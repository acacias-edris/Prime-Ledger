from __future__ import annotations

from datetime import datetime, timezone
from enum import StrEnum

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ImportTarget(StrEnum):
    LEDGERS = "LEDGERS"
    ITEMS = "ITEMS"
    VOUCHERS = "VOUCHERS"


class ImportMappingPreset(Base):
    __tablename__ = "import_mapping_presets"
    __table_args__ = (
        UniqueConstraint(
            "company_id",
            "import_target",
            "name",
            name="uq_import_preset_company_name",
        ),
        CheckConstraint(
            "import_target IN ('LEDGERS','ITEMS','VOUCHERS')",
            name="ck_import_preset_target",
        ),
        Index("ix_import_presets_company_target", "company_id", "import_target"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    import_target: Mapped[str] = mapped_column(String(16), nullable=False)
    column_map_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
