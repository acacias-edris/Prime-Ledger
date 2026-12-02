from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.core.money import MoneyNumeric18_4

if TYPE_CHECKING:
    from app.models.ledger import Ledger


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class RuleDirection(StrEnum):
    DEBIT = "DEBIT"
    CREDIT = "CREDIT"
    ANY = "ANY"


class RuleMatchField(StrEnum):
    NARRATION = "NARRATION"
    REFERENCE = "REFERENCE"
    ANY = "ANY"


class RuleMatchOperator(StrEnum):
    CONTAINS = "CONTAINS"
    STARTS_WITH = "STARTS_WITH"
    EXACT = "EXACT"
    REGEX = "REGEX"


class RecurringFrequency(StrEnum):
    DAILY = "DAILY"
    WEEKLY = "WEEKLY"
    MONTHLY = "MONTHLY"
    QUARTERLY = "QUARTERLY"
    ANNUAL = "ANNUAL"


class OcrDocumentStatus(StrEnum):
    UPLOADED = "UPLOADED"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    CONVERTED = "CONVERTED"
    FAILED = "FAILED"
    ARCHIVED = "ARCHIVED"


class OcrProviderType(StrEnum):
    MOCK = "MOCK"
    EXTERNAL_VISION = "EXTERNAL_VISION"


class CategorizationRule(Base):
    __tablename__ = "categorization_rules"
    __table_args__ = (
        CheckConstraint(
            "direction IN ('DEBIT','CREDIT','ANY')",
            name="ck_cat_rules_valid_direction",
        ),
        CheckConstraint(
            "match_field IN ('NARRATION','REFERENCE','ANY')",
            name="ck_cat_rules_valid_field",
        ),
        CheckConstraint(
            "match_operator IN ('CONTAINS','STARTS_WITH','EXACT','REGEX')",
            name="ck_cat_rules_valid_operator",
        ),
        CheckConstraint(
            "min_amount IS NULL OR max_amount IS NULL OR min_amount <= max_amount",
            name="ck_cat_rules_amount_bounds",
        ),
        CheckConstraint(
            "hit_count >= 0",
            name="ck_cat_rules_non_negative_hits",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    direction: Mapped[str] = mapped_column(
        String(10), nullable=False, default=RuleDirection.ANY.value
    )
    match_field: Mapped[str] = mapped_column(
        String(16), nullable=False, default=RuleMatchField.NARRATION.value
    )
    match_operator: Mapped[str] = mapped_column(
        String(16), nullable=False, default=RuleMatchOperator.CONTAINS.value
    )
    match_pattern: Mapped[str] = mapped_column(String(200), nullable=False)
    min_amount: Mapped[Decimal | None] = mapped_column(
        MoneyNumeric18_4, nullable=True
    )
    max_amount: Mapped[Decimal | None] = mapped_column(
        MoneyNumeric18_4, nullable=True
    )
    target_ledger_id: Mapped[int] = mapped_column(
        ForeignKey("ledgers.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    default_gst_rate: Mapped[Decimal | None] = mapped_column(
        MoneyNumeric18_4, nullable=True
    )
    is_reverse_charge: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    narration_template: Mapped[str | None] = mapped_column(
        String(255), nullable=True
    )
    hit_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    target_ledger: Mapped["Ledger"] = relationship(lazy="selectin")


class RecurringTemplate(Base):
    __tablename__ = "recurring_templates"
    __table_args__ = (
        CheckConstraint(
            "voucher_type IN ('JOURNAL','PAYMENT','RECEIPT','SALES','PURCHASE')",
            name="ck_recurring_valid_vtype",
        ),
        CheckConstraint(
            "frequency IN ('DAILY','WEEKLY','MONTHLY','QUARTERLY','ANNUAL')",
            name="ck_recurring_valid_freq",
        ),
        CheckConstraint(
            "interval_count >= 1",
            name="ck_recurring_positive_interval",
        ),
        CheckConstraint(
            "day_of_month IS NULL OR (day_of_month >= 1 AND day_of_month <= 31)",
            name="ck_recurring_valid_dom",
        ),
        Index("ix_recurring_due", "is_active", "next_run_date", "company_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    voucher_type: Mapped[str] = mapped_column(String(24), nullable=False)
    frequency: Mapped[str] = mapped_column(String(16), nullable=False)
    interval_count: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=1
    )
    day_of_month: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    next_run_date: Mapped[date] = mapped_column(Date, nullable=False)
    last_run_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    auto_post: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    template_payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )


class OcrDocument(Base):
    __tablename__ = "ocr_documents"
    __table_args__ = (
        UniqueConstraint("company_id", "file_sha256", name="uq_ocr_company_sha256"),
        CheckConstraint(
            "mime_type IN ('application/pdf','image/jpeg','image/png','image/webp')",
            name="ck_ocr_valid_mime",
        ),
        CheckConstraint(
            "file_size_bytes > 0 AND file_size_bytes <= 10485760",
            name="ck_ocr_valid_size",
        ),
        CheckConstraint(
            "status IN ('UPLOADED','NEEDS_REVIEW','CONVERTED','FAILED','ARCHIVED')",
            name="ck_ocr_valid_status",
        ),
        CheckConstraint(
            "ocr_provider IN ('MOCK','EXTERNAL_VISION')",
            name="ck_ocr_valid_provider",
        ),
        Index("ix_ocr_company_status", "company_id", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(64), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    file_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    storage_path: Mapped[str] = mapped_column(String(512), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=OcrDocumentStatus.UPLOADED.value
    )
    ocr_provider: Mapped[str] = mapped_column(
        String(32), nullable=False, default=OcrProviderType.MOCK.value
    )
    extracted_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence_score: Mapped[Decimal | None] = mapped_column(
        MoneyNumeric18_4, nullable=True
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    linked_voucher_id: Mapped[int | None] = mapped_column(
        ForeignKey("vouchers.id", ondelete="SET NULL"), nullable=True
    )
    linked_invoice_id: Mapped[int | None] = mapped_column(
        ForeignKey("invoices.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
