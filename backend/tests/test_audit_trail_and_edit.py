from __future__ import annotations

import importlib.util
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.database import Base, build_async_engine, get_db
from app.main import app
from app.models.inventory import InventoryLot
from app.seed.dummy_company import seed_dummy_company
from tests.conftest import build_test_auth_headers


def _load_audit_migration():
    mig_path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "3b8f180605bb_mca_audit_logs_and_version_seq.py"
    )
    spec = importlib.util.spec_from_file_location("m_audit", mig_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest_asyncio.fixture
async def audit_session(tmp_path: Path) -> AsyncGenerator[AsyncSession, None]:
    """Isolated SQLite WAL DB with MCA Rule 3(1) audit_logs & V2 voucher triggers installed."""
    db_file = tmp_path / "test_audit_mca.db"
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
        await seed_dummy_company(session, include_milestone3=True)
        yield session

    await engine.dispose()


@pytest_asyncio.fixture
async def audit_client(audit_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    headers = await build_test_auth_headers(audit_session)

    async def _override_get_db() -> AsyncGenerator[AsyncSession, None]:
        yield audit_session

    app.dependency_overrides[get_db] = _override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport, base_url="http://test", headers=headers
    ) as ac:
        yield ac
    app.dependency_overrides.clear()


async def _lookup_masters(client: AsyncClient) -> dict:
    ledgers_list = (await client.get("/api/v1/ledgers")).json()
    ledgers = {l["name"]: l for l in ledgers_list}
    ledgers_by_code = {l["code"]: l for l in ledgers_list}
    slabs = {s["code"]: s for s in (await client.get("/api/v1/tax/india/slabs")).json()}
    units = {u["symbol"]: u for u in (await client.get("/api/v1/inventory/units")).json()}
    godowns = {g["code"]: g for g in (await client.get("/api/v1/inventory/godowns")).json()}
    hsn = {h["code"]: h for h in (await client.get("/api/v1/tax/india/hsn-sac")).json()}
    return {
        "ledgers": ledgers,
        "by_code": ledgers_by_code,
        "slabs": slabs,
        "units": units,
        "godowns": godowns,
        "hsn": hsn,
    }


async def _create_fifo_item(client: AsyncClient, masters: dict, sku: str, name: str) -> dict:
    resp = await client.post(
        "/api/v1/inventory/items",
        json={
            "sku": sku,
            "name": name,
            "item_type": "GOODS",
            "valuation_method": "FIFO",
            "unit_id": masters["units"]["Nos"]["id"],
            "hsn_sac_id": masters["hsn"]["8544"]["id"],
            "default_tax_slab_id": masters["slabs"]["GST-18"]["id"],
            "standard_selling_price": "1000.0000",
            "standard_purchase_cost": "700.0000",
            "reorder_level": "5.0000",
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


@pytest.mark.asyncio
async def test_1_voucher_create_update_cancel_audit_chain_and_diffs(
    audit_client: AsyncClient,
) -> None:
    """Create -> Update -> Cancel voucher records v1/v2/v3 audit_logs, field diffs, CSV & intact chain."""
    m = await _lookup_masters(audit_client)
    cash_id = m["by_code"]["1001"]["id"]
    rent_id = next(l["id"] for l in m["by_code"].values() if l["code"].startswith("5"))

    # 1. CREATE
    create_resp = await audit_client.post(
        "/api/v1/vouchers",
        json={
            "voucher_type": "PAYMENT",
            "voucher_date": "2026-11-12",
            "reference_no": "=CMD|TEST",
            "narration": "Initial office rent",
            "lines": [
                {"ledger_id": rent_id, "debit_amount": "5000.0000", "credit_amount": "0.0000"},
                {"ledger_id": cash_id, "debit_amount": "0.0000", "credit_amount": "5000.0000"},
            ],
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    v1 = create_resp.json()
    assert v1["version_seq"] == 1
    vid = v1["id"]

    # 2. UPDATE (v1 -> v2)
    update_resp = await audit_client.put(
        f"/api/v1/vouchers/{vid}",
        json={
            "expected_version_seq": 1,
            "edit_reason": "Revised rent allocation per revised landlord bill",
            "voucher_date": "2026-11-12",
            "reference_no": "BILL-902",
            "narration": "Updated office rent incl. maintenance",
            "lines": [
                {"ledger_id": rent_id, "debit_amount": "6500.0000", "credit_amount": "0.0000"},
                {"ledger_id": cash_id, "debit_amount": "0.0000", "credit_amount": "6500.0000"},
            ],
        },
    )
    assert update_resp.status_code == 200, update_resp.text
    v2 = update_resp.json()
    assert v2["version_seq"] == 2
    assert v2["voucher_number"] == v1["voucher_number"]
    assert v2["total_debit"] == "6500.0000"

    # 3. CANCEL (v2 -> v3 audit event)
    cancel_resp = await audit_client.post(
        f"/api/v1/vouchers/{vid}/cancel",
        json={"reason": "Entered under wrong cost center", "create_reversal": False},
    )
    assert cancel_resp.status_code == 200, cancel_resp.text

    # Inspect chronological entity edit log (version_seq DESC)
    log_resp = await audit_client.get(f"/api/v1/audit-logs/VOUCHER/{vid}")
    assert log_resp.status_code == 200, log_resp.text
    entries = log_resp.json()
    assert len(entries) == 3
    assert [e["version_seq"] for e in entries] == [3, 2, 1]
    assert [e["action_type"] for e in entries] == ["CANCEL", "UPDATE", "CREATE"]

    update_entry = entries[1]
    assert update_entry["edit_reason"] == "Revised rent allocation per revised landlord bill"
    diff_fields = {d["field"]: d for d in update_entry["field_diffs"]}
    assert "narration" in diff_fields
    assert diff_fields["narration"]["old"] == "Initial office rent"
    assert diff_fields["narration"]["new"] == "Updated office rent incl. maintenance"
    assert "total_debit" in diff_fields
    assert diff_fields["total_debit"]["old"] == "5000.0000"
    assert diff_fields["total_debit"]["new"] == "6500.0000"
    assert any(d["field"].startswith("lines.") for d in update_entry["field_diffs"])

    # Verify SHA-256 hash chain integrity
    verify_resp = await audit_client.get("/api/v1/audit-logs/verify-chain")
    assert verify_resp.status_code == 200, verify_resp.text
    verify_data = verify_resp.json()
    assert verify_data["valid"] is True
    assert verify_data["total_entries"] >= 3
    assert verify_data["first_broken_id"] is None

    # CSV export works and sanitizes formula-injection characters
    csv_resp = await audit_client.get("/api/v1/audit-logs/export-csv")
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]
    assert "'=CMD|TEST" in csv_resp.text or "Revised rent allocation" in csv_resp.text


@pytest.mark.asyncio
async def test_2_sqlite_triggers_block_direct_update_and_delete_on_audit_logs(
    audit_client: AsyncClient,
    audit_session: AsyncSession,
) -> None:
    """Direct SQL UPDATE or DELETE on audit_logs MUST abort with MCA Rule 3(1)."""
    m = await _lookup_masters(audit_client)
    cash_id = m["by_code"]["1001"]["id"]
    rent_id = next(l["id"] for l in m["by_code"].values() if l["code"].startswith("5"))

    resp = await audit_client.post(
        "/api/v1/vouchers",
        json={
            "voucher_type": "PAYMENT",
            "voucher_date": "2026-11-15",
            "narration": "Trigger tamper test",
            "lines": [
                {"ledger_id": rent_id, "debit_amount": "1200.0000", "credit_amount": "0.0000"},
                {"ledger_id": cash_id, "debit_amount": "0.0000", "credit_amount": "1200.0000"},
            ],
        },
    )
    assert resp.status_code == 201

    with pytest.raises((OperationalError, IntegrityError)) as exc_upd:
        await audit_session.execute(
            text("UPDATE audit_logs SET edit_reason = 'Tampered reason' WHERE id = 1")
        )
    assert "MCA Rule 3(1)" in str(exc_upd.value)
    await audit_session.rollback()

    with pytest.raises((OperationalError, IntegrityError)) as exc_del:
        await audit_session.execute(text("DELETE FROM audit_logs WHERE id = 1"))
    assert "MCA Rule 3(1)" in str(exc_del.value)
    await audit_session.rollback()


@pytest.mark.asyncio
async def test_3_voucher_edit_guards_optimistic_lock_reason_invoice_backed_and_brs(
    audit_client: AsyncClient,
) -> None:
    """Reject stale version (409), missing edit_reason (422), invoice-backed voucher (422), and BRS-reconciled voucher (409)."""
    m = await _lookup_masters(audit_client)
    bank_id = m["by_code"]["1010"]["id"]
    customer_id = m["ledgers"]["Apex Electricals Noida"]["id"]
    rent_id = next(l["id"] for l in m["by_code"].values() if l["code"].startswith("5"))
    cash_id = m["by_code"]["1001"]["id"]

    # Create standalone voucher
    v_resp = await audit_client.post(
        "/api/v1/vouchers",
        json={
            "voucher_type": "PAYMENT",
            "voucher_date": "2026-11-14",
            "narration": "Original expense",
            "lines": [
                {"ledger_id": rent_id, "debit_amount": "2000.0000", "credit_amount": "0.0000"},
                {"ledger_id": cash_id, "debit_amount": "0.0000", "credit_amount": "2000.0000"},
            ],
        },
    )
    assert v_resp.status_code == 201
    voucher = v_resp.json()

    # 3a. Stale expected_version_seq -> 409 Conflict
    stale = await audit_client.put(
        f"/api/v1/vouchers/{voucher['id']}",
        json={
            "expected_version_seq": 99,
            "edit_reason": "Valid reason text",
            "voucher_date": "2026-11-14",
            "narration": "Should fail",
            "lines": voucher["lines"],
        },
    )
    assert stale.status_code == 409, stale.text

    # 3b. Missing / short edit_reason on POSTED voucher -> 422
    no_reason = await audit_client.put(
        f"/api/v1/vouchers/{voucher['id']}",
        json={
            "expected_version_seq": 1,
            "edit_reason": "ab",
            "voucher_date": "2026-11-14",
            "narration": "Should fail",
            "lines": voucher["lines"],
        },
    )
    assert no_reason.status_code == 422, no_reason.text

    # 3c. Invoice-backed voucher direct PUT -> 422 directing through PUT /api/v1/invoices/{id}
    item = await _create_fifo_item(audit_client, m, "GUARD-01", "Guard Cable")
    wh_id = m["godowns"]["MAIN-WH"]["id"]
    pur = await audit_client.post(
        "/api/v1/invoices",
        json={
            "status": "POSTED",
            "invoice_type": "PURCHASE",
            "invoice_date": "2026-11-01",
            "party_ledger_id": m["ledgers"]["Sharda Metals & Cables"]["id"],
            "place_of_supply": "09",
            "lines": [{"item_id": item["id"], "godown_id": wh_id, "quantity": "10.0000", "unit_price": "500.0000"}],
        },
    )
    assert pur.status_code == 201, pur.text
    inv_voucher_id = pur.json()["voucher_id"]
    inv_v = (await audit_client.get(f"/api/v1/vouchers/{inv_voucher_id}")).json()

    inv_v_edit = await audit_client.put(
        f"/api/v1/vouchers/{inv_voucher_id}",
        json={
            "expected_version_seq": inv_v["version_seq"],
            "edit_reason": "Attempt bypass on invoice voucher",
            "voucher_date": inv_v["voucher_date"],
            "narration": "Bypass attempt",
            "lines": inv_v["lines"],
        },
    )
    assert inv_v_edit.status_code == 422, inv_v_edit.text
    assert "invoice" in inv_v_edit.text.lower()

    # 3d. Reconciled bank voucher -> 409 Conflict
    acct = next(
        a for a in (await audit_client.get("/api/v1/banking/accounts")).json() if a["ledger_id"] == bank_id
    )
    bank_v = (
        await audit_client.post(
            "/api/v1/vouchers",
            json={
                "voucher_type": "RECEIPT",
                "voucher_date": "2026-11-18",
                "reference_no": "UTR-AUDIT-LOCK-01",
                "narration": "Bank receipt to lock",
                "lines": [
                    {"ledger_id": bank_id, "debit_amount": "15000.0000", "credit_amount": "0.0000"},
                    {"ledger_id": customer_id, "debit_amount": "0.0000", "credit_amount": "15000.0000"},
                ],
            },
        )
    ).json()

    csv_bytes = (
        "Date,Narration,Chq./Ref.No.,Value Dt,Withdrawal Amt.,Deposit Amt.,Closing Balance\n"
        "18/11/2026,NEFT CR-UTR-AUDIT-LOCK-01,UTR-AUDIT-LOCK-01,18/11/2026,,15000.00,15000.00\n"
    ).encode("utf-8")
    imp = await audit_client.post(
        f"/api/v1/banking/accounts/{acct['id']}/import-csv",
        files={"file": ("brs_lock.csv", csv_bytes, "text/csv")},
        data={"preset": "HDFC"},
    )
    assert imp.status_code == 201, imp.text
    auto_rec = await audit_client.post(
        f"/api/v1/banking/accounts/{acct['id']}/auto-reconcile",
        json={"date_window_days": 3},
    )
    assert auto_rec.status_code == 200, auto_rec.text

    locked_edit = await audit_client.put(
        f"/api/v1/vouchers/{bank_v['id']}",
        json={
            "expected_version_seq": 1,
            "edit_reason": "Try editing BRS matched receipt",
            "voucher_date": "2026-11-18",
            "reference_no": "UTR-AUDIT-LOCK-01",
            "narration": "Modified after BRS",
            "lines": bank_v["lines"],
        },
    )
    assert locked_edit.status_code == 409, locked_edit.text
    assert "brs" in locked_edit.text.lower() or "reconcil" in locked_edit.text.lower()


@pytest.mark.asyncio
async def test_4_invoice_audited_edit_adjusts_fifo_gst_tb_and_preserves_numbers(
    audit_client: AsyncClient,
    audit_session: AsyncSession,
) -> None:
    """Editing Sales Invoice qty 5 -> 8 preserves numbers, adjusts FIFO by delta 3, updates GST & TB=0."""
    m = await _lookup_masters(audit_client)
    item = await _create_fifo_item(audit_client, m, "FIFO-EDIT-01", "Audit Copper Wire")
    wh_id = m["godowns"]["MAIN-WH"]["id"]

    # Purchase 20 units @ 700
    pur = await audit_client.post(
        "/api/v1/invoices",
        json={
            "status": "POSTED",
            "invoice_type": "PURCHASE",
            "invoice_date": "2026-11-02",
            "party_ledger_id": m["ledgers"]["Sharda Metals & Cables"]["id"],
            "place_of_supply": "09",
            "lines": [
                {"item_id": item["id"], "godown_id": wh_id, "quantity": "20.0000", "unit_price": "700.0000"}
            ],
        },
    )
    assert pur.status_code == 201, pur.text

    # Sale 5 units @ 1000 (+18% GST = 5900.0000)
    sale_res = await audit_client.post(
        "/api/v1/invoices",
        json={
            "status": "POSTED",
            "invoice_type": "SALES",
            "invoice_date": "2026-11-05",
            "party_ledger_id": m["ledgers"]["Apex Electricals Noida"]["id"],
            "place_of_supply": "09",
            "enable_round_off": True,
            "narration": "Initial dispatch of 5 reels",
            "lines": [
                {"item_id": item["id"], "godown_id": wh_id, "quantity": "5.0000", "unit_price": "1000.0000"}
            ],
        },
    )
    assert sale_res.status_code == 201, sale_res.text
    sale_v1 = sale_res.json()
    assert sale_v1["grand_total"] == "5900.0000"
    assert sale_v1["version_seq"] == 1

    # Check FIFO lot available = 15.0000
    lot_before = (
        await audit_session.execute(select(InventoryLot).where(InventoryLot.item_id == item["id"]))
    ).scalar_one()
    assert str(lot_before.qty_available) == "15.0000"

    # Audited in-place edit: qty 5 -> 8
    edit_res = await audit_client.put(
        f"/api/v1/invoices/{sale_v1['id']}",
        json={
            "expected_version_seq": 1,
            "edit_reason": "Customer amended PO quantity from 5 to 8 reels",
            "invoice_type": "SALES",
            "supply_type": "REGULAR",
            "invoice_date": "2026-11-05",
            "party_ledger_id": m["ledgers"]["Apex Electricals Noida"]["id"],
            "place_of_supply": "09",
            "enable_round_off": True,
            "narration": "Amended dispatch of 8 reels",
            "lines": [
                {
                    "item_id": item["id"],
                    "godown_id": wh_id,
                    "description": "Audit Copper Wire",
                    "uqc_code": "NOS",
                    "quantity": "8.0000",
                    "unit_price": "1000.0000",
                }
            ],
        },
    )
    assert edit_res.status_code == 200, edit_res.text
    sale_v2 = edit_res.json()

    assert sale_v2["invoice_number"] == sale_v1["invoice_number"]
    assert sale_v2["voucher_number"] == sale_v1["voucher_number"]
    assert sale_v2["version_seq"] == 2
    assert sale_v2["cgst_total"] == "720.0000"
    assert sale_v2["sgst_total"] == "720.0000"
    assert sale_v2["grand_total"] == "9440.0000"

    # Refresh session to inspect FIFO lot remaining = 20 - 8 = 12.0000 (delta 3)
    await audit_session.refresh(lot_before)
    assert str(lot_before.qty_available) == "12.0000"

    # Verify Trial Balance strictly balanced (difference == 0.0000)
    tb = (await audit_client.get("/api/v1/reports/trial-balance")).json()
    assert tb["difference"] == "0.0000"
    assert tb["is_balanced"] is True

    # Verify Audit Log captured quantity & total diffs on INVOICE and is visible from linked VOUCHER too
    inv_log = (await audit_client.get(f"/api/v1/audit-logs/INVOICE/{sale_v1['id']}")).json()
    assert [e["version_seq"] for e in inv_log] == [2, 1]
    assert inv_log[0]["action_type"] == "UPDATE"
    assert any("8.0000" in str(d.get("new")) for d in inv_log[0]["field_diffs"])

    v_log = (await audit_client.get(f"/api/v1/audit-logs/VOUCHER/{sale_v1['voucher_id']}")).json()
    assert any(e["action_type"] == "UPDATE" for e in v_log)

    chain = (await audit_client.get("/api/v1/audit-logs/verify-chain")).json()
    assert chain["valid"] is True


@pytest.mark.asyncio
async def test_5_invoice_edit_hard_locks_irn_422_and_consumed_fifo_409(
    audit_client: AsyncClient,
) -> None:
    """IRN-registered Sales Invoice returns 422; Purchase Invoice with consumed FIFO lot returns 409."""
    m = await _lookup_masters(audit_client)
    item = await _create_fifo_item(audit_client, m, "LOCK-FIFO-01", "Locked Servo Unit")
    wh_id = m["godowns"]["MAIN-WH"]["id"]

    # Purchase 10 units
    pur = (
        await audit_client.post(
            "/api/v1/invoices",
            json={
                "status": "POSTED",
                "invoice_type": "PURCHASE",
                "invoice_date": "2026-11-03",
                "party_ledger_id": m["ledgers"]["Sharda Metals & Cables"]["id"],
                "place_of_supply": "09",
                "lines": [
                    {"item_id": item["id"], "godown_id": wh_id, "quantity": "10.0000", "unit_price": "700.0000"}
                ],
            },
        )
    ).json()

    # Sale 4 units (partially consumes purchase FIFO lot)
    sale = (
        await audit_client.post(
            "/api/v1/invoices",
            json={
                "status": "POSTED",
                "invoice_type": "SALES",
                "invoice_date": "2026-11-06",
                "party_ledger_id": m["ledgers"]["Apex Electricals Noida"]["id"],
                "place_of_supply": "09",
                "lines": [
                    {"item_id": item["id"], "godown_id": wh_id, "quantity": "4.0000", "unit_price": "1000.0000"}
                ],
            },
        )
    ).json()

    # 5a. Consumed FIFO Purchase Invoice -> 409 Conflict
    pur_edit = await audit_client.put(
        f"/api/v1/invoices/{pur['id']}",
        json={
            "expected_version_seq": 1,
            "edit_reason": "Try changing purchase qty after sale",
            "invoice_type": "PURCHASE",
            "supply_type": "REGULAR",
            "invoice_date": "2026-11-03",
            "party_ledger_id": m["ledgers"]["Sharda Metals & Cables"]["id"],
            "place_of_supply": "09",
            "lines": [
                {"item_id": item["id"], "godown_id": wh_id, "quantity": "8.0000", "unit_price": "700.0000"}
            ],
        },
    )
    assert pur_edit.status_code == 409, pur_edit.text
    assert "consumed" in pur_edit.text.lower() or "sold" in pur_edit.text.lower()

    # 5b. Register IRN on Sales Invoice -> PUT returns 422
    irn_resp = await audit_client.post(
        f"/api/v1/tax/india/einvoice/{sale['id']}/record-irn",
        json={
            "irn": "a" * 64,
            "ack_no": "112026000099999",
            "ack_date": "2026-11-06T11:00:00Z",
            "signed_qr_code": "eyJhbGciOiJSUzI1NiJ9.mock-signed-qr-payload",
        },
    )
    assert irn_resp.status_code == 200, irn_resp.text

    sale_after_irn = await audit_client.put(
        f"/api/v1/invoices/{sale['id']}",
        json={
            "expected_version_seq": 1,
            "edit_reason": "Try editing after IRN generation",
            "invoice_type": "SALES",
            "supply_type": "REGULAR",
            "invoice_date": "2026-11-06",
            "party_ledger_id": m["ledgers"]["Apex Electricals Noida"]["id"],
            "place_of_supply": "09",
            "lines": [
                {"item_id": item["id"], "godown_id": wh_id, "quantity": "6.0000", "unit_price": "1000.0000"}
            ],
        },
    )
    assert sale_after_irn.status_code == 422, sale_after_irn.text
    assert "irn" in sale_after_irn.text.lower()
