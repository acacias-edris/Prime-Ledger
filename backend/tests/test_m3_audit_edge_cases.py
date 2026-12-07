from __future__ import annotations

import importlib.util
import random
from collections.abc import AsyncGenerator
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.database import Base, build_async_engine, get_db
from app.core.money import ZERO, quantize_money
from app.main import app
from tests.conftest import build_test_auth_headers
from app.models.inventory import (
    InventoryItem,
    InventoryLot,
    MovementReason,
    StockMovement,
)
from app.models.invoicing import Invoice
from app.models.ledger import Ledger, Voucher
from app.modules.inventory import service as inventory_service
from app.modules.tax_india.gst_calculator import (
    GstLineInput,
    InvalidGstError,
    calculate_gst_invoice,
)
from app.seed.dummy_company import seed_dummy_company


def _load_migration(filename: str):
    mig_path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / filename
    spec = importlib.util.spec_from_file_location(filename.removesuffix(".py"), mig_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest_asyncio.fixture
async def audit_session(tmp_path: Path) -> AsyncGenerator[AsyncSession, None]:
    """Isolated SQLite WAL DB with M2 triggers and M3 synthetic seed."""
    db_file = tmp_path / "test_m3_audit.db"
    engine = build_async_engine(f"sqlite+aiosqlite:///{db_file}", echo=False)
    m7 = _load_migration("m2_0007_integrity.py")
    m8 = _load_migration("m2_0008_header_immutability.py")

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        for stmt in m7.SQLITE_TRIGGERS + m8.SQLITE_HEADER_TRIGGERS:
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


async def _masters(client: AsyncClient) -> dict:
    ledgers = {l["name"]: l for l in (await client.get("/api/v1/ledgers")).json()}
    slabs = {s["code"]: s for s in (await client.get("/api/v1/tax/india/slabs")).json()}
    units = {u["symbol"]: u for u in (await client.get("/api/v1/inventory/units")).json()}
    godowns = {g["code"]: g for g in (await client.get("/api/v1/inventory/godowns")).json()}
    hsn = {h["code"]: h for h in (await client.get("/api/v1/tax/india/hsn-sac")).json()}
    groups = {g["name"]: g for g in (await client.get("/api/v1/account-groups")).json()}
    return {
        "ledgers": ledgers,
        "slabs": slabs,
        "units": units,
        "godowns": godowns,
        "hsn": hsn,
        "groups": groups,
    }


async def _mk_item(
    client: AsyncClient,
    m: dict,
    *,
    sku: str,
    name: str,
    item_type: str = "GOODS",
    valuation: str = "FIFO",
    slab_code: str = "GST-18",
) -> dict:
    resp = await client.post(
        "/api/v1/inventory/items",
        json={
            "sku": sku,
            "name": name,
            "item_type": item_type,
            "valuation_method": valuation,
            "unit_id": m["units"]["Svc" if item_type == "SERVICE" else "Nos"]["id"],
            "hsn_sac_id": m["hsn"]["998314" if item_type == "SERVICE" else "8544"]["id"],
            "default_tax_slab_id": m["slabs"][slab_code]["id"],
            "standard_selling_price": "250.0000",
            "standard_purchase_cost": "100.0000",
            "reorder_level": "5.0000",
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


# ---------------------------------------------------------------------------
# D4 + §1.2 + §1.4: Calculator Validation & Randomized Precision Fuzz
# ---------------------------------------------------------------------------


def test_gst_calculator_d4_validations_and_fuzz() -> None:
    # 1. Reject inconsistent slabs
    with pytest.raises(InvalidGstError, match="Inconsistent GST slab"):
        calculate_gst_invoice(
            lines=[
                GstLineInput(
                    quantity=Decimal("1"),
                    unit_price=Decimal("100"),
                    slab_cgst_rate=Decimal("0"),
                    slab_sgst_rate=Decimal("0"),
                    slab_igst_rate=Decimal("18"),
                )
            ],
            origin_state_code="09",
            place_of_supply="09",
            supply_type="REGULAR",
            is_rcm=False,
            enable_round_off=False,
        )

    # 2. Reject REGULAR + PoS '96'
    with pytest.raises(InvalidGstError, match="96"):
        calculate_gst_invoice(
            lines=[GstLineInput(quantity=Decimal("1"), unit_price=Decimal("100"))],
            origin_state_code="09",
            place_of_supply="96",
            supply_type="REGULAR",
            is_rcm=False,
            enable_round_off=False,
        )

    # 3. Reject EXPORT_* with domestic PoS
    with pytest.raises(InvalidGstError, match="96"):
        calculate_gst_invoice(
            lines=[GstLineInput(quantity=Decimal("1"), unit_price=Decimal("100"))],
            origin_state_code="09",
            place_of_supply="27",
            supply_type="EXPORT_LUT",
            is_rcm=False,
            enable_round_off=False,
        )

    # 4. Reject EXPORT / SEZ + is_rcm=True
    for st, pos in (("EXPORT_LUT", "96"), ("SEZ_LUT", "27"), ("SEZ_WPAY", "27")):
        with pytest.raises(InvalidGstError, match="Reverse charge"):
            calculate_gst_invoice(
                lines=[GstLineInput(quantity=Decimal("1"), unit_price=Decimal("100"))],
                origin_state_code="09",
                place_of_supply=pos,
                supply_type=st,
                is_rcm=True,
                enable_round_off=False,
            )

    # 5. Reject both discount_pct and discount_amount simultaneously
    with pytest.raises(InvalidGstError, match="not both"):
        calculate_gst_invoice(
            lines=[
                GstLineInput(
                    quantity=Decimal("2"),
                    unit_price=Decimal("100"),
                    discount_pct=Decimal("10"),
                    discount_amount=Decimal("5"),
                )
            ],
            origin_state_code="09",
            place_of_supply="09",
            supply_type="REGULAR",
            is_rcm=False,
            enable_round_off=False,
        )

    # 6. Accept valid 3% bullion slab and SEZ supplies
    res_sez = calculate_gst_invoice(
        lines=[
            GstLineInput(
                quantity=Decimal("2"),
                unit_price=Decimal("1000"),
                slab_cgst_rate=Decimal("1.5"),
                slab_sgst_rate=Decimal("1.5"),
                slab_igst_rate=Decimal("3"),
                hsn_sac_code="7113",
            )
        ],
        origin_state_code="09",
        place_of_supply="09",
        supply_type="SEZ_WPAY",
        is_rcm=False,
        enable_round_off=False,
    )
    assert res_sez.is_inter_state is True
    assert res_sez.igst_total == Decimal("60.0000")
    assert res_sez.cgst_total == ZERO

    # 7. Deterministic 500-invoice fuzz check for zero rounding imbalance
    rng = random.Random(20261128)
    slabs = (
        (Decimal("0"), Decimal("0"), Decimal("0"), Decimal("0")),
        (Decimal("2.5"), Decimal("2.5"), Decimal("5"), Decimal("0")),
        (Decimal("6"), Decimal("6"), Decimal("12"), Decimal("0")),
        (Decimal("9"), Decimal("9"), Decimal("18"), Decimal("0")),
        (Decimal("14"), Decimal("14"), Decimal("28"), Decimal("12")),
    )
    for _ in range(500):
        n_lines = rng.randint(1, 25)
        is_rcm = rng.choice((False, True))
        supply = "REGULAR" if is_rcm else rng.choice(("REGULAR", "EXPORT_LUT", "SEZ_WPAY"))
        origin = rng.choice(("09", "27", "29"))
        pos = "96" if supply.startswith("EXPORT") else rng.choice(("09", "27", "29"))
        inputs = []
        for idx in range(n_lines):
            c, s, i, cess = rng.choice(slabs)
            qty = Decimal(f"{rng.randint(1, 20)}.{rng.randint(0, 9999):04d}")
            price = Decimal(f"{rng.randint(1, 5000)}.{rng.randint(0, 9999):04d}")
            dpct = Decimal(f"{rng.randint(0, 30)}.{rng.randint(0, 99):02d}")
            inputs.append(
                GstLineInput(
                    quantity=qty,
                    unit_price=price,
                    discount_pct=dpct,
                    slab_cgst_rate=c,
                    slab_sgst_rate=s,
                    slab_igst_rate=i,
                    slab_cess_rate=cess,
                    hsn_sac_code=f"85{idx % 10}4",
                )
            )
        inv = calculate_gst_invoice(
            lines=inputs,
            origin_state_code=origin,
            place_of_supply=pos,
            supply_type=supply,
            is_rcm=is_rcm,
            enable_round_off=rng.choice((False, True)),
        )
        assert inv.cgst_total + inv.sgst_total + inv.igst_total + inv.cess_total == inv.tax_total
        expected_raw = inv.taxable_total if is_rcm else (inv.taxable_total + inv.tax_total)
        assert inv.grand_total == quantize_money(expected_raw + inv.round_off)
        assert sum((h.total_tax for h in inv.hsn_summary), ZERO) == inv.tax_total


# ---------------------------------------------------------------------------
# D1 & D2 & D9: Outward RCM Balance + Draft->Post Voucher Relationship Sync
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_d1_d9_outward_rcm_and_draft_post_sync(audit_client: AsyncClient) -> None:
    m = await _masters(audit_client)
    svc = await _mk_item(
        audit_client, m, sku="D1-SVC", name="Outward RCM Freight", item_type="SERVICE"
    )

    # D1: Outward RCM Sales saves tax disclosure on invoice, but posts ZERO Output GST!
    rcm_sale = await audit_client.post(
        "/api/v1/invoices",
        json={
            "status": "POSTED",
            "invoice_type": "SALES",
            "invoice_date": "2026-05-03",
            "party_ledger_id": m["ledgers"]["Apex Electricals Noida"]["id"],
            "place_of_supply": "09",
            "is_rcm": True,
            "enable_round_off": False,
            "lines": [
                {"item_id": svc["id"], "quantity": "1.0000", "unit_price": "1000.3000"}
            ],
        },
    )
    assert rcm_sale.status_code == 201, rcm_sale.text
    s_body = rcm_sale.json()
    assert s_body["tax_total"] == "180.0600"
    assert s_body["grand_total"] == "1000.3000"
    assert s_body["voucher_number"] == s_body["invoice_number"]

    v = (await audit_client.get(f"/api/v1/vouchers/{s_body['voucher_id']}")).json()
    assert v["total_debit"] == "1000.3000"
    assert v["total_credit"] == "1000.3000"
    assert not any("Output" in ln["ledger_name"] for ln in v["lines"])

    # Credit Note on outward RCM also posts ZERO Output GST reversal
    cn = await audit_client.post(
        "/api/v1/invoices",
        json={
            "status": "POSTED",
            "invoice_type": "CREDIT_NOTE",
            "invoice_date": "2026-05-04",
            "party_ledger_id": m["ledgers"]["Apex Electricals Noida"]["id"],
            "place_of_supply": "09",
            "is_rcm": True,
            "original_invoice_id": s_body["id"],
            "enable_round_off": False,
            "lines": [
                {"item_id": svc["id"], "quantity": "0.5000", "unit_price": "1000.3000"}
            ],
        },
    )
    assert cn.status_code == 201, cn.text
    cn_v = (await audit_client.get(f"/api/v1/vouchers/{cn.json()['voucher_id']}")).json()
    assert cn_v["total_debit"] == cn_v["total_credit"] == "500.1500"
    assert not any("Output" in ln["ledger_name"] for ln in cn_v["lines"])

    # D9: Creating DRAFT then calling post_draft_invoice returns populated voucher_number
    draft = await audit_client.post(
        "/api/v1/invoices",
        json={
            "status": "DRAFT",
            "invoice_type": "SALES",
            "invoice_date": "2026-05-05",
            "party_ledger_id": m["ledgers"]["Apex Electricals Noida"]["id"],
            "place_of_supply": "09",
            "lines": [{"item_id": svc["id"], "quantity": "1.0000", "unit_price": "500.0000"}],
        },
    )
    assert draft.status_code == 201, draft.text
    assert draft.json()["voucher_number"] is None

    posted = await audit_client.post(f"/api/v1/invoices/{draft.json()['id']}/post")
    assert posted.status_code == 200, posted.text
    p_body = posted.json()
    assert p_body["status"] == "POSTED"
    assert p_body["voucher_number"] == p_body["invoice_number"]


# ---------------------------------------------------------------------------
# D3 & G1: Inward PoS (KA Hotel / Inter-State), Multi-state Godown, Mandatory CN/DN & Sec 17(5)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_d3_inward_pos_and_g1_blocked_itc(audit_client: AsyncClient) -> None:
    m = await _masters(audit_client)
    # Create Maharashtra supplier ("27") & Expense ledger
    mh_vendor = (
        await audit_client.post(
            "/api/v1/ledgers",
            json={
                "group_id": m["groups"]["Sundry Creditors"]["id"],
                "code": "2099",
                "name": "Sahyadri Hospitality Pune",
                "opening_balance": "0.0000",
                "opening_dr_cr": "CR",
                "party_gstin": "27AAACT0009D1Z0",
                "party_state_code": "27",
                "credit_days": 15,
            },
        )
    ).json()
    hotel_item = await _mk_item(
        audit_client, m, sku="HOTEL-STAY", name="Hotel Stay Service", item_type="SERVICE"
    )
    blocked_goods = await _mk_item(
        audit_client, m, sku="CAR-MAT", name="Executive Motor Accessory", item_type="GOODS"
    )
    wh_id = m["godowns"]["MAIN-WH"]["id"]

    # Case 1 (D3 default inward PoS): Company (09) buys from MH supplier (27) without explicit PoS
    # -> origin="27", pos="09" (recipient state!), inter-state IGST!
    pur_inter = await audit_client.post(
        "/api/v1/invoices",
        json={
            "status": "POSTED",
            "invoice_type": "PURCHASE",
            "invoice_date": "2026-05-06",
            "party_ledger_id": mh_vendor["id"],
            "lines": [{"item_id": hotel_item["id"], "quantity": "1.0000", "unit_price": "1000.0000"}],
        },
    )
    assert pur_inter.status_code == 201, pur_inter.text
    pi_body = pur_inter.json()
    assert pi_body["origin_state_code"] == "27"
    assert pi_body["place_of_supply"] == "09"
    assert pi_body["is_inter_state"] is True
    assert pi_body["igst_total"] == "180.0000"

    # Case 2 (D3 + G1 Sec 12(3) Hotel in supplier state "27" with Sec 17(5) blocked ITC):
    # origin="27", explicit pos="27" -> CGST+SGST of MH, AND tax capitalized into expense!
    pur_hotel = await audit_client.post(
        "/api/v1/invoices",
        json={
            "status": "POSTED",
            "invoice_type": "PURCHASE",
            "invoice_date": "2026-05-07",
            "party_ledger_id": mh_vendor["id"],
            "place_of_supply": "27",
            "lines": [
                {
                    "item_id": hotel_item["id"],
                    "quantity": "1.0000",
                    "unit_price": "2000.0000",
                    "is_itc_eligible": False,
                }
            ],
        },
    )
    assert pur_hotel.status_code == 201, pur_hotel.text
    ph_body = pur_hotel.json()
    assert ph_body["origin_state_code"] == "27"
    assert ph_body["place_of_supply"] == "27"
    assert ph_body["is_inter_state"] is False
    assert ph_body["cgst_total"] == "180.0000"
    assert ph_body["sgst_total"] == "180.0000"
    assert ph_body["grand_total"] == "2360.0000"
    assert ph_body["lines"][0]["is_itc_eligible"] is False

    ph_v = (await audit_client.get(f"/api/v1/vouchers/{ph_body['voucher_id']}")).json()
    by_name = {ln["ledger_name"]: ln for ln in ph_v["lines"]}
    assert by_name["Purchase Account"]["debit_amount"] == "2360.0000"
    assert "Input CGST" not in by_name
    assert "Input SGST" not in by_name

    # Case 3 (G1 Mixed Purchase under RCM: Line 1 eligible + Line 2 blocked goods)
    mixed_rcm = await audit_client.post(
        "/api/v1/invoices",
        json={
            "status": "POSTED",
            "invoice_type": "PURCHASE",
            "invoice_date": "2026-05-08",
            "party_ledger_id": m["ledgers"]["Sharda Metals & Cables"]["id"],
            "place_of_supply": "09",
            "is_rcm": True,
            "lines": [
                {
                    "item_id": hotel_item["id"],
                    "quantity": "1.0000",
                    "unit_price": "1000.0000",
                    "is_itc_eligible": True,
                },
                {
                    "item_id": blocked_goods["id"],
                    "godown_id": wh_id,
                    "quantity": "2.0000",
                    "unit_price": "500.0000",
                    "is_itc_eligible": False,
                },
            ],
        },
    )
    assert mixed_rcm.status_code == 201, mixed_rcm.text
    mr_body = mixed_rcm.json()
    assert mr_body["grand_total"] == "2000.0000"
    mr_v = (await audit_client.get(f"/api/v1/vouchers/{mr_body['voucher_id']}")).json()
    assert mr_v["total_debit"] == mr_v["total_credit"] == "2360.0000"
    mr_by = {ln["ledger_name"]: ln for ln in mr_v["lines"]}
    # Line 2 GOODS blocked tax (180) capitalized into Stock-in-Hand (1000 + 180 = 1180)!
    assert mr_by["Stock-in-Hand"]["debit_amount"] == "1180.0000"
    # Only Line 1 eligible tax goes to Input CGST/SGST (90 each)
    assert mr_by["Input CGST"]["debit_amount"] == "90.0000"
    assert mr_by["Input SGST"]["debit_amount"] == "90.0000"
    # RCM Output cash credited in FULL (180 CGST + 180 SGST)
    assert mr_by["Output CGST (RCM Cash)"]["credit_amount"] == "180.0000"
    assert mr_by["Output SGST (RCM Cash)"]["credit_amount"] == "180.0000"

    # Case 4 (D3): Multi-state Godown rejected cleanly
    gd_mh = (
        await audit_client.post(
            "/api/v1/inventory/godowns",
            json={"code": "MH-WH", "name": "Mumbai Branch Warehouse", "state_code": "27"},
        )
    ).json()
    bad_gd = await audit_client.post(
        "/api/v1/invoices",
        json={
            "status": "POSTED",
            "invoice_type": "PURCHASE",
            "invoice_date": "2026-05-09",
            "party_ledger_id": mh_vendor["id"],
            "lines": [
                {
                    "item_id": blocked_goods["id"],
                    "godown_id": gd_mh["id"],
                    "quantity": "1.0000",
                    "unit_price": "100.0000",
                }
            ],
        },
    )
    assert bad_gd.status_code == 422

    # Case 5 (D3): Mandatory original_invoice_id & party/PoS/supply mirroring on CN/DN
    no_orig = await audit_client.post(
        "/api/v1/invoices",
        json={
            "status": "POSTED",
            "invoice_type": "CREDIT_NOTE",
            "invoice_date": "2026-05-09",
            "party_ledger_id": m["ledgers"]["Apex Electricals Noida"]["id"],
            "place_of_supply": "09",
            "lines": [{"item_id": hotel_item["id"], "quantity": "1.0000", "unit_price": "100.0000"}],
        },
    )
    assert no_orig.status_code == 422

    bad_dn = await audit_client.post(
        "/api/v1/invoices",
        json={
            "status": "POSTED",
            "invoice_type": "DEBIT_NOTE",
            "invoice_date": "2026-05-09",
            "party_ledger_id": m["ledgers"]["Sharda Metals & Cables"]["id"],  # wrong party!
            "original_invoice_id": pur_hotel.json()["id"],
            "lines": [{"item_id": hotel_item["id"], "quantity": "1.0000", "unit_price": "100.0000"}],
        },
    )
    assert bad_dn.status_code == 422


# ---------------------------------------------------------------------------
# D5, D6, D7, D8, D10, D11: Inventory Integrity, Stress Drift & Safeguards
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_d5_wac_purchase_cancel_after_issue_blocked_409(
    audit_client: AsyncClient,
) -> None:
    m = await _masters(audit_client)
    wac = await _mk_item(
        audit_client, m, sku="D5-WAC", name="WAC Protected Valve", valuation="WEIGHTED_AVG"
    )
    wh_id = m["godowns"]["MAIN-WH"]["id"]

    p1 = (
        await audit_client.post(
            "/api/v1/invoices",
            json={
                "status": "POSTED",
                "invoice_type": "PURCHASE",
                "invoice_date": "2026-05-01",
                "party_ledger_id": m["ledgers"]["Sharda Metals & Cables"]["id"],
                "lines": [{"item_id": wac["id"], "godown_id": wh_id, "quantity": "10.0000", "unit_price": "100.0000"}],
            },
        )
    ).json()
    p2 = (
        await audit_client.post(
            "/api/v1/invoices",
            json={
                "status": "POSTED",
                "invoice_type": "PURCHASE",
                "invoice_date": "2026-05-02",
                "party_ledger_id": m["ledgers"]["Sharda Metals & Cables"]["id"],
                "lines": [{"item_id": wac["id"], "godown_id": wh_id, "quantity": "10.0000", "unit_price": "200.0000"}],
            },
        )
    ).json()

    # Sale consumes 5 from P1 physically in FIFO queue while pricing at WAC 150.0000;
    # P2's lot still has qty_available == qty_in == 10.
    sale = await audit_client.post(
        "/api/v1/invoices",
        json={
            "status": "POSTED",
            "invoice_type": "SALES",
            "invoice_date": "2026-05-03",
            "party_ledger_id": m["ledgers"]["Apex Electricals Noida"]["id"],
            "lines": [{"item_id": wac["id"], "godown_id": wh_id, "quantity": "5.0000", "unit_price": "300.0000"}],
        },
    )
    assert sale.status_code == 201

    # D5: Cancelling P2 MUST fail with 409 LOT_ALREADY_CONSUMED (not corrupt Stock GL to -500)!
    conflict = await audit_client.post(
        f"/api/v1/invoices/{p2['id']}/cancel",
        json={"reason": "Attempted cancel after later WAC sale"},
    )
    assert conflict.status_code == 409
    assert conflict.json()["error_code"] == "LOT_ALREADY_CONSUMED"

    # A purchase received AFTER S1 (with no later OUT movement) CAN be cancelled cleanly!
    p3 = (
        await audit_client.post(
            "/api/v1/invoices",
            json={
                "status": "POSTED",
                "invoice_type": "PURCHASE",
                "invoice_date": "2026-05-04",
                "party_ledger_id": m["ledgers"]["Sharda Metals & Cables"]["id"],
                "lines": [{"item_id": wac["id"], "godown_id": wh_id, "quantity": "5.0000", "unit_price": "300.0000"}],
            },
        )
    ).json()
    c_p3 = await audit_client.post(
        f"/api/v1/invoices/{p3['id']}/cancel",
        json={"reason": "Entered before any subsequent issue"},
    )
    assert c_p3.status_code == 200, c_p3.text
    assert p1["id"] != p2["id"]


@pytest.mark.asyncio
async def test_d6_d7_d8_d10_d11_stress_and_safeguards(
    audit_client: AsyncClient, audit_session: AsyncSession
) -> None:
    m = await _masters(audit_client)
    fifo_item = await _mk_item(
        audit_client, m, sku="D6-FIFO", name="Fractional FIFO Bar", valuation="FIFO"
    )
    wac_item = await _mk_item(
        audit_client, m, sku="D6-WAC", name="Fractional WAC Bar", valuation="WEIGHTED_AVG"
    )
    wh_id = m["godowns"]["MAIN-WH"]["id"]

    # D6: Replay interleaved fractional receipts/issues and drain strictly to 0.0000!
    cur_date = date(2026, 6, 1)
    fifo_qty = ZERO
    wac_qty = ZERO
    rng = random.Random(42)

    for step in range(24):
        cur_date = cur_date + timedelta(days=1)
        buy_q = Decimal(f"{rng.randint(1, 5)}.{rng.randint(1000, 9999):04d}")
        buy_p_f = Decimal(f"{rng.randint(50, 150)}.{rng.randint(1111, 9999):04d}")
        buy_p_w = Decimal(f"{rng.randint(50, 150)}.{rng.randint(1111, 9999):04d}")

        r = await audit_client.post(
            "/api/v1/invoices",
            json={
                "status": "POSTED",
                "invoice_type": "PURCHASE",
                "invoice_date": cur_date.isoformat(),
                "party_ledger_id": m["ledgers"]["Sharda Metals & Cables"]["id"],
                "lines": [
                    {"item_id": fifo_item["id"], "godown_id": wh_id, "quantity": str(buy_q), "unit_price": str(buy_p_f)},
                    {"item_id": wac_item["id"], "godown_id": wh_id, "quantity": str(buy_q), "unit_price": str(buy_p_w)},
                ],
            },
        )
        assert r.status_code == 201, r.text
        fifo_qty += buy_q
        wac_qty += buy_q

        if step % 2 == 1:
            sell_f = quantize_money(fifo_qty * Decimal("0.37"))
            sell_w = quantize_money(wac_qty * Decimal("0.41"))
            s_resp = await audit_client.post(
                "/api/v1/invoices",
                json={
                    "status": "POSTED",
                    "invoice_type": "SALES",
                    "invoice_date": cur_date.isoformat(),
                    "party_ledger_id": m["ledgers"]["Apex Electricals Noida"]["id"],
                    "lines": [
                        {"item_id": fifo_item["id"], "godown_id": wh_id, "quantity": str(sell_f), "unit_price": "250.0000"},
                        {"item_id": wac_item["id"], "godown_id": wh_id, "quantity": str(sell_w), "unit_price": "250.0000"},
                    ],
                },
            )
            assert s_resp.status_code == 201, s_resp.text
            fifo_qty -= sell_f
            wac_qty -= sell_w

    # Drain both items to 0.0000!
    cur_date = cur_date + timedelta(days=1)
    drain = await audit_client.post(
        "/api/v1/invoices",
        json={
            "status": "POSTED",
            "invoice_type": "SALES",
            "invoice_date": cur_date.isoformat(),
            "party_ledger_id": m["ledgers"]["Apex Electricals Noida"]["id"],
            "lines": [
                {"item_id": fifo_item["id"], "godown_id": wh_id, "quantity": str(fifo_qty), "unit_price": "250.0000"},
                {"item_id": wac_item["id"], "godown_id": wh_id, "quantity": str(wac_qty), "unit_price": "250.0000"},
            ],
        },
    )
    assert drain.status_code == 201, drain.text

    for item_obj in (fifo_item, wac_item):
        mov_ledger = (
            await audit_client.get(f"/api/v1/inventory/items/{item_obj['id']}/ledger")
        ).json()
        assert mov_ledger[-1]["running_qty"] == "0.0000"
        assert mov_ledger[-1]["running_value"] == "0.0000"
        assert mov_ledger[-1]["running_avg_cost"] == "0.0000"

    # D7: Chronology guards (backdated Sale before future lot; backdated WAC Purchase)
    fut_pur = await audit_client.post(
        "/api/v1/invoices",
        json={
            "status": "POSTED",
            "invoice_type": "PURCHASE",
            "invoice_date": "2026-08-10",
            "party_ledger_id": m["ledgers"]["Sharda Metals & Cables"]["id"],
            "lines": [
                {"item_id": fifo_item["id"], "godown_id": wh_id, "quantity": "6.0000", "unit_price": "700.0000"}
            ],
        },
    )
    assert fut_pur.status_code == 201
    back_sale = await audit_client.post(
        "/api/v1/invoices",
        json={
            "status": "POSTED",
            "invoice_type": "SALES",
            "invoice_date": "2026-08-05",  # precedes 2026-08-10 lot!
            "party_ledger_id": m["ledgers"]["Apex Electricals Noida"]["id"],
            "lines": [
                {"item_id": fifo_item["id"], "godown_id": wh_id, "quantity": "1.0000", "unit_price": "900.0000"}
            ],
        },
    )
    assert back_sale.status_code == 422
    assert back_sale.json()["error_code"] == "INSUFFICIENT_STOCK"

    back_wac = await audit_client.post(
        "/api/v1/invoices",
        json={
            "status": "POSTED",
            "invoice_type": "PURCHASE",
            "invoice_date": "2026-06-15",  # precedes drained 2026-06-26 movement
            "party_ledger_id": m["ledgers"]["Sharda Metals & Cables"]["id"],
            "lines": [
                {"item_id": wac_item["id"], "godown_id": wh_id, "quantity": "1.0000", "unit_price": "100.0000"}
            ],
        },
    )
    assert back_wac.status_code == 422

    # D10: GOODS purchase line rejecting non-inventory account_ledger_id override
    bad_d10 = await audit_client.post(
        "/api/v1/invoices",
        json={
            "status": "POSTED",
            "invoice_type": "PURCHASE",
            "invoice_date": "2026-08-11",
            "party_ledger_id": m["ledgers"]["Sharda Metals & Cables"]["id"],
            "lines": [
                {
                    "item_id": fifo_item["id"],
                    "godown_id": wh_id,
                    "account_ledger_id": m["ledgers"]["Purchase Account"]["id"],
                    "quantity": "1.0000",
                    "unit_price": "100.0000",
                }
            ],
        },
    )
    assert bad_d10.status_code == 422

    # D8 & D11: Exact multi-layer reverse-consumption CN cost + cumulative cap + cancel dependency guard
    p_l2 = await audit_client.post(
        "/api/v1/invoices",
        json={
            "status": "POSTED",
            "invoice_type": "PURCHASE",
            "invoice_date": "2026-08-12",
            "party_ledger_id": m["ledgers"]["Sharda Metals & Cables"]["id"],
            "lines": [
                {"item_id": fifo_item["id"], "godown_id": wh_id, "quantity": "4.0000", "unit_price": "725.0000"}
            ],
        },
    )
    assert p_l2.status_code == 201

    big_sale = (
        await audit_client.post(
            "/api/v1/invoices",
            json={
                "status": "POSTED",
                "invoice_type": "SALES",
                "invoice_date": "2026-08-15",
                "party_ledger_id": m["ledgers"]["Apex Electricals Noida"]["id"],
                "lines": [
                    {"item_id": fifo_item["id"], "godown_id": wh_id, "quantity": "10.0000", "unit_price": "950.0000"}
                ],
            },
        )
    ).json()
    assert big_sale["total_cogs"] == "7100.0000"  # 6*700 + 4*725

    # CN #1 returns 2 -> must restore 2 @ 725 = 1450.0000
    cn1 = (
        await audit_client.post(
            "/api/v1/invoices",
            json={
                "status": "POSTED",
                "invoice_type": "CREDIT_NOTE",
                "invoice_date": "2026-08-16",
                "party_ledger_id": m["ledgers"]["Apex Electricals Noida"]["id"],
                "original_invoice_id": big_sale["id"],
                "lines": [
                    {"item_id": fifo_item["id"], "godown_id": wh_id, "quantity": "2.0000", "unit_price": "950.0000"}
                ],
            },
        )
    ).json()
    assert cn1["total_cogs"] == "1450.0000"

    # CN #2 returns 3 -> splits remaining 2@725 + 1@700 = 2150.0000!
    cn2 = (
        await audit_client.post(
            "/api/v1/invoices",
            json={
                "status": "POSTED",
                "invoice_type": "CREDIT_NOTE",
                "invoice_date": "2026-08-17",
                "party_ledger_id": m["ledgers"]["Apex Electricals Noida"]["id"],
                "original_invoice_id": big_sale["id"],
                "lines": [
                    {"item_id": fifo_item["id"], "godown_id": wh_id, "quantity": "3.0000", "unit_price": "950.0000"}
                ],
            },
        )
    ).json()
    assert cn2["total_cogs"] == "2150.0000"

    # CN #3 returning 6 exceeds sold(10) - returned(5) -> 422!
    cn_over = await audit_client.post(
        "/api/v1/invoices",
        json={
            "status": "POSTED",
            "invoice_type": "CREDIT_NOTE",
            "invoice_date": "2026-08-18",
            "party_ledger_id": m["ledgers"]["Apex Electricals Noida"]["id"],
            "original_invoice_id": big_sale["id"],
            "lines": [
                {"item_id": fifo_item["id"], "godown_id": wh_id, "quantity": "6.0000", "unit_price": "950.0000"}
            ],
        },
    )
    assert cn_over.status_code == 422

    # D11: Cannot cancel big_sale while POSTED CNs reference it!
    c_blocked = await audit_client.post(
        f"/api/v1/invoices/{big_sale['id']}/cancel",
        json={"reason": "Has active CNs"},
    )
    assert c_blocked.status_code == 422

    # Cancel CN #2 & CN #1 -> then big_sale cancels cleanly
    assert (
        await audit_client.post(
            f"/api/v1/invoices/{cn2['id']}/cancel", json={"reason": "Revert CN2"}
        )
    ).status_code == 200
    assert (
        await audit_client.post(
            f"/api/v1/invoices/{cn1['id']}/cancel", json={"reason": "Revert CN1"}
        )
    ).status_code == 200
    assert (
        await audit_client.post(
            f"/api/v1/invoices/{big_sale['id']}/cancel", json={"reason": "Revert Sale"}
        )
    ).status_code == 200

    # Finally verify exact Stock-in-Hand GL == StockSummary grand total & balanced TB/BS
    summary = (await audit_client.get("/api/v1/inventory/stock-summary")).json()
    ledgers_after = {l["name"]: l for l in (await audit_client.get("/api/v1/ledgers")).json()}
    assert ledgers_after["Stock-in-Hand"]["closing_balance"] == summary["grand_total_value"]

    tb = (await audit_client.get("/api/v1/reports/trial-balance")).json()
    assert tb["is_balanced"] is True
    assert tb["difference"] == "0.0000"

    bs = (await audit_client.get("/api/v1/reports/balance-sheet")).json()
    assert bs["is_balanced"] is True
    assert bs["difference"] == "0.0000"

    assert len((await audit_session.execute(select(Voucher))).scalars().all()) > 0
    assert len((await audit_session.execute(select(Invoice))).scalars().all()) > 0
    assert len((await audit_session.execute(select(InventoryLot))).scalars().all()) > 0
    assert len((await audit_session.execute(select(StockMovement))).scalars().all()) > 0


# ---------------------------------------------------------------------------
# Audit Round-2 Regression Tests: D1, D2, D3, D4, D5
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_audit_r2_d1_wac_credit_note_and_multi_split_zero_drift(
    audit_client: AsyncClient,
) -> None:
    m = await _masters(audit_client)
    wac_full = await _mk_item(
        audit_client, m, sku="R2-D1-FULL", name="WAC 301 Exact Return", valuation="WEIGHTED_AVG"
    )
    wac_split = await _mk_item(
        audit_client, m, sku="R2-D1-SPLIT", name="WAC Multi Split Return", valuation="WEIGHTED_AVG"
    )
    wh_id = m["godowns"]["MAIN-WH"]["id"]
    vendor_id = m["ledgers"]["Sharda Metals & Cables"]["id"]
    cust_id = m["ledgers"]["Apex Electricals Noida"]["id"]

    # Proof 1: 2@100 + 1@101 = 301.0000 -> sell 3 (COGS 301.0000) -> 100% CN must restore 301.0000
    for inv_date, qty, price in (("2026-09-01", "2.0000", "100.0000"), ("2026-09-02", "1.0000", "101.0000")):
        r = await audit_client.post(
            "/api/v1/invoices",
            json={
                "status": "POSTED",
                "invoice_type": "PURCHASE",
                "invoice_date": inv_date,
                "party_ledger_id": vendor_id,
                "lines": [{"item_id": wac_full["id"], "godown_id": wh_id, "quantity": qty, "unit_price": price}],
            },
        )
        assert r.status_code == 201, r.text

    sale1 = (
        await audit_client.post(
            "/api/v1/invoices",
            json={
                "status": "POSTED",
                "invoice_type": "SALES",
                "invoice_date": "2026-09-05",
                "party_ledger_id": cust_id,
                "lines": [{"item_id": wac_full["id"], "godown_id": wh_id, "quantity": "3.0000", "unit_price": "150.0000"}],
            },
        )
    ).json()
    assert sale1["total_cogs"] == "301.0000"

    cn1 = (
        await audit_client.post(
            "/api/v1/invoices",
            json={
                "status": "POSTED",
                "invoice_type": "CREDIT_NOTE",
                "invoice_date": "2026-09-06",
                "party_ledger_id": cust_id,
                "original_invoice_id": sale1["id"],
                "lines": [{"item_id": wac_full["id"], "godown_id": wh_id, "quantity": "3.0000", "unit_price": "150.0000"}],
            },
        )
    ).json()
    assert cn1["total_cogs"] == "301.0000"

    # Proof 2: Partitioned partial returns (1 + 1 + 2 + 3 = 7) across one repeating-avg layer
    for inv_date, qty, price in (("2026-09-01", "3.0000", "10.0000"), ("2026-09-02", "4.0000", "10.2500")):
        assert (
            await audit_client.post(
                "/api/v1/invoices",
                json={
                    "status": "POSTED",
                    "invoice_type": "PURCHASE",
                    "invoice_date": inv_date,
                    "party_ledger_id": vendor_id,
                    "lines": [{"item_id": wac_split["id"], "godown_id": wh_id, "quantity": qty, "unit_price": price}],
                },
            )
        ).status_code == 201

    sale2 = (
        await audit_client.post(
            "/api/v1/invoices",
            json={
                "status": "POSTED",
                "invoice_type": "SALES",
                "invoice_date": "2026-09-05",
                "party_ledger_id": cust_id,
                "lines": [{"item_id": wac_split["id"], "godown_id": wh_id, "quantity": "7.0000", "unit_price": "20.0000"}],
            },
        )
    ).json()
    assert sale2["total_cogs"] == "71.0000"

    cn_cogs_sum = ZERO
    for day_off, ret_qty in enumerate(("1.0000", "1.0000", "2.0000", "3.0000"), start=6):
        cn = await audit_client.post(
            "/api/v1/invoices",
            json={
                "status": "POSTED",
                "invoice_type": "CREDIT_NOTE",
                "invoice_date": f"2026-09-{day_off:02d}",
                "party_ledger_id": cust_id,
                "original_invoice_id": sale2["id"],
                "lines": [{"item_id": wac_split["id"], "godown_id": wh_id, "quantity": ret_qty, "unit_price": "20.0000"}],
            },
        )
        assert cn.status_code == 201, cn.text
        cn_cogs_sum = quantize_money(cn_cogs_sum + Decimal(cn.json()["total_cogs"]))
    assert cn_cogs_sum == Decimal("71.0000")

    summary = (await audit_client.get("/api/v1/inventory/stock-summary")).json()
    row_full = next(r for r in summary["items"] if r["item_id"] == wac_full["id"])
    row_split = next(r for r in summary["items"] if r["item_id"] == wac_split["id"])
    assert row_full["closing_value"] == "301.0000"
    assert row_split["closing_value"] == "71.0000"


@pytest.mark.asyncio
async def test_audit_r2_d2_d3_valuation_lock_wac_clamp_and_reversal_chronology(
    audit_client: AsyncClient, audit_session: AsyncSession
) -> None:
    m = await _masters(audit_client)
    wac = await _mk_item(
        audit_client, m, sku="R2-D2-WAC", name="WAC Locked Item", valuation="WEIGHTED_AVG"
    )
    fifo = await _mk_item(
        audit_client, m, sku="R2-D3-FIFO", name="FIFO Ledger Chronology", valuation="FIFO"
    )
    wh_id = m["godowns"]["MAIN-WH"]["id"]
    vendor_id = m["ledgers"]["Sharda Metals & Cables"]["id"]
    cust_id = m["ledgers"]["Apex Electricals Noida"]["id"]

    # D2 populate_existing: changing unit_id & slab BEFORE movements returns fresh relation labels
    upd_ok = await audit_client.patch(
        f"/api/v1/inventory/items/{wac['id']}",
        json={
            "unit_id": m["units"]["kg"]["id"],
            "default_tax_slab_id": m["slabs"]["GST-12"]["id"],
        },
    )
    assert upd_ok.status_code == 200, upd_ok.text
    assert upd_ok.json()["unit_symbol"] == "kg"
    assert upd_ok.json()["default_tax_slab_code"] == "GST-12"

    # Buy PUR-1 & PUR-2 on WAC
    pur1 = (
        await audit_client.post(
            "/api/v1/invoices",
            json={
                "status": "POSTED",
                "invoice_type": "PURCHASE",
                "invoice_date": "2026-10-01",
                "party_ledger_id": vendor_id,
                "lines": [{"item_id": wac["id"], "godown_id": wh_id, "quantity": "10.0000", "unit_price": "100.0000"}],
            },
        )
    ).json()
    pur2 = (
        await audit_client.post(
            "/api/v1/invoices",
            json={
                "status": "POSTED",
                "invoice_type": "PURCHASE",
                "invoice_date": "2026-10-02",
                "party_ledger_id": vendor_id,
                "lines": [{"item_id": wac["id"], "godown_id": wh_id, "quantity": "10.0000", "unit_price": "120.0000"}],
            },
        )
    ).json()

    # D2: Switching valuation_method or inventory_ledger_id AFTER movements rejected (422)
    bad_method = await audit_client.patch(
        f"/api/v1/inventory/items/{wac['id']}",
        json={"valuation_method": "FIFO"},
    )
    assert bad_method.status_code == 422
    bad_ledger = await audit_client.patch(
        f"/api/v1/inventory/items/{wac['id']}",
        json={"inventory_ledger_id": m["ledgers"]["Purchase Account"]["id"]},
    )
    assert bad_ledger.status_code == 422

    # D3(b): Cancel PUR-2 first -> cancelling unconsumed PUR-1 must ALSO succeed cleanly!
    assert (
        await audit_client.post(
            f"/api/v1/invoices/{pur2['id']}/cancel", json={"reason": "Duplicate bill"}
        )
    ).status_code == 200
    c_pur1 = await audit_client.post(
        f"/api/v1/invoices/{pur1['id']}/cancel", json={"reason": "Order rescinded"}
    )
    assert c_pur1.status_code == 200, c_pur1.text
    summary = (await audit_client.get("/api/v1/inventory/stock-summary")).json()
    wac_row = next(r for r in summary["items"] if r["item_id"] == wac["id"])
    assert wac_row["total_qty"] == "0.0000"
    assert wac_row["closing_value"] == "0.0000"

    # D3(c) WAC outward cancellation blocked once later non-reversal movements exist
    assert (
        await audit_client.post(
            "/api/v1/invoices",
            json={
                "status": "POSTED",
                "invoice_type": "PURCHASE",
                "invoice_date": "2026-10-03",
                "party_ledger_id": vendor_id,
                "lines": [{"item_id": wac["id"], "godown_id": wh_id, "quantity": "10.0000", "unit_price": "100.0000"}],
            },
        )
    ).status_code == 201
    wac_s1 = (
        await audit_client.post(
            "/api/v1/invoices",
            json={
                "status": "POSTED",
                "invoice_type": "SALES",
                "invoice_date": "2026-10-04",
                "party_ledger_id": cust_id,
                "lines": [{"item_id": wac["id"], "godown_id": wh_id, "quantity": "5.0000", "unit_price": "200.0000"}],
            },
        )
    ).json()
    assert (
        await audit_client.post(
            "/api/v1/invoices",
            json={
                "status": "POSTED",
                "invoice_type": "PURCHASE",
                "invoice_date": "2026-10-05",
                "party_ledger_id": vendor_id,
                "lines": [{"item_id": wac["id"], "godown_id": wh_id, "quantity": "5.0000", "unit_price": "150.0000"}],
            },
        )
    ).status_code == 201
    c_wac_s1 = await audit_client.post(
        f"/api/v1/invoices/{wac_s1['id']}/cancel", json={"reason": "Historical WAC sale"}
    )
    assert c_wac_s1.status_code == 422

    # D3(c) FIFO chronological reversal_date keeps Stock Ledger monotonic with Stock Summary
    for d_str, qty, p in (("2026-10-01", "10.0000", "100.0000"),):
        assert (
            await audit_client.post(
                "/api/v1/invoices",
                json={
                    "status": "POSTED",
                    "invoice_type": "PURCHASE",
                    "invoice_date": d_str,
                    "party_ledger_id": vendor_id,
                    "lines": [{"item_id": fifo["id"], "godown_id": wh_id, "quantity": qty, "unit_price": p}],
                },
            )
        ).status_code == 201
    inv1 = (
        await audit_client.post(
            "/api/v1/invoices",
            json={
                "status": "POSTED",
                "invoice_type": "SALES",
                "invoice_date": "2026-10-02",
                "party_ledger_id": cust_id,
                "lines": [{"item_id": fifo["id"], "godown_id": wh_id, "quantity": "10.0000", "unit_price": "200.0000"}],
            },
        )
    ).json()
    assert (
        await audit_client.post(
            "/api/v1/invoices",
            json={
                "status": "POSTED",
                "invoice_type": "PURCHASE",
                "invoice_date": "2026-10-05",
                "party_ledger_id": vendor_id,
                "lines": [{"item_id": fifo["id"], "godown_id": wh_id, "quantity": "10.0000", "unit_price": "200.0000"}],
            },
        )
    ).status_code == 201
    assert (
        await audit_client.post(
            "/api/v1/invoices",
            json={
                "status": "POSTED",
                "invoice_type": "SALES",
                "invoice_date": "2026-10-06",
                "party_ledger_id": cust_id,
                "lines": [{"item_id": fifo["id"], "godown_id": wh_id, "quantity": "10.0000", "unit_price": "300.0000"}],
            },
        )
    ).status_code == 201
    assert (
        await audit_client.post(
            f"/api/v1/invoices/{inv1['id']}/cancel", json={"reason": "Restore FIFO Inv1"}
        )
    ).status_code == 200
    fifo_ledger = (await audit_client.get(f"/api/v1/inventory/items/{fifo['id']}/ledger")).json()
    assert fifo_ledger[-1]["movement_date"] == "2026-10-06"
    assert fifo_ledger[-1]["running_qty"] == "10.0000"
    assert fifo_ledger[-1]["running_value"] == "1000.0000"

    # D3(a): Negative running_value clamp when q_qty * prev_avg > prev_value
    clamp_item = await _mk_item(
        audit_client, m, sku="R2-D3-CLAMP", name="Micro Rounding WAC", valuation="WEIGHTED_AVG"
    )
    clamp_orm = await audit_session.get(InventoryItem, clamp_item["id"])
    assert clamp_orm is not None
    await inventory_service.receive_stock(
        audit_session,
        company_id=clamp_orm.company_id,
        item=clamp_orm,
        godown_id=wh_id,
        qty=Decimal("2.0000"),
        unit_cost=Decimal("0.0002"),
        received_date=date(2026, 10, 10),
        reason=MovementReason.PURCHASE,
        exact_total_cost=Decimal("0.0003"),
    )
    _m1, cogs1 = await inventory_service.issue_stock(
        audit_session,
        company_id=clamp_orm.company_id,
        item=clamp_orm,
        godown_id=wh_id,
        qty=Decimal("1.9999"),
        movement_date=date(2026, 10, 11),
        reason=MovementReason.SALE,
    )
    assert cogs1 == Decimal("0.0003")
    _m2, cogs2 = await inventory_service.issue_stock(
        audit_session,
        company_id=clamp_orm.company_id,
        item=clamp_orm,
        godown_id=wh_id,
        qty=Decimal("0.0001"),
        movement_date=date(2026, 10, 12),
        reason=MovementReason.SALE,
    )
    assert cogs2 == Decimal("0.0000")
    await audit_session.commit()


@pytest.mark.asyncio
async def test_audit_r2_d4_d5_statutory_caps_dn_isolation_and_pinv_sequence(
    audit_client: AsyncClient, audit_session: AsyncSession
) -> None:
    m = await _masters(audit_client)
    fifo = await _mk_item(
        audit_client, m, sku="R2-D4-FIFO", name="DN Isolated Wire", valuation="FIFO"
    )
    main_wh = m["godowns"]["MAIN-WH"]["id"]
    showroom = m["godowns"]["SHOWROOM"]["id"]
    vendor_id = m["ledgers"]["Sharda Metals & Cables"]["id"]
    cust_id = m["ledgers"]["Apex Electricals Noida"]["id"]

    # D5: Purchase Invoice numbering uses PINV/..., completely isolated from M2 PUR/...
    pur1 = (
        await audit_client.post(
            "/api/v1/invoices",
            json={
                "status": "POSTED",
                "invoice_type": "PURCHASE",
                "invoice_date": "2026-10-05",
                "party_ledger_id": vendor_id,
                "lines": [
                    {"item_id": fifo["id"], "godown_id": showroom, "quantity": "10.0000", "unit_price": "100.0000"}
                ],
            },
        )
    )
    assert pur1.status_code == 201, pur1.text
    p1_body = pur1.json()
    assert p1_body["invoice_number"].startswith("PINV/")

    pur2 = (
        await audit_client.post(
            "/api/v1/invoices",
            json={
                "status": "POSTED",
                "invoice_type": "PURCHASE",
                "invoice_date": "2026-10-06",
                "party_ledger_id": vendor_id,
                "lines": [
                    {"item_id": fifo["id"], "godown_id": showroom, "quantity": "10.0000", "unit_price": "200.0000"}
                ],
            },
        )
    ).json()

    # D4(1): Block EXPORT_LUT / EXPORT_WPAY on PURCHASE
    bad_export_pur = await audit_client.post(
        "/api/v1/invoices",
        json={
            "status": "POSTED",
            "invoice_type": "PURCHASE",
            "supply_type": "EXPORT_LUT",
            "invoice_date": "2026-10-07",
            "party_ledger_id": vendor_id,
            "place_of_supply": "96",
            "lines": [{"description": "Import test", "quantity": "1.0000", "unit_price": "100.0000"}],
        },
    )
    assert bad_export_pur.status_code == 422

    # D4(2): Block pre-dated Debit Note
    predated_dn = await audit_client.post(
        "/api/v1/invoices",
        json={
            "status": "POSTED",
            "invoice_type": "DEBIT_NOTE",
            "invoice_date": "2026-10-04",
            "party_ledger_id": vendor_id,
            "original_invoice_id": p1_body["id"],
            "lines": [{"item_id": fifo["id"], "quantity": "1.0000", "unit_price": "100.0000"}],
        },
    )
    assert predated_dn.status_code == 422

    # D4(3): Consume 8 from PUR-1 lot (leaving 2 in PUR-1 on SHOWROOM); attempting DN for 5 against PUR-1
    # must NOT spill onto PUR-2's 10 units on SHOWROOM!
    sale = (
        await audit_client.post(
            "/api/v1/invoices",
            json={
                "status": "POSTED",
                "invoice_type": "SALES",
                "invoice_date": "2026-10-08",
                "party_ledger_id": cust_id,
                "lines": [{"item_id": fifo["id"], "godown_id": showroom, "quantity": "8.0000", "unit_price": "250.0000"}],
            },
        )
    ).json()

    # D4 DN omitting godown_id defaults to SHOWROOM (orig purchase godown), NOT MAIN-WH (where qty=0),
    # and rejects returning 5 > remaining 2 on PUR-1 without spilling onto PUR-2!
    dn_spill = await audit_client.post(
        "/api/v1/invoices",
        json={
            "status": "POSTED",
            "invoice_type": "DEBIT_NOTE",
            "invoice_date": "2026-10-09",
            "party_ledger_id": vendor_id,
            "original_invoice_id": p1_body["id"],
            "lines": [{"item_id": fifo["id"], "quantity": "5.0000", "unit_price": "100.0000"}],
        },
    )
    assert dn_spill.status_code == 422
    assert dn_spill.json()["error_code"] == "INSUFFICIENT_STOCK"

    # Returning 2 (exact remaining PUR-1 lot) WITHOUT passing godown_id defaults to SHOWROOM & succeeds!
    dn_ok = await audit_client.post(
        "/api/v1/invoices",
        json={
            "status": "POSTED",
            "invoice_type": "DEBIT_NOTE",
            "invoice_date": "2026-10-09",
            "party_ledger_id": vendor_id,
            "original_invoice_id": p1_body["id"],
            "lines": [{"item_id": fifo["id"], "quantity": "2.0000", "unit_price": "100.0000"}],
        },
    )
    assert dn_ok.status_code == 201, dn_ok.text
    assert dn_ok.json()["lines"][0]["godown_id"] == showroom
    assert main_wh != showroom
    assert pur2["id"] != p1_body["id"]

    # D4(4): Sec 34 taxable-value cap blocks inflated CN/DN unit_price & non-item over-credit
    bad_val_cn = await audit_client.post(
        "/api/v1/invoices",
        json={
            "status": "POSTED",
            "invoice_type": "CREDIT_NOTE",
            "invoice_date": "2026-10-10",
            "party_ledger_id": cust_id,
            "original_invoice_id": sale["id"],
            "lines": [{"description": "Over-valued price adj", "quantity": "1.0000", "unit_price": "2500.0000"}],
        },
    )
    assert bad_val_cn.status_code == 422

    # Statutory #4: Dynamic code allocation avoids hardcoded code collisions
    custom_ledger = Ledger(
        company_id=m["ledgers"]["Sales Account"]["company_id"],
        group_id=m["groups"]["Duties & Taxes"]["id"],
        code="2135",
        name="Custom Tax Clash Code 2135",
        opening_balance=ZERO,
        opening_dr_cr="CR",
        is_system_ledger=False,
        is_active=True,
    )
    audit_session.add(custom_ledger)
    await audit_session.flush()
    from app.modules.invoicing.service import _resolve_or_create_cess_ledger

    cess_out = await _resolve_or_create_cess_ledger(
        audit_session, custom_ledger.company_id, is_input=False
    )
    assert cess_out.code != "2135"
    await audit_session.commit()
