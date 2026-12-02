from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.tenancy import get_active_company_id
from app.models.audit import AuditActionType, AuditEntityType
from app.modules.audit import service
from app.modules.audit.schemas import (
    AuditChainVerifyRead,
    AuditLogPageRead,
    AuditLogRead,
)

router = APIRouter(prefix="/api/v1/audit-logs", tags=["audit"])


@router.get("", response_model=AuditLogPageRead)
async def list_audit_logs_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    entity_type: Annotated[AuditEntityType | None, Query()] = None,
    action_type: Annotated[AuditActionType | None, Query()] = None,
    from_date: Annotated[date | None, Query()] = None,
    to_date: Annotated[date | None, Query()] = None,
    search: Annotated[str | None, Query(max_length=120)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AuditLogPageRead:
    return await service.list_audit_logs(
        db,
        company_id=company_id,
        entity_type=entity_type,
        action_type=action_type,
        from_date=from_date,
        to_date=to_date,
        search=search,
        limit=limit,
        offset=offset,
    )


@router.get("/verify-chain", response_model=AuditChainVerifyRead)
async def verify_audit_chain_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> AuditChainVerifyRead:
    return await service.verify_audit_chain(db, company_id=company_id)


@router.get("/export-csv")
async def export_audit_csv_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    entity_type: Annotated[AuditEntityType | None, Query()] = None,
    action_type: Annotated[AuditActionType | None, Query()] = None,
    from_date: Annotated[date | None, Query()] = None,
    to_date: Annotated[date | None, Query()] = None,
    search: Annotated[str | None, Query(max_length=120)] = None,
) -> Response:
    csv_text = await service.export_audit_logs_csv(
        db,
        company_id=company_id,
        entity_type=entity_type,
        action_type=action_type,
        from_date=from_date,
        to_date=to_date,
        search=search,
    )
    return Response(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="mca-audit-log.csv"'},
    )


@router.get("/{entity_type}/{entity_id}", response_model=list[AuditLogRead])
async def get_entity_audit_log_endpoint(
    entity_type: AuditEntityType,
    entity_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> list[AuditLogRead]:
    return await service.get_entity_audit_log(
        db, entity_type, entity_id, company_id=company_id
    )
