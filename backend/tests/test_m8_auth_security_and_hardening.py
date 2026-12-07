from __future__ import annotations

import base64
from collections.abc import AsyncGenerator, Awaitable, Callable
import hashlib
import os
from pathlib import Path
import sqlite3
import sys

from cryptography.fernet import Fernet
from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.crypto import decrypt_secret, encrypt_secret, mask_secret_hint
from app.core.database import Base, build_async_engine, get_db
from app.core.security import redact_sensitive_text, reset_rate_limiter
from app.main import app
from app.models.company import Company
from app.models.ledger import Ledger, Voucher
from app.modules.tax_india.validators import compute_gstin_check_char
from app.seed.dummy_company import (
    DEMO_USER_EMAIL,
    SECOND_COMPANY_NAME,
    SEED_COMPANY_NAME,
    seed_demo_data,
    seed_dummy_company,
)

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from scripts.encrypted_backup import BackupError, backup_database, restore_database  # noqa: E402


def _make_auth_client(
    db_session: AsyncSession, token: str
) -> AsyncClient:
    async def _override_get_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    return AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"Authorization": f"Bearer {token}"},
    )


@pytest.mark.asyncio
async def test_unauthenticated_requests_rejected_401(
    unauthenticated_client: AsyncClient,
) -> None:
    health_resp = await unauthenticated_client.get("/api/v1/health")
    assert health_resp.status_code == 200
    health_data = health_resp.json()
    assert health_data["status"] == "ok"
    assert "demo_mode_enabled" in health_data

    protected_paths = [
        "/api/v1/auth/me",
        "/api/v1/companies",
        "/api/v1/ledgers",
        "/api/v1/vouchers",
        "/api/v1/reports/trial-balance",
        "/api/v1/tax/india/ca-compliance-board",
    ]
    for path in protected_paths:
        resp = await unauthenticated_client.get(path)
        assert resp.status_code == 401, f"{path} returned {resp.status_code}"
        assert resp.headers.get("www-authenticate") == "Bearer"


@pytest.mark.asyncio
async def test_cross_tenant_idor_blocked_403_and_ca_board_scoping(
    db_session: AsyncSession,
    make_user_and_token: Callable[..., Awaitable[tuple[object, str]]],
) -> None:
    await seed_demo_data(db_session)
    companies = (
        await db_session.execute(select(Company).order_by(Company.id.asc()))
    ).scalars().all()
    assert len(companies) >= 2
    company_a = companies[0]
    company_b = companies[1]

    _, token_a = await make_user_and_token(
        db_session,
        "owner.a@ledgerprime.in",
        company_ids=[company_a.id],
    )
    _, token_b = await make_user_and_token(
        db_session,
        "owner.b@ledgerprime.in",
        company_ids=[company_b.id],
    )

    try:
        async with _make_auth_client(db_session, token_a) as client_a:
            # Company A sees only Company A
            comp_resp_a = await client_a.get("/api/v1/companies")
            assert comp_resp_a.status_code == 200
            comp_ids_a = {c["id"] for c in comp_resp_a.json()}
            assert comp_ids_a == {company_a.id}

            # Cross-tenant X-Company-Id header must be rejected with 403
            idor_ledgers = await client_a.get(
                "/api/v1/ledgers",
                headers={"X-Company-Id": str(company_b.id)},
            )
            assert idor_ledgers.status_code == 403
            assert (
                idor_ledgers.json()["detail"]["error_code"]
                == "COMPANY_ACCESS_DENIED"
            )

            idor_vouchers = await client_a.get(
                "/api/v1/vouchers",
                headers={"X-Company-Id": str(company_b.id)},
            )
            assert idor_vouchers.status_code == 403

            # CA Compliance Board must scope exclusively to Company A
            board_a = await client_a.get("/api/v1/tax/india/ca-compliance-board")
            assert board_a.status_code == 200
            board_a_ids = {row["company_id"] for row in board_a.json()["companies"]}
            assert board_a_ids == {company_a.id}

            # Creating a new company auto-grants OWNER to User A only
            gstin_prefix = "27AAACA1111A1Z"
            valid_gstin = gstin_prefix + compute_gstin_check_char(gstin_prefix)
            created = await client_a.post(
                "/api/v1/companies",
                json={
                    "name": "Alpha Tenant Exports Pvt Ltd",
                    "legal_name": "Alpha Tenant Exports Pvt Ltd",
                    "state_code": "27",
                    "fy_start_year": 2026,
                    "gstin": valid_gstin,
                },
            )
            assert created.status_code == 201
            company_c_id = created.json()["id"]

        async with _make_auth_client(db_session, token_b) as client_b:
            board_b = await client_b.get("/api/v1/tax/india/ca-compliance-board")
            assert board_b.status_code == 200
            board_b_ids = {row["company_id"] for row in board_b.json()["companies"]}
            assert board_b_ids == {company_b.id}

            idor_new = await client_b.get(
                "/api/v1/ledgers",
                headers={"X-Company-Id": str(company_c_id)},
            )
            assert idor_new.status_code == 403
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_invite_gated_register_demo_login_and_demo_reset(
    unauthenticated_client: AsyncClient,
    db_session: AsyncSession,
    make_user_and_token: Callable[..., Awaitable[tuple[object, str]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "tester_invite_code", "LP-CA-TEST-2026")

    # 1. Public signup blocked without valid invite code
    no_code = await unauthenticated_client.post(
        "/api/v1/auth/register",
        json={
            "email": "tester1@ledgerprime.in",
            "password": "StrongPass@2026",
            "full_name": "CA Tester",
            "company_name": "Tester Books LLP",
            "state_code": "29",
            "state_name": "Karnataka",
        },
    )
    assert no_code.status_code == 403
    assert no_code.json()["error_code"] == "INVITE_CODE_REQUIRED"

    bad_code = await unauthenticated_client.post(
        "/api/v1/auth/register",
        json={
            "email": "tester1@ledgerprime.in",
            "password": "StrongPass@2026",
            "full_name": "CA Tester",
            "company_name": "Tester Books LLP",
            "state_code": "29",
            "state_name": "Karnataka",
            "invite_code": "WRONG-CODE",
        },
    )
    assert bad_code.status_code == 403
    assert bad_code.json()["error_code"] == "INVITE_CODE_REQUIRED"

    # 2. Valid invite code registers user + bootstraps Indian company + FY + OWNER role
    reg_ok = await unauthenticated_client.post(
        "/api/v1/auth/register",
        json={
            "email": "tester1@ledgerprime.in",
            "password": "StrongPass@2026",
            "full_name": "CA Tester",
            "company_name": "Tester Books LLP",
            "state_code": "29",
            "state_name": "Karnataka",
            "invite_code": settings.tester_invite_code,
        },
    )
    assert reg_ok.status_code == 201
    reg_payload = reg_ok.json()
    assert reg_payload["user"]["email"] == "tester1@ledgerprime.in"
    assert reg_payload["user"]["is_demo_user"] is False
    assert reg_payload["default_company_id"] is not None

    me_resp = await unauthenticated_client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {reg_payload['access_token']}"},
    )
    assert me_resp.status_code == 200
    assert me_resp.json()["authorized_company_count"] == 1

    # Non-demo user cannot reset the shared demo sandbox
    non_demo_reset = await unauthenticated_client.post(
        "/api/v1/auth/demo-reset",
        headers={"Authorization": f"Bearer {reg_payload['access_token']}"},
    )
    assert non_demo_reset.status_code == 403

    # 3. 1-click Demo Login works
    demo_login = await unauthenticated_client.post("/api/v1/auth/demo-login")
    assert demo_login.status_code == 200
    demo_data = demo_login.json()
    assert demo_data["user"]["email"] == DEMO_USER_EMAIL
    assert demo_data["user"]["is_demo_user"] is True
    demo_token = demo_data["access_token"]
    demo_headers = {"Authorization": f"Bearer {demo_token}"}

    # Mutate demo workspace (create an extra company as demo user)
    extra_comp = await unauthenticated_client.post(
        "/api/v1/companies",
        headers=demo_headers,
        json={
            "name": "Transient Demo Scratch Co",
            "legal_name": "Transient Demo Scratch Co",
            "state_code": "27",
            "fy_start_year": 2026,
        },
    )
    assert extra_comp.status_code == 201
    old_comp_id = demo_data["default_company_id"]

    # 4. Demo reset cleanly archives old demo companies and re-seeds fresh demo workspace
    reset_resp = await unauthenticated_client.post(
        "/api/v1/auth/demo-reset",
        headers=demo_headers,
    )
    assert reset_resp.status_code == 200
    reset_payload = reset_resp.json()
    assert reset_payload["status"] == "ok"
    assert reset_payload["default_company_id"] != old_comp_id
    names = {c["name"] for c in reset_payload["companies"]}
    assert SEED_COMPANY_NAME in names
    assert SECOND_COMPANY_NAME in names
    assert "Transient Demo Scratch Co" not in names


@pytest.mark.asyncio
async def test_m7_security_guards_crypto_redaction_and_rate_limits(
    db_session: AsyncSession,
    make_user_and_token: Callable[..., Awaitable[tuple[object, str]]],
) -> None:
    await seed_demo_data(db_session)
    companies = (
        await db_session.execute(select(Company).order_by(Company.id.asc()))
    ).scalars().all()
    company_a = companies[0]
    company_b = companies[1]
    company_b_ledger = (
        await db_session.execute(
            select(Ledger).where(Ledger.company_id == company_b.id).limit(1)
        )
    ).scalar_one()

    _, owner_token = await make_user_and_token(
        db_session,
        "security.owner@ledgerprime.in",
        company_ids=[company_a.id],
    )
    _, demo_token = await make_user_and_token(
        db_session,
        "security.demo@ledgerprime.in",
        company_ids=[company_a.id],
        is_demo_user=True,
    )

    # 1. Fernet crypto round-trip & masking
    cipher = encrypt_secret("sk_test_ledgerprime_secret_9876")
    assert cipher != "sk_test_ledgerprime_secret_9876"
    assert decrypt_secret(cipher) == "sk_test_ledgerprime_secret_9876"
    assert mask_secret_hint("sk_test_ledgerprime_secret_9876") == "••••9876"

    # 2. PII & credential redaction (including multi-value Cookie/Set-Cookie headers)
    raw_log = (
        "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.secret.sig\n"
        "Cookie: ledgerprime_session=eyJhbGciOiJIUzI1NiJ9.abc123; csrf_token=super-secret-xyz\n"
        "Set-Cookie: session_id=topsecret; HttpOnly; SameSite=Strict\n"
        "gstin=29AABCU9603R1ZM pan=AABCU9603R phone=+919876543210"
    )
    scrubbed = redact_sensitive_text(raw_log)
    assert "eyJhbGciOiJIUzI1NiJ9" not in scrubbed
    assert "ledgerprime_session" not in scrubbed
    assert "csrf_token" not in scrubbed
    assert "super-secret-xyz" not in scrubbed
    assert "topsecret" not in scrubbed
    assert "29AABCU9603R1ZM" not in scrubbed
    assert "AABCU9603R" not in scrubbed
    assert "9876543210" not in scrubbed
    assert "[REDACTED]" in scrubbed
    assert "[REDACTED_GSTIN]" in scrubbed
    assert "[REDACTED_PAN]" in scrubbed
    assert "[REDACTED_PHONE]" in scrubbed

    try:
        async with _make_auth_client(db_session, owner_token) as ac:
            # 3. Security response headers on API responses
            hdr_resp = await ac.get("/api/v1/health")
            assert hdr_resp.headers.get("x-content-type-options") == "nosniff"
            assert hdr_resp.headers.get("x-frame-options") == "DENY"
            assert (
                hdr_resp.headers.get("referrer-policy")
                == "strict-origin-when-cross-origin"
            )
            assert "camera=()" in hdr_resp.headers.get("permissions-policy", "")

            # Integrations status exercises Fernet round-trip
            int_resp = await ac.get(
                "/api/v1/automation/integrations/status",
                headers={"X-Company-Id": str(company_a.id)},
            )
            assert int_resp.status_code == 200
            assert "integrations" in int_resp.json()

            # 4. SVG XSS guard on invoice template logo_data_url
            svg_b64 = base64.b64encode(
                b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
            ).decode("ascii")
            svg_resp = await ac.put(
                "/api/v1/companies/current/invoice-template",
                headers={"X-Company-Id": str(company_a.id)},
                json={
                    "logo_data_url": f"data:image/svg+xml;base64,{svg_b64}",
                    "signatory_title": "Authorised Signatory",
                },
            )
            assert svg_resp.status_code == 422

            # 5. Bulk import cross-tenant ledger FK guard (Company B ledger ID on Company A)
            cross_csv = (
                "voucher_date,voucher_type,debit_ledger,credit_ledger_id,amount,narration\n"
                f"2026-04-05,JOURNAL,Cash,{company_b_ledger.id},1500.00,Cross tenant probe\n"
            ).encode("utf-8")
            cross_resp = await ac.post(
                "/api/v1/imports/dry-run",
                headers={"X-Company-Id": str(company_a.id)},
                data={
                    "import_target": "VOUCHERS",
                    "column_map_json": (
                        '{"voucher_date":"voucher_date","voucher_type":"voucher_type",'
                        '"debit_ledger":"debit_ledger","credit_ledger_id":"credit_ledger_id",'
                        '"amount":"amount","narration":"narration"}'
                    ),
                },
                files={"file": ("cross.csv", cross_csv, "text/csv")},
            )
            assert cross_resp.status_code == 403
            assert cross_resp.json()["error_code"] == "CROSS_TENANT_REFERENCE"

            # 6. Bulk import >2500 row DoS cap (2502 data rows)
            header = "name,group_name,opening_balance,opening_balance_side\n"
            body = "".join(
                f"Bulk Party {i},Sundry Debtors,0.00,DR\n" for i in range(2502)
            )
            oversized_rows_resp = await ac.post(
                "/api/v1/imports/dry-run",
                headers={"X-Company-Id": str(company_a.id)},
                data={"import_target": "LEDGERS", "column_map_json": "{}"},
                files={
                    "file": (
                        "too_many_rows.csv",
                        (header + body).encode("utf-8"),
                        "text/csv",
                    )
                },
            )
            assert oversized_rows_resp.status_code == 422

        # 7. Demo user 2 MB upload ceiling (413)
        async with _make_auth_client(db_session, demo_token) as demo_ac:
            oversized_demo_bytes = b"x" * (2 * 1024 * 1024 + 256)
            demo_cap_resp = await demo_ac.post(
                "/api/v1/imports/dry-run",
                headers={"X-Company-Id": str(company_a.id)},
                data={"import_target": "LEDGERS", "column_map_json": "{}"},
                files={"file": ("big_demo.csv", oversized_demo_bytes, "text/csv")},
            )
            assert demo_cap_resp.status_code == 413

        # 8. Login sliding-window rate limiter (10 allowed / 60s -> 11th returns 429)
        reset_rate_limiter()
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as anon_ac:
            for _ in range(10):
                attempt = await anon_ac.post(
                    "/api/v1/auth/login",
                    json={"email": "nobody@ledgerprime.in", "password": "wrong"},
                )
                assert attempt.status_code == 401

            throttled = await anon_ac.post(
                "/api/v1/auth/login",
                json={"email": "nobody@ledgerprime.in", "password": "wrong"},
            )
            assert throttled.status_code == 429
            assert int(throttled.headers.get("retry-after", "0")) >= 1
    finally:
        reset_rate_limiter()
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_encrypted_backup_and_restore_roundtrip(tmp_path: Path) -> None:
    source_db = tmp_path / "source_ledgerprime.db"
    db_url = f"sqlite+aiosqlite:///{source_db}"
    engine = build_async_engine(db_url, echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(
        bind=engine, class_=AsyncSession, expire_on_commit=False
    )
    async with session_factory() as session:
        await seed_dummy_company(session)
        expected_companies = (
            await session.execute(select(func.count(Company.id)))
        ).scalar_one()
        expected_vouchers = (
            await session.execute(select(func.count(Voucher.id)))
        ).scalar_one()
    await engine.dispose()

    fernet_key = Fernet.generate_key().decode("ascii")
    backup_dir = tmp_path / "backups"
    enc_path, sha_path = backup_database(
        database_url=db_url,
        output_dir=backup_dir,
        key=fernet_key,
    )
    assert enc_path.exists()
    assert sha_path.exists()
    raw_cipher = enc_path.read_bytes()
    assert b"SQLite format 3" not in raw_cipher

    # Wrong key fails cleanly
    wrong_key = Fernet.generate_key().decode("ascii")
    with pytest.raises(BackupError):
        restore_database(
            encrypted_file=enc_path,
            target=tmp_path / "wrong_key.db",
            key=wrong_key,
        )

    # Tampered checksum fails cleanly
    orig_sha = sha_path.read_text(encoding="utf-8")
    tampered_digest = hashlib.sha256(b"tampered").hexdigest()
    sha_path.write_text(f"{tampered_digest}  {enc_path.name}\n", encoding="utf-8")
    with pytest.raises(BackupError, match="SHA-256"):
        restore_database(
            encrypted_file=enc_path,
            target=tmp_path / "tampered.db",
            key=fernet_key,
        )

    # Restore valid checksum and verify intact data
    sha_path.write_text(orig_sha, encoding="utf-8")
    restored_db = tmp_path / "restored.db"
    restore_database(
        encrypted_file=enc_path,
        target=restored_db,
        key=fernet_key,
    )
    conn = sqlite3.connect(str(restored_db))
    try:
        integrity = conn.execute("PRAGMA integrity_check;").fetchone()
        assert integrity is not None and integrity[0] == "ok"
        c_count = conn.execute("SELECT COUNT(*) FROM companies;").fetchone()[0]
        v_count = conn.execute("SELECT COUNT(*) FROM vouchers;").fetchone()[0]
        assert c_count == expected_companies
        assert v_count == expected_vouchers
    finally:
        conn.close()


@pytest.mark.postgres
@pytest.mark.asyncio
async def test_postgres_triggers_and_rls_live_parity() -> None:
    pg_url = os.getenv("TEST_POSTGRES_URL", "").strip()
    if not pg_url:
        pytest.skip(
            "TEST_POSTGRES_URL not set; skipping live PostgreSQL RLS & trigger parity test."
        )

    from sqlalchemy import text

    pg_engine = build_async_engine(pg_url, echo=False)
    try:
        async with pg_engine.connect() as conn:
            policies = (
                await conn.execute(
                    text(
                        "SELECT tablename, policyname FROM pg_policies WHERE schemaname = 'public'"
                    )
                )
            ).all()
            assert len(policies) >= 29

            triggers = (
                await conn.execute(
                    text(
                        "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal"
                    )
                )
            ).scalars().all()
            assert any("audit_logs" in t for t in triggers)
            assert any("vouchers" in t for t in triggers)
    finally:
        await pg_engine.dispose()
