from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class AuthUserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    full_name: str
    is_demo_user: bool


class RegisterRequest(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=120)
    password: str = Field(min_length=8, max_length=128)
    invite_code: str | None = Field(default=None, max_length=120)
    company_name: str | None = Field(default=None, max_length=160)
    state_code: str = Field(default="09", min_length=2, max_length=2)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class AuthTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in_seconds: int
    user: AuthUserRead
    default_company_id: int | None = None


class AuthMeResponse(BaseModel):
    user: AuthUserRead
    authorized_company_count: int
    default_company_id: int | None = None
    demo_mode_enabled: bool


class DemoCompanySummary(BaseModel):
    id: int
    name: str
    legal_name: str
    gstin: str | None = None
    state_code: str


class DemoResetResponse(BaseModel):
    status: str = "ok"
    reset_at_utc: datetime
    companies: list[DemoCompanySummary]
    default_company_id: int
