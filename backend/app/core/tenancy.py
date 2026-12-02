from __future__ import annotations

from fastapi import Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models.company import Company


async def get_active_company_id(
    x_company_id: int | None = Header(default=None, alias="X-Company-Id"),
    db: AsyncSession = Depends(get_db),
) -> int:
    """Resolve active tenant company from ``X-Company-Id`` header (or primary active company)."""
    if x_company_id is not None:
        cid = (
            await db.execute(
                select(Company.id).where(
                    Company.id == x_company_id,
                    Company.is_active.is_(True),
                )
            )
        ).scalar_one_or_none()
        if cid is None:
            raise HTTPException(
                status_code=404,
                detail={
                    "error_code": "COMPANY_NOT_FOUND",
                    "message": f"Active company #{x_company_id} not found.",
                },
            )
        return int(cid)

    primary_cid = (
        await db.execute(
            select(Company.id)
            .where(Company.is_active.is_(True))
            .order_by(Company.id.asc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if primary_cid is None:
        raise HTTPException(
            status_code=404,
            detail={
                "error_code": "NO_ACTIVE_COMPANY",
                "message": "No active company configured.",
            },
        )
    return int(primary_cid)
