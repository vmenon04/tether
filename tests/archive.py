"""Writes WHOOP payloads (tests/payloads.py) into the archive tables, as the retired API
sync stored them: top-level fields and score fields flattened into columns, sleep_needed.*
with a `sleep_needed_` prefix, and the whole payload in `raw`."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import DateTime, Uuid, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from tether.models import Base, Cycle, Recovery, Sleep, Workout

Record = dict[str, Any]


def _columns(table: type[Base], raw: Record) -> dict[str, Any]:
    values: dict[str, Any] = {k: v for k, v in raw.items() if not isinstance(v, dict)}
    for name, value in (raw.get("score") or {}).items():
        if isinstance(value, dict):
            prefix = "sleep_needed_" if name == "sleep_needed" else ""
            values.update({prefix + k: v for k, v in value.items()})
        else:
            values[name] = value
    columns = table.__table__.c
    values = {k: v for k, v in values.items() if k in columns}
    for name, value in values.items():
        if isinstance(value, str) and isinstance(columns[name].type, DateTime):
            values[name] = datetime.fromisoformat(value)
        elif isinstance(value, str) and isinstance(columns[name].type, Uuid):
            values[name] = UUID(value)
    return {**values, "raw": raw, "fetched_at": datetime.now(UTC)}


async def _put(session: AsyncSession, table: type[Base], key: str, raw: Record) -> None:
    values = _columns(table, raw)
    statement = insert(table).values(**values)
    changes = {name: statement.excluded[name] for name in values if name != key}
    await session.execute(statement.on_conflict_do_update(index_elements=[key], set_=changes))


async def upsert_cycle(session: AsyncSession, raw: Record) -> None:
    await _put(session, Cycle, "id", raw)


async def upsert_sleep(session: AsyncSession, raw: Record) -> None:
    await _put(session, Sleep, "id", raw)


async def upsert_recovery(session: AsyncSession, raw: Record) -> None:
    await _put(session, Recovery, "sleep_id", raw)


async def upsert_workout(session: AsyncSession, raw: Record) -> None:
    await _put(session, Workout, "id", raw)


async def soft_delete_recovery(session: AsyncSession, sleep_id: UUID) -> None:
    now = datetime.now(UTC)
    await session.execute(
        update(Recovery).where(Recovery.sleep_id == sleep_id).values(deleted_at=now)
    )


async def soft_delete_sleep(session: AsyncSession, sleep_id: UUID) -> None:
    now = datetime.now(UTC)
    await session.execute(update(Sleep).where(Sleep.id == sleep_id).values(deleted_at=now))
    await soft_delete_recovery(session, sleep_id)
