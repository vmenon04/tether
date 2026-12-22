"""Record which capture files the worker has imported: ble_imported_captures.

Revision ID: 0017
Revises: 0016

The worker used to import only captures taken in the last few days, so one copied to the
server later than that was never imported. It now imports any file this table does not
list with the same size and modification time. `failed` marks a file that could not be
read; the worker tries it again when it restarts.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "ble_imported_captures",
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("mtime_ns", sa.BigInteger(), nullable=False),
        sa.Column("failed", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column(
            "imported_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("path", name=op.f("pk_ble_imported_captures")),
    )


def downgrade() -> None:
    op.drop_table("ble_imported_captures")
