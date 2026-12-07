from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from app.core.money import ZERO, MoneyStr

ColumnarRegisterType = Literal[
    "SALES",
    "PURCHASE",
    "CREDIT_NOTE",
    "DEBIT_NOTE",
    "LEDGER",
]

ColumnarColumnCategory = Literal[
    "TAXABLE",
    "CGST",
    "SGST",
    "IGST",
    "CESS",
    "OTHER_CHARGE",
    "TDS",
    "ROUND_OFF",
]

UniversalReportType = Literal[
    "COLUMNAR",
    "LEDGER_STATEMENT",
    "DAY_BOOK",
    "TRIAL_BALANCE",
    "PROFIT_LOSS",
    "BALANCE_SHEET",
    "YTD_GST_RECON",
]

ReportExportFormat = Literal["XLSX", "CSV"]
ReportExportPreset = Literal[
    "GST_COLUMNAR",
    "CA_AUDIT_DETAILED",
    "PARTY_CONFIRMATION",
    "CUSTOM",
]


class ColumnarDynamicColumn(BaseModel):
    key: str
    ledger_id: int
    ledger_code: str
    label: str
    category: ColumnarColumnCategory


class ColumnarRowRead(BaseModel):
    voucher_id: int
    voucher_date: date
    voucher_number: str
    voucher_type: str
    party_ledger_id: int
    party_name: str
    party_gstin: str | None = None
    party_pan: str | None = None
    ref_no: str | None = None
    place_of_supply: str | None = None
    quantity_summary: str | None = None
    total_quantity: MoneyStr = ZERO
    narration: str | None = None
    gstr2b_status: str | None = None
    taxable_value: MoneyStr = ZERO
    dynamic_values: dict[str, MoneyStr]
    gross_total: MoneyStr = ZERO


class ColumnarTotalsRead(BaseModel):
    taxable_value: MoneyStr = ZERO
    dynamic_totals: dict[str, MoneyStr]
    gross_total: MoneyStr = ZERO
    row_count: int = 0


class ColumnarRegisterResponse(BaseModel):
    company_id: int
    register_type: ColumnarRegisterType
    ledger_id: int | None = None
    ledger_name: str | None = None
    from_date: date
    to_date: date
    dynamic_columns: list[ColumnarDynamicColumn]
    rows: list[ColumnarRowRead]
    totals: ColumnarTotalsRead


class ReportExportRequest(BaseModel):
    report_type: UniversalReportType
    format: ReportExportFormat = "XLSX"
    preset: ReportExportPreset = "CUSTOM"
    from_date: date | None = None
    to_date: date | None = None
    fiscal_year_id: int | None = None
    register_type: ColumnarRegisterType | None = None
    ledger_id: int | None = None
    voucher_type: str | None = None
    status: str | None = None
    search: str | None = None
    condensed_vs_detailed: Literal["CONDENSED", "DETAILED"] = "DETAILED"
    show_narration: bool = False
    show_voucher_no: bool = True
    show_running_balance: bool = True
    show_opening_balance: bool = True
    show_party_gstin: bool = True
    show_party_pan: bool = False
    show_qty: bool = False
    show_gstr2b_status: bool = False
    include_zero_balances: bool = False


class AuditPackRequest(BaseModel):
    group_id: int | None = Field(default=None, ge=1)
    ledger_ids: list[int] | None = None
    from_date: date | None = None
    to_date: date | None = None
    include_narration: bool = True
    include_zero_ledgers: bool = False

    @model_validator(mode="after")
    def _validate_scope(self) -> "AuditPackRequest":
        has_group = self.group_id is not None
        has_ledgers = bool(self.ledger_ids and len(self.ledger_ids) > 0)
        if not has_group and not has_ledgers:
            raise ValueError("Provide either group_id or a non-empty ledger_ids list.")
        return self


HealthCheckCode = Literal[
    "NEGATIVE_CASH_OR_BANK",
    "UNCLEARED_SUSPENSE",
    "DUPLICATE_VENDOR_BILLS",
    "EXPENSE_OUTLIER_3X",
    "RULE_37_180_DAY_CLIFF",
    "MSME_43BH_45_DAY_CLIFF",
    "UNRECONCILED_BANK_ITEMS",
]


class HealthDrilldownRecord(BaseModel):
    entity_type: Literal["VOUCHER", "INVOICE", "LEDGER", "BANK_LINE"]
    entity_id: int
    voucher_id: int | None = None
    ledger_id: int | None = None
    title: str
    subtitle: str
    reference_no: str | None = None
    record_date: date | None = None
    amount: MoneyStr = ZERO
    days_aged: int | None = None
    limit_days: int | None = None
    msme_udyam_no: str | None = None
    party_phone: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class HealthCheckItemRead(BaseModel):
    code: HealthCheckCode
    severity: Literal["CRITICAL", "WARNING", "INFO"]
    status: Literal["PASS", "FLAGGED"]
    title: str
    description: str
    count: int = 0
    impact_amount: MoneyStr = ZERO
    drilldown_records: list[HealthDrilldownRecord] = Field(default_factory=list)


class CleanupRadarSummary(BaseModel):
    critical_count: int = 0
    warning_count: int = 0
    info_count: int = 0
    passed_checks: int = 0
    total_checks: int = 7


class CleanupRadarResponse(BaseModel):
    company_id: int
    from_date: date
    to_date: date
    as_of_date: date
    summary: CleanupRadarSummary
    checks: list[HealthCheckItemRead]
