from __future__ import annotations

from datetime import date, datetime, timezone
import hmac

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import (
    create_access_token,
    hash_password,
    verify_dummy_password,
    verify_password,
)
from app.core.config import get_settings
from app.core.database import begin_write_transaction
from app.models.auth import CompanyMembership, CompanyRole, User
from app.models.company import Company
from app.modules.auth.schemas import (
    AuthMeResponse,
    AuthTokenResponse,
    AuthUserRead,
    DemoCompanySummary,
    DemoResetResponse,
    LoginRequest,
    RegisterRequest,
)
from app.modules.core.schemas import CompanyCreateRequest
from app.modules.core.service import bootstrap_indian_company
from app.modules.ledger.exceptions import AccountingError


def _normalize_email(raw_email: str) -> str:
    return raw_email.strip().lower()


def _current_indian_fy_start_year(today: date | None = None) -> int:
    ref = today or date.today()
    return ref.year if ref.month >= 4 else ref.year - 1


async def _get_authorized_company_ids(db: AsyncSession, user_id: int) -> list[int]:
    rows = (
        await db.execute(
            select(Company.id)
            .join(
                CompanyMembership,
                CompanyMembership.company_id == Company.id,
            )
            .where(
                Company.is_active.is_(True),
                CompanyMembership.user_id == user_id,
                CompanyMembership.is_active.is_(True),
            )
            .order_by(Company.id.asc())
        )
    ).scalars().all()
    return [int(cid) for cid in rows]


def _build_token_response(
    user: User, default_company_id: int | None
) -> AuthTokenResponse:
    settings = get_settings()
    token = create_access_token(user=user)
    return AuthTokenResponse(
        access_token=token,
        token_type="bearer",
        expires_in_seconds=settings.jwt_access_exp_minutes * 60,
        user=AuthUserRead.model_validate(user),
        default_company_id=default_company_id,
    )


async def register_user(
    db: AsyncSession, payload: RegisterRequest
) -> AuthTokenResponse:
    settings = get_settings()
    has_valid_invite = bool(settings.tester_invite_code) and hmac.compare_digest(
        (payload.invite_code or "").strip(),
        settings.tester_invite_code,
    )
    if not settings.allow_public_signup and not has_valid_invite:
        raise AccountingError(
            "Valid tester invite code is required for registration.",
            status_code=403,
            error_code="INVITE_CODE_REQUIRED",
        )

    norm_email = _normalize_email(str(payload.email))
    await begin_write_transaction(db)

    try:
        existing = (
            await db.execute(select(User).where(User.email == norm_email))
        ).scalar_one_or_none()
        if existing is not None:
            raise AccountingError(
                f"An account with email '{norm_email}' already exists.",
                status_code=409,
                error_code="EMAIL_ALREADY_EXISTS",
            )

        clean_name = payload.full_name.strip()
        user = User(
            email=norm_email,
            full_name=clean_name,
            hashed_password=hash_password(payload.password),
            is_active=True,
            is_demo_user=False,
        )
        db.add(user)
        await db.flush()

        comp_name = (
            payload.company_name.strip()
            if payload.company_name and payload.company_name.strip()
            else f"{clean_name}'s Enterprise"
        )
        if not (payload.company_name and payload.company_name.strip()):
            collision = (
                await db.execute(
                    select(Company.id).where(
                        Company.legal_name == comp_name,
                        Company.is_active.is_(True),
                    )
                )
            ).scalar_one_or_none()
            if collision is not None:
                comp_name = f"{comp_name} ({user.id})"

        company = await bootstrap_indian_company(
            db,
            CompanyCreateRequest(
                name=comp_name,
                legal_name=comp_name,
                gstin=None,
                state_code=payload.state_code,
                fy_start_year=_current_indian_fy_start_year(),
            ),
            current_user=user,
            commit=False,
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    await db.refresh(user)
    return _build_token_response(user, company.id)


async def login_user(db: AsyncSession, payload: LoginRequest) -> AuthTokenResponse:
    norm_email = _normalize_email(str(payload.email))
    user = (
        await db.execute(select(User).where(User.email == norm_email))
    ).scalar_one_or_none()

    if user is None:
        verify_dummy_password(payload.password)
        raise AccountingError(
            "Invalid email or password.",
            status_code=401,
            error_code="INVALID_CREDENTIALS",
        )

    if not verify_password(payload.password, user.hashed_password) or not user.is_active:
        raise AccountingError(
            "Invalid email or password.",
            status_code=401,
            error_code="INVALID_CREDENTIALS",
        )

    cids = await _get_authorized_company_ids(db, user.id)
    default_cid = cids[0] if cids else None
    return _build_token_response(user, default_cid)


async def demo_login(db: AsyncSession) -> AuthTokenResponse:
    from app.seed.dummy_company import (
        DEMO_USER_EMAIL,
        SEED_COMPANY_NAME,
        seed_demo_data,
    )

    settings = get_settings()
    if not settings.demo_mode_enabled:
        raise AccountingError(
            "Interactive portfolio demo mode is disabled.",
            status_code=403,
            error_code="DEMO_MODE_DISABLED",
        )

    demo_user = (
        await db.execute(
            select(User).where(
                User.email == DEMO_USER_EMAIL,
                User.is_demo_user.is_(True),
                User.is_active.is_(True),
            )
        )
    ).scalar_one_or_none()

    cids = await _get_authorized_company_ids(db, demo_user.id) if demo_user else []
    if demo_user is None or not cids:
        await seed_demo_data(db)
        demo_user = (
            await db.execute(
                select(User).where(
                    User.email == DEMO_USER_EMAIL,
                    User.is_demo_user.is_(True),
                    User.is_active.is_(True),
                )
            )
        ).scalar_one()
        cids = await _get_authorized_company_ids(db, demo_user.id)

    bharat_id = (
        await db.execute(
            select(Company.id)
            .join(CompanyMembership, CompanyMembership.company_id == Company.id)
            .where(
                Company.legal_name == SEED_COMPANY_NAME,
                Company.is_active.is_(True),
                CompanyMembership.user_id == demo_user.id,
                CompanyMembership.is_active.is_(True),
            )
            .order_by(Company.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    default_cid = int(bharat_id) if bharat_id is not None else (cids[0] if cids else None)
    return _build_token_response(demo_user, default_cid)


async def get_auth_me(db: AsyncSession, current_user: User) -> AuthMeResponse:
    settings = get_settings()
    cids = await _get_authorized_company_ids(db, current_user.id)
    return AuthMeResponse(
        user=AuthUserRead.model_validate(current_user),
        authorized_company_count=len(cids),
        default_company_id=cids[0] if cids else None,
        demo_mode_enabled=settings.demo_mode_enabled,
    )


async def reset_demo_sandbox(
    db: AsyncSession, current_user: User
) -> DemoResetResponse:
    from app.seed.dummy_company import (
        SEED_COMPANY_NAME,
        seed_demo_data,
    )

    settings = get_settings()
    if not current_user.is_demo_user or not settings.demo_mode_enabled:
        raise AccountingError(
            "Only the interactive portfolio demo user can reset the sandbox.",
            status_code=403,
            error_code="DEMO_RESET_FORBIDDEN",
        )

    await begin_write_transaction(db)
    reset_ts = datetime.now(timezone.utc)
    archive_suffix = f" [Archived {reset_ts.strftime('%Y%m%d%H%M%S%f')}]"

    try:
        memberships = list(
            (
                await db.execute(
                    select(CompanyMembership).where(
                        CompanyMembership.user_id == current_user.id,
                        CompanyMembership.is_active.is_(True),
                    )
                )
            )
            .scalars()
            .all()
        )
        demo_company_ids = [m.company_id for m in memberships]
        for m in memberships:
            m.is_active = False

        if demo_company_ids:
            companies = list(
                (
                    await db.execute(
                        select(Company).where(
                            Company.id.in_(demo_company_ids),
                            Company.is_active.is_(True),
                        )
                    )
                )
                .scalars()
                .all()
            )
            for comp in companies:
                comp.is_active = False
                max_base = 160 - len(archive_suffix)
                comp.name = f"{comp.name[:max_base]}{archive_suffix}"
                comp.legal_name = f"{comp.legal_name[:max_base]}{archive_suffix}"
                if comp.gstin:
                    comp.gstin = None

            # Also deactivate any other memberships pointing at archived demo companies
            other_memberships = list(
                (
                    await db.execute(
                        select(CompanyMembership).where(
                            CompanyMembership.company_id.in_(demo_company_ids),
                            CompanyMembership.is_active.is_(True),
                        )
                    )
                )
                .scalars()
                .all()
            )
            for om in other_memberships:
                om.is_active = False

        await db.flush()
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    # Provision fresh synthetic Bharat Hardware & Deccan Precision without touching audit_logs/vouchers triggers
    summary = await seed_demo_data(db)

    active_companies = list(
        (
            await db.execute(
                select(Company)
                .join(CompanyMembership, CompanyMembership.company_id == Company.id)
                .where(
                    Company.is_active.is_(True),
                    CompanyMembership.user_id == current_user.id,
                    CompanyMembership.is_active.is_(True),
                )
                .order_by(Company.id.asc())
            )
        )
        .scalars()
        .all()
    )
    default_cid = next(
        (c.id for c in active_companies if c.legal_name == SEED_COMPANY_NAME),
        summary.get("company_id", active_companies[0].id),
    )

    return DemoResetResponse(
        status="ok",
        reset_at_utc=reset_ts,
        companies=[
            DemoCompanySummary(
                id=c.id,
                name=c.name,
                legal_name=c.legal_name,
                gstin=c.gstin,
                state_code=c.state_code,
            )
            for c in active_companies
        ],
        default_company_id=default_cid,
    )
