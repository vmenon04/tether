"""Shared handles passed to every worker job."""

from __future__ import annotations

from dataclasses import dataclass

import httpx

from tether.config import Settings
from tether.db import SessionFactory


@dataclass(frozen=True)
class WorkerContext:
    settings: Settings
    session_factory: SessionFactory
    http: httpx.AsyncClient

    @classmethod
    def create(
        cls, settings: Settings, session_factory: SessionFactory, http: httpx.AsyncClient
    ) -> WorkerContext:
        return cls(settings, session_factory, http)
