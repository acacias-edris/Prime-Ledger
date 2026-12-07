from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import jwt
from pwdlib import PasswordHash
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db
from app.models.auth import CompanyMembership, CompanyRole, User

_password_hash = PasswordHash.recommended()
_DUMMY_HASH = _password_hash.hash("ledgerprime-constant-time-dummy-2026")

oauth2_bearer = HTTPBearer(auto_error=False)


def hash_password(plain_password: str) -> str:
    """Hashes a plaintext password using Argon2id."""
    return _password_hash.hash(plain_password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verifies a plaintext password against a stored Argon2id hash."""
    try:
        return bool(_password_hash.verify(plain_password, hashed_password))
    except Exception:
        return False


def verify_dummy_password(plain_password: str = "dummy-check") -> None:
    """Executes constant-time Argon2id work when a login email does not exist."""
    try:
        _password_hash.verify(plain_password, _DUMMY_HASH)
    except Exception:
        pass


def create_access_token(
    *, user: User, expires_minutes: int | None = None
) -> str:
    """Mints a signed HS256 JWT carrying user id, email, and demo flag."""
    settings = get_settings()
    ttl_minutes = (
        expires_minutes
        if expires_minutes is not None
        else settings.jwt_access_exp_minutes
    )
    now = datetime.now(timezone.utc)
    exp = now + timedelta(minutes=ttl_minutes)
    payload: dict[str, Any] = {
        "sub": str(user.id),
        "email": user.email,
        "is_demo": bool(user.is_demo_user),
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
        "jti": uuid4().hex,
    }
    return jwt.encode(payload, settings.secret_key, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> dict[str, Any]:
    """Validates and decodes a JWT access token; raises HTTP 401 on any failure."""
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.secret_key,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["sub", "exp", "iat"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "error_code": "TOKEN_EXPIRED",
                "message": "Your session has expired. Please sign in again.",
            },
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    except jwt.InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "error_code": "INVALID_TOKEN",
                "message": "Invalid authentication token.",
            },
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    return dict(payload)


def try_extract_user_id_from_auth_header(auth_header: str | None) -> int | None:
    """Best-effort verified user ID extraction for rate-limiting and access logging."""
    if not auth_header:
        return None
    parts = auth_header.strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    settings = get_settings()
    try:
        payload = jwt.decode(
            parts[1],
            settings.secret_key,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["sub", "exp"]},
        )
        return int(payload["sub"])
    except Exception:
        return None


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(oauth2_bearer),
    db: AsyncSession = Depends(get_db),
) -> User:
    """Authenticates Bearer JWT and resolves active User ORM row."""
    if (
        credentials is None
        or credentials.scheme.lower() != "bearer"
        or not credentials.credentials
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "error_code": "AUTHENTICATION_REQUIRED",
                "message": "Authentication required. Provide a Bearer access token.",
            },
            headers={"WWW-Authenticate": "Bearer"},
        )

    payload = decode_access_token(credentials.credentials)
    try:
        user_id = int(payload["sub"])
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "error_code": "INVALID_TOKEN",
                "message": "Invalid subject claim in access token.",
            },
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    user = (
        await db.execute(
            select(User).where(
                User.id == user_id,
                User.is_active.is_(True),
            )
        )
    ).scalar_one_or_none()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "error_code": "AUTHENTICATION_REQUIRED",
                "message": "Authenticated user account is inactive or missing.",
            },
            headers={"WWW-Authenticate": "Bearer"},
        )

    request.state.user_id = user.id
    request.state.is_demo_user = bool(user.is_demo_user)
    return user


def require_company_roles(*allowed_roles: CompanyRole):
    """Dependency factory enforcing active CompanyMembership role for a company."""
    allowed_values = frozenset(r.value for r in allowed_roles)

    async def _checker(
        company_id: int,
        current_user: User = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
    ) -> CompanyMembership:
        membership = (
            await db.execute(
                select(CompanyMembership).where(
                    CompanyMembership.user_id == current_user.id,
                    CompanyMembership.company_id == company_id,
                    CompanyMembership.is_active.is_(True),
                )
            )
        ).scalar_one_or_none()
        if membership is None or membership.role not in allowed_values:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error_code": "INSUFFICIENT_ROLE",
                    "message": "Your role does not permit this operation.",
                },
            )
        return membership

    return _checker
