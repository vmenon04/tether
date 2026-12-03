"""Gaps in the band's history: `ble_gaps`.

Revision ID: 0016
Revises: 0015

One row per stretch of at least two minutes with no per-second record, keyed by the
last record before it, with its cause (`ble.gaps.Cause`): not worn, paused after a
restart, records missing, or unexplained. Found on import from the captures, which
carry the band's record index; `ble_minutes` does not.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0016"
down_revision: str | None = "0015"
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
        sa.PrimaryKeyConstraint("started_at", name="pk_ble_gaps"),
    )


def downgrade() -> None:
    op.drop_table("ble_gaps")
