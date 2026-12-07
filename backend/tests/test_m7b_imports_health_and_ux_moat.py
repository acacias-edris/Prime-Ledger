from __future__ import annotations

import base64
from collections.abc import AsyncGenerator
from datetime import date, timedelta
from decimal import Decimal
import importlib.util
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.database import Base, build_async_engine, get_db
from app.main import app
from app.models.audit import AuditActionType, AuditEntityType, AuditLog
from app.models.banking import BankAccount, BankStatementLine, StatementLineStatus
from app.models.company import Company, FiscalYear
from app.models.gst import GstTaxSlab
from app.models.ledger import AccountGroup, Ledger, Voucher, VoucherLine
from app.models.tax_compliance import (
    Gstr2bDocCategory,
    Gstr2bReconStatus,
    Gstr2bRecord,
    ImsAction,
)
from app.modules.tax_india.validators import compute_gstin_check_char
from tests.conftest import build_test_auth_headers
from app.seed.dummy_company import (
    SECOND_COMPANY_NAME,
    SEED_COMPANY_NAME,
    seed_dummy_company,
)


def _load_audit_migration():
    mig_path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "3b8f180605bb_mca_audit_logs_and_version_seq.py"
    )
    spec = importlib.util.spec_from_file_location("m_audit_m7b", mig_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _valid_gstin(prefix14: str) -> str:
    return f"{prefix14}{compute_gstin_check_char(prefix14)}"


@pytest_asyncio.fixture
async def m7b_session(tmp_path: Path) -> AsyncGenerator[AsyncSession, None]:
    db_file = tmp_path / "test_m7b.db"
    engine = build_async_engine(f"sqlite+aiosqlite:///{db_file}", echo=False)
    mig = _load_audit_migration()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        for stmt in mig._SQLITE_AUDIT_TRIGGERS:
            await conn.execute(text(stmt))
        for stmt in mig._SQLITE_VOUCHER_TRIGGERS_V2:
            await conn.execute(text(stmt))

    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
    async with session_factory() as session:
        await seed_dummy_company(
            session,
            include_milestone3=True,
            include_milestone5=True,
            include_second_company=True,
        )
        yield session

    await engine.dispose()


@pytest_asyncio.fixture
async def m7b_client(m7b_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    headers = await build_test_auth_headers(m7b_session)

    async def _override_get_db() -> AsyncGenerator[AsyncSession, None]:
        yield m7b_session

    app.dependency_overrides[get_db] = _override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport, base_url="http://test", headers=headers
    ) as ac:
        yield ac
    app.dependency_overrides.clear()


async def _company_ctx(session: AsyncSession, legal_name: str) -> dict:
    comp = (
        await session.execute(select(Company).where(Company.legal_name == legal_name))
    ).scalar_one()
    fy = (
        await session.execute(select(FiscalYear).where(FiscalYear.company_id == comp.id))
    ).scalar_one()
    groups = {
        g.code: g
        for g in (
            await session.execute(
                select(AccountGroup).where(AccountGroup.company_id == comp.id)
            )
        )
        .scalars()
        .all()
    }
    ledgers = {
        l.code: l
        for l in (
            await session.execute(select(Ledger).where(Ledger.company_id == comp.id))
        )
        .scalars()
        .all()
    }
    slabs = {
        s.code: s
        for s in (
            await session.execute(
                select(GstTaxSlab).where(GstTaxSlab.company_id == comp.id)
            )
        )
        .scalars()
        .all()
    }
    return {
        "company": comp,
        "fy": fy,
        "groups": groups,
        "ledgers": ledgers,
        "slabs": slabs,
    }


@pytest.mark.asyncio
async def test_bulk_import_dry_run_commit_auto_masters_and_size_limit(
    m7b_session: AsyncSession, m7b_client: AsyncClient
) -> None:
    ctx = await _company_ctx(m7b_session, SEED_COMPANY_NAME)
    company_id = int(ctx["company"].id)
    cash_name = str(ctx["ledgers"]["1001"].name)
    headers = {"X-Company-Id": str(company_id)}

    # (1a) Invalid Mod-36 GSTIN on LEDGERS
    bad_ledgers_csv = (
        "name,group_name,party_gstin\n"
        "Bad GSTIN Party,Sundry Debtors,27AAPFU0939F1ZA\n"
    ).encode("utf-8")
    dr_bad_ldg = await m7b_client.post(
        "/api/v1/imports/dry-run",
        headers=headers,
        data={"import_target": "LEDGERS", "column_map_json": "{}", "auto_create_masters": "false"},
        files={"file": ("bad_ledgers.csv", bad_ledgers_csv, "text/csv")},
    )
    assert dr_bad_ldg.status_code == 200, dr_bad_ldg.text
    assert dr_bad_ldg.json()["error_count"] >= 1
    assert dr_bad_ldg.json()["can_commit"] is False

    cm_bad_ldg = await m7b_client.post(
        "/api/v1/imports/commit",
        headers=headers,
        data={"import_target": "LEDGERS", "column_map_json": "{}", "auto_create_masters": "false"},
        files={"file": ("bad_ledgers.csv", bad_ledgers_csv, "text/csv")},
    )
    assert cm_bad_ldg.status_code == 422

    # (1b) Unbalanced voucher group on VOUCHERS
    bad_vouchers_csv = (
        "voucher_group,voucher_date,voucher_type,ledger_name,debit_amount,credit_amount,narration\n"
        "G1,2026-11-10,PAYMENT,Cash-in-Hand,1000.00,0,Bad leg 1\n"
        "G1,2026-11-10,PAYMENT,HDFC Bank Current A/c,0,900.00,Bad leg 2\n"
    ).encode("utf-8")
    dr_bad_v = await m7b_client.post(
        "/api/v1/imports/dry-run",
        headers=headers,
        data={"import_target": "VOUCHERS", "column_map_json": "{}", "auto_create_masters": "false"},
        files={"file": ("bad_vouchers.csv", bad_vouchers_csv, "text/csv")},
    )
    assert dr_bad_v.status_code == 200
    assert dr_bad_v.json()["error_count"] >= 1
    assert dr_bad_v.json()["can_commit"] is False

    cm_bad_v = await m7b_client.post(
        "/api/v1/imports/commit",
        headers=headers,
        data={"import_target": "VOUCHERS", "column_map_json": "{}", "auto_create_masters": "false"},
        files={"file": ("bad_vouchers.csv", bad_vouchers_csv, "text/csv")},
    )
    assert cm_bad_v.status_code == 422

    # (2) Valid 10-row VOUCHERS simple 2-leg CSV referencing 2 brand-new expense ledgers
    csv_lines = [
        "voucher_date,voucher_type,debit_ledger,credit_ledger,amount,reference_no,narration"
    ]
    for i in range(1, 11):
        new_exp = "Cloud Hosting Fees M7B" if i <= 5 else "Staff Welfare Tea M7B"
        csv_lines.append(
            f"2026-11-{10 + (i % 9):02d},PAYMENT,{new_exp},{cash_name},{250 + i * 10}.00,IMP-{i:03d},Bulk expense {i}"
        )
    valid_vouchers_csv = ("\n".join(csv_lines) + "\n").encode("utf-8")

    # With auto_create_masters=False -> fails validation
    dr_no_auto = await m7b_client.post(
        "/api/v1/imports/dry-run",
        headers=headers,
        data={"import_target": "VOUCHERS", "column_map_json": "{}", "auto_create_masters": "false"},
        files={"file": ("vouchers_10.csv", valid_vouchers_csv, "text/csv")},
    )
    assert dr_no_auto.status_code == 200
    assert dr_no_auto.json()["error_count"] == 10
    assert dr_no_auto.json()["can_commit"] is False

    # With auto_create_masters=True -> 0 errors, 2 missing ledgers
    dr_auto = await m7b_client.post(
        "/api/v1/imports/dry-run",
        headers=headers,
        data={"import_target": "VOUCHERS", "column_map_json": "{}", "auto_create_masters": "true"},
        files={"file": ("vouchers_10.csv", valid_vouchers_csv, "text/csv")},
    )
    assert dr_auto.status_code == 200
    dr_data = dr_auto.json()
    assert dr_data["error_count"] == 0
    assert dr_data["can_commit"] is True
    assert len(dr_data["missing_ledgers"]) == 2

    cm_auto = await m7b_client.post(
        "/api/v1/imports/commit",
        headers=headers,
        data={"import_target": "VOUCHERS", "column_map_json": "{}", "auto_create_masters": "true"},
        files={"file": ("vouchers_10.csv", valid_vouchers_csv, "text/csv")},
    )
    assert cm_auto.status_code == 200, cm_auto.text
    cm_data = cm_auto.json()
    assert cm_data["created_count"] == 10
    assert cm_data["auto_created_ledgers_count"] == 2
    assert len(cm_data["created_ids"]) == 10

    # Trial Balance remains strictly balanced
    tb_resp = await m7b_client.get("/api/v1/reports/trial-balance", headers=headers)
    assert tb_resp.status_code == 200
    tb = tb_resp.json()
    assert Decimal(tb["difference"]) == Decimal("0.0000")
    assert tb["is_balanced"] is True

    # Audit logs: 1 BULK_IMPORT summary + 10 VOUCHER CREATE events
    bulk_logs = (
        await m7b_session.execute(
            select(AuditLog).where(
                AuditLog.company_id == company_id,
                AuditLog.entity_type == AuditEntityType.BULK_IMPORT.value,
            )
        )
    ).scalars().all()
    assert len(bulk_logs) == 1

    v_create_logs = (
        await m7b_session.execute(
            select(AuditLog).where(
                AuditLog.company_id == company_id,
                AuditLog.entity_type == AuditEntityType.VOUCHER.value,
                AuditLog.entity_id.in_(cm_data["created_ids"]),
                AuditLog.action_type == AuditActionType.CREATE.value,
            )
        )
    ).scalars().all()
    assert len(v_create_logs) == 10

    # (3) Preset CRUD & >5 MB 413 payload check
    p_create = await m7b_client.post(
        "/api/v1/imports/presets",
        headers=headers,
        json={
            "name": "Tally Payment Sheet",
            "import_target": "VOUCHERS",
            "column_map": {"voucher_date": "Date", "amount": "Amount"},
        },
    )
    assert p_create.status_code == 201, p_create.text
    pid = p_create.json()["id"]

    p_list = await m7b_client.get(
        "/api/v1/imports/presets?import_target=VOUCHERS", headers=headers
    )
    assert p_list.status_code == 200
    assert any(p["id"] == pid for p in p_list.json())

    p_del = await m7b_client.delete(f"/api/v1/imports/presets/{pid}", headers=headers)
    assert p_del.status_code == 204

    oversized = b"x" * (5 * 1024 * 1024 + 128)
    too_big = await m7b_client.post(
        "/api/v1/imports/dry-run",
        headers=headers,
        data={"import_target": "LEDGERS", "column_map_json": "{}"},
        files={"file": ("huge.csv", oversized, "text/csv")},
    )
    assert too_big.status_code == 413


@pytest.mark.asyncio
async def test_unlimited_batch_recategorize_30_vouchers_and_safety_locks(
    m7b_session: AsyncSession, m7b_client: AsyncClient
) -> None:
    ctx = await _company_ctx(m7b_session, SEED_COMPANY_NAME)
    company_id = int(ctx["company"].id)
    cash_name = str(ctx["ledgers"]["1001"].name)
    headers = {"X-Company-Id": str(company_id)}
    cash_id = ctx["ledgers"]["1001"].id
    exp_grp_id = ctx["groups"]["GRP-IEXP"].id

    l1_resp = await m7b_client.post(
        "/api/v1/ledgers",
        headers=headers,
        json={
            "group_id": exp_grp_id,
            "code": "5291",
            "name": "Office Expenses M7B",
            "opening_balance": "0.0000",
            "opening_dr_cr": "DR",
        },
    )
    assert l1_resp.status_code == 201
    office_id = l1_resp.json()["id"]

    l2_resp = await m7b_client.post(
        "/api/v1/ledgers",
        headers=headers,
        json={
            "group_id": exp_grp_id,
            "code": "5292",
            "name": "Repairs & Maintenance M7B",
            "opening_balance": "0.0000",
            "opening_dr_cr": "DR",
        },
    )
    assert l2_resp.status_code == 201
    repairs_id = l2_resp.json()["id"]

    created_vids: list[int] = []
    for idx in range(30):
        vr = await m7b_client.post(
            "/api/v1/vouchers",
            headers=headers,
            json={
                "voucher_type": "PAYMENT",
                "voucher_date": "2026-11-18",
                "narration": f"Batch expense #{idx + 1}",
                "lines": [
                    {"ledger_id": office_id, "debit_amount": "1000.0000", "credit_amount": "0.0000"},
                    {"ledger_id": cash_id, "debit_amount": "0.0000", "credit_amount": "1000.0000"},
                ],
            },
        )
        assert vr.status_code == 201, vr.text
        created_vids.append(vr.json()["id"])

    batch_resp = await m7b_client.post(
        "/api/v1/vouchers/batch-recategorize",
        headers=headers,
        json={
            "voucher_ids": created_vids,
            "from_ledger_id": office_id,
            "to_ledger_id": repairs_id,
            "edit_reason": "Reclassify annual workshop repairs",
            "skip_locked": False,
        },
    )
    assert batch_resp.status_code == 200, batch_resp.text
    b_data = batch_resp.json()
    assert b_data["updated_count"] == 30
    assert b_data["audit_events_written"] == 30

    reloaded_vouchers = list(
        (
            await m7b_session.execute(
                select(Voucher)
                .where(Voucher.id.in_(created_vids))
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    for v in reloaded_vouchers:
        assert v.version_seq >= 2

    update_logs = (
        await m7b_session.execute(
            select(AuditLog).where(
                AuditLog.company_id == ctx["company"].id,
                AuditLog.entity_type == AuditEntityType.VOUCHER.value,
                AuditLog.entity_id.in_(created_vids),
                AuditLog.action_type == AuditActionType.UPDATE.value,
            )
        )
    ).scalars().all()
    assert len(update_logs) == 30

    tb_resp = await m7b_client.get("/api/v1/reports/trial-balance", headers=headers)
    assert tb_resp.status_code == 200
    assert Decimal(tb_resp.json()["difference"]) == Decimal("0.0000")

    # BRS-reconciled voucher safety lock -> HTTP 409 BRS_RECONCILED_VOUCHER
    bank_acct = (
        await m7b_session.execute(
            select(BankAccount).where(BankAccount.company_id == ctx["company"].id)
        )
    ).scalars().first()
    assert bank_acct is not None

    bank_pay_resp = await m7b_client.post(
        "/api/v1/vouchers",
        headers=headers,
        json={
            "voucher_type": "PAYMENT",
            "voucher_date": "2026-11-22",
            "reference_no": "UTR9988776655",
            "narration": "Bank expense to be reconciled",
            "lines": [
                {"ledger_id": repairs_id, "debit_amount": "5500.0000", "credit_amount": "0.0000"},
                {"ledger_id": bank_acct.ledger_id, "debit_amount": "0.0000", "credit_amount": "5500.0000"},
            ],
        },
    )
    assert bank_pay_resp.status_code == 201
    bank_vid = bank_pay_resp.json()["id"]
    bank_line_id = next(
        ln["id"]
        for ln in bank_pay_resp.json()["lines"]
        if ln["ledger_id"] == bank_acct.ledger_id
    )

    stmt_line = BankStatementLine(
        company_id=ctx["company"].id,
        bank_account_id=bank_acct.id,
        txn_date=date(2026, 11, 22),
        narration="NEFT REPAIR",
        raw_ref_no="UTR9988776655",
        extracted_ref="UTR9988776655",
        payment_mode="NEFT",
        withdrawal=Decimal("5500.0000"),
        deposit=Decimal("0.0000"),
        allocated_amount=Decimal("0.0000"),
        status=StatementLineStatus.UNRECONCILED.value,
        row_hash="m7b_lock_test_hash_001",
    )
    m7b_session.add(stmt_line)
    await m7b_session.commit()

    match_resp = await m7b_client.post(
        "/api/v1/banking/matches",
        headers=headers,
        json={
            "statement_line_id": stmt_line.id,
            "allocations": [{"voucher_line_id": bank_line_id, "matched_amount": "5500.0000"}],
        },
    )
    assert match_resp.status_code == 201, match_resp.text

    locked_batch = await m7b_client.post(
        "/api/v1/vouchers/batch-recategorize",
        headers=headers,
        json={
            "voucher_ids": [bank_vid],
            "from_ledger_id": repairs_id,
            "to_ledger_id": office_id,
            "edit_reason": "Should be blocked by BRS",
            "skip_locked": False,
        },
    )
    assert locked_batch.status_code == 409
    assert locked_batch.json()["error_code"] == "BRS_RECONCILED_VOUCHER"


@pytest.mark.asyncio
async def test_pre_close_cleanup_radar_all_7_checks(
    m7b_session: AsyncSession, m7b_client: AsyncClient
) -> None:
    comp_resp = await m7b_client.post(
        "/api/v1/companies",
        json={
            "name": "Narmada Agro Tools Pvt. Ltd.",
            "legal_name": "Narmada Agro Tools Pvt. Ltd.",
            "gstin": _valid_gstin("23AAACN4444D1Z"),
            "state_code": "23",
            "fy_start_year": 2026,
        },
    )
    assert comp_resp.status_code == 201, comp_resp.text
    cid = comp_resp.json()["id"]
    headers = {"X-Company-Id": str(cid)}
    ctx = await _company_ctx(m7b_session, "Narmada Agro Tools Pvt. Ltd.")

    cash_id = ctx["ledgers"]["1001"].id
    pur_id = ctx["ledgers"]["5010"].id
    slab18 = ctx["slabs"]["GST-18"].id

    # Bank ledger for bank account & unreconciled bank line
    bank_resp = await m7b_client.post(
        "/api/v1/ledgers",
        headers=headers,
        json={
            "group_id": ctx["groups"]["GRP-BANK"].id,
            "code": "1010",
            "name": "SBI Current A/c",
            "opening_balance": "500000.0000",
            "opening_dr_cr": "DR",
        },
    )
    assert bank_resp.status_code == 201
    bank_ldg_id = bank_resp.json()["id"]

    # Travelling expenses ledger (outlier 4.5x)
    trav_resp = await m7b_client.post(
        "/api/v1/ledgers",
        headers=headers,
        json={
            "group_id": ctx["groups"]["GRP-IEXP"].id,
            "code": "5205",
            "name": "Travelling Expenses",
            "opening_balance": "0.0000",
            "opening_dr_cr": "DR",
        },
    )
    assert trav_resp.status_code == 201
    trav_id = trav_resp.json()["id"]

    # Regular vendor for dup bills & Rule 37
    vend_resp = await m7b_client.post(
        "/api/v1/ledgers",
        headers=headers,
        json={
            "group_id": ctx["groups"]["GRP-CRED"].id,
            "code": "2011",
            "name": "Malwa Steel Traders",
            "opening_balance": "0.0000",
            "opening_dr_cr": "CR",
            "party_gstin": _valid_gstin("23AAACM5555E1Z"),
            "party_state_code": "23",
            "party_phone": "9826011111",
        },
    )
    assert vend_resp.status_code == 201
    vend_id = vend_resp.json()["id"]

    # 6. MSME vendor (terms 30 days)
    msme_resp = await m7b_client.post(
        "/api/v1/ledgers",
        headers=headers,
        json={
            "group_id": ctx["groups"]["GRP-CRED"].id,
            "code": "2012",
            "name": "Indore Micro Precision",
            "opening_balance": "0.0000",
            "opening_dr_cr": "CR",
            "party_gstin": _valid_gstin("23AAACI6666F1Z"),
            "party_state_code": "23",
            "party_phone": "9826022222",
            "is_msme_vendor": True,
            "msme_udyam_no": "UDYAM-MP-01-0001234",
            "msme_payment_terms_days": 30,
        },
    )
    assert msme_resp.status_code == 201, msme_resp.text
    msme_id = msme_resp.json()["id"]

    # 1. Overdraw Cash by 5,000.0000 (Cr balance)
    await m7b_client.post(
        "/api/v1/vouchers",
        headers=headers,
        json={
            "voucher_type": "PAYMENT",
            "voucher_date": "2026-10-10",
            "lines": [
                {"ledger_id": trav_id, "debit_amount": "5000.0000", "credit_amount": "0.0000"},
                {"ledger_id": cash_id, "debit_amount": "0.0000", "credit_amount": "5000.0000"},
            ],
        },
    )

    # 2. Uncleared Suspense A/c (2,500.0000)
    susp_resp = await m7b_client.post(
        "/api/v1/ledgers",
        headers=headers,
        json={
            "group_id": ctx["groups"]["GRP-SUSP"].id,
            "code": "2801",
            "name": "Suspense A/c",
            "opening_balance": "0.0000",
            "opening_dr_cr": "CR",
        },
    )
    assert susp_resp.status_code == 201
    susp_id = susp_resp.json()["id"]
    await m7b_client.post(
        "/api/v1/vouchers",
        headers=headers,
        json={
            "voucher_type": "JOURNAL",
            "voucher_date": "2026-10-12",
            "lines": [
                {"ledger_id": susp_id, "debit_amount": "2500.0000", "credit_amount": "0.0000"},
                {"ledger_id": bank_ldg_id, "debit_amount": "0.0000", "credit_amount": "2500.0000"},
            ],
        },
    )

    # 4. Travelling Expenses: prior window 10,000, current window 45,000 (Note Cash overdrawn above already added 5,000 in current window; let's post cleanly)
    # Wait: test window: from_date = 2026-10-01 to_date = 2026-12-31 (window_days=91 -> prior 2026-07-01..2026-09-30)
    await m7b_client.post(
        "/api/v1/vouchers",
        headers=headers,
        json={
            "voucher_type": "PAYMENT",
            "voucher_date": "2026-08-15",
            "lines": [
                {"ledger_id": trav_id, "debit_amount": "10000.0000", "credit_amount": "0.0000"},
                {"ledger_id": bank_ldg_id, "debit_amount": "0.0000", "credit_amount": "10000.0000"},
            ],
        },
    )
    await m7b_client.post(
        "/api/v1/vouchers",
        headers=headers,
        json={
            "voucher_type": "PAYMENT",
            "voucher_date": "2026-11-15",
            "lines": [
                {"ledger_id": trav_id, "debit_amount": "40000.0000", "credit_amount": "0.0000"},
                {"ledger_id": bank_ldg_id, "debit_amount": "0.0000", "credit_amount": "40000.0000"},
            ],
        },
    )

    # 3. Duplicate vendor bills (INV-0042 vs INV/42)
    for ref in ("INV-0042", "INV/42"):
        p_dup = await m7b_client.post(
            "/api/v1/invoices",
            headers=headers,
            json={
                "invoice_type": "PURCHASE",
                "supply_type": "REGULAR",
                "invoice_date": "2026-11-05",
                "party_ledger_id": vend_id,
                "place_of_supply": "23",
                "supplier_invoice_no": ref,
                "supplier_invoice_date": "2026-11-05",
                "status": "POSTED",
                "lines": [
                    {
                        "description": "Steel Angle",
                        "uqc_code": "KGS",
                        "quantity": "10.000",
                        "unit_price": "1000.0000",
                        "tax_slab_id": slab18,
                        "purchase_ledger_id": pur_id,
                    }
                ],
            },
        )
        assert p_dup.status_code == 201, p_dup.text

    # 5. Rule 37 165-day unpaid ITC bill (as_of_date = 2026-12-31 -> 165 days prior = 2026-07-19)
    p_r37 = await m7b_client.post(
        "/api/v1/invoices",
        headers=headers,
        json={
            "invoice_type": "PURCHASE",
            "supply_type": "REGULAR",
            "invoice_date": "2026-07-19",
            "party_ledger_id": vend_id,
            "place_of_supply": "23",
            "supplier_invoice_no": "OLD-R37-01",
            "supplier_invoice_date": "2026-07-19",
            "status": "POSTED",
            "lines": [
                {
                    "description": "Old Unpaid Plate",
                    "uqc_code": "KGS",
                    "quantity": "10.000",
                    "unit_price": "2000.0000",
                    "tax_slab_id": slab18,
                    "purchase_ledger_id": pur_id,
                }
            ],
        },
    )
    assert p_r37.status_code == 201, p_r37.text

    # 6. MSME bill 38 days old as of 2026-12-31 -> 2026-11-23 (> 30d limit)
    p_msme = await m7b_client.post(
        "/api/v1/invoices",
        headers=headers,
        json={
            "invoice_type": "PURCHASE",
            "supply_type": "REGULAR",
            "invoice_date": "2026-11-23",
            "party_ledger_id": msme_id,
            "place_of_supply": "23",
            "supplier_invoice_no": "MSME-09",
            "supplier_invoice_date": "2026-11-23",
            "status": "POSTED",
            "lines": [
                {
                    "description": "Precision Bushings",
                    "uqc_code": "NOS",
                    "quantity": "10.0000",
                    "unit_price": "1500.0000",
                    "tax_slab_id": slab18,
                    "purchase_ledger_id": pur_id,
                }
            ],
        },
    )
    assert p_msme.status_code == 201, p_msme.text

    # 7. Unreconciled BankStatementLine 25 days before 2026-12-31 -> 2026-12-06
    bank_acc = BankAccount(
        company_id=cid,
        ledger_id=bank_ldg_id,
        bank_name="SBI",
        account_holder_name="Narmada Agro Tools Pvt. Ltd.",
        account_number_masked="XXXXXX1010",
    )
    m7b_session.add(bank_acc)
    await m7b_session.flush()
    m7b_session.add(
        BankStatementLine(
            company_id=cid,
            bank_account_id=bank_acc.id,
            txn_date=date(2026, 12, 6),
            narration="UNRECONCILED NEFT",
            raw_ref_no="SBIN9999",
            withdrawal=Decimal("4200.0000"),
            deposit=Decimal("0.0000"),
            allocated_amount=Decimal("0.0000"),
            status=StatementLineStatus.UNRECONCILED.value,
            row_hash="m7b_health_bank_line_001",
        )
    )
    await m7b_session.commit()

    res = await m7b_client.get(
        "/api/v1/reports/health-check?from_date=2026-10-01&to_date=2026-12-31&as_of_date=2026-12-31",
        headers=headers,
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert len(data["checks"]) == 7

    by_code = {c["code"]: c for c in data["checks"]}
    for code in (
        "NEGATIVE_CASH_OR_BANK",
        "UNCLEARED_SUSPENSE",
        "DUPLICATE_VENDOR_BILLS",
        "EXPENSE_OUTLIER_3X",
        "RULE_37_180_DAY_CLIFF",
        "MSME_43BH_45_DAY_CLIFF",
        "UNRECONCILED_BANK_ITEMS",
    ):
        assert by_code[code]["status"] == "FLAGGED", f"{code} should be FLAGGED"
        assert by_code[code]["count"] >= 1
        assert Decimal(by_code[code]["impact_amount"]) > Decimal("0")
        assert len(by_code[code]["drilldown_records"]) >= 1

    assert by_code["MSME_43BH_45_DAY_CLIFF"]["severity"] == "CRITICAL"
    assert by_code["MSME_43BH_45_DAY_CLIFF"]["drilldown_records"][0]["msme_udyam_no"] == "UDYAM-MP-01-0001234"
    assert by_code["NEGATIVE_CASH_OR_BANK"]["impact_amount"] == "5000.0000"
    assert by_code["UNCLEARED_SUSPENSE"]["impact_amount"] == "2500.0000"


@pytest.mark.asyncio
async def test_vendor_itc_reliability_grades(
    m7b_session: AsyncSession, m7b_client: AsyncClient
) -> None:
    comp_resp = await m7b_client.post(
        "/api/v1/companies",
        json={
            "name": "Kaveri Bearings Ltd.",
            "legal_name": "Kaveri Bearings Ltd.",
            "gstin": _valid_gstin("27AAACK7777G1Z"),
            "state_code": "27",
            "fy_start_year": 2026,
        },
    )
    assert comp_resp.status_code == 201
    cid = comp_resp.json()["id"]
    headers = {"X-Company-Id": str(cid)}
    ctx = await _company_ctx(m7b_session, "Kaveri Bearings Ltd.")
    pur_id = ctx["ledgers"]["5010"].id
    slab18 = ctx["slabs"]["GST-18"].id

    alpha_gstin = _valid_gstin("27AAACA8888H1Z")
    beta_gstin = _valid_gstin("27AAACB9999J1Z")

    v_alpha = (
        await m7b_client.post(
            "/api/v1/ledgers",
            headers=headers,
            json={
                "group_id": ctx["groups"]["GRP-CRED"].id,
                "code": "2051",
                "name": "Vendor Alpha Steel",
                "opening_balance": "0.0000",
                "opening_dr_cr": "CR",
                "party_gstin": alpha_gstin,
                "party_state_code": "27",
                "party_phone": "9876543210",
            },
        )
    ).json()["id"]

    v_beta = (
        await m7b_client.post(
            "/api/v1/ledgers",
            headers=headers,
            json={
                "group_id": ctx["groups"]["GRP-CRED"].id,
                "code": "2052",
                "name": "Vendor Beta Plastics",
                "opening_balance": "0.0000",
                "opening_dr_cr": "CR",
                "party_gstin": beta_gstin,
                "party_state_code": "27",
                "party_phone": "9123456789",
            },
        )
    ).json()["id"]

    # Alpha: 2 matched purchase bills (10,000 + 1,800 GST each)
    for n in ("ALPHA-01", "ALPHA-02"):
        inv_r = await m7b_client.post(
            "/api/v1/invoices",
            headers=headers,
            json={
                "invoice_type": "PURCHASE",
                "supply_type": "REGULAR",
                "invoice_date": "2026-11-10",
                "party_ledger_id": v_alpha,
                "place_of_supply": "27",
                "supplier_invoice_no": n,
                "supplier_invoice_date": "2026-11-10",
                "status": "POSTED",
                "lines": [
                    {
                        "description": "Steel Rod",
                        "uqc_code": "NOS",
                        "quantity": "10.0000",
                        "unit_price": "1000.0000",
                        "tax_slab_id": slab18,
                        "purchase_ledger_id": pur_id,
                    }
                ],
            },
        )
        assert inv_r.status_code == 201
        inv_id = inv_r.json()["id"]
        m7b_session.add(
            Gstr2bRecord(
                company_id=cid,
                return_period="112026",
                doc_category=Gstr2bDocCategory.B2B.value,
                supplier_gstin=alpha_gstin,
                supplier_name="Vendor Alpha Steel",
                invoice_no=n,
                invoice_date=date(2026, 11, 10),
                place_of_supply="27",
                taxable_value=Decimal("10000.0000"),
                cgst_amount=Decimal("900.0000"),
                sgst_amount=Decimal("900.0000"),
                invoice_value=Decimal("11800.0000"),
                ims_action=ImsAction.A.value,
                matched_invoice_id=inv_id,
                recon_status=Gstr2bReconStatus.EXACT_MATCH.value,
            )
        )

    # Beta: 2 purchase bills absent from GSTR-2B (20,000 + 3,600 GST each = 7,200 GST)
    for n in ("BETA-01", "BETA-02"):
        inv_b = await m7b_client.post(
            "/api/v1/invoices",
            headers=headers,
            json={
                "invoice_type": "PURCHASE",
                "supply_type": "REGULAR",
                "invoice_date": "2026-11-12",
                "party_ledger_id": v_beta,
                "place_of_supply": "27",
                "supplier_invoice_no": n,
                "supplier_invoice_date": "2026-11-12",
                "status": "POSTED",
                "lines": [
                    {
                        "description": "Polymer Housing",
                        "uqc_code": "NOS",
                        "quantity": "20.0000",
                        "unit_price": "1000.0000",
                        "tax_slab_id": slab18,
                        "purchase_ledger_id": pur_id,
                    }
                ],
            },
        )
        assert inv_b.status_code == 201

    await m7b_session.commit()

    grades_resp = await m7b_client.get("/api/v1/tax/india/vendor-grades", headers=headers)
    assert grades_resp.status_code == 200, grades_resp.text
    g_data = grades_resp.json()
    by_name = {v["vendor_name"]: v for v in g_data["vendors"]}

    alpha = by_name["Vendor Alpha Steel"]
    assert alpha["grade"] == "A"
    assert alpha["match_rate"] == "100.0000"
    assert alpha["gst_at_risk"] == "0.0000"

    beta = by_name["Vendor Beta Plastics"]
    assert beta["grade"] == "HOLD_RISK"
    assert beta["missing_in_2b_count"] == 2
    assert beta["gst_at_risk"] == "7200.0000"
    assert len(beta["missing_invoices"]) == 2
    assert beta["party_phone"] == "9123456789"


@pytest.mark.asyncio
async def test_visual_invoice_template_validation_and_tenant_isolation(
    m7b_session: AsyncSession, m7b_client: AsyncClient
) -> None:
    ctx_a = await _company_ctx(m7b_session, SEED_COMPANY_NAME)
    ctx_b = await _company_ctx(m7b_session, SECOND_COMPANY_NAME)
    headers_a = {"X-Company-Id": str(ctx_a["company"].id)}
    headers_b = {"X-Company-Id": str(ctx_b["company"].id)}

    # Minimal 1x1 PNG encoded in base64
    tiny_png_b64 = base64.b64encode(
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
    ).decode("ascii")
    tiny_logo = f"data:image/png;base64,{tiny_png_b64}"

    put_ok = await m7b_client.put(
        "/api/v1/companies/current/invoice-template",
        headers=headers_a,
        json={
            "layout": "CLEAN_MODERN",
            "header_style": "SUBTLE_SLATE",
            "upi_vpa": "bharathardware@upi",
            "upi_payee_name": "Bharat Hardware",
            "logo_data_url": tiny_logo,
            "show_upi_qr": True,
        },
    )
    assert put_ok.status_code == 200, put_ok.text

    get_a = await m7b_client.get(
        "/api/v1/companies/current/invoice-template", headers=headers_a
    )
    assert get_a.status_code == 200
    assert get_a.json()["layout"] == "CLEAN_MODERN"
    assert get_a.json()["upi_vpa"] == "bharathardware@upi"
    assert get_a.json()["show_upi_qr"] is True

    # Tenant isolation: Company B remains default CLASSIC_GST with upi_vpa is None
    get_b = await m7b_client.get(
        "/api/v1/companies/current/invoice-template", headers=headers_b
    )
    assert get_b.status_code == 200
    assert get_b.json()["layout"] == "CLASSIC_GST"
    assert get_b.json()["upi_vpa"] is None

    # Invalid UPI VPA -> 422
    bad_vpa = await m7b_client.put(
        "/api/v1/companies/current/invoice-template",
        headers=headers_a,
        json={"upi_vpa": "not-a-valid-vpa"},
    )
    assert bad_vpa.status_code == 422

    # Oversized PNG (>150 KB decoded) -> 422
    huge_b64 = base64.b64encode(b"A" * 160_000).decode("ascii")
    bad_size = await m7b_client.put(
        "/api/v1/companies/current/invoice-template",
        headers=headers_a,
        json={"logo_data_url": f"data:image/png;base64,{huge_b64}"},
    )
    assert bad_size.status_code == 422

    # Non-image MIME -> 422
    bad_mime = await m7b_client.put(
        "/api/v1/companies/current/invoice-template",
        headers=headers_a,
        json={"logo_data_url": "data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg=="},
    )
    assert bad_mime.status_code == 422

    # Verify Company audit log recorded update
    comp_logs = (
        await m7b_session.execute(
            select(AuditLog).where(
                AuditLog.company_id == ctx_a["company"].id,
                AuditLog.entity_type == AuditEntityType.COMPANY.value,
                AuditLog.action_type == AuditActionType.UPDATE.value,
            )
        )
    ).scalars().all()
    assert len(comp_logs) >= 1
