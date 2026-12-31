"""Declarative base, constraint naming, and a timezone-safe datetime column."""

from __future__ import annotations

import datetime as dt

from sqlalchemy import DateTime, MetaData, TypeDecorator
from sqlalchemy.orm import DeclarativeBase

# Explicit names so Alembic can ALTER constraints, and so SQLite batch
# migrations have something to refer to.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class UtcDateTime(TypeDecorator):
    """A timestamp that is always UTC-aware in Python, on every backend.

    Postgres ``timestamptz`` already round-trips an aware datetime, but SQLite
    silently drops the offset and hands back a naive value. Mixing the two is
    how an Asia/Karachi booking quietly becomes a UTC one. This type:

    * rejects naive datetimes on the way in (a caller must be explicit),
    * normalises to UTC before storing,
    * re-attaches UTC on the way out when the driver returns a naive value.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: dt.datetime | None, dialect) -> dt.datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError(
                "Naive datetime passed to a UtcDateTime column. "
                "Attach a timezone (ZoneInfo('Asia/Karachi') or UTC) first."
            )
        return value.astimezone(dt.UTC)

    def process_result_value(self, value: dt.datetime | None, dialect) -> dt.datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=dt.UTC)
        return value.astimezone(dt.UTC)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)

    type_annotation_map = {
        dt.datetime: UtcDateTime,
    }
