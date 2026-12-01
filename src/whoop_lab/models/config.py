"""Settings SQL needs but cannot read from the environment."""

from __future__ import annotations

from sqlalchemy import CheckConstraint, SmallInteger, Text
from sqlalchemy.orm import Mapped, mapped_column

from whoop_lab.models.base import Base


class AppConfig(Base):
    """Single row. Holds what SQL needs to know but cannot read from the environment."""

    __tablename__ = "app_config"
    __table_args__ = (CheckConstraint("id = 1", name="single_row"),)

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False)
    local_timezone: Mapped[str] = mapped_column(Text)
    hr_max_estimate: Mapped[int | None] = mapped_column(SmallInteger)
