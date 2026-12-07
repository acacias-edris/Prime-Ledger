from __future__ import annotations

import importlib.util
from collections.abc import AsyncGenerator
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.database import Base, build_async_engine, get_db
from app.main import app
from app.models.audit import AuditActionType, AuditEntityType, AuditLog
from app.models.automation import OcrDocument
from app.models.ledger import Voucher
from app.models.tax_compliance import TdsSection
from app.seed.dummy_company import seed_dummy_company
from tests.conftest import build_test_auth_headers


def _load_migration(filename: str):
    mig_path = (
        Path(__file__).resolve().parents[1] / "alembic" / "versions" / filename
    )
    spec = importlib.util.spec_from_file_location(f"mig_{filename}", mig_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest_asyncio.fixture
async def hardened_session(tmp_path: Path) -> AsyncGenerator[AsyncSession, None]:
    """Isolated SQLite WAL DB with MCA Rule 3(1) + V2 voucher triggers and M3/M5 masters."""
    db_file = tmp_path / "test_m6_hardening.db"
    engine = build_async_engine(f"sqlite+aiosqlite:///{db_file}", echo=False)
    mig = _load_migration("3b8f180605bb_mca_audit_logs_and_version_seq.py")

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
            session, include_milestone3=True, include_milestone5=True
        )
        yield session

    await engine.dispose()


@pytest_asyncio.fixture
async def hardened_client(
    hardened_session: AsyncSession,
) -> AsyncGenerator[AsyncClient, None]:
    headers = await build_test_auth_headers(hardened_session)

    async def _override_get_db() -> AsyncGenerator[AsyncSession, None]:
        yield hardened_session

    app.dependency_overrides[get_db] = _override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport, base_url="http://test", headers=headers
    ) as ac:
        yield ac
    app.dependency_overrides.clear()


async def _masters(client: AsyncClient) -> dict:
    ledgers_list = (await client.get("/api/v1/ledgers")).json()
    return {
        "by_name": {lg["name"]: lg for lg in ledgers_list},
        "slabs": {s["code"]: s for s in (await client.get("/api/v1/tax/india/slabs")).json()},
        "units": {u["symbol"]: u for u in (await client.get("/api/v1/inventory/units")).json()},
        "godowns": {g["code"]: g for g in (await client.get("/api/v1/inventory/godowns")).json()},
        "hsn": {h["code"]: h for h in (await client.get("/api/v1/tax/india/hsn-sac")).json()},
    }


async def _new_fifo_item(client: AsyncClient, masters: dict, sku: str) -> dict:
    resp = await client.post(
        "/api/v1/inventory/items",
        json={
            "sku": sku,
            "name": f"Hardening Test Item {sku}",
            "item_type": "GOODS",
            "valuation_method": "FIFO",
            "unit_id": masters["units"]["Nos"]["id"],
            "hsn_sac_id": masters["hsn"]["8544"]["id"],
            "default_tax_slab_id": masters["slabs"]["GST-18"]["id"],
            "standard_selling_price": "1000.0000",
            "standard_purchase_cost": "700.0000",
            "reorder_level": "2.0000",
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


@pytest.mark.asyncio
async def test_edit_and_cancel_invoice_write_voucher_level_audit_rows(
    hardened_client: AsyncClient,
    hardened_session: AsyncSession,
) -> None:
    """Creating, editing, and cancelling a posted Sales Invoice records VOUCHER CREATE/UPDATE/CANCEL audit rows and diffs."""
    # Verify Section 194Q no-PAN proviso rate = 5.0000 while 194C stays 20.0000
    secs = {
        s.section_code: s
        for s in (await hardened_session.execute(select(TdsSection))).scalars().all()
    }
    assert secs["194Q"].rate_no_pan == Decimal("5.0000")
    assert secs["194C"].rate_no_pan == Decimal("20.0000")

    m = await _masters(hardened_client)
    item = await _new_fifo_item(hardened_client, m, "HRD-FIFO-01")
    wh_id = m["godowns"]["MAIN-WH"]["id"]

    # Record initial voucher ids (pre-existing synthetic seed does not retroactively backfill)
    existing_voucher_ids = set(
        (await hardened_session.execute(select(Voucher.id))).scalars().all()
    )

    pur_res = await hardened_client.post(
        "/api/v1/invoices",
        json={
            "status": "POSTED",
            "invoice_type": "PURCHASE",
            "invoice_date": "2026-11-02",
            "party_ledger_id": m["by_name"]["Sharda Metals & Cables"]["id"],
            "place_of_supply": "09",
            "lines": [
                {
                    "item_id": item["id"],
                    "godown_id": wh_id,
                    "quantity": "15.0000",
                    "unit_price": "700.0000",
                }
            ],
        },
    )
    assert pur_res.status_code == 201, pur_res.text

    # 1. Create POSTED Sales Invoice -> VOUCHER CREATE row must exist
    sale_res = await hardened_client.post(
        "/api/v1/invoices",
        json={
            "status": "POSTED",
            "invoice_type": "SALES",
            "invoice_date": "2026-11-05",
            "party_ledger_id": m["by_name"]["Apex Electricals Noida"]["id"],
            "place_of_supply": "09",
            "enable_round_off": True,
            "narration": "Initial dispatch of 3 units",
            "lines": [
                {
                    "item_id": item["id"],
                    "godown_id": wh_id,
                    "quantity": "3.0000",
                    "unit_price": "1000.0000",
                }
            ],
        },
    )
    assert sale_res.status_code == 201, sale_res.text
    sale_v1 = sale_res.json()
    voucher_id = sale_v1["voucher_id"]
    assert voucher_id is not None

    create_voucher_logs = list(
        (
            await hardened_session.execute(
                select(AuditLog)
                .where(
                    AuditLog.entity_type == AuditEntityType.VOUCHER.value,
                    AuditLog.entity_id == voucher_id,
                )
                .order_by(AuditLog.version_seq.asc())
            )
        )
        .scalars()
        .all()
    )
    assert len(create_voucher_logs) == 1
    assert create_voucher_logs[0].action_type == AuditActionType.CREATE.value
    assert create_voucher_logs[0].version_seq == 1

    # 2. Edit POSTED Sales Invoice qty 3 -> 5 -> VOUCHER UPDATE row must match version_seq & capture GL diffs
    edit_res = await hardened_client.put(
        f"/api/v1/invoices/{sale_v1['id']}",
        json={
            "expected_version_seq": 1,
            "edit_reason": "Customer revised dispatch order from 3 to 5",
            "invoice_type": "SALES",
            "supply_type": "REGULAR",
            "invoice_date": "2026-11-05",
            "party_ledger_id": m["by_name"]["Apex Electricals Noida"]["id"],
            "place_of_supply": "09",
            "enable_round_off": True,
            "narration": "Amended dispatch of 5 units",
            "lines": [
                {
                    "item_id": item["id"],
                    "godown_id": wh_id,
                    "description": "Amended Copper Item",
                    "uqc_code": "NOS",
                    "quantity": "5.0000",
                    "unit_price": "1000.0000",
                }
            ],
        },
    )
    assert edit_res.status_code == 200, edit_res.text

    voucher_after_edit = (
        await hardened_client.get(f"/api/v1/vouchers/{voucher_id}")
    ).json()
    assert voucher_after_edit["version_seq"] == 2

    update_voucher_logs = list(
        (
            await hardened_session.execute(
                select(AuditLog)
                .where(
                    AuditLog.entity_type == AuditEntityType.VOUCHER.value,
                    AuditLog.entity_id == voucher_id,
                )
                .order_by(AuditLog.version_seq.asc())
            )
        )
        .scalars()
        .all()
    )
    assert [r.action_type for r in update_voucher_logs] == ["CREATE", "UPDATE"]
    assert update_voucher_logs[1].version_seq == voucher_after_edit["version_seq"]
    assert update_voucher_logs[1].before_json != update_voucher_logs[1].after_json
    assert "debit_amount" in update_voucher_logs[1].field_diffs_json

    # 3. F9 check: Whitespace-only or too-short cancellation reason returns 422
    bad_cancel = await hardened_client.post(
        f"/api/v1/invoices/{sale_v1['id']}/cancel",
        json={"reason": "   "},
    )
    assert bad_cancel.status_code == 422
    short_cancel = await hardened_client.post(
        f"/api/v1/invoices/{sale_v1['id']}/cancel",
        json={"reason": "x"},
    )
    assert short_cancel.status_code == 422

    # 4. Cancel Sales Invoice with valid reason -> VOUCHER CANCEL row must be written
    cancel_res = await hardened_client.post(
        f"/api/v1/invoices/{sale_v1['id']}/cancel",
        json={"reason": "Order withdrawn by buyer"},
    )
    assert cancel_res.status_code == 200, cancel_res.text

    voucher_after_cancel = (
        await hardened_client.get(f"/api/v1/vouchers/{voucher_id}")
    ).json()
    assert voucher_after_cancel["status"] == "CANCELLED"

    all_voucher_logs = list(
        (
            await hardened_session.execute(
                select(AuditLog)
                .where(
                    AuditLog.entity_type == AuditEntityType.VOUCHER.value,
                    AuditLog.entity_id == voucher_id,
                )
                .order_by(AuditLog.version_seq.asc())
            )
        )
        .scalars()
        .all()
    )
    assert [r.action_type for r in all_voucher_logs] == ["CREATE", "UPDATE", "CANCEL"]
    assert all_voucher_logs[-1].version_seq == voucher_after_cancel["version_seq"]

    # Combined entity edit log endpoint serves both INVOICE and VOUCHER history cleanly
    combined_log = (
        await hardened_client.get(f"/api/v1/audit-logs/VOUCHER/{voucher_id}")
    )
    assert combined_log.status_code == 200
    assert len(combined_log.json()) == 6  # 3 VOUCHER + 3 INVOICE

    # Zero newly created vouchers lack VOUCHER audit rows
    new_vouchers = list(
        (
            await hardened_session.execute(
                select(Voucher).where(Voucher.id.not_in(existing_voucher_ids))
            )
        )
        .scalars()
        .all()
    )
    assert len(new_vouchers) >= 2
    for nv in new_vouchers:
        v_audits = (
            await hardened_session.execute(
                select(AuditLog.id).where(
                    AuditLog.entity_type == AuditEntityType.VOUCHER.value,
                    AuditLog.entity_id == nv.id,
                )
            )
        ).scalars().all()
        assert len(v_audits) >= 1

    # Hash chain remains strictly valid
    verify = (await hardened_client.get("/api/v1/audit-logs/verify-chain")).json()
    assert verify["valid"] is True


@pytest.mark.asyncio
async def test_carry_forward_locks_source_fy_against_post_cf_edit_and_cancel(
    hardened_client: AsyncClient,
) -> None:
    """Running carry_forward locks source FY so post-CF edit_invoice and cancel_invoice fail with HTTP 422."""
    ctx = (await hardened_client.get("/api/v1/company")).json()
    fy1_id = ctx["active_fiscal_year"]["id"]

    m = await _masters(hardened_client)
    inv_res = await hardened_client.post(
        "/api/v1/invoices",
        json={
            "status": "POSTED",
            "invoice_type": "SALES",
            "invoice_date": "2026-12-01",
            "party_ledger_id": m["by_name"]["Apex Electricals Noida"]["id"],
            "place_of_supply": "09",
            "narration": "FY1 Service Invoice before carry-forward",
            "lines": [
                {
                    "account_ledger_id": m["by_name"]["Sales — Electrical Hardware"]["id"],
                    "description": "Engineering Consultancy",
                    "hsn_sac_code": "998314",
                    "uqc_code": "NA",
                    "quantity": "1.0000",
                    "unit_price": "10000.0000",
                    "tax_slab_id": m["slabs"]["GST-18"]["id"],
                }
            ],
        },
    )
    assert inv_res.status_code == 201, inv_res.text
    inv = inv_res.json()

    fy2_res = await hardened_client.post("/api/v1/fiscal-years", json={"fy_start_year": 2027})
    assert fy2_res.status_code == 201
    fy2 = fy2_res.json()

    cf_res = await hardened_client.post(
        f"/api/v1/fiscal-years/{fy1_id}/carry-forward",
        json={"target_fiscal_year_id": fy2["id"]},
    )
    assert cf_res.status_code == 200, cf_res.text

    # Source FY1 must now be locked
    fys = (await hardened_client.get("/api/v1/fiscal-years")).json()
    fy1_after = next(f for f in fys if f["id"] == fy1_id)
    assert fy1_after["is_locked"] is True
    assert fy1_after["lock_date"] == "2027-03-31"

    # Both edit_invoice and cancel_invoice against FY1 must be blocked with HTTP 422
    edit_blocked = await hardened_client.put(
        f"/api/v1/invoices/{inv['id']}",
        json={
            "expected_version_seq": inv["version_seq"],
            "edit_reason": "Post carry-forward tamper attempt",
            "invoice_type": "SALES",
            "supply_type": "REGULAR",
            "invoice_date": "2026-12-01",
            "party_ledger_id": m["by_name"]["Apex Electricals Noida"]["id"],
            "place_of_supply": "09",
            "narration": "Blocked edit",
            "lines": [
                {
                    "account_ledger_id": m["by_name"]["Sales — Electrical Hardware"]["id"],
                    "description": "Engineering Consultancy",
                    "hsn_sac_code": "998314",
                    "uqc_code": "NA",
                    "quantity": "2.0000",
                    "unit_price": "10000.0000",
                    "tax_slab_id": m["slabs"]["GST-18"]["id"],
                }
            ],
        },
    )
    assert edit_blocked.status_code == 422, edit_blocked.text

    cancel_blocked = await hardened_client.post(
        f"/api/v1/invoices/{inv['id']}/cancel",
        json={"reason": "Post carry-forward cancel attempt"},
    )
    assert cancel_blocked.status_code == 422, cancel_blocked.text


@pytest.mark.asyncio
async def test_carry_forward_rejects_different_target_fy_after_first_run(
    client: AsyncClient,
) -> None:
    """Carry-forward to FY2 is idempotent across repeats, whereas targeting a different FY3 raises HTTP 422."""
    ctx = (await client.get("/api/v1/company")).json()
    fy1_id = ctx["active_fiscal_year"]["id"]

    fy2 = (await client.post("/api/v1/fiscal-years", json={"fy_start_year": 2027})).json()
    fy3 = (await client.post("/api/v1/fiscal-years", json={"fy_start_year": 2028})).json()

    run1 = await client.post(
        f"/api/v1/fiscal-years/{fy1_id}/carry-forward",
        json={"target_fiscal_year_id": fy2["id"]},
    )
    assert run1.status_code == 200, run1.text

    # Repeat against the SAME target FY2 is idempotent
    run2 = await client.post(
        f"/api/v1/fiscal-years/{fy1_id}/carry-forward",
        json={"target_fiscal_year_id": fy2["id"]},
    )
    assert run2.status_code == 200
    assert run2.json()["opening_voucher_id"] == run1.json()["opening_voucher_id"]

    # Attempting to carry FY1 forward into a DIFFERENT FY3 must fail with 422
    run_diff = await client.post(
        f"/api/v1/fiscal-years/{fy1_id}/carry-forward",
        json={"target_fiscal_year_id": fy3["id"]},
    )
    assert run_diff.status_code == 422, run_diff.text
    assert "already carried forward" in run_diff.text.lower()


@pytest.mark.asyncio
async def test_ocr_upload_sanitizes_windows_backslash_filename(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Uploading '..\\..\\evil\\vendor_bill.pdf' strips backslashes/traversal segments cleanly on Linux."""
    monkeypatch.setattr(get_settings(), "uploads_dir", str(tmp_path))
    ctx = (await client.get("/api/v1/company")).json()
    company_id = ctx["id"]

    pdf_bytes = b"%PDF-1.4\n%Synthetic GST Invoice\n"
    res = await client.post(
        "/api/v1/automation/ocr/upload",
        files={
            "file": (
                "..\\..\\evil\\vendor_bill.pdf",
                pdf_bytes,
                "application/pdf",
            )
        },
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["file_name"] == "vendor_bill.pdf"
    assert ".." not in body["file_name"]
    assert "\\" not in body["file_name"]
    assert "/" not in body["file_name"]

    doc_row = (
        await db_session.execute(
            select(OcrDocument).where(OcrDocument.id == body["id"])
        )
    ).scalar_one()
    stored_path = Path(doc_row.storage_path).resolve()
    tenant_dir = (tmp_path / f"company_{company_id}").resolve()
    assert stored_path.is_relative_to(tenant_dir)
    assert stored_path.name.endswith("_vendor_bill.pdf")


def test_postgres_trigger_migration_sql_compiles(monkeypatch: pytest.MonkeyPatch) -> None:
    """PostgreSQL parity migration no-ops on SQLite and emits all 11 balanced PL/pgSQL triggers on Postgres."""
    mig = _load_migration("ad9968f8ecc5_m6_audit_triggers_postgres.py")

    executed_sqlite: list[str] = []
    sqlite_op = SimpleNamespace(
        get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="sqlite")),
        execute=lambda sql: executed_sqlite.append(str(sql)),
    )
    monkeypatch.setattr(mig, "op", sqlite_op)
    mig.upgrade()
    mig.downgrade()
    assert executed_sqlite == []

    executed_pg_up: list[str] = []
    executed_pg_down: list[str] = []
    pg_op_up = SimpleNamespace(
        get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="postgresql")),
        execute=lambda sql: executed_pg_up.append(str(sql)),
    )
    monkeypatch.setattr(mig, "op", pg_op_up)
    mig.upgrade()

    pg_op_down = SimpleNamespace(
        get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="postgresql")),
        execute=lambda sql: executed_pg_down.append(str(sql)),
    )
    monkeypatch.setattr(mig, "op", pg_op_down)
    mig.downgrade()

    full_up = "\n".join(executed_pg_up)
    full_down = "\n".join(executed_pg_down)

    expected_triggers = (
        "trg_audit_logs_no_update",
        "trg_audit_logs_no_delete",
        "trg_vouchers_no_direct_posted",
        "trg_vouchers_post_balanced",
        "trg_vouchers_no_unpost",
        "trg_vouchers_no_delete_posted",
        "trg_vouchers_cancelled_immutable",
        "trg_vouchers_posted_header_immutable",
        "trg_voucher_lines_immutable_insert",
        "trg_voucher_lines_immutable_update",
        "trg_voucher_lines_immutable_delete",
    )
    for trg in expected_triggers:
        assert trg in full_up
        assert f"DROP TRIGGER IF EXISTS {trg}" in full_down

    for stmt in executed_pg_up:
        # Balanced $$ dollar-quoting and PL/pgSQL block structure
        assert stmt.count("$$") % 2 == 0
    assert "DROP FUNCTION IF EXISTS" in full_down
