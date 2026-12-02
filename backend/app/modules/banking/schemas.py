from __future__ import annotations

from datetime import date, datetime
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.money import ZERO, MoneyInput, MoneyStr
from app.models.banking import (
    CsvPreset,
    MatchMethod,
    PaymentMode,
    StatementLineStatus,
    StatementSourceType,
)
from app.models.ledger import DrCr, VoucherType

_RAW_ACCOUNT_DIGITS_RE = re.compile(r"\d{9,}")


# ---------------------------------------------------------------------------
# Bank Accounts
# ---------------------------------------------------------------------------


class BankAccountCreate(BaseModel):
    ledger_id: int
    bank_name: str = Field(min_length=1, max_length=80)
    account_holder_name: str = Field(min_length=1, max_length=160)
    account_number_masked: str = Field(min_length=4, max_length=32)
    ifsc_or_routing_code: str | None = Field(default=None, max_length=20)
    currency_code: str = Field(default="INR", min_length=3, max_length=3)
    default_csv_preset: CsvPreset = CsvPreset.AUTO

    @model_validator(mode="after")
    def _validate_masked_account(self) -> "BankAccountCreate":
        if _RAW_ACCOUNT_DIGITS_RE.search(self.account_number_masked.strip()):
            raise ValueError(
                "account_number_masked must be masked (cannot contain 9 or more consecutive digits)."
            )
        return self


class BankAccountRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    company_id: int
    ledger_id: int
    ledger_code: str
    ledger_name: str
    bank_name: str
    account_holder_name: str
    account_number_masked: str
    ifsc_or_routing_code: str | None
    currency_code: str
    default_csv_preset: CsvPreset
    is_active: bool
    created_at: datetime
    book_balance: MoneyStr
    book_dr_cr: DrCr
    latest_statement_balance: MoneyStr | None
    unreconciled_count: int
    reconciliation_variance: MoneyStr | None


# ---------------------------------------------------------------------------
# Import, Statement Lines & Match Allocations
# ---------------------------------------------------------------------------


class ImportStatementResponse(BaseModel):
    bank_account_id: int
    total_parsed: int
    inserted_rows: int
    skipped_duplicates: int
    auto_reconciled: int


class MatchAllocationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    statement_line_id: int
    voucher_line_id: int
    voucher_id: int
    voucher_number: str
    voucher_type: VoucherType
    voucher_date: date
    voucher_narration: str
    matched_amount: MoneyStr
    match_method: MatchMethod
    confidence_score: int
    matched_at: datetime


class BankStatementLineRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    company_id: int
    bank_account_id: int
    txn_date: date
    value_date: date | None
    narration: str
    raw_ref_no: str
    extracted_ref: str | None
    payment_mode: PaymentMode | None
    withdrawal: MoneyStr
    deposit: MoneyStr
    closing_balance: MoneyStr | None
    allocated_amount: MoneyStr
    status: StatementLineStatus
    source_type: StatementSourceType
    row_hash: str
    imported_at: datetime
    line_amount: MoneyStr
    remaining_amount: MoneyStr
    best_suggestion_score: int | None
    matches: list[MatchAllocationRead]


class StatementLinesPageRead(BaseModel):
    total_count: int
    unreconciled_count: int
    partial_count: int
    reconciled_count: int
    ignored_count: int
    items: list[BankStatementLineRead]


# ---------------------------------------------------------------------------
# Deterministic Match Suggestions & Auto-Reconcile
# ---------------------------------------------------------------------------


class MatchCandidateRead(BaseModel):
    voucher_line_id: int
    voucher_id: int
    voucher_number: str
    voucher_type: VoucherType
    voucher_date: date
    reference_no: str | None
    narration: str
    counterparty_name: str
    line_amount: MoneyStr
    already_allocated: MoneyStr
    remaining_amount: MoneyStr
    score: int
    match_reasons: list[str]


class SuggestedRuleRead(BaseModel):
    rule_id: int
    rule_name: str
    priority: int
    target_ledger_id: int
    target_ledger_name: str
    explanation: str
    default_gst_rate: MoneyStr | None = None


class LineSuggestionsRead(BaseModel):
    statement_line_id: int
    suggestions: list[MatchCandidateRead]
    open_book_lines: list[MatchCandidateRead]
    suggested_rule: SuggestedRuleRead | None = None


class AutoReconcileRequest(BaseModel):
    date_window_days: int = Field(default=3, ge=0, le=30)


class AutoReconcileResponse(BaseModel):
    bank_account_id: int
    matched_count: int
    skipped_ambiguous: int
    matched_ids: list[int]


# ---------------------------------------------------------------------------
# Manual / Split Allocation, Ignore & Quick-Add Voucher
# ---------------------------------------------------------------------------


class AllocationItemCreate(BaseModel):
    voucher_line_id: int
    matched_amount: MoneyInput

    @model_validator(mode="after")
    def _validate_positive(self) -> "AllocationItemCreate":
        if self.matched_amount <= ZERO:
            raise ValueError("matched_amount must be greater than 0.0000.")
        return self


class AllocateMatchesRequest(BaseModel):
    statement_line_id: int
    allocations: list[AllocationItemCreate] = Field(min_length=1)


class IgnoreStatementLineRequest(BaseModel):
    is_ignored: bool = True


class QuickAddOffsetLine(BaseModel):
    ledger_id: int
    debit_amount: MoneyInput = ZERO
    credit_amount: MoneyInput = ZERO
    line_narration: str | None = Field(default=None, max_length=255)

    @model_validator(mode="after")
    def _validate_single_sided(self) -> "QuickAddOffsetLine":
        if self.debit_amount < ZERO or self.credit_amount < ZERO:
            raise ValueError("debit_amount and credit_amount must be non-negative.")
        if not (
            (self.debit_amount > ZERO and self.credit_amount == ZERO)
            or (self.credit_amount > ZERO and self.debit_amount == ZERO)
        ):
            raise ValueError(
                "Each offset line must have strictly either debit_amount > 0 OR credit_amount > 0."
            )
        return self


class QuickAddVoucherRequest(BaseModel):
    voucher_type: Literal["PAYMENT", "RECEIPT", "CONTRA"]
    voucher_date: date | None = None
    reference_no: str | None = Field(default=None, max_length=64)
    narration: str | None = Field(default=None, max_length=500)
    offset_lines: list[QuickAddOffsetLine] = Field(min_length=1)


class QuickAddVoucherResponse(BaseModel):
    voucher: "VoucherRead"
    statement_line: BankStatementLineRead


# ---------------------------------------------------------------------------
# Formal Bank Reconciliation Statement (BRS)
# ---------------------------------------------------------------------------


class BrsBookItemRead(BaseModel):
    voucher_line_id: int
    voucher_id: int
    voucher_date: date
    voucher_number: str
    voucher_type: VoucherType
    particulars: str
    reference_no: str | None
    narration: str
    amount: MoneyStr


class BrsStatementItemRead(BaseModel):
    statement_line_id: int
    txn_date: date
    narration: str
    extracted_ref: str | None
    payment_mode: PaymentMode | None
    amount: MoneyStr


class BrsReportRead(BaseModel):
    bank_account_id: int
    bank_name: str
    account_number_masked: str
    ifsc_or_routing_code: str | None
    ledger_code: str
    ledger_name: str
    as_of_date: date
    books_balance: MoneyStr
    books_balance_dr_cr: DrCr
    books_balance_signed: MoneyStr
    uncleared_payments: list[BrsBookItemRead]
    total_uncleared_payments: MoneyStr
    uncleared_deposits: list[BrsBookItemRead]
    total_uncleared_deposits: MoneyStr
    direct_bank_credits: list[BrsStatementItemRead]
    total_direct_bank_credits: MoneyStr
    direct_bank_debits: list[BrsStatementItemRead]
    total_direct_bank_debits: MoneyStr
    computed_bank_balance: MoneyStr
    statement_closing_balance: MoneyStr | None
    latest_statement_date: date | None
    reconciliation_variance: MoneyStr | None
    is_reconciled: bool
    ignored_lines_count: int


from app.modules.ledger.schemas import VoucherRead  # noqa: E402

QuickAddVoucherResponse.model_rebuild()
