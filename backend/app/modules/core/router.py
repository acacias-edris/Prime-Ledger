from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.database import get_db
from app.core.tenancy import get_active_company_id
from app.models.auth import User
from app.modules.core import service
from app.modules.core.schemas import (
    CompanyCreateRequest,
    CompanyListItemRead,
    FiscalYearCarryForwardRequest,
    FiscalYearCarryForwardResponse,
    FiscalYearCreateRequest,
    FiscalYearLockRequest,
    InvoiceTemplateConfig,
    InvoiceTemplateRead,
)
from app.modules.ledger.schemas import FiscalYearRead

router = APIRouter(prefix="/api/v1", tags=["core-tenancy"])


@router.get("/companies", response_model=list[CompanyListItemRead])
async def list_companies_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> list[CompanyListItemRead]:
    return await service.list_companies(db, user_id=current_user.id)


@router.post(
    "/companies",
    response_model=CompanyListItemRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_company_endpoint(
    payload: CompanyCreateRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> CompanyListItemRead:
    return await service.bootstrap_indian_company(
        db, payload, current_user=current_user
    )


@router.get("/fiscal-years", response_model=list[FiscalYearRead])
async def list_fiscal_years_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> list[FiscalYearRead]:
    return await service.list_fiscal_years(db, company_id)


@router.post(
    "/fiscal-years",
    response_model=FiscalYearRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_fiscal_year_endpoint(
    payload: FiscalYearCreateRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> FiscalYearRead:
    return await service.create_fiscal_year(db, company_id, payload)


@router.patch("/fiscal-years/{fy_id}/lock", response_model=FiscalYearRead)
async def lock_fiscal_year_endpoint(
    fy_id: int,
    payload: FiscalYearLockRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> FiscalYearRead:
    return await service.lock_fiscal_year(db, company_id, fy_id, payload)


@router.post(
    "/fiscal-years/{fy_id}/carry-forward",
    response_model=FiscalYearCarryForwardResponse,
)
async def carry_forward_fiscal_year_endpoint(
    fy_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    payload: FiscalYearCarryForwardRequest | None = None,
) -> FiscalYearCarryForwardResponse:
    return await service.carry_forward_fiscal_year(
        db, company_id, fy_id, payload
    )


@router.get("/companies/current/invoice-template", response_model=InvoiceTemplateRead)
async def read_current_invoice_template_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> InvoiceTemplateRead:
    return await service.get_company_invoice_template(db, company_id)


@router.put("/companies/current/invoice-template", response_model=InvoiceTemplateRead)
async def update_current_invoice_template_endpoint(
    payload: InvoiceTemplateConfig,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> InvoiceTemplateRead:
    return await service.update_company_invoice_template(db, company_id, payload)
