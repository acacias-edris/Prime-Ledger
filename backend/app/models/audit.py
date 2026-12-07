from __future__ import annotations

from datetime import date, datetime, timezone
from enum import StrEnum
from uuid import uuid4

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


class AuditEntityType(StrEnum):
    VOUCHER = "VOUCHER"
    INVOICE = "INVOICE"
    LEDGER = "LEDGER"
    FISCAL_YEAR = "FISCAL_YEAR"
    BANK_RULE = "BANK_RULE"
    RECURRING_TEMPLATE = "RECURRING_TEMPLATE"
    OCR_DOCUMENT = "OCR_DOCUMENT"
    GST_PORTAL_SNAPSHOT = "GST_PORTAL_SNAPSHOT"
    BULK_IMPORT = "BULK_IMPORT"
    COMPANY = "COMPANY"


class AuditActionType(StrEnum):
    CREATE = "CREATE"
    UPDATE = "UPDATE"
    CANCEL = "CANCEL"
    LOCK = "LOCK"
    RECLASSIFY = "RECLASSIFY"


class AuditLog(Base):
    """
    Strictly append-only MCA Rule 3(1) & Rule 11(g) tamper-evident edit log.
    Protected by SHA-256 hash chaining and SQLite BEFORE UPDATE/DELETE triggers.
    """

    __tablename__ = "audit_logs"
    __table_args__ = (
        UniqueConstraint(
            "company_id",
            "entity_type",
            "entity_id",
            "version_seq",
            name="uq_audit_logs_entity_ver",
        ),
        CheckConstraint("version_seq >= 1", name="version_seq_positive"),
        CheckConstraint(
            "action_type IN ('CREATE','UPDATE','CANCEL','LOCK','RECLASSIFY')",
            name="valid_action_type",
        ),
        Index("ix_audit_logs_company_time", "company_id", "logged_at_utc"),
        Index("ix_audit_logs_entity", "company_id", "entity_type", "entity_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    audit_uuid: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, default=lambda: str(uuid4())
    )
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False
    )
    entity_type: Mapped[str] = mapped_column(String(40), nullable=False)
    entity_id: Mapped[int] = mapped_column(Integer, nullable=False)
    entity_ref: Mapped[str] = mapped_column(String(64), nullable=False)
    version_seq: Mapped[int] = mapped_column(Integer, nullable=False)
    action_type: Mapped[str] = mapped_column(String(16), nullable=False)
    actor_name: Mapped[str] = mapped_column(
        String(120),
        nullable=False,
        default="System / Local Admin",
        server_default="System / Local Admin",
    )
    edit_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    effective_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    logged_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    before_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    after_json: Mapped[str] = mapped_column(Text, nullable=False)
    field_diffs_json: Mapped[str] = mapped_column(
        Text, nullable=False, default="[]", server_default="[]"
    )
    prev_record_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    record_hash: Mapped[str] = mapped_column(String(64), nullable=False)
