from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.database import get_db
from app.models.auth import User
from app.modules.auth import service
from app.modules.auth.schemas import (
    AuthMeResponse,
    AuthTokenResponse,
    DemoResetResponse,
    LoginRequest,
    RegisterRequest,
)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


@router.post(
    "/register",
    response_model=AuthTokenResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register_endpoint(
    payload: RegisterRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AuthTokenResponse:
    return await service.register_user(db, payload)


@router.post("/login", response_model=AuthTokenResponse)
async def login_endpoint(
    payload: LoginRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AuthTokenResponse:
    return await service.login_user(db, payload)


@router.post("/demo-login", response_model=AuthTokenResponse)
async def demo_login_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AuthTokenResponse:
    return await service.demo_login(db)


@router.get("/me", response_model=AuthMeResponse)
async def auth_me_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> AuthMeResponse:
    return await service.get_auth_me(db, current_user)


@router.post("/demo-reset", response_model=DemoResetResponse)
async def demo_reset_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> DemoResetResponse:
    return await service.reset_demo_sandbox(db, current_user)
