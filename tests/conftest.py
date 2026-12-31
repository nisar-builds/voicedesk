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
async def pg_session() -> AsyncIterator[AsyncSession]:
    """A session on a throwaway Postgres database with the real constraints."""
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
        async with maker() as s:
            yield s
    finally:
        await engine.dispose()
        admin = create_async_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
        async with admin.connect() as conn:
            await conn.exec_driver_sql(f'DROP DATABASE IF EXISTS "{test_db}"')
        await admin.dispose()
