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
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.core.money import ZERO, MoneyNumeric18_4

if TYPE_CHECKING:
    from app.models.invoicing import Invoice
    from app.models.ledger import Ledger, Voucher


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Gstr2bDocCategory(StrEnum):
    B2B = "B2B"
    B2BA = "B2BA"
    CDNR = "CDNR"
    CDNRA = "CDNRA"
    ISD = "ISD"
    IMPG = "IMPG"
    IMPGSEZ = "IMPGSEZ"


class ImsAction(StrEnum):
    A = "A"
    R = "R"
    P = "P"
    NAT = "NAT"


class Gstr2bReconStatus(StrEnum):
    EXACT_MATCH = "EXACT_MATCH"
    VALUE_MISMATCH = "VALUE_MISMATCH"
    MISSING_IN_BOOKS = "MISSING_IN_BOOKS"
    MISSING_IN_2B = "MISSING_IN_2B"
    REJECTED_IMS = "REJECTED_IMS"
    PENDING_IMS = "PENDING_IMS"


class TdsThresholdBasis(StrEnum):
    CUMULATIVE_FULL = "CUMULATIVE_FULL"
    EXCESS_ONLY = "EXCESS_ONLY"


class Gstr2bRecord(Base):
    __tablename__ = "gstr2b_records"
    __table_args__ = (
        UniqueConstraint(
            "company_id",
            "return_period",
            "doc_category",
            "supplier_gstin",
            "invoice_no",
            name="uq_gstr2b_doc",
        ),
        CheckConstraint(
            "doc_category IN ('B2B','B2BA','CDNR','CDNRA','ISD','IMPG','IMPGSEZ')",
            name="ck_gstr2b_doc_category",
        ),
        CheckConstraint(
            "itc_availability IN ('Y','N')",
            name="ck_gstr2b_itc_avail",
        ),
        CheckConstraint(
            "ims_action IN ('A','R','P','NAT')",
            name="ck_gstr2b_ims_action",
        ),
        CheckConstraint(
            "ims_pending_periods >= 0",
            name="ck_gstr2b_ims_pending_non_neg",
        ),
        CheckConstraint(
            "recon_status IN ('EXACT_MATCH','VALUE_MISMATCH','MISSING_IN_BOOKS',"
            "'MISSING_IN_2B','REJECTED_IMS','PENDING_IMS')",
            name="ck_gstr2b_recon_status",
        ),
        Index(
            "ix_gstr2b_company_period_status",
            "company_id",
            "return_period",
            "recon_status",
            "ims_action",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    return_period: Mapped[str] = mapped_column(String(6), nullable=False)
    doc_category: Mapped[str] = mapped_column(String(16), nullable=False)
    supplier_gstin: Mapped[str] = mapped_column(String(15), nullable=False)
    supplier_name: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    supplier_filing_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    invoice_no: Mapped[str] = mapped_column(String(40), nullable=False)
    invoice_date: Mapped[date] = mapped_column(Date, nullable=False)
    invoice_type: Mapped[str] = mapped_column(String(8), nullable=False, default="R")
    place_of_supply: Mapped[str] = mapped_column(String(8), nullable=False)
    is_reverse_charge: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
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
    invoice_value: Mapped[Decimal] = mapped_column(
        MoneyNumeric18_4, nullable=False, default=ZERO
    )
    itc_availability: Mapped[str] = mapped_column(String(1), nullable=False, default="Y")
    itc_reason: Mapped[str | None] = mapped_column(String(160), nullable=True)
    ims_action: Mapped[str] = mapped_column(
        String(4), nullable=False, default=ImsAction.NAT.value
    )
    ims_pending_periods: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=0
    )
    source_type: Mapped[str | None] = mapped_column(String(24), nullable=True)
    irn: Mapped[str | None] = mapped_column(String(64), nullable=True)
    matched_voucher_id: Mapped[int | None] = mapped_column(
        ForeignKey("vouchers.id", ondelete="SET NULL"), nullable=True
    )
    matched_invoice_id: Mapped[int | None] = mapped_column(
        ForeignKey("invoices.id", ondelete="SET NULL"), nullable=True
    )
    recon_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default=Gstr2bReconStatus.MISSING_IN_BOOKS.value
    )
    variance_amount: Mapped[Decimal] = mapped_column(
        MoneyNumeric18_4, nullable=False, default=ZERO
    )
    raw_payload_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, onupdate=_utc_now
    )

    matched_invoice: Mapped["Invoice | None"] = relationship(lazy="selectin")
    matched_voucher: Mapped["Voucher | None"] = relationship(lazy="selectin")


class TdsSection(Base):
    __tablename__ = "tds_sections"
    __table_args__ = (
        UniqueConstraint(
            "company_id",
            "section_code",
            "effective_from",
            name="uq_tds_sections_company_code_eff",
        ),
        CheckConstraint(
            "rate_individual_huf >= 0 AND rate_company_other >= 0 AND rate_no_pan >= 0 "
            "AND single_txn_threshold >= 0 AND annual_agg_threshold >= 0",
            name="ck_tds_sections_non_neg",
        ),
        CheckConstraint(
            "threshold_basis IN ('CUMULATIVE_FULL', 'EXCESS_ONLY')",
            name="ck_tds_sections_threshold_basis",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    section_code: Mapped[str] = mapped_column(String(16), nullable=False)
    description: Mapped[str] = mapped_column(String(160), nullable=False)
    rate_individual_huf: Mapped[Decimal] = mapped_column(
        MoneyNumeric18_4, nullable=False
    )
    rate_company_other: Mapped[Decimal] = mapped_column(
        MoneyNumeric18_4, nullable=False
    )
    rate_no_pan: Mapped[Decimal] = mapped_column(
        MoneyNumeric18_4, nullable=False, default=Decimal("20.0000")
    )
    single_txn_threshold: Mapped[Decimal] = mapped_column(
        MoneyNumeric18_4, nullable=False, default=ZERO
    )
    annual_agg_threshold: Mapped[Decimal] = mapped_column(
        MoneyNumeric18_4, nullable=False, default=ZERO
    )
    threshold_basis: Mapped[str] = mapped_column(
        String(20), nullable=False, default=TdsThresholdBasis.CUMULATIVE_FULL.value
    )
    tds_payable_ledger_id: Mapped[int] = mapped_column(
        ForeignKey("ledgers.id", ondelete="RESTRICT"), nullable=False
    )
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    tds_payable_ledger: Mapped["Ledger"] = relationship(
        lazy="selectin", foreign_keys=[tds_payable_ledger_id]
    )


class TdsDeduction(Base):
    __tablename__ = "tds_deductions"
    __table_args__ = (
        CheckConstraint(
            "gross_amount > 0 AND tds_rate_applied >= 0 AND tds_amount >= 0",
            name="ck_tds_deductions_amounts",
        ),
        CheckConstraint(
            "quarter IN ('Q1','Q2','Q3','Q4')",
            name="ck_tds_deductions_quarter",
        ),
        Index(
            "ix_tds_deductions_fy_vendor_sec",
            "company_id",
            "fiscal_year_id",
            "vendor_ledger_id",
            "tds_section_id",
            "is_cancelled",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    fiscal_year_id: Mapped[int] = mapped_column(
        ForeignKey("fiscal_years.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    voucher_id: Mapped[int] = mapped_column(
        ForeignKey("vouchers.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    invoice_id: Mapped[int | None] = mapped_column(
        ForeignKey("invoices.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    vendor_ledger_id: Mapped[int] = mapped_column(
        ForeignKey("ledgers.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    tds_section_id: Mapped[int] = mapped_column(
        ForeignKey("tds_sections.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    deduction_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    gross_amount: Mapped[Decimal] = mapped_column(MoneyNumeric18_4, nullable=False)
    tds_rate_applied: Mapped[Decimal] = mapped_column(MoneyNumeric18_4, nullable=False)
    tds_amount: Mapped[Decimal] = mapped_column(MoneyNumeric18_4, nullable=False)
    pan_available: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    challan_no: Mapped[str | None] = mapped_column(String(32), nullable=True)
    challan_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    bsr_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    quarter: Mapped[str] = mapped_column(String(2), nullable=False)
    is_cancelled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    vendor_ledger: Mapped["Ledger"] = relationship(
        lazy="selectin", foreign_keys=[vendor_ledger_id]
    )
    tds_section: Mapped["TdsSection"] = relationship(
        lazy="selectin", foreign_keys=[tds_section_id]
    )
    voucher: Mapped["Voucher"] = relationship(lazy="selectin")
    invoice: Mapped["Invoice | None"] = relationship(lazy="selectin")
