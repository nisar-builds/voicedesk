"""Shared fixtures.

Unit tests run against in-memory SQLite — fast, no services to start. SQLite
cannot express the GiST exclusion constraint, so the tests that prove the
database itself refuses a double booking are marked ``postgres`` and skipped
by default. Run them with::

    uv run pytest -m postgres

They build a throwaway ``<db>_test`` database next to the configured one, so
the development data is never touched.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import AsyncIterator
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio
from sqlalchemy import event
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings
from app.db import models  # noqa: F401  -- registers tables on Base.metadata
from app.db.base import Base

KARACHI = ZoneInfo("Asia/Karachi")


@pytest.fixture(scope="session")
def karachi() -> ZoneInfo:
    return KARACHI


@pytest.fixture
def today() -> dt.date:
    """A fixed Wednesday, so weekday-dependent tests never drift."""
    return dt.date(2027, 1, 6)


# The instant every tool test runs at: Wednesday 6 January 2027, 10:00 in
# Karachi. Fixed, so "tomorrow" and "next Monday" mean the same thing in every
# test, and so a slot at 17:00 is always in the future.
NOW = dt.datetime(2027, 1, 6, 10, 0, tzinfo=KARACHI).astimezone(dt.UTC)


@pytest.fixture
def now() -> dt.datetime:
    return NOW


@pytest_asyncio.fixture
async def ctx(session: AsyncSession):
    """A clinic with staff, services and hours — and an empty diary.

    The seed's two weeks of appointments are cleared: a test that books 17:00
    should fail because of the rule under test, never because the seed's
    pseudo-random diary happened to take that slot. Tests that need a clash
    create one themselves, which also documents what the clash is.
    """
    from sqlalchemy import delete

    from app.db.models import Booking
    from app.seed import seed
    from app.tools import build_context

    await seed(session, today=NOW.astimezone(KARACHI).date())
    await session.execute(delete(Booking))
    await session.commit()
    return await build_context(session, slug="clinic", now=NOW)


@pytest_asyncio.fixture
async def salon_ctx(session: AsyncSession):
    """The salon preset, also with an empty diary."""
    from sqlalchemy import delete

    from app.db.models import Booking
    from app.seed import seed
    from app.tools import build_context

    await seed(session, today=NOW.astimezone(KARACHI).date())
    await session.execute(delete(Booking))
    await session.commit()
    return await build_context(session, slug="salon", now=NOW)


@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    """An in-memory SQLite session with the full schema.

    ``PRAGMA foreign_keys`` is switched on so SQLite enforces the foreign keys
    it otherwise ignores. Without it the unit-test backend silently accepts
    referential breakage that Postgres would reject, which is the wrong way
    round for a test database.
    """
    engine = create_async_engine("sqlite+aiosqlite://", future=True)

    @event.listens_for(engine.sync_engine, "connect")
    def _enable_foreign_keys(dbapi_connection, _record):  # noqa: ANN202
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    async with maker() as s:
        yield s
    await engine.dispose()


# ---------------------------------------------------------------------------
# Postgres-only
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def pg_sessionmaker():
    """A sessionmaker on a throwaway Postgres database with the real constraints.

    A maker rather than a single session, because proving the exclusion
    constraint works takes two connections writing at the same time.
    """
    url = make_url(get_settings().database_url)
    if url.get_backend_name() != "postgresql":
        pytest.skip("DATABASE_URL is not PostgreSQL")

    test_db = f"{url.database}_test"
    admin = create_async_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        async with admin.connect() as conn:
            await conn.exec_driver_sql(f'DROP DATABASE IF EXISTS "{test_db}"')
            await conn.exec_driver_sql(f'CREATE DATABASE "{test_db}"')
    except Exception as exc:  # pragma: no cover - environment problem, not a bug
        await admin.dispose()
        pytest.skip(f"cannot reach PostgreSQL: {exc}")
    await admin.dispose()

    engine = create_async_engine(url.set(database=test_db))
    async with engine.begin() as conn:
        # create_all attaches btree_gist and the exclusion constraint via the
        # dialect-guarded DDL in app/db/models.py.
        await conn.run_sync(Base.metadata.create_all)

    maker = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    try:
        yield maker
    finally:
        await engine.dispose()
        admin = create_async_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
        async with admin.connect() as conn:
            await conn.exec_driver_sql(f'DROP DATABASE IF EXISTS "{test_db}"')
        await admin.dispose()


@pytest_asyncio.fixture
async def pg_session(pg_sessionmaker) -> AsyncIterator[AsyncSession]:
    """One session on that throwaway database."""
    async with pg_sessionmaker() as s:
        yield s


@pytest_asyncio.fixture
async def pg_ctx(pg_sessionmaker):
    """A seeded clinic on real PostgreSQL, diary emptied, plus the sessionmaker.

    Returns `(build, sessionmaker)`: `build(session)` makes a ToolContext at the
    same fixed instant, so a test can drive two concurrent callers.
    """
    from sqlalchemy import delete

    from app.db.models import Booking
    from app.seed import seed
    from app.tools import build_context

    async with pg_sessionmaker() as setup:
        await seed(setup, today=NOW.astimezone(KARACHI).date())
        await setup.execute(delete(Booking))
        await setup.commit()

    async def build(session: AsyncSession):
        return await build_context(session, slug="clinic", now=NOW)

    return build, pg_sessionmaker


# ---------------------------------------------------------------------------
# The HTTP surface
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def api(session: AsyncSession):
    """An HTTP client on the app, wired to the test session and the fakes.

    Four things are overridden, and each would otherwise reach outside the
    test: the database session (the app builds its own engine), the clock (so
    "tomorrow evening" means the same Thursday in every run), and the three
    providers (so no key is needed and nothing is billed).

    The language model is returned alongside the client so a test can script
    the next turn: `llm.script = [...]`.
    """
    from asgi_lifespan import LifespanManager
    from httpx import ASGITransport, AsyncClient

    from app.api.deps import get_now
    from app.db.session import get_session
    from app.main import app
    from app.providers.fake import FakeLanguageModel, FakeSpeechToText, FakeTextToSpeech
    from app.seed import seed

    await seed(session, today=NOW.astimezone(KARACHI).date())
    await session.commit()

    llm = FakeLanguageModel(script=[], name="fake", model="fake-model")
    fakes = {"stt": FakeSpeechToText(), "llm": llm, "tts": FakeTextToSpeech()}

    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_now] = lambda: NOW
    try:
        async with LifespanManager(app):
            # Replace the real providers the lifespan just built.
            app.state.providers = fakes
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                yield client, llm, fakes
    finally:
        app.dependency_overrides.clear()
