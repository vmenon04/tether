"""Runtime configuration, read from environment variables."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL, make_url

from tether.db import build_database_url

HOST_NAME = re.compile(r"(\*\.)?[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*")
THIS_COMPUTER = ("localhost", "127.0.0.1", "[::1]")


def _split(value: str) -> list[str]:
    return [name.strip() for name in value.split(",") if name.strip()]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Either the parts (what Compose passes; any password works) or a full, already
    # percent-encoded DATABASE_URL, which wins when both are set.
    database_url: SecretStr | None = None
    postgres_host: str = "db"
    postgres_port: int = 5432
    postgres_user: str | None = None
    postgres_password: SecretStr | None = None
    postgres_db: str | None = None

    # Grafana's address, if not /grafana/ on this app's own host (a tunnel routes that path
    # to Grafana). Locally, without a tunnel: http://localhost:3001/grafana/.
    grafana_url: str | None = None

    # Host names the app answers to, separated by commas ("*.example.com" covers every name
    # under it). Empty: any. Names for this computer are always allowed; see `hosts`.
    allowed_hosts: str = ""

    local_timezone: str = "America/New_York"
    # Estimated maximum heart rate for training load (Strain), e.g. 208 - 0.7 x age
    # (Tanaka et al. 2001). The database uses the higher of this and the highest clean
    # full-minute heart rate the band has recorded (the hr_max view).
    hr_max_estimate: int | None = Field(default=None, ge=120, le=230)

    ntfy_url: str | None = Field(default=None, description="Full topic URL, e.g. https://ntfy.sh/x")
    ntfy_token: SecretStr | None = None

    # Password for the read-only `grafana_ro` database role. Unset: the role is not created.
    grafana_db_password: SecretStr | None = None

    # Local hour of the daily reminder while band data is overdue.
    morning_alert_hour: int = Field(default=12, ge=0, le=23)

    # Band data on the server older than this many hours means a drain is overdue: alert
    # once when it crosses, then each day at `morning_alert_hour` until a drain arrives.
    band_stale_hours: float = Field(default=36.0, gt=0)
    # Days of history the band holds before it overwrites the oldest (measured 22 to 27
    # on the owner's band; the low end, so the countdown errs early).
    band_history_days: float = Field(default=22.0, gt=0)

    # Bluetooth captures copied to the server (scripts/push_ble.sh). The worker imports
    # any it has not imported yet, with those taken up to `capture_import_days` days
    # either side, so nights split between captures are read whole.
    captures_dir: Path = Path("/captures")
    capture_poll_minutes: int = 5
    # Leave captures alone that changed less than this many seconds ago: still being written.
    capture_settle_seconds: float = 0.0
    capture_import_days: int = 3

    log_level: str = "INFO"

    @property
    def hosts(self) -> list[str] | None:
        """The host names to answer to, or None for any. This computer's own names are safe
        to allow, as another website's requests carry that site's name, and the container's
        health check uses one."""
        names = _split(self.allowed_hosts)
        return [*names, *THIS_COMPUTER] if names else None

    @field_validator("allowed_hosts")
    @classmethod
    def _valid_hosts(cls, value: str) -> str:
        for name in _split(value):
            if not HOST_NAME.fullmatch(name):
                raise ValueError(f"not a host name: {name} (leave out https://, ports and paths)")
        return value

    @field_validator("local_timezone")
    @classmethod
    def _valid_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown timezone: {value}") from exc
        return value

    @field_validator(
        "ntfy_url",
        "ntfy_token",
        "grafana_db_password",
        "database_url",
        "hr_max_estimate",
        mode="before",
    )
    @classmethod
    def _empty_is_none(cls, value: object) -> object:
        return None if value == "" else value

    @model_validator(mode="after")
    def _database_is_configured(self) -> Settings:
        if self.database_url is None and not (
            self.postgres_user and self.postgres_password and self.postgres_db
        ):
            raise ValueError(
                "set DATABASE_URL, or POSTGRES_USER, POSTGRES_PASSWORD and POSTGRES_DB"
            )
        return self

    @property
    def db_url(self) -> URL:
        if self.database_url is not None:
            return make_url(self.database_url.get_secret_value())
        if not (self.postgres_user and self.postgres_password and self.postgres_db):
            raise ValueError("database is not configured")  # unreachable after validation
        return build_database_url(
            user=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            database=self.postgres_db,
            host=self.postgres_host,
            port=self.postgres_port,
        )

    @property
    def grafana_home(self) -> str:
        return self.grafana_url or "/grafana/"

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.local_timezone)


@lru_cache
def get_settings() -> Settings:
    return Settings()
