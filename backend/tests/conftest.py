from __future__ import annotations

from collections.abc import AsyncGenerator, Awaitable, Callable
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.auth import create_access_token, hash_password
from app.core.database import Base, build_async_engine, get_db
from app.core.security import reset_rate_limiter
from app.main import app
from app.models.auth import CompanyMembership, CompanyRole, User
from app.models.company import Company
from app.seed.dummy_company import (
    ADMIN_USER_EMAIL,
    ensure_seed_users_and_memberships,
    seed_dummy_company,
)


@pytest.fixture(autouse=True)
def _reset_rate_limiter_fixture() -> None:
    reset_rate_limiter()


async def build_test_auth_headers(session: AsyncSession) -> dict[str, str]:
    """
    Ensures the synthetic Local Admin user exists and holds OWNER membership for
    every active company in ``session``, returning an ``Authorization`` header.
    """
    active_cids = [
        int(cid)
        for cid in (
            await session.execute(
                select(Company.id).where(Company.is_active.is_(True))
            )
        )
        .scalars()
        .all()
    ]
    await ensure_seed_users_and_memberships(session, active_cids)
    await session.commit()

    admin_user = (
        await session.execute(select(User).where(User.email == ADMIN_USER_EMAIL))
    ).scalar_one()
    token = create_access_token(user=admin_user)
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture
async def db_session(tmp_path: Path) -> AsyncGenerator[AsyncSession, None]:
    """Isolated async SQLite WAL database per test function."""
    db_file = tmp_path / "test_ledgerprime.db"
    test_engine = build_async_engine(f"sqlite+aiosqlite:///{db_file}", echo=False)

    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(
        bind=test_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )

    async with session_factory() as session:
        await seed_dummy_company(session)
        yield session

    await test_engine.dispose()


@pytest_asyncio.fixture
async def client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    """Authenticated async httpx ASGI client wired to the isolated test SQLite session."""
    headers = await build_test_auth_headers(db_session)

    async def _override_get_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport, base_url="http://test", headers=headers
    ) as ac:
        yield ac
    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def unauthenticated_client(
    db_session: AsyncSession,
) -> AsyncGenerator[AsyncClient, None]:
    """Unauthenticated async httpx ASGI client (no Authorization header)."""

    async def _override_get_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
    app.dependency_overrides.clear()


@pytest.fixture
def make_user_and_token() -> Callable[..., Awaitable[tuple[User, str]]]:
    """Factory fixture creating a user + CompanyMembership rows + Bearer JWT token."""

    async def _factory(
        db: AsyncSession,
        email: str,
        company_ids: list[int] | None = None,
        *,
        full_name: str = "Test Accountant",
        password: str = "TestPass@2026",
        is_demo_user: bool = False,
        role: str = CompanyRole.OWNER.value,
    ) -> tuple[User, str]:
        norm_email = email.strip().lower()
        user = User(
            email=norm_email,
            full_name=full_name,
            hashed_password=hash_password(password),
            is_active=True,
            is_demo_user=is_demo_user,
        )
        db.add(user)
        await db.flush()

        for cid in company_ids or []:
            db.add(
                CompanyMembership(
                    user_id=user.id,
                    company_id=cid,
                    role=role,
                    is_active=True,
                )
            )
        await db.commit()
        await db.refresh(user)
        return user, create_access_token(user=user)

    return _factory
