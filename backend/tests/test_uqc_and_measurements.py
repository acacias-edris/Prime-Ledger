from __future__ import annotations

import importlib.util
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.database import Base, build_async_engine, get_db
from app.main import app
from app.models.company import Company
from app.models.gst import GstTaxSlab, HsnSacCode
from app.models.inventory import Godown, UnitOfMeasure
from app.models.ledger import AccountGroup, Ledger
from app.seed.dummy_company import seed_dummy_company
from tests.conftest import build_test_auth_headers


def _load_migration(filename: str):
    mig_path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / filename
    spec = importlib.util.spec_from_file_location(filename.removesuffix(".py"), mig_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest_asyncio.fixture
async def uqc_session(tmp_path: Path) -> AsyncGenerator[AsyncSession, None]:
    db_file = tmp_path / "test_uqc.db"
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
        await seed_dummy_company(
            session, include_milestone3=True, include_milestone5=True
        )
        yield session

    await engine.dispose()


@pytest_asyncio.fixture
async def uqc_client(uqc_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    headers = await build_test_auth_headers(uqc_session)

    async def _override_get_db() -> AsyncGenerator[AsyncSession, None]:
        yield uqc_session

    app.dependency_overrides[get_db] = _override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport, base_url="http://test", headers=headers
    ) as ac:
        yield ac
    app.dependency_overrides.clear()


async def _load_ctx(session: AsyncSession) -> dict:
    comp = (await session.execute(select(Company))).scalar_one()
    units = {
        u.symbol: u
        for u in (
            await session.execute(
                select(UnitOfMeasure).where(UnitOfMeasure.company_id == comp.id)
            )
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
    hsns = {
        h.code: h
        for h in (
            await session.execute(
                select(HsnSacCode).where(HsnSacCode.company_id == comp.id)
            )
        )
        .scalars()
        .all()
    }
    godowns = {
        g.code: g
        for g in (
            await session.execute(select(Godown).where(Godown.company_id == comp.id))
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
    return {
        "company": comp,
        "units": units,
        "slabs": slabs,
        "hsns": hsns,
        "godowns": godowns,
        "ledgers": ledgers,
        "groups": groups,
    }


@pytest.mark.asyncio
async def test_uqc_catalog_endpoint_returns_47_official_codes(
    uqc_client: AsyncClient, uqc_session: AsyncSession
):
    resp = await uqc_client.get("/api/v1/tax/india/uqc-codes")
    assert resp.status_code == 200, resp.text
    rows = resp.json()
    assert len(rows) == 47
    codes = {r["code"] for r in rows}
    expected_common = {
        "NOS",
        "PCS",
        "PAC",
        "BOX",
        "CTN",
        "BAG",
        "KGS",
        "GMS",
        "LTR",
        "MTR",
        "DOZ",
        "SET",
        "ROL",
        "SQF",
        "SQM",
        "OTH",
        "NA",
    }
    assert expected_common.issubset(codes)

    # Also verify seeded company now includes the 17 default Indian UOMs
    ctx = await _load_ctx(uqc_session)
    assert len(ctx["units"]) >= 17
    assert ctx["units"]["Pcs"].uqc_code == "PCS"
    assert ctx["units"]["Pac"].uqc_code == "PAC"
    assert ctx["units"]["Svc"].uqc_code == "NA"


@pytest.mark.asyncio
async def test_invalid_uqc_rejected_with_422(
    uqc_client: AsyncClient, uqc_session: AsyncSession
):
    ctx = await _load_ctx(uqc_session)

    bad_unit = await uqc_client.post(
        "/api/v1/inventory/units",
        json={
            "symbol": "FOO",
            "formal_name": "Invalid Unit",
            "uqc_code": "FOO",
            "decimal_places": 0,
        },
    )
    assert bad_unit.status_code == 422

    # Valid lowercase UQC normalizes cleanly
    good_unit = await uqc_client.post(
        "/api/v1/inventory/units",
        json={
            "symbol": "TRAY",
            "formal_name": "Tray of Parts",
            "uqc_code": "pcs",
            "decimal_places": 0,
        },
    )
    assert good_unit.status_code == 201, good_unit.text
    assert good_unit.json()["uqc_code"] == "PCS"

    cust_id = ctx["ledgers"]["1111"].id
    slab18 = ctx["slabs"]["GST-18"].id

    # Invalid UQC on ad-hoc invoice line -> 422
    bad_inv = await uqc_client.post(
        "/api/v1/invoices",
        json={
            "invoice_type": "SALES",
            "supply_type": "REGULAR",
            "invoice_date": "2026-12-01",
            "party_ledger_id": cust_id,
            "lines": [
                {
                    "description": "Custom Part",
                    "hsn_sac_code": "8544",
                    "uqc_code": "XYZ",
                    "quantity": "1.0000",
                    "unit_price": "100.0000",
                    "tax_slab_id": slab18,
                }
            ],
        },
    )
    assert bad_inv.status_code == 422

    # Non-NA UQC on SAC 99xxxx line -> 422
    bad_sac = await uqc_client.post(
        "/api/v1/invoices",
        json={
            "invoice_type": "SALES",
            "supply_type": "REGULAR",
            "invoice_date": "2026-12-01",
            "party_ledger_id": cust_id,
            "lines": [
                {
                    "description": "Engineering Service",
                    "hsn_sac_code": "998314",
                    "uqc_code": "NOS",
                    "quantity": "1.0000",
                    "unit_price": "1000.0000",
                    "tax_slab_id": slab18,
                }
            ],
        },
    )
    assert bad_sac.status_code == 422


@pytest.mark.asyncio
async def test_compound_unit_purchase_and_fifo_sale_cogs(
    uqc_client: AsyncClient, uqc_session: AsyncSession
):
    ctx = await _load_ctx(uqc_session)
    pcs_unit = ctx["units"]["Pcs"]
    godown = ctx["godowns"]["MAIN-WH"]
    slab18 = ctx["slabs"]["GST-18"]
    hsn8205 = ctx["hsns"]["8205"]

    # Create compound unit: 1 BOX12 = 12 Pcs
    box12_resp = await uqc_client.post(
        "/api/v1/inventory/units",
        json={
            "symbol": "BOX-12",
            "formal_name": "Box of 12 Pieces",
            "uqc_code": "BOX",
            "decimal_places": 0,
            "base_unit_id": pcs_unit.id,
            "conversion_factor": "12.0000",
        },
    )
    assert box12_resp.status_code == 201, box12_resp.text
    box12 = box12_resp.json()
    assert box12["base_unit_id"] == pcs_unit.id
    assert box12["conversion_factor"] == "12.0000"

    # Create FIFO GOODS item in Pcs
    item_resp = await uqc_client.post(
        "/api/v1/inventory/items",
        json={
            "sku": "FAST-M8",
            "name": "M8 Hex Fasteners",
            "item_type": "GOODS",
            "valuation_method": "FIFO",
            "unit_id": pcs_unit.id,
            "hsn_sac_id": hsn8205.id,
            "default_tax_slab_id": slab18.id,
            "standard_selling_price": "150.0000",
            "standard_purchase_cost": "100.0000",
            "reorder_level": "10.0000",
        },
    )
    assert item_resp.status_code == 201, item_resp.text
    item_id = item_resp.json()["id"]

    # Create vendor & customer ledgers
    vendor_resp = await uqc_client.post(
        "/api/v1/ledgers",
        json={
            "group_id": ctx["groups"]["GRP-CRED"].id,
            "code": "V-UQC-1",
            "name": "Fastener Suppliers Pvt Ltd",
            "party_state_code": "09",
            "opening_balance": "0.0000",
            "opening_dr_cr": "CR",
        },
    )
    assert vendor_resp.status_code == 201, vendor_resp.text
    vendor_id = vendor_resp.json()["id"]

    cust_resp = await uqc_client.post(
        "/api/v1/ledgers",
        json={
            "group_id": ctx["groups"]["GRP-DEBT"].id,
            "code": "C-UQC-1",
            "name": "UQC Hardware Buyers Pvt Ltd",
            "party_state_code": "09",
            "opening_balance": "0.0000",
            "opening_dr_cr": "DR",
        },
    )
    assert cust_resp.status_code == 201, cust_resp.text
    cust_id = cust_resp.json()["id"]

    # Purchase 2 BOX-12 @ 1200.00/BOX (24 Pcs @ 100.00/Pcs)
    pur_resp = await uqc_client.post(
        "/api/v1/invoices",
        json={
            "invoice_type": "PURCHASE",
            "supply_type": "REGULAR",
            "invoice_date": "2026-12-01",
            "party_ledger_id": vendor_id,
            "place_of_supply": "09",
            "is_itc_eligible": True,
            "lines": [
                {
                    "item_id": item_id,
                    "godown_id": godown.id,
                    "unit_id": box12["id"],
                    "uqc_code": "BOX",
                    "quantity": "2.0000",
                    "unit_price": "1200.0000",
                    "tax_slab_id": slab18.id,
                    "is_itc_eligible": True,
                }
            ],
        },
    )
    assert pur_resp.status_code == 201, pur_resp.text
    pur_data = pur_resp.json()
    assert pur_data["lines"][0]["unit_id"] == box12["id"]
    assert pur_data["lines"][0]["uqc_code"] == "BOX"

    lots_after_pur = await uqc_client.get(f"/api/v1/inventory/items/{item_id}/lots")
    assert lots_after_pur.status_code == 200
    lot_list = lots_after_pur.json()
    assert len(lot_list) == 1
    assert lot_list[0]["qty_in"] == "24.0000"
    assert lot_list[0]["qty_available"] == "24.0000"
    assert lot_list[0]["unit_cost"] == "100.0000"

    # Sell 6 Pcs -> FIFO COGS should be 600.0000, leaving 18.0000 Pcs
    sale_resp = await uqc_client.post(
        "/api/v1/invoices",
        json={
            "invoice_type": "SALES",
            "supply_type": "REGULAR",
            "invoice_date": "2026-12-02",
            "party_ledger_id": cust_id,
            "place_of_supply": "09",
            "lines": [
                {
                    "item_id": item_id,
                    "godown_id": godown.id,
                    "unit_id": pcs_unit.id,
                    "uqc_code": "PCS",
                    "quantity": "6.0000",
                    "unit_price": "150.0000",
                    "tax_slab_id": slab18.id,
                }
            ],
        },
    )
    assert sale_resp.status_code == 201, sale_resp.text
    sale_data = sale_resp.json()
    assert sale_data["total_cogs"] == "600.0000"
    assert sale_data["lines"][0]["line_cogs"] == "600.0000"
    assert sale_data["lines"][0]["uqc_code"] == "PCS"

    lots_after_sale = await uqc_client.get(f"/api/v1/inventory/items/{item_id}/lots")
    assert lots_after_sale.status_code == 200
    assert lots_after_sale.json()[0]["qty_available"] == "18.0000"


@pytest.mark.asyncio
async def test_incompatible_unit_on_invoice_rejected_with_422(
    uqc_client: AsyncClient, uqc_session: AsyncSession
):
    ctx = await _load_ctx(uqc_session)
    kg_unit = ctx["units"]["kg"]
    box_unit = ctx["units"]["Box"]
    godown = ctx["godowns"]["MAIN-WH"]
    slab18 = ctx["slabs"]["GST-18"]
    hsn8205 = ctx["hsns"]["8205"]

    item_resp = await uqc_client.post(
        "/api/v1/inventory/items",
        json={
            "sku": "STEEL-KG",
            "name": "Alloy Steel Rod",
            "item_type": "GOODS",
            "valuation_method": "FIFO",
            "unit_id": kg_unit.id,
            "hsn_sac_id": hsn8205.id,
            "default_tax_slab_id": slab18.id,
            "standard_selling_price": "200.0000",
            "standard_purchase_cost": "140.0000",
            "reorder_level": "10.0000",
        },
    )
    assert item_resp.status_code == 201, item_resp.text
    item_id = item_resp.json()["id"]

    cust_resp = await uqc_client.post(
        "/api/v1/ledgers",
        json={
            "group_id": ctx["groups"]["GRP-DEBT"].id,
            "code": "C-UQC-2",
            "name": "Steel Buyers LLP",
            "party_state_code": "09",
            "opening_balance": "0.0000",
            "opening_dr_cr": "DR",
        },
    )
    assert cust_resp.status_code == 201
    cust_id = cust_resp.json()["id"]

    # Attempt to bill a kg item using unrelated Box unit -> HTTP 422
    bad_resp = await uqc_client.post(
        "/api/v1/invoices",
        json={
            "invoice_type": "SALES",
            "supply_type": "REGULAR",
            "invoice_date": "2026-12-02",
            "party_ledger_id": cust_id,
            "place_of_supply": "09",
            "lines": [
                {
                    "item_id": item_id,
                    "godown_id": godown.id,
                    "unit_id": box_unit.id,
                    "uqc_code": "BOX",
                    "quantity": "5.0000",
                    "unit_price": "200.0000",
                    "tax_slab_id": slab18.id,
                }
            ],
        },
    )
    assert bad_resp.status_code == 422, bad_resp.text


@pytest.mark.asyncio
async def test_gstr1_export_and_validator_with_uqc_and_sac_na(
    uqc_client: AsyncClient, uqc_session: AsyncSession
):
    ctx = await _load_ctx(uqc_session)
    slab18 = ctx["slabs"]["GST-18"].id

    cust_id = ctx["ledgers"]["1111"].id  # Seeded B2B debtor 09AAACT0001A1ZC (state 09)

    inv_resp = await uqc_client.post(
        "/api/v1/invoices",
        json={
            "invoice_type": "SALES",
            "supply_type": "REGULAR",
            "invoice_date": "2026-12-10",
            "party_ledger_id": cust_id,
            "place_of_supply": "09",
            "lines": [
                {
                    "description": "Precision Screw Packs",
                    "hsn_sac_code": "7318",
                    "unit_id": ctx["units"]["Pac"].id,
                    "uqc_code": "PAC",
                    "quantity": "5.0000",
                    "unit_price": "400.0000",
                    "tax_slab_id": slab18,
                },
                {
                    "description": "Switchgear Spares",
                    "hsn_sac_code": "8536",
                    "unit_id": ctx["units"]["Pcs"].id,
                    "uqc_code": "PCS",
                    "quantity": "10.0000",
                    "unit_price": "250.0000",
                    "tax_slab_id": slab18,
                },
                {
                    "description": "Installation Supervision",
                    "hsn_sac_code": "998314",
                    "unit_id": ctx["units"]["Svc"].id,
                    "uqc_code": "NA",
                    "quantity": "1.0000",
                    "unit_price": "5000.0000",
                    "tax_slab_id": slab18,
                },
            ],
        },
    )
    assert inv_resp.status_code == 201, inv_resp.text

    val_resp = await uqc_client.get("/api/v1/tax/india/gstr1/122026/summary")
    assert val_resp.status_code == 200, val_resp.text
    val = val_resp.json()["validation"]
    assert val["is_valid"] is True
    assert val["blocking_errors"] == []

    exp_resp = await uqc_client.get("/api/v1/tax/india/gstr1/122026/export-json")
    assert exp_resp.status_code == 200, exp_resp.text
    gstr1 = exp_resp.json()
    hsn_rows = {row["hsn_sc"]: row for row in gstr1["hsn"]["hsn_b2b"]}
    assert hsn_rows["7318"]["uqc"] == "PAC"
    assert hsn_rows["8536"]["uqc"] == "PCS"
    assert hsn_rows["998314"]["uqc"] == "NA"
