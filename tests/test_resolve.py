"""Matching speech to rows: service names, practitioners, phone numbers."""

from __future__ import annotations

import pytest

from app.tools.resolve import (
    format_phone,
    normalise_phone,
    resolve_practitioner,
    resolve_service,
)

# ---------------------------------------------------------------------------
# Services
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("Consultation", "Consultation"),
        ("consultation", "Consultation"),
        ("a consultation please", "Consultation"),
        ("I'd like to book a consultation", "Consultation"),
        ("consult", "Consultation"),
        ("opd", "Consultation"),
        ("follow up", "Follow-up"),
        ("followup", "Follow-up"),
        ("Follow-up", "Follow-up"),
        ("review", "Follow-up"),
        ("vaccine", "Vaccination"),
        ("the jab", "Vaccination"),
        ("teeka", "Vaccination"),
        ("check up", "Health check"),
        ("checkup", "Health check"),
        ("health check", "Health check"),
        ("full check", "Health check"),
    ],
)
async def test_services_a_caller_might_say(ctx, said: str, expected: str) -> None:
    service, _ = await resolve_service(ctx.session, ctx.business, said)
    assert service is not None, f"{said!r} matched nothing"
    assert service.name == expected


async def test_a_mishearing_still_matches(ctx) -> None:
    """Speech recognition drops letters; a near miss should not be a dead end."""
    for said in ("consultaton", "consulation", "vaccinaton"):
        service, _ = await resolve_service(ctx.session, ctx.business, said)
        assert service is not None, f"{said!r} matched nothing"


async def test_something_we_do_not_offer_is_refused_with_the_menu(ctx) -> None:
    service, available = await resolve_service(ctx.session, ctx.business, "root canal")
    assert service is None
    assert [s.name for s in available] == [
        "Consultation",
        "Follow-up",
        "Health check",
        "Vaccination",
    ]


async def test_a_salon_service_is_not_matched_at_the_clinic(ctx) -> None:
    """Fuzzy matching must not reach across businesses or invent a service."""
    service, _ = await resolve_service(ctx.session, ctx.business, "hair colour")
    assert service is None


async def test_nothing_said_matches_nothing(ctx) -> None:
    service, available = await resolve_service(ctx.session, ctx.business, "please")
    assert service is None
    assert available  # the caller can still be told what is on offer


@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("haircut", "Haircut"),
        ("hair cut", "Haircut"),
        ("a trim", "Haircut"),
        ("blow dry", "Blow dry"),
        ("blowdry", "Blow dry"),
        ("hair colour", "Hair colour"),
        ("hair color", "Hair colour"),
        ("colour", "Hair colour"),
        ("highlights", "Hair colour"),
        ("nails", "Manicure"),
        ("manicure", "Manicure"),
        ("bridal", "Bridal trial"),
        ("dulhan", "Bridal trial"),
    ],
)
async def test_salon_services(salon_ctx, said: str, expected: str) -> None:
    service, _ = await resolve_service(salon_ctx.session, salon_ctx.business, said)
    assert service is not None, f"{said!r} matched nothing"
    assert service.name == expected


# ---------------------------------------------------------------------------
# Practitioners
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "said",
    ["Nadia Khan", "nadia", "Dr. Nadia", "doctor nadia khan", "khan", "Nadia Kahn"],
)
async def test_practitioners_a_caller_might_say(ctx, said: str) -> None:
    person, named = await resolve_practitioner(ctx.session, ctx.business, said)
    assert named is True
    assert person is not None, f"{said!r} matched nobody"
    assert person.name == "Nadia Khan"


async def test_no_preference_is_not_a_failure(ctx) -> None:
    """Saying nothing means "anyone", which must be distinguishable from a miss."""
    for said in (None, "", "   "):
        person, named = await resolve_practitioner(ctx.session, ctx.business, said)
        assert person is None
        assert named is False


async def test_someone_we_do_not_have_is_reported(ctx) -> None:
    person, named = await resolve_practitioner(ctx.session, ctx.business, "Dr. Zubair")
    assert person is None
    assert named is True, "the caller asked for someone; that needs saying"


# ---------------------------------------------------------------------------
# Phone numbers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("0300 0000001", "03000000001"),
        ("03000000001", "03000000001"),
        ("0300-000-0001", "03000000001"),
        ("+92 300 0000001", "03000000001"),
        ("92-300-0000001", "03000000001"),
        ("(0300) 0000001", "03000000001"),
        ("300 0000001", "03000000001"),
    ],
)
def test_phone_shapes_a_caller_might_give(said: str, expected: str) -> None:
    assert normalise_phone(said) == expected


@pytest.mark.parametrize(
    "said",
    ["", "   ", "hello", "12345", "021 3500 0000", "0300 000000", "030000000012"],
)
def test_numbers_that_are_not_pakistani_mobiles_are_rejected(said: str) -> None:
    assert normalise_phone(said) is None


def test_a_landline_is_not_accepted_as_a_mobile() -> None:
    """The clinic's own 021 landline must not pass as a caller's mobile."""
    assert normalise_phone("021 3500 0000") is None


def test_formatting_is_how_a_number_is_read_back() -> None:
    assert format_phone("03000000001") == "0300 0000001"
    assert format_phone("0300 0000001") == "0300 0000001"


def test_formatting_leaves_an_unexpected_number_alone() -> None:
    assert format_phone("12345") == "12345"


def test_normalise_then_format_is_stable() -> None:
    for said in ("+92 300 0000001", "0300-000-0001", "03000000001"):
        assert format_phone(normalise_phone(said) or "") == "0300 0000001"
