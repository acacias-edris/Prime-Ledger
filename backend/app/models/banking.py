from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from enum import StrEnum
import hashlib
import re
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
    UniqueConstraint,
    event,
    inspect as sa_inspect,
)
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship
from sqlalchemy.orm.base import NO_VALUE

from app.core.database import Base
from app.core.money import ZERO, MoneyNumeric18_4, format_money_str, quantize_money
from app.modules.banking.exceptions import (
    BankingOverAllocationError,
    InvalidReconciliationError,
)

if TYPE_CHECKING:
    from app.models.ledger import Ledger, VoucherLine


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class CsvPreset(StrEnum):
    AUTO = "AUTO"
    HDFC = "HDFC"
    SBI = "SBI"
    ICICI = "ICICI"
    AXIS = "AXIS"
    GENERIC_CSV = "GENERIC_CSV"
    OFX = "OFX"


class PaymentMode(StrEnum):
    UPI = "UPI"
    NEFT = "NEFT"
    RTGS = "RTGS"
    IMPS = "IMPS"
    CHEQUE = "CHEQUE"
    OTHER = "OTHER"


class StatementLineStatus(StrEnum):
    UNRECONCILED = "UNRECONCILED"
    PARTIAL = "PARTIAL"
    RECONCILED = "RECONCILED"
    IGNORED = "IGNORED"


class StatementSourceType(StrEnum):
    CSV = "CSV"
    OFX = "OFX"
    SETU_AA = "SETU_AA"


class MatchMethod(StrEnum):
    AUTO_REF = "AUTO_REF"
    MANUAL = "MANUAL"
    SPLIT = "SPLIT"


_MULTI_WS_RE = re.compile(r"\s+")


def canonical_statement_base_tuple(
    *,
    txn_date: date,
    withdrawal: Decimal,
    deposit: Decimal,
    narration: str,
    raw_ref_no: str,
    closing_balance: Decimal | None,
) -> tuple[str, str, str, str, str, str]:
    """Produces the canonical base tuple shared by parser occurrence numbering and row hashing."""
    norm_narration = _MULTI_WS_RE.sub(" ", narration.strip()).upper()
    norm_ref = _MULTI_WS_RE.sub("", raw_ref_no.strip()).upper()
    norm_closing = (
        format_money_str(quantize_money(closing_balance))
        if closing_balance is not None
        else "NONE"
    )
    return (
        txn_date.isoformat(),
        format_money_str(quantize_money(withdrawal)),
        format_money_str(quantize_money(deposit)),
        norm_narration,
        norm_ref,
        norm_closing,
    )


def compute_statement_row_hash(
    *,
    bank_account_id: int,
    txn_date: date,
    withdrawal: Decimal,
    deposit: Decimal,
    narration: str,
    raw_ref_no: str,
    closing_balance: Decimal | None,
    occurrence_seq: int = 1,
) -> str:
    """
    Deterministic SHA-256 fingerprint preventing duplicate re-imports across overlapping
    bank statements while preserving genuinely identical intra-day transactions via occurrence_seq.
    """
    base_parts = canonical_statement_base_tuple(
        txn_date=txn_date,
        withdrawal=withdrawal,
        deposit=deposit,
        narration=narration,
        raw_ref_no=raw_ref_no,
        closing_balance=closing_balance,
    )
    payload = "|".join((str(bank_account_id), *base_parts, str(occurrence_seq)))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class BankAccount(Base):
    __tablename__ = "bank_accounts"
    __table_args__ = (
        UniqueConstraint(
            "company_id", "ledger_id", name="uq_bank_accounts_company_ledger"
        ),
        CheckConstraint(
            "default_csv_preset IN ('AUTO','HDFC','SBI','ICICI','AXIS','GENERIC_CSV','OFX')",
            name="valid_csv_preset",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    ledger_id: Mapped[int] = mapped_column(
        ForeignKey("ledgers.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    bank_name: Mapped[str] = mapped_column(String(80), nullable=False)
    account_holder_name: Mapped[str] = mapped_column(String(160), nullable=False)
    account_number_masked: Mapped[str] = mapped_column(String(32), nullable=False)
    ifsc_or_routing_code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    default_csv_preset: Mapped[str] = mapped_column(
        String(24), nullable=False, default=CsvPreset.AUTO.value
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    ledger: Mapped["Ledger"] = relationship(lazy="selectin")
    statement_lines: Mapped[list["BankStatementLine"]] = relationship(
        back_populates="bank_account",
        lazy="raise_on_sql",
    )


class BankStatementLine(Base):
    __tablename__ = "bank_statement_lines"
    __table_args__ = (
        UniqueConstraint(
            "company_id", "row_hash", name="uq_bank_stmt_company_row_hash"
        ),
        CheckConstraint(
            "withdrawal >= 0 AND deposit >= 0 AND allocated_amount >= 0",
            name="non_negative_amounts",
        ),
        CheckConstraint(
            "(withdrawal > 0 AND deposit = 0) OR (deposit > 0 AND withdrawal = 0)",
            name="single_sided",
        ),
        CheckConstraint(
            "allocated_amount <= (withdrawal + deposit)",
            name="not_over_allocated",
        ),
        CheckConstraint(
            "status IN ('UNRECONCILED','PARTIAL','RECONCILED','IGNORED')",
            name="valid_status",
        ),
        CheckConstraint(
            "source_type IN ('CSV','OFX','SETU_AA')",
            name="valid_source_type",
        ),
        CheckConstraint(
            "payment_mode IS NULL OR payment_mode IN ('UPI','NEFT','RTGS','IMPS','CHEQUE','OTHER')",
            name="valid_payment_mode",
        ),
        Index(
            "ix_bank_stmt_account_status_date",
            "company_id",
            "bank_account_id",
            "status",
            "txn_date",
        ),
        Index(
            "ix_bank_stmt_account_extracted_ref",
            "company_id",
            "bank_account_id",
            "extracted_ref",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    bank_account_id: Mapped[int] = mapped_column(
        ForeignKey("bank_accounts.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    txn_date: Mapped[date] = mapped_column(Date, nullable=False)
    value_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    narration: Mapped[str] = mapped_column(String(500), nullable=False)
    raw_ref_no: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    extracted_ref: Mapped[str | None] = mapped_column(
        String(64), nullable=True, index=True
    )
    payment_mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    withdrawal: Mapped[Decimal] = mapped_column(
        MoneyNumeric18_4, nullable=False, default=ZERO
    )
    deposit: Mapped[Decimal] = mapped_column(
        MoneyNumeric18_4, nullable=False, default=ZERO
    )
    closing_balance: Mapped[Decimal | None] = mapped_column(
        MoneyNumeric18_4, nullable=True
    )
    allocated_amount: Mapped[Decimal] = mapped_column(
        MoneyNumeric18_4, nullable=False, default=ZERO
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=StatementLineStatus.UNRECONCILED.value
    )
    source_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default=StatementSourceType.CSV.value
    )
    row_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    bank_account: Mapped["BankAccount"] = relationship(
        back_populates="statement_lines",
        lazy="selectin",
    )
    matches: Mapped[list["ReconciliationMatch"]] = relationship(
        back_populates="statement_line",
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="ReconciliationMatch.id",
    )

    @property
    def line_amount(self) -> Decimal:
        return quantize_money(self.withdrawal) + quantize_money(self.deposit)

    @property
    def remaining_amount(self) -> Decimal:
        return self.line_amount - quantize_money(self.allocated_amount)

    @property
    def is_deposit(self) -> bool:
        return quantize_money(self.deposit) > ZERO


class ReconciliationMatch(Base):
    __tablename__ = "reconciliation_matches"
    __table_args__ = (
        UniqueConstraint(
            "statement_line_id",
            "voucher_line_id",
            name="uq_recon_matches_stmt_voucher_line",
        ),
        CheckConstraint("matched_amount > 0", name="positive_amount"),
        CheckConstraint(
            "match_method IN ('AUTO_REF','MANUAL','SPLIT')",
            name="valid_method",
        ),
        CheckConstraint(
            "confidence_score >= 0 AND confidence_score <= 100",
            name="score_range",
        ),
        Index(
            "ix_recon_matches_company_voucher_line",
            "company_id",
            "voucher_line_id",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    statement_line_id: Mapped[int] = mapped_column(
        ForeignKey("bank_statement_lines.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    voucher_line_id: Mapped[int] = mapped_column(
        ForeignKey("voucher_lines.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    matched_amount: Mapped[Decimal] = mapped_column(MoneyNumeric18_4, nullable=False)
    match_method: Mapped[str] = mapped_column(String(20), nullable=False)
    confidence_score: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=100
    )
    matched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    statement_line: Mapped["BankStatementLine"] = relationship(
        back_populates="matches",
        lazy="selectin",
    )
    voucher_line: Mapped["VoucherLine"] = relationship(lazy="selectin")


@event.listens_for(Session, "before_flush")
def _sync_statement_allocations_before_flush(
    session: Session, _flush_context, _instances
) -> None:
    """
    Synchronous ORM safety net for reconciliation allocations:
      - Keeps BankStatementLine.allocated_amount and status strictly synced to active matches
      - Prevents statement-side over-allocation and allocating onto IGNORED lines
      - Never triggers lazy SQL inside async sessions
    """
    candidate_lines: set[BankStatementLine] = set()

    for obj in session.new.union(session.dirty).union(session.deleted):
        if isinstance(obj, BankStatementLine):
            candidate_lines.add(obj)
        elif isinstance(obj, ReconciliationMatch):
            match_state = sa_inspect(obj)
            loaded_stmt = match_state.attrs.statement_line.loaded_value
            if loaded_stmt is not NO_VALUE and loaded_stmt is not None:
                candidate_lines.add(loaded_stmt)

    for stmt_line in candidate_lines:
        if stmt_line in session.deleted:
            continue

        line_amount = quantize_money(stmt_line.withdrawal) + quantize_money(
            stmt_line.deposit
        )
        line_state = sa_inspect(stmt_line)
        loaded_matches = line_state.attrs.matches.loaded_value

        if loaded_matches is not NO_VALUE:
            active_matches = [m for m in loaded_matches if m not in session.deleted]
            total_allocated = ZERO
            for match in active_matches:
                amt = quantize_money(match.matched_amount)
                if amt <= ZERO:
                    raise BankingOverAllocationError(
                        "Matched allocation amount must exceed 0.0000."
                    )
                total_allocated += amt

            if total_allocated > line_amount:
                raise BankingOverAllocationError(
                    f"Over-allocation on statement line #{stmt_line.id}: "
                    f"allocated {format_money_str(total_allocated)} exceeds "
                    f"line amount {format_money_str(line_amount)}."
                )

            if (
                stmt_line.status == StatementLineStatus.IGNORED.value
                and total_allocated > ZERO
            ):
                raise InvalidReconciliationError(
                    "Cannot allocate matches to an IGNORED statement line."
                )

            stmt_line.allocated_amount = total_allocated
            if stmt_line.status != StatementLineStatus.IGNORED.value:
                if total_allocated == ZERO:
                    stmt_line.status = StatementLineStatus.UNRECONCILED.value
                elif total_allocated < line_amount:
                    stmt_line.status = StatementLineStatus.PARTIAL.value
                else:
                    stmt_line.status = StatementLineStatus.RECONCILED.value
        else:
            allocated = quantize_money(stmt_line.allocated_amount)
            if allocated < ZERO or allocated > line_amount:
                raise BankingOverAllocationError(
                    f"Invalid allocated_amount {format_money_str(allocated)} for "
                    f"line amount {format_money_str(line_amount)}."
                )
