from __future__ import annotations

import importlib.util
from collections.abc import AsyncGenerator
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.database import Base, build_async_engine, get_db
from app.main import app
from app.models.company import Company, FiscalYear
from app.models.gst import GstTaxSlab
from app.models.invoicing import Invoice
from app.models.ledger import AccountGroup, Ledger
from app.models.tax_compliance import Gstr2bRecord, TdsDeduction, TdsSection
from app.modules.tax_india.gstr3b_service import TaxHeads, solve_itc_setoff
from app.seed.dummy_company import seed_dummy_company
from tests.conftest import build_test_auth_headers

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "synthetic_gstr2b.json"


def _load_migration(filename: str):
    mig_path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / filename
    spec = importlib.util.spec_from_file_location(filename.removesuffix(".py"), mig_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest_asyncio.fixture
async def m5_session(tmp_path: Path) -> AsyncGenerator[AsyncSession, None]:
    """Isolated async SQLite WAL DB with M2 integrity triggers and M2+M3+M5 synthetic seed."""
    db_file = tmp_path / "test_m5.db"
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
async def m5_client(m5_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    headers = await build_test_auth_headers(m5_session)

    async def _override_get_db() -> AsyncGenerator[AsyncSession, None]:
        yield m5_session

    app.dependency_overrides[get_db] = _override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport, base_url="http://test", headers=headers
    ) as ac:
        yield ac
    app.dependency_overrides.clear()


async def _ctx(session: AsyncSession) -> dict:
    comp = (await session.execute(select(Company))).scalar_one()
    fy = (await session.execute(select(FiscalYear))).scalar_one()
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
    tds_sections = {
        t.section_code: t
        for t in (
            await session.execute(
                select(TdsSection).where(TdsSection.company_id == comp.id)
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
        "tds_sections": tds_sections,
    }


async def _create_ledger(
    client: AsyncClient,
    *,
    group_id: int,
    code: str,
    name: str,
    party_gstin: str | None = None,
    party_state_code: str | None = None,
    party_pan: str | None = None,
    deductee_type: str = "COMPANY_OTHER",
) -> int:
    resp = await client.post(
        "/api/v1/ledgers",
        json={
            "group_id": group_id,
            "code": code,
            "name": name,
            "opening_balance": "0.0000",
            "opening_dr_cr": "DR",
            "party_gstin": party_gstin,
            "party_state_code": party_state_code,
            "party_pan": party_pan,
            "deductee_type": deductee_type,
            "credit_days": 30,
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _post_inv(client: AsyncClient, payload: dict) -> dict:
    resp = await client.post("/api/v1/invoices", json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()


# ---------------------------------------------------------------------------
# 1. GSTR-1 Offline JSON v3.2.4 & Pre-Export Validation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_gstr1_v324_export_and_validation(
    m5_session: AsyncSession, m5_client: AsyncClient
) -> None:
    ctx = await _ctx(m5_session)
    slab18 = ctx["slabs"]["GST-18"].id
    slab0 = ctx["slabs"]["GST-0"].id
    sales_acct = ctx["ledgers"]["4001"].id
    b2b_party = ctx["ledgers"]["1111"].id  # 09AAACT0001A1ZC (UP 09)

    unreg_inter_party = await _create_ledger(
        m5_client,
        group_id=ctx["groups"]["GRP-DEBT"].id,
        code="1191",
        name="Unregistered Maharashtra Walk-In",
        party_gstin=None,
        party_state_code="27",
    )
    unreg_intra_party = await _create_ledger(
        m5_client,
        group_id=ctx["groups"]["GRP-DEBT"].id,
        code="1192",
        name="Unregistered UP Local Retail",
        party_gstin=None,
        party_state_code="09",
    )
    export_party = await _create_ledger(
        m5_client,
        group_id=ctx["groups"]["GRP-DEBT"].id,
        code="1193",
        name="EuroVolt GmbH Berlin",
        party_gstin=None,
        party_state_code="96",
    )

    # 1. Registered B2B intra-state invoice (50,000 + 9% CGST + 9% SGST)
    b2b_inv = await _post_inv(
        m5_client,
        {
            "invoice_type": "SALES",
            "supply_type": "REGULAR",
            "invoice_date": "2026-11-05",
            "party_ledger_id": b2b_party,
            "place_of_supply": "09",
            "lines": [
                {
                    "account_ledger_id": sales_acct,
                    "description": "Armoured Copper Cable 4C",
                    "hsn_sac_code": "85444290",
                    "uqc_code": "MTR",
                    "quantity": "100.0000",
                    "unit_price": "500.0000",
                    "tax_slab_id": slab18,
                }
            ],
        },
    )

    # 2. Unregistered Inter-State > 1,00,000 -> B2CL + hsn_b2c
    await _post_inv(
        m5_client,
        {
            "invoice_type": "SALES",
            "supply_type": "REGULAR",
            "invoice_date": "2026-11-08",
            "party_ledger_id": unreg_inter_party,
            "place_of_supply": "27",
            "lines": [
                {
                    "account_ledger_id": sales_acct,
                    "description": "Switchgear Panel Bulk",
                    "hsn_sac_code": "85371000",
                    "uqc_code": "NOS",
                    "quantity": "10.0000",
                    "unit_price": "12000.0000",
                    "tax_slab_id": slab18,
                }
            ],
        },
    )

    # 3. Unregistered Intra-State SAC 998314 with uqc="NA" -> B2CS + hsn_b2c
    await _post_inv(
        m5_client,
        {
            "invoice_type": "SALES",
            "supply_type": "REGULAR",
            "invoice_date": "2026-11-10",
            "party_ledger_id": unreg_intra_party,
            "place_of_supply": "09",
            "lines": [
                {
                    "account_ledger_id": sales_acct,
                    "description": "Electrical Consultancy",
                    "hsn_sac_code": "998314",
                    "uqc_code": "NA",
                    "quantity": "1.0000",
                    "unit_price": "10000.0000",
                    "tax_slab_id": slab18,
                }
            ],
        },
    )

    # 4. Registered Sales Credit Note (5,000 taxable) -> cdnr & nets down hsn_b2b
    await _post_inv(
        m5_client,
        {
            "invoice_type": "CREDIT_NOTE",
            "supply_type": "REGULAR",
            "invoice_date": "2026-11-12",
            "party_ledger_id": b2b_party,
            "place_of_supply": "09",
            "original_invoice_id": b2b_inv["id"],
            "lines": [
                {
                    "account_ledger_id": sales_acct,
                    "description": "Price allowance on Cable",
                    "hsn_sac_code": "85444290",
                    "uqc_code": "MTR",
                    "quantity": "10.0000",
                    "unit_price": "500.0000",
                    "tax_slab_id": slab18,
                }
            ],
        },
    )

    # 5. Export LUT invoice -> exp (WOPAY) + hsn_b2b
    await _post_inv(
        m5_client,
        {
            "invoice_type": "SALES",
            "supply_type": "EXPORT_LUT",
            "invoice_date": "2026-11-15",
            "party_ledger_id": export_party,
            "place_of_supply": "96",
            "lines": [
                {
                    "account_ledger_id": sales_acct,
                    "description": "Brass Busbar Connectors",
                    "hsn_sac_code": "74199990",
                    "uqc_code": "KGS",
                    "quantity": "200.0000",
                    "unit_price": "250.0000",
                    "tax_slab_id": slab0,
                }
            ],
        },
    )

    # 6. Soft-cancelled Sales Invoice -> excluded from taxable tables, counted in doc_issue
    to_cancel = await _post_inv(
        m5_client,
        {
            "invoice_type": "SALES",
            "supply_type": "REGULAR",
            "invoice_date": "2026-11-18",
            "party_ledger_id": b2b_party,
            "place_of_supply": "09",
            "lines": [
                {
                    "account_ledger_id": sales_acct,
                    "description": "Cancelled Order",
                    "hsn_sac_code": "85444290",
                    "uqc_code": "MTR",
                    "quantity": "1.0000",
                    "unit_price": "9999.0000",
                    "tax_slab_id": slab18,
                }
            ],
        },
    )
    c_resp = await m5_client.post(
        f"/api/v1/invoices/{to_cancel['id']}/cancel",
        json={"reason": "Customer cancelled PO"},
    )
    assert c_resp.status_code == 200, c_resp.text

    exp_resp = await m5_client.get("/api/v1/tax/india/gstr1/112026/export-json")
    assert exp_resp.status_code == 200, exp_resp.text
    gstr1 = exp_resp.json()

    assert gstr1["version"] == "GST3.2.4"
    assert gstr1["fp"] == "112026"
    assert gstr1["gstin"] == "09AAACT0000A1ZD"

    # b2b excludes cancelled invoice
    assert len(gstr1["b2b"]) == 1
    assert len(gstr1["b2b"][0]["inv"]) == 1
    assert gstr1["b2b"][0]["inv"][0]["inum"] == b2b_inv["invoice_number"]

    # b2cl captures > 1,00,000 inter-state unregistered
    assert len(gstr1["b2cl"]) == 1
    assert gstr1["b2cl"][0]["pos"] == "27"
    assert gstr1["b2cl"][0]["inv"][0]["val"] == 141600.0

    # b2cs captures 10,000 intra-state SAC service
    assert len(gstr1["b2cs"]) == 1
    assert gstr1["b2cs"][0]["txval"] == 10000.0

    # cdnr captures registered Credit Note
    assert len(gstr1["cdnr"]) == 1
    assert gstr1["cdnr"][0]["nt"][0]["ntty"] == "C"

    # exp captures EXPORT_LUT under WOPAY
    assert len(gstr1["exp"]) == 1
    assert gstr1["exp"][0]["exp_typ"] == "WOPAY"

    # Strict Table 12A (hsn_b2b) vs Table 12B (hsn_b2c) separation & Credit Note netting
    hsn_b2b = {row["hsn_sc"]: row for row in gstr1["hsn"]["hsn_b2b"]}
    hsn_b2c = {row["hsn_sc"]: row for row in gstr1["hsn"]["hsn_b2c"]}
    assert "85444290" in hsn_b2b
    assert hsn_b2b["85444290"]["txval"] == 45000.0  # 50,000 - 5,000 Credit Note
    assert hsn_b2b["85444290"]["qty"] == 90.0       # 100 - 10 Credit Note
    assert "74199990" in hsn_b2b
    assert "998314" in hsn_b2c
    assert hsn_b2c["998314"]["uqc"] == "NA"
    assert hsn_b2c["998314"]["qty"] == 0
    assert "85371000" in hsn_b2c

    # Table 13 doc_issue reflects cancelled invoice
    sales_doc_entry = next(
        d["docs"][0] for d in gstr1["doc_issue"]["doc_det"] if d["doc_num"] == 1
    )
    assert sales_doc_entry["cancel"] >= 1
    assert sales_doc_entry["net_issue"] == sales_doc_entry["totnum"] - sales_doc_entry["cancel"]

    # Blocking pre-export validation on bad GSTIN (HTTP 422 when strict=true)
    bad_party = await _create_ledger(
        m5_client,
        group_id=ctx["groups"]["GRP-DEBT"].id,
        code="1199",
        name="Broken GSTIN Buyer",
        party_gstin="09AAACT0001A1Z9",  # invalid Mod-36 check char
        party_state_code="09",
    )
    await _post_inv(
        m5_client,
        {
            "invoice_type": "SALES",
            "supply_type": "REGULAR",
            "invoice_date": "2026-11-20",
            "party_ledger_id": bad_party,
            "place_of_supply": "09",
            "lines": [
                {
                    "account_ledger_id": sales_acct,
                    "description": "Cable",
                    "hsn_sac_code": "85444290",
                    "uqc_code": "MTR",
                    "quantity": "1.0000",
                    "unit_price": "1000.0000",
                    "tax_slab_id": slab18,
                }
            ],
        },
    )
    strict_fail = await m5_client.get("/api/v1/tax/india/gstr1/112026/export-json?strict=true")
    assert strict_fail.status_code == 422
    assert strict_fail.json()["error_code"] == "GSTR1_VALIDATION_FAILED"


# ---------------------------------------------------------------------------
# 2. GSTR-2B Importer, 3-Way Recon & CSV Formula Injection Sanitization
# ---------------------------------------------------------------------------


async def _seed_nov_purchases_for_recon(
    session: AsyncSession, client: AsyncClient
) -> dict[str, int]:
    ctx = await _ctx(session)
    slab18 = ctx["slabs"]["GST-18"].id
    pur_acct = ctx["ledgers"]["5001"].id
    v_sharda = ctx["ledgers"]["2011"].id   # 09AAACT0003C1Z6 (UP 09)
    v_kalyani = ctx["ledgers"]["2002"].id  # 07AAACK4444D1ZW (DL 07)
    v_mahavir = ctx["ledgers"]["2001"].id  # 09AAACM3333C1ZY (UP 09)

    # Book match for EXACT_MATCH (portal has 900.25/900.25 vs book 900.00/900.00 -> 0.25 <= 0.50 tolerance)
    inv_exact = await _post_inv(
        client,
        {
            "invoice_type": "PURCHASE",
            "supply_type": "REGULAR",
            "invoice_date": "2026-11-05",
            "party_ledger_id": v_sharda,
            "place_of_supply": "09",
            "supplier_invoice_no": "SMC-26/001",
            "supplier_invoice_date": "2026-11-05",
            "lines": [
                {
                    "account_ledger_id": pur_acct,
                    "description": "Copper Strips Exact Match",
                    "hsn_sac_code": "74091100",
                    "uqc_code": "KGS",
                    "quantity": "10.0000",
                    "unit_price": "1000.0000",
                    "tax_slab_id": slab18,
                }
            ],
        },
    )

    # Book match for VALUE_MISMATCH (book IGST 3600 vs portal IGST 3780 -> diff 180.0000)
    inv_mismatch = await _post_inv(
        client,
        {
            "invoice_type": "PURCHASE",
            "supply_type": "REGULAR",
            "invoice_date": "2026-11-10",
            "party_ledger_id": v_kalyani,
            "place_of_supply": "09",
            "supplier_invoice_no": "KFL/26/088",
            "supplier_invoice_date": "2026-11-10",
            "lines": [
                {
                    "account_ledger_id": pur_acct,
                    "description": "Freight Inward Mismatch",
                    "hsn_sac_code": "996511",
                    "uqc_code": "NA",
                    "quantity": "1.0000",
                    "unit_price": "20000.0000",
                    "tax_slab_id": slab18,
                }
            ],
        },
    )

    # Book invoice absent from GSTR-2B -> MISSING_IN_2B
    inv_only_books = await _post_inv(
        client,
        {
            "invoice_type": "PURCHASE",
            "supply_type": "REGULAR",
            "invoice_date": "2026-11-14",
            "party_ledger_id": v_mahavir,
            "place_of_supply": "09",
            "supplier_invoice_no": "MCI/26/777",
            "supplier_invoice_date": "2026-11-14",
            "lines": [
                {
                    "account_ledger_id": pur_acct,
                    "description": "Local Copper Rods Missing in 2B",
                    "hsn_sac_code": "74081190",
                    "uqc_code": "KGS",
                    "quantity": "50.0000",
                    "unit_price": "300.0000",
                    "tax_slab_id": slab18,
                }
            ],
        },
    )

    return {
        "exact_inv_id": inv_exact["id"],
        "mismatch_inv_id": inv_mismatch["id"],
        "only_books_inv_id": inv_only_books["id"],
    }


@pytest.mark.asyncio
async def test_gstr2b_import_3way_recon_and_csv_sanitization(
    m5_session: AsyncSession, m5_client: AsyncClient
) -> None:
    await _seed_nov_purchases_for_recon(m5_session, m5_client)
    fixture_bytes = FIXTURE_PATH.read_bytes()

    # Guard: > 5 MB upload rejected with HTTP 413
    oversized = await m5_client.post(
        "/api/v1/tax/india/gstr2b/112026/import-json",
        files={"file": ("too_big.json", b"x" * (5 * 1024 * 1024 + 10), "application/json")},
    )
    assert oversized.status_code == 413

    # Upload 1
    up1 = await m5_client.post(
        "/api/v1/tax/india/gstr2b/112026/import-json?tolerance=0.5000",
        files={"file": ("synthetic_gstr2b.json", fixture_bytes, "application/json")},
    )
    assert up1.status_code == 200, up1.text
    d1 = up1.json()
    assert d1["imported_count"] == 5

    # Upload 2 (idempotent — 0 new rows inserted, 5 updated)
    up2 = await m5_client.post(
        "/api/v1/tax/india/gstr2b/112026/import-json?tolerance=0.5000",
        files={"file": ("synthetic_gstr2b.json", fixture_bytes, "application/json")},
    )
    assert up2.status_code == 200
    d2 = up2.json()
    assert d2["imported_count"] == 0
    assert d2["updated_count"] == 5

    cnt = len((await m5_session.execute(select(Gstr2bRecord))).scalars().all())
    assert cnt == 5

    recon = d2["reconciliation"]
    s = recon["summary"]
    assert s["exact_match"] >= 1
    assert s["value_mismatch"] >= 1
    assert s["missing_in_books"] >= 1
    assert s["missing_in_2b"] >= 1

    records_by_no = {r["invoice_no"]: r for r in recon["records"]}
    assert records_by_no["SMC-26/001"]["recon_status"] == "EXACT_MATCH"
    assert records_by_no["KFL/26/088"]["recon_status"] == "VALUE_MISMATCH"
    assert records_by_no["KFL/26/088"]["variance_amount"] == "180.0000"
    assert records_by_no["TST/26/404"]["recon_status"] == "MISSING_IN_BOOKS"
    assert records_by_no["TST/26/404"]["draft_purchase_payload"] is not None
    assert records_by_no["TST/26/404"]["draft_purchase_payload"]["supplier_invoice_no"] == "TST/26/404"

    # CSV formula injection sanitized via sanitize_csv_cell
    csv_resp = await m5_client.get(
        "/api/v1/tax/india/gstr2b/112026/export-mismatch-csv?tolerance=0.5000"
    )
    assert csv_resp.status_code == 200
    csv_text = csv_resp.text
    assert "'=SUM(A1:A2) Test Traders" in csv_text


# ---------------------------------------------------------------------------
# 3. IMS Statutory Guards (RCM Pending Forbidden, CDNR 1-Period Cap, Rejected Exclude)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ims_statutory_guards(
    m5_session: AsyncSession, m5_client: AsyncClient
) -> None:
    await _seed_nov_purchases_for_recon(m5_session, m5_client)
    up = await m5_client.post(
        "/api/v1/tax/india/gstr2b/112026/import-json",
        files={"file": ("synthetic_gstr2b.json", FIXTURE_PATH.read_bytes(), "application/json")},
    )
    assert up.status_code == 200
    records_by_no = {r["invoice_no"]: r for r in up.json()["reconciliation"]["records"]}

    rcm_rec_id = records_by_no["GTA/26/109"]["id"]
    cdnr_rec_id = records_by_no["SMC-CN-09"]["id"]
    exact_rec_id = records_by_no["SMC-26/001"]["id"]

    # RCM cannot be marked Pending -> HTTP 422 IMS_RCM_PENDING_FORBIDDEN
    rcm_p = await m5_client.patch(
        f"/api/v1/tax/india/gstr2b/records/{rcm_rec_id}/ims-action",
        json={"ims_action": "P"},
    )
    assert rcm_p.status_code == 422
    assert rcm_p.json()["error_code"] == "IMS_RCM_PENDING_FORBIDDEN"

    # CDNR Pending allowed 1st time
    cdnr_p1 = await m5_client.patch(
        f"/api/v1/tax/india/gstr2b/records/{cdnr_rec_id}/ims-action",
        json={"ims_action": "P"},
    )
    assert cdnr_p1.status_code == 200, cdnr_p1.text
    assert cdnr_p1.json()["ims_pending_periods"] == 1
    assert cdnr_p1.json()["recon_status"] == "PENDING_IMS"

    # Switch back to NAT, then attempt P again -> HTTP 422 IMS_CDNR_PENDING_CAP_EXCEEDED
    cdnr_nat = await m5_client.patch(
        f"/api/v1/tax/india/gstr2b/records/{cdnr_rec_id}/ims-action",
        json={"ims_action": "NAT"},
    )
    assert cdnr_nat.status_code == 200
    cdnr_p2 = await m5_client.patch(
        f"/api/v1/tax/india/gstr2b/records/{cdnr_rec_id}/ims-action",
        json={"ims_action": "P"},
    )
    assert cdnr_p2.status_code == 422
    assert cdnr_p2.json()["error_code"] == "IMS_CDNR_PENDING_CAP_EXCEEDED"

    # Rejecting a matched record immediately excludes its ITC from GSTR-3B Table 4A
    before_3b = (await m5_client.get("/api/v1/tax/india/gstr3b/112026/compute")).json()
    assert Decimal(before_3b["table_4a_5"]["cgst"]) == Decimal("900.0000")

    rej = await m5_client.patch(
        f"/api/v1/tax/india/gstr2b/records/{exact_rec_id}/ims-action",
        json={"ims_action": "R"},
    )
    assert rej.status_code == 200
    assert rej.json()["recon_status"] == "REJECTED_IMS"

    after_3b = (await m5_client.get("/api/v1/tax/india/gstr3b/112026/compute")).json()
    assert Decimal(after_3b["table_4a_5"]["cgst"]) == Decimal("0.0000")


# ---------------------------------------------------------------------------
# 4. Pure Statutory Rule 88A & Rule 86B Set-Off Solver Proofs
# ---------------------------------------------------------------------------


def test_rule_88a_optimal_setoff_and_rule_86b_cap() -> None:
    # Subtest A: Rule 88A mandatory Input IGST exhaustion before CGST/SGST
    mx_a = solve_itc_setoff(
        output_normal=TaxHeads(igst=Decimal("4000"), cgst=Decimal("8000"), sgst=Decimal("8000")),
        output_rcm=TaxHeads(),
        available_itc=TaxHeads(igst=Decimal("10000"), cgst=Decimal("5000"), sgst=Decimal("5000")),
        monthly_taxable_turnover=Decimal("100000.0000"),
    )
    assert mx_a.igst_to_igst == Decimal("4000.0000")
    assert mx_a.igst_to_cgst + mx_a.igst_to_sgst == Decimal("6000.0000")
    assert mx_a.igst_to_cgst == Decimal("3000.0000")
    assert mx_a.igst_to_sgst == Decimal("3000.0000")
    assert mx_a.closing_itc.igst == Decimal("0.0000")
    assert mx_a.cgst_to_cgst == Decimal("5000.0000")
    assert mx_a.cgst_to_sgst == Decimal("0.0000")
    assert mx_a.sgst_to_sgst == Decimal("5000.0000")
    assert mx_a.sgst_to_cgst == Decimal("0.0000")
    assert mx_a.total_cash_payable.total == Decimal("0.0000")

    # Subtest B: Anti-stranding shortfall-first + zero CGST<->SGST cross-utilization
    mx_b1 = solve_itc_setoff(
        output_normal=TaxHeads(igst=Decimal("0"), cgst=Decimal("10000"), sgst=Decimal("10000")),
        output_rcm=TaxHeads(),
        available_itc=TaxHeads(igst=Decimal("6000"), cgst=Decimal("10000"), sgst=Decimal("4000")),
        monthly_taxable_turnover=Decimal("150000.0000"),
    )
    assert mx_b1.igst_to_sgst == Decimal("6000.0000")
    assert mx_b1.igst_to_cgst == Decimal("0.0000")
    assert mx_b1.total_cash_payable.total == Decimal("0.0000")

    mx_b2 = solve_itc_setoff(
        output_normal=TaxHeads(igst=Decimal("0"), cgst=Decimal("5000"), sgst=Decimal("0")),
        output_rcm=TaxHeads(),
        available_itc=TaxHeads(igst=Decimal("0"), cgst=Decimal("0"), sgst=Decimal("5000")),
        monthly_taxable_turnover=Decimal("50000.0000"),
    )
    assert mx_b2.sgst_to_cgst == Decimal("0.0000")
    assert mx_b2.cash_normal.cgst == Decimal("5000.0000")

    # Subtest C: Rule 86B 99% ITC cap (> Rs 50 Lakh taxable turnover) + 100% RCM cash
    mx_c = solve_itc_setoff(
        output_normal=TaxHeads(igst=Decimal("100000")),
        output_rcm=TaxHeads(igst=Decimal("2000")),
        available_itc=TaxHeads(igst=Decimal("200000")),
        monthly_taxable_turnover=Decimal("6000000.0000"),
    )
    assert mx_c.rule_86b_triggered is True
    assert mx_c.max_itc_cap == Decimal("99000.0000")
    assert mx_c.total_itc_used == Decimal("99000.0000")
    assert mx_c.cash_normal.igst == Decimal("1000.0000")
    assert mx_c.cash_rcm.igst == Decimal("2000.0000")
    assert mx_c.total_cash_payable.igst == Decimal("3000.0000")


# ---------------------------------------------------------------------------
# 5. GSTR-3B Atomic TAX_SETOFF Voucher Posting & Idempotency Guard
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_gstr3b_post_setoff_atomic_and_idempotent(
    m5_session: AsyncSession, m5_client: AsyncClient
) -> None:
    ctx = await _ctx(m5_session)
    slab18 = ctx["slabs"]["GST-18"].id
    sales_acct = ctx["ledgers"]["4001"].id
    pur_acct = ctx["ledgers"]["5001"].id
    cust = ctx["ledgers"]["1111"].id
    vend_gta = ctx["ledgers"]["2002"].id

    # Post Outward Sale + RCM Purchase + Matched GSTR-2B in 112026
    await _seed_nov_purchases_for_recon(m5_session, m5_client)
    await _post_inv(
        m5_client,
        {
            "invoice_type": "SALES",
            "supply_type": "REGULAR",
            "invoice_date": "2026-11-20",
            "party_ledger_id": cust,
            "place_of_supply": "09",
            "lines": [
                {
                    "account_ledger_id": sales_acct,
                    "description": "HV Copper Busbar",
                    "hsn_sac_code": "85444290",
                    "uqc_code": "MTR",
                    "quantity": "10.0000",
                    "unit_price": "5000.0000",
                    "tax_slab_id": slab18,
                }
            ],
        },
    )
    await _post_inv(
        m5_client,
        {
            "invoice_type": "PURCHASE",
            "supply_type": "REGULAR",
            "invoice_date": "2026-11-21",
            "party_ledger_id": vend_gta,
            "place_of_supply": "09",
            "is_rcm": True,
            "supplier_invoice_no": "RCM-GTA-99",
            "lines": [
                {
                    "account_ledger_id": pur_acct,
                    "description": "RCM Freight",
                    "hsn_sac_code": "996511",
                    "uqc_code": "NA",
                    "quantity": "1.0000",
                    "unit_price": "5000.0000",
                    "tax_slab_id": slab18,
                }
            ],
        },
    )
    up = await m5_client.post(
        "/api/v1/tax/india/gstr2b/112026/import-json",
        files={"file": ("synthetic_gstr2b.json", FIXTURE_PATH.read_bytes(), "application/json")},
    )
    assert up.status_code == 200

    post_1 = await m5_client.post("/api/v1/tax/india/gstr3b/112026/post-setoff")
    assert post_1.status_code == 201, post_1.text
    assert post_1.json()["voucher_type"] == "TAX_SETOFF"

    tb = await m5_client.get("/api/v1/reports/trial-balance")
    assert tb.status_code == 200
    assert tb.json()["difference"] == "0.0000"

    # Second post for same period -> 409 Conflict
    post_2 = await m5_client.post("/api/v1/tax/india/gstr3b/112026/post-setoff")
    assert post_2.status_code == 409
    assert post_2.json()["error_code"] == "GSTR3B_SETOFF_ALREADY_POSTED"


# ---------------------------------------------------------------------------
# 6. NIC E-Invoice INV-01 v1.1 Payload & IRN Edit Lock
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_einvoice_inv01_v11_and_irn_lock(
    m5_session: AsyncSession, m5_client: AsyncClient
) -> None:
    ctx = await _ctx(m5_session)
    slab18 = ctx["slabs"]["GST-18"].id
    sales_acct = ctx["ledgers"]["4001"].id
    cust = ctx["ledgers"]["1111"].id

    b2b = await _post_inv(
        m5_client,
        {
            "invoice_type": "SALES",
            "supply_type": "REGULAR",
            "invoice_date": date.today().isoformat(),
            "party_ledger_id": cust,
            "place_of_supply": "09",
            "lines": [
                {
                    "account_ledger_id": sales_acct,
                    "description": "Industrial Control Panel",
                    "hsn_sac_code": "85371000",
                    "uqc_code": "NOS",
                    "quantity": "2.0000",
                    "unit_price": "15000.0000",
                    "tax_slab_id": slab18,
                }
            ],
        },
    )

    p_resp = await m5_client.get(f"/api/v1/tax/india/einvoice/{b2b['id']}/payload")
    assert p_resp.status_code == 200, p_resp.text
    p_data = p_resp.json()
    assert p_data["is_valid"] is True
    payload = p_data["payload"]
    assert payload["Version"] == "1.1"
    assert payload["TranDtls"]["SupTyp"] == "B2B"
    v = payload["ValDtls"]
    val_sum = v["AssVal"] + v["CgstVal"] + v["SgstVal"] + v["IgstVal"] + v["CesVal"] + v["RndOffAmt"]
    assert abs(val_sum - v["TotInvVal"]) <= 0.01

    synth_irn = "a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f90"
    rec_resp = await m5_client.post(
        f"/api/v1/tax/india/einvoice/{b2b['id']}/record-irn",
        json={
            "irn": synth_irn,
            "ack_no": "112600009988776",
            "ack_date": datetime.now(timezone.utc).isoformat(),
            "signed_qr_code": "SYNTHETIC_JWT_QR_PAYLOAD",
        },
    )
    assert rec_resp.status_code == 200, rec_resp.text

    # Editing an IRN-locked invoice MUST be blocked with HTTP 422 IRN_LOCKED_INVOICE
    patch_resp = await m5_client.patch(
        f"/api/v1/invoices/{b2b['id']}",
        json={"narration": "Attempt unauthorized edit"},
    )
    assert patch_resp.status_code == 422
    assert patch_resp.json()["error_code"] == "IRN_LOCKED_INVOICE"


# ---------------------------------------------------------------------------
# 7. India TDS Engine: 194C Cumulative Catch-Up, 194Q Excess, Sec 206AA & Cancel
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_tds_194c_cumulative_194q_excess_and_206aa_no_pan(
    m5_session: AsyncSession, m5_client: AsyncClient
) -> None:
    ctx = await _ctx(m5_session)
    slab0 = ctx["slabs"]["GST-0"].id
    pur_acct = ctx["ledgers"]["5001"].id
    cred_grp = ctx["groups"]["GRP-CRED"].id
    sec_194c_id = ctx["tds_sections"]["194C"].id
    sec_194q_id = ctx["tds_sections"]["194Q"].id

    # Subtest A1: Seeded 194C cumulative catch-up across 4 sub-30k bills -> 28+28+28+26 = 1,10,000
    contractor_id = await _create_ledger(
        m5_client,
        group_id=cred_grp,
        code="2081",
        name="Apex Civil Works Pvt. Ltd.",
        party_gstin="09AAACT1234A1ZZ",
        party_state_code="09",
        party_pan="AAACT1234A",
        deductee_type="COMPANY_OTHER",
    )
    for idx, amt in enumerate(("28000.0000", "28000.0000", "28000.0000"), start=1):
        res = await _post_inv(
            m5_client,
            {
                "invoice_type": "PURCHASE",
                "supply_type": "REGULAR",
                "invoice_date": f"2026-11-0{idx}",
                "party_ledger_id": contractor_id,
                "place_of_supply": "09",
                "tds_section_id": sec_194c_id,
                "supplier_invoice_no": f"CON-B{idx}",
                "lines": [
                    {
                        "account_ledger_id": pur_acct,
                        "description": f"Contract Work #{idx}",
                        "hsn_sac_code": "995411",
                        "uqc_code": "NA",
                        "quantity": "1.0000",
                        "unit_price": amt,
                        "tax_slab_id": slab0,
                    }
                ],
            },
        )
        assert res["tds_amount"] == "0.0000"

    bill4 = await _post_inv(
        m5_client,
        {
            "invoice_type": "PURCHASE",
            "supply_type": "REGULAR",
            "invoice_date": "2026-11-05",
            "party_ledger_id": contractor_id,
            "place_of_supply": "09",
            "tds_section_id": sec_194c_id,
            "supplier_invoice_no": "CON-B4",
            "lines": [
                {
                    "account_ledger_id": pur_acct,
                    "description": "Contract Work #4",
                    "hsn_sac_code": "995411",
                    "uqc_code": "NA",
                    "quantity": "1.0000",
                    "unit_price": "26000.0000",
                    "tax_slab_id": slab0,
                }
            ],
        },
    )
    # 2% on cumulative untaxed Rs 1,10,000.0000 = Rs 2,200.0000
    assert bill4["tds_amount"] == "2200.0000"
    assert bill4["net_payable_amount"] == "23800.0000"

    # Subtest A2: Custom-threshold section (single=0, annual=1,00,000, CUMULATIVE_FULL): 40k+40k+30k
    custom_sec_resp = await m5_client.post(
        "/api/v1/tax/india/tds/sections",
        json={
            "section_code": "194C-AGG",
            "description": "Contractor Aggregate Only",
            "rate_individual_huf": "1.0000",
            "rate_company_other": "2.0000",
            "rate_no_pan": "20.0000",
            "single_txn_threshold": "0.0000",
            "annual_agg_threshold": "100000.0000",
            "threshold_basis": "CUMULATIVE_FULL",
            "tds_payable_ledger_id": ctx["ledgers"]["2141"].id,
            "effective_from": "2026-04-01",
        },
    )
    assert custom_sec_resp.status_code == 201, custom_sec_resp.text
    sec_agg_id = custom_sec_resp.json()["id"]

    agg_vendor_id = await _create_ledger(
        m5_client,
        group_id=cred_grp,
        code="2082",
        name="Metro Erectors Co.",
        party_gstin="09AAACT1234A1ZZ",
        party_state_code="09",
        party_pan="AAACT1234A",
        deductee_type="COMPANY_OTHER",
    )
    for idx, amt in enumerate(("40000.0000", "40000.0000"), start=1):
        b = await _post_inv(
            m5_client,
            {
                "invoice_type": "PURCHASE",
                "supply_type": "REGULAR",
                "invoice_date": f"2026-11-0{idx}",
                "party_ledger_id": agg_vendor_id,
                "place_of_supply": "09",
                "tds_section_id": sec_agg_id,
                "supplier_invoice_no": f"AGG-{idx}",
                "lines": [
                    {
                        "account_ledger_id": pur_acct,
                        "description": f"Erection #{idx}",
                        "hsn_sac_code": "995411",
                        "uqc_code": "NA",
                        "quantity": "1.0000",
                        "unit_price": amt,
                        "tax_slab_id": slab0,
                    }
                ],
            },
        )
        assert b["tds_amount"] == "0.0000"

    agg_b3 = await _post_inv(
        m5_client,
        {
            "invoice_type": "PURCHASE",
            "supply_type": "REGULAR",
            "invoice_date": "2026-11-09",
            "party_ledger_id": agg_vendor_id,
            "place_of_supply": "09",
            "tds_section_id": sec_agg_id,
            "supplier_invoice_no": "AGG-3",
            "lines": [
                {
                    "account_ledger_id": pur_acct,
                    "description": "Erection #3",
                    "hsn_sac_code": "995411",
                    "uqc_code": "NA",
                    "quantity": "1.0000",
                    "unit_price": "30000.0000",
                    "tax_slab_id": slab0,
                }
            ],
        },
    )
    assert agg_b3["tds_amount"] == "2200.0000"

    # Subtest B: Section 194Q Excess-Over-50L Trigger
    q_vendor_id = await _create_ledger(
        m5_client,
        group_id=cred_grp,
        code="2083",
        name="National Copper Refineries",
        party_gstin="29AAACT9999K1Z8",
        party_state_code="29",
        party_pan="AAACT9999K",
        deductee_type="COMPANY_OTHER",
    )
    q1 = await _post_inv(
        m5_client,
        {
            "invoice_type": "PURCHASE",
            "supply_type": "REGULAR",
            "invoice_date": "2026-11-10",
            "party_ledger_id": q_vendor_id,
            "place_of_supply": "09",
            "tds_section_id": sec_194q_id,
            "supplier_invoice_no": "NCR-1",
            "lines": [
                {
                    "account_ledger_id": pur_acct,
                    "description": "Copper Cathode Lot 1",
                    "hsn_sac_code": "74031100",
                    "uqc_code": "KGS",
                    "quantity": "1000.0000",
                    "unit_price": "3000.0000",
                    "tax_slab_id": slab0,
                }
            ],
        },
    )
    assert q1["tds_amount"] == "0.0000"

    q2 = await _post_inv(
        m5_client,
        {
            "invoice_type": "PURCHASE",
            "supply_type": "REGULAR",
            "invoice_date": "2026-11-11",
            "party_ledger_id": q_vendor_id,
            "place_of_supply": "09",
            "tds_section_id": sec_194q_id,
            "supplier_invoice_no": "NCR-2",
            "lines": [
                {
                    "account_ledger_id": pur_acct,
                    "description": "Copper Cathode Lot 2",
                    "hsn_sac_code": "74031100",
                    "uqc_code": "KGS",
                    "quantity": "1000.0000",
                    "unit_price": "2500.0000",
                    "tax_slab_id": slab0,
                }
            ],
        },
    )
    assert q2["tds_amount"] == "500.0000"

    q3 = await _post_inv(
        m5_client,
        {
            "invoice_type": "PURCHASE",
            "supply_type": "REGULAR",
            "invoice_date": "2026-11-12",
            "party_ledger_id": q_vendor_id,
            "place_of_supply": "09",
            "tds_section_id": sec_194q_id,
            "supplier_invoice_no": "NCR-3",
            "lines": [
                {
                    "account_ledger_id": pur_acct,
                    "description": "Copper Cathode Lot 3",
                    "hsn_sac_code": "74031100",
                    "uqc_code": "KGS",
                    "quantity": "1000.0000",
                    "unit_price": "1000.0000",
                    "tax_slab_id": slab0,
                }
            ],
        },
    )
    assert q3["tds_amount"] == "1000.0000"

    # Subtest C: Section 206AA No-PAN 20% Fallback & Cancellation Consistency
    no_pan_vendor_id = await _create_ledger(
        m5_client,
        group_id=cred_grp,
        code="2084",
        name="Unregistered Transporter Without PAN",
        party_gstin=None,
        party_state_code="09",
        party_pan=None,
        deductee_type="INDIVIDUAL_HUF",
    )
    np_bill = await _post_inv(
        m5_client,
        {
            "invoice_type": "PURCHASE",
            "supply_type": "REGULAR",
            "invoice_date": "2026-11-15",
            "party_ledger_id": no_pan_vendor_id,
            "place_of_supply": "09",
            "tds_section_id": sec_194c_id,
            "supplier_invoice_no": "NP-001",
            "lines": [
                {
                    "account_ledger_id": pur_acct,
                    "description": "Freight Without PAN",
                    "hsn_sac_code": "996511",
                    "uqc_code": "NA",
                    "quantity": "1.0000",
                    "unit_price": "40000.0000",
                    "tax_slab_id": slab0,
                }
            ],
        },
    )
    assert np_bill["tds_amount"] == "8000.0000"

    ded_row = (
        await m5_session.execute(
            select(TdsDeduction).where(TdsDeduction.invoice_id == np_bill["id"])
        )
    ).scalar_one()
    assert ded_row.tds_rate_applied == Decimal("20.0000")
    assert ded_row.pan_available is False

    # Trial Balance stays balanced at 0.0000 difference after all TDS purchases
    tb1 = (await m5_client.get("/api/v1/reports/trial-balance")).json()
    assert tb1["difference"] == "0.0000"

    # Verify Form 26Q shows sec_206aa_flag before cancel
    f26_before = (
        await m5_client.get(
            f"/api/v1/tax/india/tds/form-26q?fiscal_year_id={ctx['fy'].id}&quarter=Q3"
        )
    ).json()
    assert any(r["invoice_id"] == np_bill["id"] and r["sec_206aa_flag"] for r in f26_before["rows"])

    # Cancel no-PAN bill -> TdsDeduction.is_cancelled = True, excluded from Challan 281 & 26Q
    can = await m5_client.post(
        f"/api/v1/invoices/{np_bill['id']}/cancel",
        json={"reason": "Duplicate bill entered"},
    )
    assert can.status_code == 200, can.text

    await m5_session.refresh(ded_row)
    assert ded_row.is_cancelled is True

    f26_after = (
        await m5_client.get(
            f"/api/v1/tax/india/tds/form-26q?fiscal_year_id={ctx['fy'].id}&quarter=Q3"
        )
    ).json()
    assert not any(r["invoice_id"] == np_bill["id"] for r in f26_after["rows"])

    ch281 = (await m5_client.get("/api/v1/tax/india/tds/challan-281/112026")).json()
    sec_194c_row = next(r for r in ch281["rows"] if r["section_code"] == "194C")
    assert sec_194c_row["total_tds"] == "2200.0000"

    tb2 = (await m5_client.get("/api/v1/reports/trial-balance")).json()
    assert tb2["difference"] == "0.0000"


@pytest.mark.asyncio
async def test_rule86b_cap_never_touches_cess_and_excludes_exempt_31c(
    m5_session: AsyncSession, m5_client: AsyncClient
) -> None:
    # 1. Pure solver proof: Cess pool stays independent of Rule 86B 99% cap
    res = solve_itc_setoff(
        output_normal=TaxHeads(
            igst=Decimal("0"),
            cgst=Decimal("50000"),
            sgst=Decimal("50000"),
            cess=Decimal("10000"),
        ),
        output_rcm=TaxHeads(),
        available_itc=TaxHeads(
            igst=Decimal("0"),
            cgst=Decimal("50000"),
            sgst=Decimal("50000"),
            cess=Decimal("10000"),
        ),
        monthly_taxable_turnover=Decimal("6000000.0000"),
    )
    assert res.rule_86b_triggered is True
    assert res.max_itc_cap == Decimal("99000.0000")
    assert res.cess_to_cess == Decimal("10000.0000")
    assert res.closing_itc.cess == Decimal("0.0000")
    assert res.cash_normal.cess == Decimal("0.0000")
    assert res.cash_normal.cgst + res.cash_normal.sgst == Decimal("1000.0000")

    # 2. HTTP GSTR-3B compute proof: 40L exempt/nil (GST-0) goes to Table 3.1(c), excluded from Rule 86B
    ctx = await _ctx(m5_session)
    slab0 = ctx["slabs"]["GST-0"].id
    slab18 = ctx["slabs"]["GST-18"].id
    sales_acct = ctx["ledgers"]["4001"].id
    cust = ctx["ledgers"]["1111"].id

    await _post_inv(
        m5_client,
        {
            "invoice_type": "SALES",
            "supply_type": "REGULAR",
            "invoice_date": "2026-11-18",
            "party_ledger_id": cust,
            "place_of_supply": "09",
            "lines": [
                {
                    "account_ledger_id": sales_acct,
                    "description": "Nil-Rated Exempt Agricultural Supply",
                    "hsn_sac_code": "10019910",
                    "uqc_code": "KGS",
                    "quantity": "1000.0000",
                    "unit_price": "4000.0000",
                    "tax_slab_id": slab0,
                }
            ],
        },
    )
    await _post_inv(
        m5_client,
        {
            "invoice_type": "SALES",
            "supply_type": "REGULAR",
            "invoice_date": "2026-11-19",
            "party_ledger_id": cust,
            "place_of_supply": "09",
            "lines": [
                {
                    "account_ledger_id": sales_acct,
                    "description": "Taxable Switchgear Supply",
                    "hsn_sac_code": "85371000",
                    "uqc_code": "NOS",
                    "quantity": "200.0000",
                    "unit_price": "10000.0000",
                    "tax_slab_id": slab18,
                }
            ],
        },
    )

    g3b = (await m5_client.get("/api/v1/tax/india/gstr3b/112026/compute")).json()
    assert g3b["table_3_1a"]["taxable_value"] == "2000000.0000"
    assert g3b["table_3_1c"]["taxable_value"] == "4000000.0000"
    assert g3b["setoff_matrix"]["rule_86b_triggered"] is False


@pytest.mark.asyncio
async def test_tds_challan_deposited_blocks_cancel_and_void_unblocks_headroom(
    m5_session: AsyncSession, m5_client: AsyncClient
) -> None:
    ctx = await _ctx(m5_session)
    slab0 = ctx["slabs"]["GST-0"].id
    pur_acct = ctx["ledgers"]["5001"].id
    cred_grp = ctx["groups"]["GRP-CRED"].id
    sec_194c_id = ctx["tds_sections"]["194C"].id

    v1 = await _create_ledger(
        m5_client,
        group_id=cred_grp,
        code="2091",
        name="Challan Locked Vendor",
        party_gstin="09AAACT1234A1ZZ",
        party_state_code="09",
        party_pan="AAACT1234A",
        deductee_type="COMPANY_OTHER",
    )
    inv_dep = await _post_inv(
        m5_client,
        {
            "invoice_type": "PURCHASE",
            "supply_type": "REGULAR",
            "invoice_date": "2026-11-10",
            "party_ledger_id": v1,
            "place_of_supply": "09",
            "tds_section_id": sec_194c_id,
            "supplier_invoice_no": "DEP-001",
            "lines": [
                {
                    "account_ledger_id": pur_acct,
                    "description": "Civil Contract",
                    "hsn_sac_code": "995411",
                    "uqc_code": "NA",
                    "quantity": "1.0000",
                    "unit_price": "120000.0000",
                    "tax_slab_id": slab0,
                }
            ],
        },
    )
    assert inv_dep["tds_amount"] == "2400.0000"
    ded_dep = (
        await m5_session.execute(
            select(TdsDeduction).where(TdsDeduction.invoice_id == inv_dep["id"])
        )
    ).scalar_one()

    ch_resp = await m5_client.patch(
        f"/api/v1/tax/india/tds/deductions/{ded_dep.id}/challan",
        json={
            "challan_no": "CHLN-9001",
            "bsr_code": "0510002",
            "challan_date": "2026-12-05",
        },
    )
    assert ch_resp.status_code == 200, ch_resp.text

    blocked_cancel = await m5_client.post(
        f"/api/v1/invoices/{inv_dep['id']}/cancel",
        json={"reason": "Attempt post-challan cancel"},
    )
    assert blocked_cancel.status_code == 422
    assert blocked_cancel.json()["error_code"] == "TDS_DEDUCTION_ALREADY_DEPOSITED"

    # Un-deposited deduction voids cleanly and restores full FY threshold headroom
    v2 = await _create_ledger(
        m5_client,
        group_id=cred_grp,
        code="2092",
        name="Voidable Headroom Vendor",
        party_gstin="09AAACT1234A1ZZ",
        party_state_code="09",
        party_pan="AAACT1234A",
        deductee_type="COMPANY_OTHER",
    )
    inv_void = await _post_inv(
        m5_client,
        {
            "invoice_type": "PURCHASE",
            "supply_type": "REGULAR",
            "invoice_date": "2026-11-11",
            "party_ledger_id": v2,
            "place_of_supply": "09",
            "tds_section_id": sec_194c_id,
            "supplier_invoice_no": "VOID-001",
            "lines": [
                {
                    "account_ledger_id": pur_acct,
                    "description": "Civil Contract Draft Error",
                    "hsn_sac_code": "995411",
                    "uqc_code": "NA",
                    "quantity": "1.0000",
                    "unit_price": "120000.0000",
                    "tax_slab_id": slab0,
                }
            ],
        },
    )
    ok_cancel = await m5_client.post(
        f"/api/v1/invoices/{inv_void['id']}/cancel",
        json={"reason": "Entered under wrong vendor"},
    )
    assert ok_cancel.status_code == 200, ok_cancel.text

    pv = (
        await m5_client.post(
            "/api/v1/tax/india/tds/preview",
            json={
                "vendor_ledger_id": v2,
                "tds_section_id": sec_194c_id,
                "gross_amount": "5000.0000",
                "deduction_date": "2026-11-12",
            },
        )
    ).json()
    assert pv["prior_gross"] == "0.0000"
    assert pv["prior_taxed_base"] == "0.0000"
    assert pv["is_triggered"] is False
