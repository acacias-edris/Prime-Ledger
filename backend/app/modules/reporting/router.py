from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.tenancy import get_active_company_id
from app.modules.reporting import health_service, service
from app.modules.reporting.schemas import (
    AuditPackRequest,
    CleanupRadarResponse,
    ColumnarRegisterResponse,
    ColumnarRegisterType,
    ReportExportRequest,
)

router = APIRouter(prefix="/api/v1/reports", tags=["reporting"])


@router.get("/columnar-register", response_model=ColumnarRegisterResponse)
async def read_columnar_register(
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    register_type: Annotated[ColumnarRegisterType, Query()],
    ledger_id: Annotated[int | None, Query(ge=1)] = None,
    from_date: Annotated[date | None, Query()] = None,
    to_date: Annotated[date | None, Query()] = None,
    include_gstin: Annotated[bool, Query()] = True,
    include_pan: Annotated[bool, Query()] = False,
    include_ref_no: Annotated[bool, Query()] = True,
    include_pos: Annotated[bool, Query()] = True,
    include_qty: Annotated[bool, Query()] = False,
    include_narration: Annotated[bool, Query()] = False,
    include_gstr2b_status: Annotated[bool, Query()] = False,
) -> ColumnarRegisterResponse:
    return await service.get_columnar_register(
        db,
        company_id,
        register_type=register_type,
        ledger_id=ledger_id,
        from_date=from_date,
        to_date=to_date,
        include_gstin=include_gstin,
        include_pan=include_pan,
        include_ref_no=include_ref_no,
        include_pos=include_pos,
        include_qty=include_qty,
        include_narration=include_narration,
        include_gstr2b_status=include_gstr2b_status,
    )


@router.post("/export")
async def export_universal_report_endpoint(
    payload: ReportExportRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> Response:
    content, media_type, filename = await service.export_universal_report(
        db, company_id, payload
    )
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Access-Control-Expose-Headers": "Content-Disposition",
        },
    )


@router.post("/audit-pack-xlsx")
async def export_audit_pack_xlsx_endpoint(
    payload: AuditPackRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> Response:
    content, filename = await service.export_audit_pack_xlsx(db, company_id, payload)
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Access-Control-Expose-Headers": "Content-Disposition",
        },
    )


@router.get("/health-check", response_model=CleanupRadarResponse)
async def read_cleanup_radar_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    from_date: Annotated[date | None, Query()] = None,
    to_date: Annotated[date | None, Query()] = None,
    as_of_date: Annotated[date | None, Query()] = None,
) -> CleanupRadarResponse:
    return await health_service.get_cleanup_radar(
        db,
        company_id,
        from_date=from_date,
        to_date=to_date,
        as_of_date=as_of_date,
    )
