"""Service aliases, and phone numbers stored as canonical digits.

Revision ID: 0002
Revises: 0001
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Other things a caller calls a service ("check up", "jab", "colour").
    # A server_default is required because existing rows must get a value
    # before the NOT NULL can hold; the ORM supplies `[]` for new rows.
    op.add_column(
        "services",
        sa.Column(
            "aliases",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
    )

    # Phone numbers become canonical 11-digit strings ("0300 0000001" ->
    # "03000000001") so a lookup is an indexed equality test instead of a scan
    # with string munging. Formatting for display moves to
    # `app.tools.resolve.format_phone`.
    #
    # Only the digits are kept, and only where the result still looks like a
    # Pakistani mobile; anything else is left exactly as it was rather than
    # being mangled into a number that cannot be dialled.
    for table in ("customers", "callback_requests"):
        op.execute(
            f"""
            UPDATE {table}
            SET phone = regexp_replace(phone, '\\D', '', 'g')
            WHERE regexp_replace(phone, '\\D', '', 'g') ~ '^03[0-9]{{9}}$'
            """
            if op.get_bind().dialect.name == "postgresql"
            else f"""
            UPDATE {table}
            SET phone = replace(phone, ' ', '')
            WHERE length(replace(phone, ' ', '')) = 11
              AND replace(phone, ' ', '') LIKE '03%'
            """
        )


def downgrade() -> None:
    op.drop_column("services", "aliases")
    # Phone formatting is not restored: the digits are the data, the spacing
    # was presentation, and re-inserting a space would be a guess.
