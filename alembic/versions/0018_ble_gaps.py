"""Gaps in the band's history: ble_gaps.

Revision ID: 0018
Revises: 0017

One row per stretch of at least two minutes with no per-second record, keyed by the
last record before it, with its cause (`pipeline.gaps.Cause`): battery ran flat,
records missing, paused after a restart, charging off the wrist, not worn, or
unexplained. Found on import from the captures, which carry the band's record index;
`ble_minutes` does not.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | None = None
depends_on: str | None = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "ble_gaps",
        sa.Column("started_at", TS, nullable=False),
        sa.Column("ended_at", TS, nullable=False),
        sa.Column("missing_records", sa.Integer(), nullable=False),
        sa.Column("cause", sa.Text(), nullable=False),
        sa.Column("decoder_version", sa.Text(), nullable=False),
        sa.Column("detected_at", TS, server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("started_at", name=op.f("pk_ble_gaps")),
    )


def downgrade() -> None:
    op.drop_table("ble_gaps")
