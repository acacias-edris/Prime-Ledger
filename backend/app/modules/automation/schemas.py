from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.money import ZERO, MoneyInput, MoneyStr
from app.models.automation import (
    OcrDocumentStatus,
    OcrProviderType,
    RecurringFrequency,
    RuleDirection,
    RuleMatchField,
    RuleMatchOperator,
)
from app.models.banking import StatementSourceType
from app.models.ledger import VoucherType
from app.modules.audit.schemas import AuditLogRead
from app.modules.ledger.schemas import VoucherLineCreate, VoucherRead


# ---------------------------------------------------------------------------
# Categorization Rules Engine
# ---------------------------------------------------------------------------


class CategorizationRuleCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    priority: int = Field(default=100, ge=1, le=10000)
    direction: RuleDirection = RuleDirection.ANY
    match_field: RuleMatchField = RuleMatchField.NARRATION
    match_operator: RuleMatchOperator = RuleMatchOperator.CONTAINS
    match_pattern: str = Field(min_length=1, max_length=200)
    min_amount: MoneyInput | None = Field(default=None, ge=0)
    max_amount: MoneyInput | None = Field(default=None, ge=0)
    target_ledger_id: int = Field(ge=1)
    default_gst_rate: MoneyInput | None = Field(default=None, ge=0, le=28)
    is_reverse_charge: bool = False
    narration_template: str | None = Field(default=None, max_length=255)
    is_active: bool = True

    @model_validator(mode="after")
    def _validate_bounds(self) -> "CategorizationRuleCreate":
        if (
            self.min_amount is not None
            and self.max_amount is not None
            and self.min_amount > self.max_amount
        ):
            raise ValueError("min_amount cannot exceed max_amount.")
        return self


class CategorizationRuleUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    priority: int | None = Field(default=None, ge=1, le=10000)
    direction: RuleDirection | None = None
    match_field: RuleMatchField | None = None
    match_operator: RuleMatchOperator | None = None
    match_pattern: str | None = Field(default=None, min_length=1, max_length=200)
    min_amount: MoneyInput | None = Field(default=None, ge=0)
    max_amount: MoneyInput | None = Field(default=None, ge=0)
    target_ledger_id: int | None = Field(default=None, ge=1)
    default_gst_rate: MoneyInput | None = Field(default=None, ge=0, le=28)
    is_reverse_charge: bool | None = None
    narration_template: str | None = Field(default=None, max_length=255)
    is_active: bool | None = None


class CategorizationRuleRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    company_id: int
    name: str
    priority: int
    direction: RuleDirection
    match_field: RuleMatchField
    match_operator: RuleMatchOperator
    match_pattern: str
    min_amount: MoneyStr | None
    max_amount: MoneyStr | None
    target_ledger_id: int
    target_ledger_name: str
    target_ledger_code: str
    default_gst_rate: MoneyStr | None
    is_reverse_charge: bool
    narration_template: str | None
    hit_count: int
    is_active: bool
    created_at: datetime


class RuleDryRunRequest(BaseModel):
    rule_id: int | None = Field(default=None, ge=1)
    bank_account_id: int | None = Field(default=None, ge=1)
    draft_rule: CategorizationRuleCreate | None = None


class RuleDryRunPreviewItem(BaseModel):
    statement_line_id: int
    bank_account_id: int
    txn_date: date
    narration: str
    amount: MoneyStr
    direction: str
    rule_id: int | None = None
    rule_name: str
    target_ledger_id: int
    target_ledger_name: str
    explanation: str


class RuleDryRunResponse(BaseModel):
    matched_count: int
    previews: list[RuleDryRunPreviewItem]


class RuleApplyBatchItem(BaseModel):
    statement_line_id: int = Field(ge=1)
    rule_id: int = Field(ge=1)


class RuleApplyBatchRequest(BaseModel):
    items: list[RuleApplyBatchItem] = Field(min_length=1, max_length=100)


class RuleApplyBatchResponse(BaseModel):
    applied_count: int
    voucher_ids: list[int]
    statement_line_ids: list[int]


# ---------------------------------------------------------------------------
# Recurring Voucher Templates
# ---------------------------------------------------------------------------


class RecurringTemplateCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    voucher_type: VoucherType
    frequency: RecurringFrequency
    interval_count: int = Field(default=1, ge=1, le=60)
    day_of_month: int | None = Field(default=None, ge=1, le=31)
    start_date: date
    end_date: date | None = None
    auto_post: bool = False
    reference_no: str | None = Field(default=None, max_length=64)
    narration: str = Field(default="", max_length=500)
    lines: list[VoucherLineCreate]

    @model_validator(mode="after")
    def _validate_recurring(self) -> "RecurringTemplateCreate":
        if self.voucher_type.value not in ("JOURNAL", "PAYMENT", "RECEIPT", "SALES", "PURCHASE"):
            raise ValueError(
                "Recurring templates support JOURNAL, PAYMENT, RECEIPT, SALES, or PURCHASE."
            )
        if self.end_date is not None and self.end_date < self.start_date:
            raise ValueError("end_date cannot be before start_date.")
        if len(self.lines) < 2:
            raise ValueError("Recurring template requires at least 2 balanced ledger lines.")
        dr = sum((ln.debit_amount for ln in self.lines), ZERO)
        cr = sum((ln.credit_amount for ln in self.lines), ZERO)
        if dr <= ZERO or dr != cr:
            raise ValueError(
                f"Recurring template lines must balance > 0 (Dr={dr:.4f}, Cr={cr:.4f})."
            )
        return self


class RecurringTemplateUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    interval_count: int | None = Field(default=None, ge=1, le=60)
    day_of_month: int | None = Field(default=None, ge=1, le=31)
    end_date: date | None = None
    auto_post: bool | None = None
    is_active: bool | None = None


class RecurringTemplateRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    company_id: int
    name: str
    voucher_type: VoucherType
    frequency: RecurringFrequency
    interval_count: int
    day_of_month: int | None
    start_date: date
    end_date: date | None
    next_run_date: date
    last_run_date: date | None
    auto_post: bool
    narration: str
    reference_no: str | None
    lines: list[dict[str, Any]]
    total_amount: MoneyStr
    is_active: bool
    created_at: datetime


class RunDueRequest(BaseModel):
    as_of_date: date | None = None


class RunDueResponse(BaseModel):
    as_of_date: date
    processed_templates: int
    created_vouchers: int
    skipped_existing: int
    voucher_ids: list[int]


# ---------------------------------------------------------------------------
# OCR GST Bill Inbox
# ---------------------------------------------------------------------------


class ExtractedGstBillLine(BaseModel):
    description: str = Field(min_length=1, max_length=255)
    hsn_sac_code: str = Field(default="7318", max_length=16)
    uqc_code: str = Field(default="NOS", max_length=16)
    quantity: MoneyStr = Decimal("1.0000")
    unit_price: MoneyStr = ZERO
    taxable_value: MoneyStr = ZERO
    gst_rate: MoneyStr = Decimal("18.0000")


class ExtractedGstBillSchema(BaseModel):
    supplier_name: str = Field(min_length=1, max_length=160)
    supplier_gstin: str | None = Field(default=None, max_length=32)
    invoice_number: str = Field(min_length=1, max_length=64)
    invoice_date: date
    place_of_supply: str = Field(default="09", min_length=2, max_length=2)
    is_inter_state: bool = False
    taxable_value: MoneyStr
    cgst_amount: MoneyStr = ZERO
    sgst_amount: MoneyStr = ZERO
    igst_amount: MoneyStr = ZERO
    grand_total: MoneyStr
    lines: list[ExtractedGstBillLine] = Field(default_factory=list)


class OcrDocumentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    company_id: int
    file_name: str
    mime_type: str
    file_size_bytes: int
    file_sha256: str
    status: OcrDocumentStatus
    ocr_provider: OcrProviderType
    confidence_score: MoneyStr | None
    error_message: str | None
    linked_voucher_id: int | None
    linked_invoice_id: int | None
    preview_url: str
    extracted: ExtractedGstBillSchema | None = None
    created_at: datetime


class OcrDocumentUpdateRequest(BaseModel):
    status: OcrDocumentStatus | None = None
    extracted: ExtractedGstBillSchema | None = None


class OcrCreateDraftRequest(BaseModel):
    vendor_ledger_id: int = Field(ge=1)
    expense_ledger_id: int = Field(ge=1)
    voucher_date: date | None = None
    narration: str | None = Field(default=None, max_length=500)


class OcrCreateDraftResponse(BaseModel):
    document: OcrDocumentRead
    voucher: VoucherRead


# ---------------------------------------------------------------------------
# India Sandbox Adapters (Setu AA & India GSP)
# ---------------------------------------------------------------------------


class IntegrationStatusItem(BaseModel):
    key: str
    label: str
    mode: str
    configured: bool
    key_hint: str | None = None
    description: str


class IntegrationsStatusResponse(BaseModel):
    integrations: list[IntegrationStatusItem]


class SetuConsentResponse(BaseModel):
    consent_handle: str
    status: str
    bank_account_id: int
    mode: str


class SetuSyncResponse(BaseModel):
    bank_account_id: int
    source_type: StatementSourceType
    inserted_rows: int
    skipped_duplicates: int
    mode: str


class GspGstinLookupResponse(BaseModel):
    gstin: str
    legal_name: str
    trade_name: str
    state_code: str
    status: str
    taxpayer_type: str
    registration_date: date
    mode: str


# ---------------------------------------------------------------------------
# Unified Glass-Box X-Ray Read Model
# ---------------------------------------------------------------------------


class XRayOcrSummary(BaseModel):
    id: int
    file_name: str
    mime_type: str
    status: OcrDocumentStatus
    confidence_score: MoneyStr | None
    preview_url: str
    extracted: ExtractedGstBillSchema | None = None


class XRayGstr2bSummary(BaseModel):
    record_id: int
    return_period: str
    match_status: str
    supplier_gstin: str
    invoice_no: str
    portal_taxable_value: MoneyStr
    books_taxable_value: MoneyStr
    ims_action: str


class XRayRecurringSummary(BaseModel):
    id: int
    name: str
    frequency: RecurringFrequency
    next_run_date: date


class VoucherXRayRead(BaseModel):
    voucher: VoucherRead
    ocr_document: XRayOcrSummary | None = None
    audit_history: list[AuditLogRead]
    gstr2b_status: XRayGstr2bSummary | None = None
    recurring_template: XRayRecurringSummary | None = None
