from __future__ import annotations

from datetime import date
import json
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, File, Query, Request, Response, UploadFile, status
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.database import get_db
from app.core.security import enforce_demo_upload_limit, max_upload_bytes_for_user
from app.core.tenancy import get_active_company_id
from app.models.auth import User
from app.models.gst import HsnSacType
from app.models.gst_recon import GstFilingStatus, GstPortalSnapshotType
from app.modules.ledger.exceptions import AccountingError
from app.modules.tax_india import (
    einvoice_service,
    gst_calculator,
    gstr1_service,
    gstr2b_service,
    gstr3b_service,
    gstr9_service,
    service,
    tds_service,
    uqc_master,
    vendor_grade_service,
    ytd_recon_service,
)
from app.modules.tax_india.schemas import (
    CaComplianceBoardResponse,
    Challan281SummaryResponse,
    EinvoiceEligibleItem,
    EinvoicePayloadResponse,
    Form26qDeductionRow,
    Form26qScheduleResponse,
    GstPortalSnapshotRead,
    GstinValidationResponse,
    GstPreviewRequest,
    GstPreviewResponse,
    GstTaxSlabCreate,
    GstTaxSlabRead,
    GstUqcCodeRead,
    Gstr1SummaryResponse,
    Gstr2aImportResponse,
    Gstr2bImportResponse,
    Gstr2bReconResponse,
    Gstr2bRecordRead,
    Gstr3bComputationResponse,
    Gstr3bPostSetoffResponse,
    Gstr9AnnualResponse,
    HsnSacCodeCreate,
    HsnSacCodeRead,
    ImsActionUpdateRequest,
    PortalSnapshotUpsertRequest,
    RecordIrnRequest,
    RecordIrnResponse,
    RecordTdsChallanRequest,
    TdsPreviewRequest,
    TdsPreviewResponse,
    TdsSectionCreate,
    TdsSectionRead,
    VendorGradesResponse,
    YtdGstReconResponse,
)

router = APIRouter(prefix="/api/v1/tax/india", tags=["tax-india"])


# ---------------------------------------------------------------------------
# Milestone 3 GST Master & Live Preview Endpoints
# ---------------------------------------------------------------------------


@router.get("/uqc-codes", response_model=list[GstUqcCodeRead])
async def read_gst_uqc_codes() -> list[GstUqcCodeRead]:
    return [
        GstUqcCodeRead(
            code=entry.code,
            label=entry.label,
            category=entry.category,
            default_decimals=entry.default_decimals,
        )
        for entry in uqc_master.GST_UQC_CATALOG
    ]


@router.get("/slabs", response_model=list[GstTaxSlabRead])
async def read_tax_slabs(
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    active_only: Annotated[bool, Query()] = True,
) -> list[GstTaxSlabRead]:
    return await service.list_tax_slabs(
        db, company_id=company_id, active_only=active_only
    )


@router.post(
    "/slabs",
    response_model=GstTaxSlabRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_tax_slab_endpoint(
    payload: GstTaxSlabCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> GstTaxSlabRead:
    return await service.create_tax_slab(db, payload, company_id=company_id)


@router.get("/hsn-sac", response_model=list[HsnSacCodeRead])
async def read_hsn_sac_codes(
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    q: Annotated[str | None, Query(max_length=120)] = None,
    code_type: Annotated[HsnSacType | None, Query()] = None,
) -> list[HsnSacCodeRead]:
    return await service.list_hsn_sac_codes(
        db, company_id=company_id, q=q, code_type=code_type
    )


@router.post(
    "/hsn-sac",
    response_model=HsnSacCodeRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_hsn_sac_endpoint(
    payload: HsnSacCodeCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> HsnSacCodeRead:
    return await service.create_hsn_sac_code(db, payload, company_id=company_id)


@router.post("/gst/preview", response_model=GstPreviewResponse)
async def preview_gst_endpoint(
    payload: GstPreviewRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> GstPreviewResponse:
    return await service.preview_gst(db, payload, company_id=company_id)


@router.get("/validate-gstin/{gstin}", response_model=GstinValidationResponse)
async def validate_gstin_endpoint(gstin: str) -> GstinValidationResponse:
    res = gst_calculator.validate_gstin(gstin)
    return GstinValidationResponse(
        is_valid=res.is_valid,
        normalized=res.normalized,
        state_code=res.state_code,
        pan=res.pan,
        error=res.error,
    )


# ---------------------------------------------------------------------------
# Milestone 5: GSTR-1 Offline JSON v3.2.4
# ---------------------------------------------------------------------------


@router.get("/gstr1/{period}/summary", response_model=Gstr1SummaryResponse)
async def get_gstr1_summary_endpoint(
    period: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> Gstr1SummaryResponse:
    return await gstr1_service.get_gstr1_summary(db, company_id, period)


@router.get("/gstr1/{period}/export-json")
async def export_gstr1_json_endpoint(
    period: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    strict: Annotated[bool, Query()] = True,
) -> Response:
    payload = await gstr1_service.export_gstr1_json(
        db, company_id, period, strict=strict
    )
    body = json.dumps(payload, indent=2)
    return Response(
        content=body,
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="GSTR1_{period.strip()}.json"'
        },
    )


# ---------------------------------------------------------------------------
# Milestone 5: GSTR-2B JSON Import, 3-Way Recon & IMS Action Manager
# ---------------------------------------------------------------------------


@router.post("/gstr2b/{period}/import-json", response_model=Gstr2bImportResponse)
async def import_gstr2b_json_endpoint(
    period: str,
    file: Annotated[UploadFile, File()],
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    current_user: Annotated[User, Depends(get_current_user)],
    tolerance: Annotated[Decimal, Query(ge=0)] = Decimal("1.0000"),
) -> Gstr2bImportResponse:
    limit = max_upload_bytes_for_user(current_user, ytd_recon_service.MAX_GST_JSON_BYTES)
    raw_bytes = await file.read(limit + 1)
    enforce_demo_upload_limit(current_user, len(raw_bytes))
    if len(raw_bytes) > ytd_recon_service.MAX_GST_JSON_BYTES:
        raise AccountingError(
            "GSTR-2B JSON exceeds maximum 5 MB file size limit.",
            status_code=413,
            error_code="PAYLOAD_TOO_LARGE",
        )
    return await gstr2b_service.import_gstr2b_json(
        db, company_id, period, raw_bytes, tolerance=tolerance
    )


@router.get("/gstr2b/{period}/reconciliation", response_model=Gstr2bReconResponse)
async def get_gstr2b_reconciliation_endpoint(
    period: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    tolerance: Annotated[Decimal, Query(ge=0)] = Decimal("1.0000"),
) -> Gstr2bReconResponse:
    return await gstr2b_service.get_gstr2b_reconciliation(
        db, company_id, period, tolerance=tolerance
    )


@router.patch("/gstr2b/records/{record_id}/ims-action", response_model=Gstr2bRecordRead)
async def update_ims_action_endpoint(
    record_id: int,
    payload: ImsActionUpdateRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    tolerance: Annotated[Decimal, Query(ge=0)] = Decimal("1.0000"),
) -> Gstr2bRecordRead:
    return await gstr2b_service.update_ims_action(
        db, company_id, record_id, payload, tolerance=tolerance
    )


@router.get("/gstr2b/{period}/export-mismatch-csv")
async def export_gstr2b_mismatch_csv_endpoint(
    period: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    tolerance: Annotated[Decimal, Query(ge=0)] = Decimal("1.0000"),
) -> Response:
    csv_text = await gstr2b_service.export_gstr2b_mismatch_csv(
        db, company_id, period, tolerance=tolerance
    )
    return Response(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="GSTR2B_Mismatch_{period.strip()}.csv"'
        },
    )


# ---------------------------------------------------------------------------
# Milestone 5: GSTR-3B Summary & Rule 88A / 86B Set-Off Voucher
# ---------------------------------------------------------------------------


@router.get("/gstr3b/{period}/compute", response_model=Gstr3bComputationResponse)
async def compute_gstr3b_endpoint(
    period: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> Gstr3bComputationResponse:
    return await gstr3b_service.compute_gstr3b(db, company_id, period)


@router.post(
    "/gstr3b/{period}/post-setoff",
    response_model=Gstr3bPostSetoffResponse,
    status_code=status.HTTP_201_CREATED,
)
async def post_gstr3b_setoff_endpoint(
    period: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> Gstr3bPostSetoffResponse:
    return await gstr3b_service.post_gstr3b_setoff(db, company_id, period)


# ---------------------------------------------------------------------------
# Milestone 5: NIC E-Invoice INV-01 v1.1 & IRN Lock
# ---------------------------------------------------------------------------


@router.get("/einvoice/eligible", response_model=list[EinvoiceEligibleItem])
async def list_einvoice_eligible_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    period: Annotated[str | None, Query(max_length=6)] = None,
) -> list[EinvoiceEligibleItem]:
    return await einvoice_service.list_einvoice_eligible(
        db, company_id, period=period
    )


@router.get("/einvoice/{invoice_id}/payload", response_model=EinvoicePayloadResponse)
async def build_einvoice_payload_endpoint(
    invoice_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> EinvoicePayloadResponse:
    return await einvoice_service.build_einvoice_payload(db, company_id, invoice_id)


@router.post("/einvoice/{invoice_id}/record-irn", response_model=RecordIrnResponse)
async def record_irn_endpoint(
    invoice_id: int,
    payload: RecordIrnRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> RecordIrnResponse:
    return await einvoice_service.record_irn(db, company_id, invoice_id, payload)


# ---------------------------------------------------------------------------
# Milestone 5: India TDS Engine (194C/J/I/H/Q/206AA, Challan 281, Form 26Q)
# ---------------------------------------------------------------------------


@router.get("/tds/sections", response_model=list[TdsSectionRead])
async def list_tds_sections_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    active_only: Annotated[bool, Query()] = True,
) -> list[TdsSectionRead]:
    return await tds_service.list_tds_sections(
        db, company_id, active_only=active_only
    )


@router.post(
    "/tds/sections",
    response_model=TdsSectionRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_tds_section_endpoint(
    payload: TdsSectionCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> TdsSectionRead:
    return await tds_service.create_tds_section(db, payload, company_id=company_id)


@router.post("/tds/preview", response_model=TdsPreviewResponse)
async def preview_tds_endpoint(
    payload: TdsPreviewRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> TdsPreviewResponse:
    return await tds_service.preview_tds_deduction(db, payload, company_id=company_id)


@router.get("/tds/challan-281/{period}", response_model=Challan281SummaryResponse)
async def get_challan_281_endpoint(
    period: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> Challan281SummaryResponse:
    return await tds_service.get_challan_281_summary(db, company_id, period)


@router.patch("/tds/deductions/{deduction_id}/challan", response_model=Form26qDeductionRow)
async def record_tds_challan_endpoint(
    deduction_id: int,
    payload: RecordTdsChallanRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> Form26qDeductionRow:
    return await tds_service.record_tds_challan(
        db, deduction_id, payload, company_id=company_id
    )


@router.get("/tds/form-26q", response_model=Form26qScheduleResponse)
async def get_form_26q_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    quarter: Annotated[str, Query(min_length=2, max_length=2)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    fiscal_year_id: Annotated[int | None, Query(ge=1)] = None,
) -> Form26qScheduleResponse:
    return await tds_service.get_form_26q_schedule(
        db, company_id, fiscal_year_id=fiscal_year_id, quarter=quarter
    )


@router.get("/tds/form-26q/export-csv")
async def export_form_26q_csv_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    quarter: Annotated[str, Query(min_length=2, max_length=2)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    fiscal_year_id: Annotated[int | None, Query(ge=1)] = None,
) -> Response:
    csv_text = await tds_service.export_form_26q_csv(
        db, company_id, fiscal_year_id=fiscal_year_id, quarter=quarter
    )
    return Response(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="Form26Q_{quarter.strip().upper()}.csv"'
        },
    )


# ---------------------------------------------------------------------------
# Milestone 7A: YTD GST Recon, Portal Snapshots, GSTR-2A, GSTR-9/9C & CA Board
# ---------------------------------------------------------------------------


@router.post("/portal-snapshots/{period}", response_model=GstPortalSnapshotRead)
async def upsert_portal_snapshot_endpoint(
    period: str,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> GstPortalSnapshotRead:
    content_type = (request.headers.get("content-type") or "").lower()
    max_bytes = max_upload_bytes_for_user(current_user, ytd_recon_service.MAX_GST_JSON_BYTES)

    if "multipart/form-data" in content_type:
        form = await request.form()
        raw_type = str(form.get("snapshot_type") or "").strip().upper()
        try:
            snap_type = GstPortalSnapshotType(raw_type)
        except ValueError as exc:
            raise AccountingError(
                f"Invalid snapshot_type '{raw_type}'.",
                status_code=422,
                error_code="INVALID_SNAPSHOT_TYPE",
            ) from exc

        raw_status = str(form.get("filing_status") or "").strip().upper()
        filing_status = GstFilingStatus(raw_status) if raw_status else None
        raw_date = str(form.get("filing_date") or "").strip()
        filing_date = date.fromisoformat(raw_date) if raw_date else None
        arn = str(form.get("arn") or "").strip() or None

        uploaded = form.get("file")
        if uploaded is None or not hasattr(uploaded, "read"):
            raise AccountingError(
                "Multipart upload requires a 'file' JSON field.",
                status_code=422,
                error_code="MISSING_UPLOAD_FILE",
            )
        raw_bytes = await uploaded.read(max_bytes + 1)
        enforce_demo_upload_limit(current_user, len(raw_bytes))
        if len(raw_bytes) > ytd_recon_service.MAX_GST_JSON_BYTES:
            raise AccountingError(
                "Portal snapshot JSON exceeds maximum 5 MB limit.",
                status_code=413,
                error_code="PAYLOAD_TOO_LARGE",
            )
        try:
            gstn_json = json.loads(raw_bytes.decode("utf-8"))
        except Exception as exc:
            raise AccountingError(
                f"Invalid JSON file: {exc}",
                status_code=422,
                error_code="INVALID_PORTAL_JSON",
            ) from exc
        if not isinstance(gstn_json, dict):
            raise AccountingError(
                "Portal snapshot JSON root must be an object.",
                status_code=422,
                error_code="INVALID_PORTAL_JSON",
            )
        payload = PortalSnapshotUpsertRequest(
            snapshot_type=snap_type,
            filing_status=filing_status,
            filing_date=filing_date,
            arn=arn,
            gstn_json=gstn_json,
        )
    else:
        raw_body = await request.body()
        enforce_demo_upload_limit(current_user, len(raw_body))
        if len(raw_body) > ytd_recon_service.MAX_GST_JSON_BYTES:
            raise AccountingError(
                "Portal snapshot payload exceeds maximum 5 MB limit.",
                status_code=413,
                error_code="PAYLOAD_TOO_LARGE",
            )
        try:
            payload = PortalSnapshotUpsertRequest.model_validate_json(raw_body)
        except ValidationError as exc:
            raise AccountingError(
                f"Invalid portal snapshot payload: {exc.errors()[0].get('msg', 'Validation error')}",
                status_code=422,
                error_code="VALIDATION_ERROR",
            ) from exc

    return await ytd_recon_service.upsert_portal_snapshot(db, company_id, period, payload)


@router.post("/gstr2a/{period}/import-json", response_model=Gstr2aImportResponse)
async def import_gstr2a_json_endpoint(
    period: str,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> Gstr2aImportResponse:
    content_type = (request.headers.get("content-type") or "").lower()
    max_bytes = max_upload_bytes_for_user(current_user, ytd_recon_service.MAX_GST_JSON_BYTES)

    if "multipart/form-data" in content_type:
        form = await request.form()
        uploaded = form.get("file")
        if uploaded is None or not hasattr(uploaded, "read"):
            raise AccountingError(
                "Multipart upload requires a 'file' JSON field.",
                status_code=422,
                error_code="MISSING_UPLOAD_FILE",
            )
        raw_bytes = await uploaded.read(max_bytes + 1)
    else:
        raw_bytes = await request.body()

    enforce_demo_upload_limit(current_user, len(raw_bytes))
    if len(raw_bytes) > ytd_recon_service.MAX_GST_JSON_BYTES:
        raise AccountingError(
            "GSTR-2A JSON exceeds maximum 5 MB file size limit.",
            status_code=413,
            error_code="PAYLOAD_TOO_LARGE",
        )
    return await ytd_recon_service.import_gstr2a_json(db, company_id, period, raw_bytes)


@router.get("/ytd-recon", response_model=YtdGstReconResponse)
async def get_ytd_gst_recon_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    fiscal_year_id: Annotated[int | None, Query(ge=1)] = None,
) -> YtdGstReconResponse:
    return await ytd_recon_service.get_ytd_gst_recon(
        db, company_id, fiscal_year_id=fiscal_year_id
    )


@router.get("/gstr9", response_model=Gstr9AnnualResponse)
async def get_gstr9_annual_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    fiscal_year_id: Annotated[int | None, Query(ge=1)] = None,
) -> Gstr9AnnualResponse:
    return await gstr9_service.get_gstr9_annual(
        db, company_id, fiscal_year_id=fiscal_year_id
    )


@router.get("/gstr9/export-xlsx")
async def export_gstr9_xlsx_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    fiscal_year_id: Annotated[int | None, Query(ge=1)] = None,
) -> Response:
    xlsx_bytes, filename = await gstr9_service.export_gstr9_xlsx(
        db, company_id, fiscal_year_id=fiscal_year_id
    )
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Access-Control-Expose-Headers": "Content-Disposition",
        },
    )


@router.get("/ca-compliance-board", response_model=CaComplianceBoardResponse)
async def get_ca_compliance_board_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    period_mmyyyy: Annotated[str | None, Query(max_length=6)] = None,
) -> CaComplianceBoardResponse:
    return await ytd_recon_service.get_ca_compliance_board(
        db, user_id=current_user.id, period_mmyyyy=period_mmyyyy
    )


@router.get("/vendor-grades", response_model=VendorGradesResponse)
async def get_vendor_grades_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    fiscal_year_id: Annotated[int | None, Query(ge=1)] = None,
) -> VendorGradesResponse:
    return await vendor_grade_service.get_vendor_grades(
        db, company_id, fiscal_year_id=fiscal_year_id
    )
