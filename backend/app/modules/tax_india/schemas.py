from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.money import ZERO, MoneyInput, MoneyStr
from app.models.gst import HsnSacType
from app.models.invoicing import InvoiceStatus, InvoiceType, SupplyType
from app.models.tax_compliance import (
    Gstr2bDocCategory,
    Gstr2bReconStatus,
    ImsAction,
    TdsThresholdBasis,
)
from app.modules.tax_india.validators import validate_irn


class GstUqcCodeRead(BaseModel):
    code: str
    label: str
    category: str
    default_decimals: int


class GstTaxSlabCreate(BaseModel):
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=80)
    cgst_rate: MoneyInput = ZERO
    sgst_rate: MoneyInput = ZERO
    igst_rate: MoneyInput = ZERO
    cess_rate: MoneyInput = ZERO

    @model_validator(mode="after")
    def _validate_rates(self) -> "GstTaxSlabCreate":
        hundred = Decimal("100")
        for label, val in (
            ("cgst_rate", self.cgst_rate),
            ("sgst_rate", self.sgst_rate),
            ("igst_rate", self.igst_rate),
            ("cess_rate", self.cess_rate),
        ):
            if val < ZERO or val > hundred:
                raise ValueError(f"{label} must be between 0.0000 and 100.0000.")
        if self.cgst_rate != self.sgst_rate or self.cgst_rate + self.sgst_rate != self.igst_rate:
            raise ValueError("cgst_rate must equal sgst_rate and cgst_rate + sgst_rate must equal igst_rate.")
        return self


class GstTaxSlabRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    company_id: int
    code: str
    name: str
    cgst_rate: MoneyStr
    sgst_rate: MoneyStr
    igst_rate: MoneyStr
    cess_rate: MoneyStr
    is_active: bool
    created_at: datetime


class HsnSacCodeCreate(BaseModel):
    code: str = Field(min_length=4, max_length=8)
    code_type: HsnSacType
    description: str = Field(min_length=1, max_length=255)
    default_tax_slab_id: int | None = None
    default_uqc: str = Field(default="NOS", min_length=1, max_length=16)

    @model_validator(mode="after")
    def _validate_hsn_sac(self) -> "HsnSacCodeCreate":
        clean_code = self.code.strip().upper()
        if not clean_code.isdigit():
            raise ValueError("HSN/SAC code must contain digits only (4-8 digits).")
        if self.code_type == HsnSacType.SAC and self.default_uqc.strip().upper() != "NA":
            raise ValueError("SAC (Service) codes must use default_uqc='NA'.")
        return self


class HsnSacCodeRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    company_id: int
    code: str
    code_type: HsnSacType
    description: str
    default_tax_slab_id: int | None
    default_tax_slab_code: str | None = None
    default_uqc: str
    is_active: bool


class GstPreviewLineRequest(BaseModel):
    hsn_sac_code: str | None = Field(default=None, max_length=8)
    tax_slab_id: int | None = None
    cgst_rate: MoneyInput = ZERO
    sgst_rate: MoneyInput = ZERO
    igst_rate: MoneyInput = ZERO
    cess_rate: MoneyInput = ZERO
    quantity: MoneyInput
    unit_price: MoneyInput
    discount_pct: MoneyInput = ZERO
    discount_amount: MoneyInput = ZERO

    @model_validator(mode="after")
    def _validate_line(self) -> "GstPreviewLineRequest":
        if self.quantity <= ZERO:
            raise ValueError("quantity must be > 0.")
        if self.unit_price < ZERO:
            raise ValueError("unit_price must be >= 0.")
        if self.discount_pct < ZERO or self.discount_pct > Decimal("100"):
            raise ValueError("discount_pct must be between 0 and 100.")
        if self.discount_amount < ZERO:
            raise ValueError("discount_amount must be >= 0.")
        if self.discount_pct > ZERO and self.discount_amount > ZERO:
            raise ValueError("Provide either discount_pct or discount_amount, not both.")
        return self


class GstPreviewRequest(BaseModel):
    origin_state_code: str = Field(min_length=2, max_length=8)
    place_of_supply: str = Field(min_length=2, max_length=8)
    supply_type: SupplyType = SupplyType.REGULAR
    is_rcm: bool = False
    enable_round_off: bool = True
    lines: list[GstPreviewLineRequest] = Field(min_length=1)


class GstPreviewLineRead(BaseModel):
    hsn_sac_code: str | None
    quantity: MoneyStr
    unit_price: MoneyStr
    gross_amount: MoneyStr
    discount_pct: MoneyStr
    discount_amount: MoneyStr
    taxable_amount: MoneyStr
    is_inter_state: bool
    cgst_rate: MoneyStr
    sgst_rate: MoneyStr
    igst_rate: MoneyStr
    cess_rate: MoneyStr
    cgst_amount: MoneyStr
    sgst_amount: MoneyStr
    igst_amount: MoneyStr
    cess_amount: MoneyStr
    tax_amount: MoneyStr
    line_total: MoneyStr


class HsnSummaryRowRead(BaseModel):
    hsn_sac_code: str
    uqc_code: str = "NOS"
    taxable_amount: MoneyStr
    cgst_rate: MoneyStr
    cgst_amount: MoneyStr
    sgst_rate: MoneyStr
    sgst_amount: MoneyStr
    igst_rate: MoneyStr
    igst_amount: MoneyStr
    cess_rate: MoneyStr
    cess_amount: MoneyStr
    total_tax: MoneyStr


class GstPreviewResponse(BaseModel):
    is_inter_state: bool
    lines: list[GstPreviewLineRead]
    subtotal: MoneyStr
    total_discount: MoneyStr
    taxable_total: MoneyStr
    cgst_total: MoneyStr
    sgst_total: MoneyStr
    igst_total: MoneyStr
    cess_total: MoneyStr
    tax_total: MoneyStr
    round_off: MoneyStr
    grand_total: MoneyStr
    hsn_summary: list[HsnSummaryRowRead]
    amount_in_words: str


class GstinValidationResponse(BaseModel):
    is_valid: bool
    normalized: str
    state_code: str | None
    pan: str | None
    error: str | None


# ---------------------------------------------------------------------------
# Milestone 5: Shared Statutory Validation Issues
# ---------------------------------------------------------------------------


class ValidationIssue(BaseModel):
    code: str
    severity: str
    invoice_id: int | None = None
    invoice_number: str | None = None
    field: str
    message: str


# ---------------------------------------------------------------------------
# GSTR-1 Offline JSON v3.2.4 & Summary
# ---------------------------------------------------------------------------


class Gstr1ValidationResult(BaseModel):
    is_valid: bool
    blocking_errors: list[ValidationIssue]
    warnings: list[ValidationIssue]


class Gstr1TableTotals(BaseModel):
    count: int = 0
    taxable_value: MoneyStr = ZERO
    igst: MoneyStr = ZERO
    cgst: MoneyStr = ZERO
    sgst: MoneyStr = ZERO
    cess: MoneyStr = ZERO
    invoice_value: MoneyStr = ZERO


class Gstr1SummaryResponse(BaseModel):
    company_id: int
    company_gstin: str
    return_period: str
    validation: Gstr1ValidationResult
    b2b_summary: Gstr1TableTotals
    b2cl_summary: Gstr1TableTotals
    b2cs_summary: Gstr1TableTotals
    cdnr_summary: Gstr1TableTotals
    exp_summary: Gstr1TableTotals
    hsn_b2b_count: int
    hsn_b2c_count: int
    doc_issue_total: int
    doc_issue_cancelled: int
    doc_issue_net: int
    payload: dict[str, Any]


# ---------------------------------------------------------------------------
# GSTR-2B Importer, 3-Way Recon & IMS Actions
# ---------------------------------------------------------------------------


class ImsActionUpdateRequest(BaseModel):
    ims_action: ImsAction


class DraftPurchaseLinePrefill(BaseModel):
    description: str
    hsn_sac_code: str | None = None
    uqc_code: str = "NOS"
    quantity: MoneyStr = Decimal("1.0000")
    unit_price: MoneyStr = ZERO
    cgst_rate: MoneyStr = ZERO
    sgst_rate: MoneyStr = ZERO
    igst_rate: MoneyStr = ZERO
    cess_rate: MoneyStr = ZERO
    is_itc_eligible: bool = True


class DraftPurchasePayload(BaseModel):
    supplier_gstin: str
    supplier_name: str
    supplier_invoice_no: str
    supplier_invoice_date: date
    place_of_supply: str
    is_rcm: bool = False
    taxable_value: MoneyStr
    igst_amount: MoneyStr
    cgst_amount: MoneyStr
    sgst_amount: MoneyStr
    cess_amount: MoneyStr
    lines: list[DraftPurchaseLinePrefill]


class Gstr2bRecordRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    company_id: int
    return_period: str
    doc_category: Gstr2bDocCategory
    supplier_gstin: str
    supplier_name: str
    supplier_filing_date: date | None
    invoice_no: str
    invoice_date: date
    invoice_type: str
    place_of_supply: str
    is_reverse_charge: bool
    taxable_value: MoneyStr
    igst_amount: MoneyStr
    cgst_amount: MoneyStr
    sgst_amount: MoneyStr
    cess_amount: MoneyStr
    invoice_value: MoneyStr
    itc_availability: str
    itc_reason: str | None
    ims_action: ImsAction
    ims_pending_periods: int
    source_type: str | None
    irn: str | None
    matched_voucher_id: int | None
    matched_invoice_id: int | None
    recon_status: Gstr2bReconStatus
    variance_amount: MoneyStr
    book_invoice_number: str | None = None
    book_taxable_value: MoneyStr = ZERO
    book_igst: MoneyStr = ZERO
    book_cgst: MoneyStr = ZERO
    book_sgst: MoneyStr = ZERO
    book_cess: MoneyStr = ZERO
    book_total_tax: MoneyStr = ZERO
    draft_purchase_payload: DraftPurchasePayload | None = None


class Gstr2bMissingIn2bItem(BaseModel):
    invoice_id: int
    invoice_number: str
    supplier_invoice_no: str | None
    invoice_date: date
    invoice_type: InvoiceType
    party_ledger_id: int
    supplier_gstin: str | None
    supplier_name: str
    place_of_supply: str
    is_rcm: bool
    taxable_total: MoneyStr
    igst_total: MoneyStr
    cgst_total: MoneyStr
    sgst_total: MoneyStr
    cess_total: MoneyStr
    tax_total: MoneyStr
    grand_total: MoneyStr
    recon_status: Gstr2bReconStatus = Gstr2bReconStatus.MISSING_IN_2B


class Gstr2bReconSummaryCounts(BaseModel):
    exact_match: int = 0
    value_mismatch: int = 0
    missing_in_books: int = 0
    missing_in_2b: int = 0
    rejected_ims: int = 0
    pending_ims: int = 0
    exact_match_tax: MoneyStr = ZERO
    value_mismatch_variance: MoneyStr = ZERO
    missing_in_books_tax: MoneyStr = ZERO
    missing_in_2b_tax: MoneyStr = ZERO
    eligible_itc_total: MoneyStr = ZERO


class Gstr2bReconResponse(BaseModel):
    company_id: int
    return_period: str
    tolerance: MoneyStr
    summary: Gstr2bReconSummaryCounts
    records: list[Gstr2bRecordRead]
    missing_in_2b: list[Gstr2bMissingIn2bItem]


class Gstr2bImportResponse(BaseModel):
    imported_count: int
    updated_count: int
    reconciliation: Gstr2bReconResponse


# ---------------------------------------------------------------------------
# GSTR-3B Summary & Rule 88A / Rule 86B Set-Off Matrix
# ---------------------------------------------------------------------------


class TaxHeadsRead(BaseModel):
    igst: MoneyStr = ZERO
    cgst: MoneyStr = ZERO
    sgst: MoneyStr = ZERO
    cess: MoneyStr = ZERO
    total: MoneyStr = ZERO


class Gstr3bTable31Row(BaseModel):
    section: str
    label: str
    taxable_value: MoneyStr = ZERO
    igst: MoneyStr = ZERO
    cgst: MoneyStr = ZERO
    sgst: MoneyStr = ZERO
    cess: MoneyStr = ZERO


class ItcSetoffMatrixRead(BaseModel):
    igst_to_igst: MoneyStr = ZERO
    igst_to_cgst: MoneyStr = ZERO
    igst_to_sgst: MoneyStr = ZERO
    cgst_to_cgst: MoneyStr = ZERO
    cgst_to_igst: MoneyStr = ZERO
    cgst_to_sgst: MoneyStr = ZERO
    sgst_to_sgst: MoneyStr = ZERO
    sgst_to_igst: MoneyStr = ZERO
    sgst_to_cgst: MoneyStr = ZERO
    cess_to_cess: MoneyStr = ZERO
    closing_itc: TaxHeadsRead
    cash_normal: TaxHeadsRead
    cash_rcm: TaxHeadsRead
    total_cash_payable: TaxHeadsRead
    rule_86b_triggered: bool
    monthly_taxable_turnover: MoneyStr = ZERO
    max_itc_cap: MoneyStr = ZERO
    total_itc_used: MoneyStr = ZERO
    min_cash_required: MoneyStr = ZERO


class Gstr3bJournalPreviewLine(BaseModel):
    ledger_name: str
    side: str
    amount: MoneyStr
    note: str


class Gstr3bComputationResponse(BaseModel):
    company_id: int
    company_gstin: str
    return_period: str
    period_start: date
    period_end: date
    table_3_1a: Gstr3bTable31Row
    table_3_1b: Gstr3bTable31Row
    table_3_1c: Gstr3bTable31Row
    table_3_1d: Gstr3bTable31Row
    table_4a_3: TaxHeadsRead
    table_4a_5: TaxHeadsRead
    table_4a_total: TaxHeadsRead
    table_4b: TaxHeadsRead
    table_4c: TaxHeadsRead
    setoff_matrix: ItcSetoffMatrixRead
    already_posted_voucher_id: int | None = None
    already_posted_voucher_number: str | None = None
    journal_preview: list[Gstr3bJournalPreviewLine]


class Gstr3bPostSetoffResponse(BaseModel):
    voucher_id: int
    voucher_number: str
    voucher_type: str
    voucher_date: date
    reference_no: str
    total_debit: MoneyStr
    total_credit: MoneyStr
    cash_payable_total: MoneyStr


# ---------------------------------------------------------------------------
# NIC E-Invoice INV-01 v1.1 & IRN Recording
# ---------------------------------------------------------------------------


class EinvoiceEligibleItem(BaseModel):
    invoice_id: int
    invoice_number: str
    invoice_date: date
    invoice_type: InvoiceType
    supply_type: SupplyType
    status: InvoiceStatus
    party_name: str
    party_gstin: str | None
    place_of_supply: str
    grand_total: MoneyStr
    irn: str | None = None
    ack_no: str | None = None
    ack_date: datetime | None = None
    days_since_invoice: int
    window_30_day_status: str


class EinvoicePayloadResponse(BaseModel):
    invoice_id: int
    invoice_number: str
    payload: dict[str, Any]
    is_valid: bool
    window_30_day_status: str
    days_since_invoice: int
    errors: list[ValidationIssue]
    warnings: list[ValidationIssue]


class RecordIrnRequest(BaseModel):
    irn: str = Field(min_length=64, max_length=64)
    ack_no: str = Field(min_length=1, max_length=32)
    ack_date: datetime
    signed_qr_code: str = Field(min_length=1)

    @model_validator(mode="after")
    def _check_irn_hex(self) -> "RecordIrnRequest":
        cleaned = self.irn.strip()
        if not validate_irn(cleaned):
            raise ValueError("irn must be a valid 64-character hexadecimal SHA-256 string.")
        self.irn = cleaned.lower()
        return self


class RecordIrnResponse(BaseModel):
    invoice_id: int
    invoice_number: str
    irn: str
    ack_no: str
    ack_date: datetime


# ---------------------------------------------------------------------------
# India TDS Engine (Sec 194C/J/I/H/Q/206AA, Challan 281, Form 26Q)
# ---------------------------------------------------------------------------


class TdsSectionCreate(BaseModel):
    section_code: str = Field(min_length=2, max_length=16)
    description: str = Field(min_length=2, max_length=160)
    rate_individual_huf: MoneyInput
    rate_company_other: MoneyInput
    rate_no_pan: MoneyInput = Decimal("20.0000")
    single_txn_threshold: MoneyInput = ZERO
    annual_agg_threshold: MoneyInput = ZERO
    threshold_basis: TdsThresholdBasis = TdsThresholdBasis.CUMULATIVE_FULL
    tds_payable_ledger_id: int
    effective_from: date
    effective_to: date | None = None

    @model_validator(mode="after")
    def _validate_rates(self) -> "TdsSectionCreate":
        hundred = Decimal("100")
        for label, val in (
            ("rate_individual_huf", self.rate_individual_huf),
            ("rate_company_other", self.rate_company_other),
            ("rate_no_pan", self.rate_no_pan),
        ):
            if val < ZERO or val > hundred:
                raise ValueError(f"{label} must be between 0 and 100.")
        if self.single_txn_threshold < ZERO or self.annual_agg_threshold < ZERO:
            raise ValueError("Thresholds must be >= 0.")
        if self.effective_to is not None and self.effective_to < self.effective_from:
            raise ValueError("effective_to cannot precede effective_from.")
        return self


class TdsSectionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    company_id: int
    section_code: str
    description: str
    rate_individual_huf: MoneyStr
    rate_company_other: MoneyStr
    rate_no_pan: MoneyStr
    single_txn_threshold: MoneyStr
    annual_agg_threshold: MoneyStr
    threshold_basis: TdsThresholdBasis
    tds_payable_ledger_id: int
    tds_payable_ledger_name: str | None = None
    effective_from: date
    effective_to: date | None
    is_active: bool


class TdsPreviewRequest(BaseModel):
    vendor_ledger_id: int
    tds_section_id: int
    gross_amount: MoneyInput
    deduction_date: date
    fiscal_year_id: int | None = None

    @model_validator(mode="after")
    def _validate_amt(self) -> "TdsPreviewRequest":
        if self.gross_amount <= ZERO:
            raise ValueError("gross_amount must be > 0.")
        return self


class TdsPreviewResponse(BaseModel):
    vendor_ledger_id: int
    tds_section_id: int
    section_code: str
    deductee_type: str
    pan_valid: bool
    sec_206aa_applied: bool
    rate: MoneyStr
    prior_gross: MoneyStr
    prior_taxed_base: MoneyStr
    prior_untaxed_gross: MoneyStr
    cumulative_gross: MoneyStr
    single_txn_threshold: MoneyStr
    annual_agg_threshold: MoneyStr
    threshold_basis: TdsThresholdBasis
    is_triggered: bool
    trigger_reason: str
    tds_base: MoneyStr
    tds_amount: MoneyStr


class Challan281SectionRow(BaseModel):
    tds_section_id: int
    section_code: str
    description: str
    deduction_count: int
    total_gross: MoneyStr
    total_tds: MoneyStr
    deposited_tds: MoneyStr
    pending_tds: MoneyStr
    due_date: date


class Challan281SummaryResponse(BaseModel):
    company_id: int
    return_period: str
    due_date: date
    rows: list[Challan281SectionRow]
    total_tds: MoneyStr
    deposited_tds: MoneyStr
    pending_tds: MoneyStr


class RecordTdsChallanRequest(BaseModel):
    challan_no: str = Field(min_length=1, max_length=32)
    challan_date: date
    bsr_code: str = Field(min_length=1, max_length=16)


class Form26qDeductionRow(BaseModel):
    id: int
    voucher_id: int
    voucher_number: str | None
    invoice_id: int | None
    invoice_number: str | None
    vendor_ledger_id: int
    vendor_name: str
    party_pan: str | None
    pan_display: str
    deductee_type: str
    tds_section_id: int
    section_code: str
    deduction_date: date
    quarter: str
    gross_amount: MoneyStr
    tds_rate_applied: MoneyStr
    tds_amount: MoneyStr
    pan_available: bool
    sec_206aa_flag: bool
    challan_no: str | None
    bsr_code: str | None
    challan_date: date | None
    is_cancelled: bool


class Form26qScheduleResponse(BaseModel):
    company_id: int
    fiscal_year_id: int
    fiscal_year_label: str
    quarter: str
    rows: list[Form26qDeductionRow]
    total_gross: MoneyStr
    total_tds: MoneyStr
    sec_206aa_count: int
