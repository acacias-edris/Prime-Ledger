from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, File, Query, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.config import get_settings
from app.core.crypto import decrypt_secret, encrypt_secret, mask_secret_hint
from app.core.database import get_db
from app.core.security import max_upload_bytes_for_user
from app.core.tenancy import get_active_company_id
from app.models.auth import User
from app.models.automation import OcrDocumentStatus
from app.modules.automation import ocr_service, recurring_service, rules_service
from app.modules.automation.adapters import (
    IndiaGspFilingAdapter,
    SetuAccountAggregatorAdapter,
)
from app.modules.automation.ocr_service import get_active_ocr_adapter
from app.modules.automation.schemas import (
    CategorizationRuleCreate,
    CategorizationRuleRead,
    CategorizationRuleUpdate,
    GspGstinLookupResponse,
    IntegrationStatusItem,
    IntegrationsStatusResponse,
    OcrCreateDraftRequest,
    OcrCreateDraftResponse,
    OcrDocumentRead,
    OcrDocumentUpdateRequest,
    RecurringTemplateCreate,
    RecurringTemplateRead,
    RecurringTemplateUpdate,
    RuleApplyBatchRequest,
    RuleApplyBatchResponse,
    RuleDryRunRequest,
    RuleDryRunResponse,
    RunDueRequest,
    RunDueResponse,
    SetuConsentResponse,
    SetuSyncResponse,
)

router = APIRouter(prefix="/api/v1/automation", tags=["automation"])


# ---------------------------------------------------------------------------
# Categorization Rules
# ---------------------------------------------------------------------------


@router.get("/rules", response_model=list[CategorizationRuleRead])
async def list_rules_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> list[CategorizationRuleRead]:
    return await rules_service.list_rules(db, company_id)


@router.post(
    "/rules",
    response_model=CategorizationRuleRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_rule_endpoint(
    payload: CategorizationRuleCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> CategorizationRuleRead:
    return await rules_service.create_rule(db, company_id, payload)


@router.patch("/rules/{rule_id}", response_model=CategorizationRuleRead)
async def update_rule_endpoint(
    rule_id: int,
    payload: CategorizationRuleUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> CategorizationRuleRead:
    return await rules_service.update_rule(db, company_id, rule_id, payload)


@router.delete("/rules/{rule_id}")
async def delete_rule_endpoint(
    rule_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> dict[str, int | bool]:
    return await rules_service.delete_rule(db, company_id, rule_id)


@router.post("/rules/dry-run", response_model=RuleDryRunResponse)
async def dry_run_rules_endpoint(
    payload: RuleDryRunRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> RuleDryRunResponse:
    return await rules_service.dry_run_rules(db, company_id, payload)


@router.post("/rules/apply-batch", response_model=RuleApplyBatchResponse)
async def apply_rule_batch_endpoint(
    payload: RuleApplyBatchRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> RuleApplyBatchResponse:
    return await rules_service.apply_rule_batch(db, company_id, payload)


# ---------------------------------------------------------------------------
# Recurring Voucher Templates
# ---------------------------------------------------------------------------


@router.get("/recurring", response_model=list[RecurringTemplateRead])
async def list_recurring_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> list[RecurringTemplateRead]:
    return await recurring_service.list_templates(db, company_id)


@router.post(
    "/recurring",
    response_model=RecurringTemplateRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_recurring_endpoint(
    payload: RecurringTemplateCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> RecurringTemplateRead:
    return await recurring_service.create_template(db, company_id, payload)


@router.patch("/recurring/{template_id}", response_model=RecurringTemplateRead)
async def update_recurring_endpoint(
    template_id: int,
    payload: RecurringTemplateUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> RecurringTemplateRead:
    return await recurring_service.update_template(
        db, company_id, template_id, payload
    )


@router.delete("/recurring/{template_id}")
async def delete_recurring_endpoint(
    template_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> dict[str, int | bool]:
    return await recurring_service.delete_template(db, company_id, template_id)


@router.post("/recurring/run-due", response_model=RunDueResponse)
async def run_due_recurring_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    payload: RunDueRequest | None = None,
) -> RunDueResponse:
    as_of = payload.as_of_date if payload is not None else None
    return await recurring_service.run_due_templates(
        db, company_id, as_of_date=as_of
    )


# ---------------------------------------------------------------------------
# Human-in-the-Loop OCR GST Bill Inbox
# ---------------------------------------------------------------------------


@router.post(
    "/ocr/upload",
    response_model=OcrDocumentRead,
    status_code=status.HTTP_201_CREATED,
)
async def upload_ocr_document_endpoint(
    file: Annotated[UploadFile, File(...)],
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> OcrDocumentRead:
    max_bytes = max_upload_bytes_for_user(current_user, ocr_service.MAX_OCR_BYTES)
    return await ocr_service.upload_and_extract_document(
        db,
        company_id,
        file,
        max_bytes=max_bytes,
        is_demo_user=bool(current_user.is_demo_user),
    )


@router.get("/ocr/documents", response_model=list[OcrDocumentRead])
async def list_ocr_documents_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    status_filter: Annotated[OcrDocumentStatus | None, Query(alias="status")] = None,
) -> list[OcrDocumentRead]:
    return await ocr_service.list_documents(
        db, company_id, status=status_filter
    )


@router.get("/ocr/documents/{doc_id}/file")
async def get_ocr_document_file_endpoint(
    doc_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> FileResponse:
    path, mime, filename = await ocr_service.get_document_file_info(
        db, company_id, doc_id
    )
    return FileResponse(path=path, media_type=mime, filename=filename)


@router.patch("/ocr/documents/{doc_id}", response_model=OcrDocumentRead)
async def update_ocr_document_endpoint(
    doc_id: int,
    payload: OcrDocumentUpdateRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> OcrDocumentRead:
    return await ocr_service.update_document(db, company_id, doc_id, payload)


@router.post(
    "/ocr/documents/{doc_id}/create-draft",
    response_model=OcrCreateDraftResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_draft_from_ocr_endpoint(
    doc_id: int,
    payload: OcrCreateDraftRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> OcrCreateDraftResponse:
    return await ocr_service.convert_document_to_draft_voucher(
        db, company_id, doc_id, payload
    )


# ---------------------------------------------------------------------------
# India-Only Sandbox Feed & Filing Adapters
# ---------------------------------------------------------------------------


@router.get("/integrations/status", response_model=IntegrationsStatusResponse)
async def get_integrations_status_endpoint(
    _company_id: Annotated[int, Depends(get_active_company_id)],
) -> IntegrationsStatusResponse:
    settings = get_settings()
    ocr_adapter = get_active_ocr_adapter()
    setu_adapter = SetuAccountAggregatorAdapter()
    gsp_adapter = IndiaGspFilingAdapter()

    def _safe_masked_hint(raw_secret: str | None) -> str | None:
        if not raw_secret or not raw_secret.strip():
            return None
        # Round-trip through Fernet encryption/decryption so credential handling stays masked
        sealed = encrypt_secret(raw_secret.strip())
        return mask_secret_hint(decrypt_secret(sealed))

    ocr_configured = ocr_adapter.provider_name == "EXTERNAL_VISION"
    setu_configured = setu_adapter.mode() == "LIVE_CONFIGURED"
    gsp_configured = gsp_adapter.mode() == "LIVE_CONFIGURED"

    return IntegrationsStatusResponse(
        integrations=[
            IntegrationStatusItem(
                key="ocr",
                label="OCR GST Bill Extraction",
                mode="LIVE_CONFIGURED" if ocr_configured else "SANDBOX",
                configured=ocr_configured,
                key_hint=_safe_masked_hint(settings.ocr_api_key) if ocr_configured else None,
                description="Extracts Indian GST supplier, GSTIN, HSN, and CGST/SGST/IGST lines into reviewable DRAFT vouchers.",
            ),
            IntegrationStatusItem(
                key="setu_aa",
                label="Setu RBI Account Aggregator",
                mode=setu_adapter.mode(),
                configured=setu_configured,
                key_hint=_safe_masked_hint(settings.setu_client_secret) if setu_configured else None,
                description="Fetches RBI AA v2 bank FI statement lines directly into Banking Reconciliation.",
            ),
            IntegrationStatusItem(
                key="india_gsp",
                label="India GSP GSTN Gateway",
                mode=gsp_adapter.mode(),
                configured=gsp_configured,
                key_hint=_safe_masked_hint(settings.gsp_api_key) if gsp_configured else None,
                description="Mod-36 GSTIN verification and sandbox GSTR-1/2B portal exchange.",
            ),
        ]
    )


@router.post(
    "/integrations/setu/consent/{bank_account_id}",
    response_model=SetuConsentResponse,
)
async def initiate_setu_consent_endpoint(
    bank_account_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> SetuConsentResponse:
    adapter = SetuAccountAggregatorAdapter()
    return await adapter.initiate_consent(db, company_id, bank_account_id)


@router.post(
    "/integrations/setu/sync-sandbox/{bank_account_id}",
    response_model=SetuSyncResponse,
)
async def sync_setu_sandbox_endpoint(
    bank_account_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> SetuSyncResponse:
    adapter = SetuAccountAggregatorAdapter()
    return await adapter.sync_fi_transactions(db, company_id, bank_account_id)


@router.post(
    "/integrations/gsp/gstin-lookup/{gstin}",
    response_model=GspGstinLookupResponse,
)
async def lookup_gsp_gstin_endpoint(
    gstin: str,
    _company_id: Annotated[int, Depends(get_active_company_id)],
) -> GspGstinLookupResponse:
    adapter = IndiaGspFilingAdapter()
    return await adapter.lookup_gstin_status(gstin)
