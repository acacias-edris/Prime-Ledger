from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.money import ZERO, MoneyNumeric18_4


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class GstPortalSnapshotType(StrEnum):
    GSTR1_FILED = "GSTR1_FILED"
    GSTR3B_FILED = "GSTR3B_FILED"
    PORTAL_LEDGER = "PORTAL_LEDGER"


class GstFilingStatus(StrEnum):
    PENDING = "PENDING"
    IN_PROGRESS = "IN_PROGRESS"
    FILED = "FILED"


class GstPortalSnapshot(Base):
    __tablename__ = "gst_portal_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "company_id",
            "period_mmyyyy",
            "snapshot_type",
            name="uq_gst_portal_snap_key",
        ),
        CheckConstraint(
            "snapshot_type IN ('GSTR1_FILED','GSTR3B_FILED','PORTAL_LEDGER')",
            name="ck_gst_portal_snap_type",
        ),
        CheckConstraint(
            "filing_status IN ('PENDING','IN_PROGRESS','FILED')",
            name="ck_gst_portal_snap_status",
        ),
        CheckConstraint(
            "length(period_mmyyyy) = 6",
            name="ck_gst_portal_snap_period_len",
        ),
        Index(
            "ix_gst_portal_snap_company_fy_period",
            "company_id",
            "fiscal_year_id",
            "period_mmyyyy",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    fiscal_year_id: Mapped[int] = mapped_column(
        ForeignKey("fiscal_years.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    period_mmyyyy: Mapped[str] = mapped_column(String(6), nullable=False)
    snapshot_type: Mapped[str] = mapped_column(String(24), nullable=False)
    filing_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=GstFilingStatus.PENDING.value
    )
    filing_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    arn: Mapped[str | None] = mapped_column(String(32), nullable=True)
    outward_taxable: Mapped[Decimal] = mapped_column(
        MoneyNumeric18_4, nullable=False, default=ZERO
    )
    outward_igst: Mapped[Decimal] = mapped_column(
        MoneyNumeric18_4, nullable=False, default=ZERO
    )
    outward_cgst: Mapped[Decimal] = mapped_column(
        MoneyNumeric18_4, nullable=False, default=ZERO
    )
    outward_sgst: Mapped[Decimal] = mapped_column(
        MoneyNumeric18_4, nullable=False, default=ZERO
    )
    outward_cess: Mapped[Decimal] = mapped_column(
        MoneyNumeric18_4, nullable=False, default=ZERO
    )
    itc_igst: Mapped[Decimal] = mapped_column(
        MoneyNumeric18_4, nullable=False, default=ZERO
    )
    itc_cgst: Mapped[Decimal] = mapped_column(
        MoneyNumeric18_4, nullable=False, default=ZERO
    )
    itc_sgst: Mapped[Decimal] = mapped_column(
        MoneyNumeric18_4, nullable=False, default=ZERO
    )
    itc_cess: Mapped[Decimal] = mapped_column(
        MoneyNumeric18_4, nullable=False, default=ZERO
    )
    cash_ledger_balance: Mapped[Decimal] = mapped_column(
        MoneyNumeric18_4, nullable=False, default=ZERO
    )
    credit_ledger_balance: Mapped[Decimal] = mapped_column(
        MoneyNumeric18_4, nullable=False, default=ZERO
    )
    liability_ledger_balance: Mapped[Decimal] = mapped_column(
        MoneyNumeric18_4, nullable=False, default=ZERO
    )
    raw_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, onupdate=_utc_now
    )


class Gstr2aRecord(Base):
    __tablename__ = "gstr2a_records"
    __table_args__ = (
        UniqueConstraint(
            "company_id",
            "period_mmyyyy",
            "supplier_gstin",
            "normalized_invoice_no",
            name="uq_gstr2a_key",
        ),
        CheckConstraint(
            "counterparty_filing_status IN ('Y','N')",
            name="ck_gstr2a_cf_status",
        ),
        CheckConstraint(
            "length(period_mmyyyy) = 6",
            name="ck_gstr2a_period_len",
        ),
        Index(
            "ix_gstr2a_company_period_gstin",
            "company_id",
            "period_mmyyyy",
            "supplier_gstin",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    period_mmyyyy: Mapped[str] = mapped_column(String(6), nullable=False)
    supplier_gstin: Mapped[str] = mapped_column(String(15), nullable=False)
    supplier_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    invoice_number: Mapped[str] = mapped_column(String(64), nullable=False)
    normalized_invoice_no: Mapped[str] = mapped_column(String(64), nullable=False)
    invoice_date: Mapped[date] = mapped_column(Date, nullable=False)
    taxable_value: Mapped[Decimal] = mapped_column(
        MoneyNumeric18_4, nullable=False, default=ZERO
    )
    igst_amount: Mapped[Decimal] = mapped_column(
        MoneyNumeric18_4, nullable=False, default=ZERO
    )
    cgst_amount: Mapped[Decimal] = mapped_column(
        MoneyNumeric18_4, nullable=False, default=ZERO
    )
    sgst_amount: Mapped[Decimal] = mapped_column(
        MoneyNumeric18_4, nullable=False, default=ZERO
    )
    cess_amount: Mapped[Decimal] = mapped_column(
        MoneyNumeric18_4, nullable=False, default=ZERO
    )
    counterparty_filing_status: Mapped[str] = mapped_column(
        String(8), nullable=False, default="Y"
    )
    gstr1_filing_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
