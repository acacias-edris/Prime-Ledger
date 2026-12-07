from __future__ import annotations

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.database import get_db
from app.models.auth import CompanyMembership, User
from app.models.company import Company


async def bind_postgres_rls_company(db: AsyncSession, company_id: int) -> None:
    """Binds PostgreSQL session-local ``app.current_company_id`` for Row-Level Security."""
    if db.get_bind().dialect.name == "postgresql":
        await db.execute(
            text("SELECT set_config('app.current_company_id', :cid, true)"),
            {"cid": str(company_id)},
        )


async def get_active_company_id(
    current_user: User = Depends(get_current_user),
    x_company_id: int | None = Header(default=None, alias="X-Company-Id"),
    db: AsyncSession = Depends(get_db),
) -> int:
    """
    Resolve active tenant company strictly scoped to ``current_user``'s active
    ``CompanyMembership`` rows, then bind PostgreSQL RLS session context.
    """
    if x_company_id is not None:
        cid = (
            await db.execute(
                select(Company.id)
                .join(
                    CompanyMembership,
                    CompanyMembership.company_id == Company.id,
                )
                .where(
                    Company.id == x_company_id,
                    Company.is_active.is_(True),
                    CompanyMembership.user_id == current_user.id,
                    CompanyMembership.is_active.is_(True),
                )
            )
        ).scalar_one_or_none()
        if cid is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error_code": "COMPANY_ACCESS_DENIED",
                    "message": "You do not have access to this company.",
                },
            )
        resolved = int(cid)
        await bind_postgres_rls_company(db, resolved)
        return resolved

    primary_cid = (
        await db.execute(
            select(Company.id)
            .join(
                CompanyMembership,
                CompanyMembership.company_id == Company.id,
            )
            .where(
                Company.is_active.is_(True),
                CompanyMembership.user_id == current_user.id,
                CompanyMembership.is_active.is_(True),
            )
            .order_by(Company.id.asc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if primary_cid is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error_code": "NO_AUTHORIZED_COMPANY",
                "message": "No authorized active company is assigned to your account.",
            },
        )
    resolved = int(primary_cid)
    await bind_postgres_rls_company(db, resolved)
    return resolved
