from __future__ import annotations

from collections.abc import AsyncGenerator
from datetime import date
from decimal import Decimal
import io
import json
from pathlib import Path

import openpyxl
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.database import Base, build_async_engine, get_db
from app.main import app
from app.models.audit import AuditEntityType, AuditLog
from app.models.company import Company, FiscalYear
from app.models.gst import GstTaxSlab
from app.models.ledger import AccountGroup, Ledger
from app.models.tax_compliance import (
    Gstr2bDocCategory,
    Gstr2bReconStatus,
    Gstr2bRecord,
    ImsAction,
    TdsSection,
)
from app.modules.tax_india.validators import compute_gstin_check_char
from tests.conftest import build_test_auth_headers
from app.seed.dummy_company import (
    SECOND_COMPANY_NAME,
    SEED_COMPANY_NAME,
    seed_dummy_company,
)


@pytest_asyncio.fixture
async def m7a_session(tmp_path: Path) -> AsyncGenerator[AsyncSession, None]:
    db_file = tmp_path / "test_m7a.db"
    engine = build_async_engine(f"sqlite+aiosqlite:///{db_file}", echo=False)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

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
async def m7a_client(m7a_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    headers = await build_test_auth_headers(m7a_session)

    async def _override_get_db() -> AsyncGenerator[AsyncSession, None]:
        yield m7a_session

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


def _valid_gstin(prefix14: str) -> str:
    return prefix14 + compute_gstin_check_char(prefix14)


# ---------------------------------------------------------------------------
# 1. YTD GST Recon, DRC-01B / DRC-01C, GSTR-2A Late Filers, Ledger Mirror, 413 & Audit
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ytd_recon_drc01b_drc01c_and_2a_late_filers(
    m7a_session: AsyncSession, m7a_client: AsyncClient
) -> None:
    ctx = await _company_ctx(m7a_session, SEED_COMPANY_NAME)
    cid = ctx["company"].id
    headers = {"X-Company-Id": str(cid)}

    # Upsert GSTR1_FILED for 102026
    r1 = await m7a_client.post(
        "/api/v1/tax/india/portal-snapshots/102026",
        headers=headers,
        json={
            "snapshot_type": "GSTR1_FILED",
            "filing_status": "FILED",
            "filing_date": "2026-11-11",
            "arn": "AA0911260011223",
            "outward_taxable": "100000.0000",
            "outward_igst": "18000.0000",
        },
    )
    assert r1.status_code == 200, r1.text

    # Upsert GSTR3B_FILED for 102026 (short outward discharge + excess ITC claimed)
    r3b = await m7a_client.post(
        "/api/v1/tax/india/portal-snapshots/102026",
        headers=headers,
        json={
            "snapshot_type": "GSTR3B_FILED",
            "filing_status": "FILED",
            "filing_date": "2026-11-20",
            "arn": "AB0911260099887",
            "outward_taxable": "80000.0000",
            "outward_igst": "14400.0000",
            "itc_igst": "12000.0000",
        },
    )
    assert r3b.status_code == 200, r3b.text

    # Seed one GSTR-2B record for 102026 (igst=9000.0000, SUP/26/001)
    sup_gstin = _valid_gstin("27AAACS1111A1Z")
    m7a_session.add(
        Gstr2bRecord(
            company_id=cid,
            return_period="102026",
            doc_category=Gstr2bDocCategory.B2B.value,
            supplier_gstin=sup_gstin,
            supplier_name="Supplier Alpha Pvt Ltd",
            invoice_no="SUP/26/001",
            invoice_date=date(2026, 10, 8),
            place_of_supply="09",
            taxable_value=Decimal("50000.0000"),
            igst_amount=Decimal("9000.0000"),
            invoice_value=Decimal("59000.0000"),
            itc_availability="Y",
            ims_action=ImsAction.A.value,
            recon_status=Gstr2bReconStatus.EXACT_MATCH.value,
        )
    )
    await m7a_session.commit()

    # Import GSTR-2A JSON containing SUP/26/001 AND late-filed SUP/26/002
    g2a_payload = {
        "b2b": [
            {
                "ctin": sup_gstin,
                "trdnm": "Supplier Alpha Pvt Ltd",
                "cfs": "Y",
                "inv": [
                    {
                        "inum": "SUP/26/001",
                        "idt": "08-10-2026",
                        "fldtr1": "2026-11-10",
                        "itms": [
                            {
                                "num": 1801,
                                "itm_det": {
                                    "txval": 50000,
                                    "iamt": 9000,
                                    "camt": 0,
                                    "samt": 0,
                                    "csamt": 0,
                                },
                            }
                        ],
                    },
                    {
                        "inum": "SUP/26/002",
                        "idt": "15-10-2026",
                        "fldtr1": "2026-11-15",
                        "itms": [
                            {
                                "num": 1801,
                                "itm_det": {
                                    "txval": 16666.67,
                                    "iamt": 3000,
                                    "camt": 0,
                                    "samt": 0,
                                    "csamt": 0,
                                },
                            }
                        ],
                    },
                ],
            }
        ]
    }
    r2a = await m7a_client.post(
        "/api/v1/tax/india/gstr2a/102026/import-json",
        headers=headers,
        json=g2a_payload,
    )
    assert r2a.status_code == 200, r2a.text
    assert r2a.json()["imported_count"] == 2

    # Upsert PORTAL_LEDGER snapshot
    r_pl = await m7a_client.post(
        "/api/v1/tax/india/portal-snapshots/102026",
        headers=headers,
        json={
            "snapshot_type": "PORTAL_LEDGER",
            "filing_status": "FILED",
            "cash_ledger_balance": "25000.0000",
            "credit_ledger_balance": "12000.0000",
            "liability_ledger_balance": "0.0000",
        },
    )
    assert r_pl.status_code == 200, r_pl.text

    # Call GET /ytd-recon
    ytd_resp = await m7a_client.get("/api/v1/tax/india/ytd-recon", headers=headers)
    assert ytd_resp.status_code == 200, ytd_resp.text
    ytd = ytd_resp.json()

    assert len(ytd["months"]) == 12
    assert ytd["months"][0]["period_mmyyyy"] == "042026"
    assert ytd["months"][-1]["period_mmyyyy"] == "032027"

    oct_row = next(m for m in ytd["months"] if m["period_mmyyyy"] == "102026")
    assert oct_row["diff_1_vs_3b_tax"] == "3600.0000"
    assert oct_row["drc_01b_risk"] is True
    assert "102026" in ytd["drc_01b_risk_months"]

    assert oct_row["diff_3b_vs_2b_itc"] == "3000.0000"
    assert oct_row["drc_01c_risk"] is True
    assert "102026" in ytd["drc_01c_risk_months"]

    late_nums = [x["invoice_number"] for x in ytd["late_filing_2a_only"]]
    assert "SUP/26/002" in late_nums
    assert "SUP/26/001" not in late_nums
    late_002 = next(
        x for x in ytd["late_filing_2a_only"] if x["invoice_number"] == "SUP/26/002"
    )
    assert late_002["total_itc"] == "3000.0000"

    cash_mirror = ytd["portal_ledger_mirror"]["cash"]
    assert cash_mirror["portal_balance"] == "25000.0000"
    assert Decimal(cash_mirror["variance"]) == (
        Decimal(cash_mirror["portal_balance"]) - Decimal(cash_mirror["books_gl_balance"])
    )

    # Assert 5 MB HTTP 413 guard on both endpoints
    oversized = b"{" + (b" " * (5 * 1024 * 1024 + 64)) + b"}"
    r_big_snap = await m7a_client.post(
        "/api/v1/tax/india/portal-snapshots/102026",
        headers=headers,
        files={"file": ("big.json", oversized, "application/json")},
        data={"snapshot_type": "GSTR1_FILED"},
    )
    assert r_big_snap.status_code == 413

    r_big_2a = await m7a_client.post(
        "/api/v1/tax/india/gstr2a/102026/import-json",
        headers=headers,
        files={"file": ("big2a.json", oversized, "application/json")},
    )
    assert r_big_2a.status_code == 413

    # Assert audit_logs recorded GST_PORTAL_SNAPSHOT
    audit_rows = (
        await m7a_session.execute(
            select(AuditLog).where(
                AuditLog.company_id == cid,
                AuditLog.entity_type == AuditEntityType.GST_PORTAL_SNAPSHOT.value,
            )
        )
    ).scalars().all()
    assert len(audit_rows) >= 3


# ---------------------------------------------------------------------------
# 2. Auto GSTR-9 & GSTR-9C Tie-Out + 3-Sheet .xlsx Export
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_gstr9_and_gstr9c_tieout_and_xlsx_export(
    m7a_session: AsyncSession, m7a_client: AsyncClient
) -> None:
    # Bootstrap a clean Indian company where all sales & purchases flow strictly through Invoices
    c_gstin = _valid_gstin("09AAACG1234K1Z")
    comp_resp = await m7a_client.post(
        "/api/v1/companies",
        json={
            "name": "Ganga Switchgear Pvt. Ltd.",
            "legal_name": "Ganga Switchgear Pvt. Ltd.",
            "gstin": c_gstin,
            "state_code": "09",
            "fy_start_year": 2026,
            "address": "Noida Sector 62, UP",
        },
    )
    assert comp_resp.status_code == 201, comp_resp.text
    cid = comp_resp.json()["id"]
    headers = {"X-Company-Id": str(cid)}

    ctx = await _company_ctx(m7a_session, "Ganga Switchgear Pvt. Ltd.")
    sales_acct = ctx["ledgers"]["4010"].id
    pur_acct = ctx["ledgers"]["5010"].id
    slab18 = ctx["slabs"]["GST-18"].id

    # Create UP customer (intra-state), MH customer (inter-state), and UP vendor
    cust_up_resp = await m7a_client.post(
        "/api/v1/ledgers",
        headers=headers,
        json={
            "group_id": ctx["groups"]["GRP-DEBT"].id,
            "code": "1151",
            "name": "Noida Panels Co",
            "opening_balance": "0.0000",
            "opening_dr_cr": "DR",
            "party_gstin": _valid_gstin("09AAACN1111A1Z"),
            "party_state_code": "09",
        },
    )
    assert cust_up_resp.status_code == 201, cust_up_resp.text
    cust_up = cust_up_resp.json()["id"]

    cust_mh_resp = await m7a_client.post(
        "/api/v1/ledgers",
        headers=headers,
        json={
            "group_id": ctx["groups"]["GRP-DEBT"].id,
            "code": "1152",
            "name": "Mumbai Infra Corp",
            "opening_balance": "0.0000",
            "opening_dr_cr": "DR",
            "party_gstin": _valid_gstin("27AAACM2222B1Z"),
            "party_state_code": "27",
        },
    )
    assert cust_mh_resp.status_code == 201, cust_mh_resp.text
    cust_mh = cust_mh_resp.json()["id"]

    vend_up_resp = await m7a_client.post(
        "/api/v1/ledgers",
        headers=headers,
        json={
            "group_id": ctx["groups"]["GRP-CRED"].id,
            "code": "2051",
            "name": "UP Copper Suppliers",
            "opening_balance": "0.0000",
            "opening_dr_cr": "CR",
            "party_gstin": _valid_gstin("09AAACU3333C1Z"),
            "party_state_code": "09",
        },
    )
    assert vend_up_resp.status_code == 201, vend_up_resp.text
    vend_up = vend_up_resp.json()["id"]

    # 1. Intra-state Sales (100,000 + 9% CGST + 9% SGST)
    s1 = await m7a_client.post(
        "/api/v1/invoices",
        headers=headers,
        json={
            "invoice_type": "SALES",
            "supply_type": "REGULAR",
            "invoice_date": "2026-10-10",
            "party_ledger_id": cust_up,
            "place_of_supply": "09",
            "lines": [
                {
                    "account_ledger_id": sales_acct,
                    "description": "Control Panel 100A",
                    "hsn_sac_code": "85371000",
                    "uqc_code": "NOS",
                    "quantity": "10.0000",
                    "unit_price": "10000.0000",
                    "tax_slab_id": slab18,
                }
            ],
        },
    )
    assert s1.status_code == 201, s1.text
    s1_id = s1.json()["id"]

    # 2. Inter-state Sales (50,000 + 18% IGST)
    s2 = await m7a_client.post(
        "/api/v1/invoices",
        headers=headers,
        json={
            "invoice_type": "SALES",
            "supply_type": "REGULAR",
            "invoice_date": "2026-11-05",
            "party_ledger_id": cust_mh,
            "place_of_supply": "27",
            "lines": [
                {
                    "account_ledger_id": sales_acct,
                    "description": "Busbar Set",
                    "hsn_sac_code": "85444290",
                    "uqc_code": "NOS",
                    "quantity": "5.0000",
                    "unit_price": "10000.0000",
                    "tax_slab_id": slab18,
                }
            ],
        },
    )
    assert s2.status_code == 201, s2.text

    # 3. Credit Note against s1 (20,000 + 3,600 tax)
    cn = await m7a_client.post(
        "/api/v1/invoices",
        headers=headers,
        json={
            "invoice_type": "CREDIT_NOTE",
            "supply_type": "REGULAR",
            "invoice_date": "2026-11-12",
            "party_ledger_id": cust_up,
            "original_invoice_id": s1_id,
            "place_of_supply": "09",
            "lines": [
                {
                    "account_ledger_id": sales_acct,
                    "description": "Returned Control Panel",
                    "hsn_sac_code": "85371000",
                    "uqc_code": "NOS",
                    "quantity": "2.0000",
                    "unit_price": "10000.0000",
                    "tax_slab_id": slab18,
                }
            ],
        },
    )
    assert cn.status_code == 201, cn.text

    # 4. Purchase Invoice with 1 eligible line (40,000 + 7,200) and 1 Sec 17(5) ineligible line (10,000 + 1,800)
    p1 = await m7a_client.post(
        "/api/v1/invoices",
        headers=headers,
        json={
            "invoice_type": "PURCHASE",
            "supply_type": "REGULAR",
            "invoice_date": "2026-10-15",
            "party_ledger_id": vend_up,
            "supplier_invoice_no": "UCS/26/101",
            "supplier_invoice_date": "2026-10-15",
            "place_of_supply": "09",
            "lines": [
                {
                    "account_ledger_id": pur_acct,
                    "description": "Copper Busbar Raw Material",
                    "hsn_sac_code": "74091100",
                    "uqc_code": "KGS",
                    "quantity": "40.0000",
                    "unit_price": "1000.0000",
                    "tax_slab_id": slab18,
                    "is_itc_eligible": True,
                },
                {
                    "account_ledger_id": pur_acct,
                    "description": "Canteen Catering Sec 17(5)",
                    "hsn_sac_code": "996331",
                    "uqc_code": "NA",
                    "quantity": "1.0000",
                    "unit_price": "10000.0000",
                    "tax_slab_id": slab18,
                    "is_itc_eligible": False,
                },
            ],
        },
    )
    assert p1.status_code == 201, p1.text

    # Compare P&L and GSTR-9/9C
    pl_resp = await m7a_client.get("/api/v1/reports/profit-loss", headers=headers)
    assert pl_resp.status_code == 200
    pl_direct_inc = Decimal(pl_resp.json()["total_direct_income"])

    g9_resp = await m7a_client.get("/api/v1/tax/india/gstr9", headers=headers)
    assert g9_resp.status_code == 200, g9_resp.text
    g9_data = g9_resp.json()

    assert Decimal(g9_data["gstr9c"]["table_5"]["audited_turnover_pnl"]) == pl_direct_inc
    assert g9_data["gstr9c"]["table_5"]["unreconciled_turnover"] == "0.0000"
    assert g9_data["gstr9"]["table_7"]["sec_17_5_blocked_total"] == "1800.0000"
    assert g9_data["gstr9c"]["table_12"]["unreconciled_itc"] == "0.0000"

    hsn_sum_tx = sum(
        (Decimal(r["taxable_value"]) for r in g9_data["gstr9"]["table_17_hsn"]),
        Decimal("0.0000"),
    )
    expected_turnover = Decimal(
        g9_data["gstr9"]["table_4"]["net_taxable_excluding_rcm"]
    ) + Decimal(g9_data["gstr9"]["table_5"]["subtotal_taxable"])
    assert hsn_sum_tx == expected_turnover

    # Export 3-sheet .xlsx
    xlsx_resp = await m7a_client.get(
        "/api/v1/tax/india/gstr9/export-xlsx", headers=headers
    )
    assert xlsx_resp.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_resp.content), data_only=False)
    assert wb.sheetnames == [
        "GSTR-9 Summary",
        "GSTR-9C Turnover & ITC Recon",
        "Table 17 HSN",
    ]
    ws_hsn = wb["Table 17 HSN"]
    assert isinstance(ws_hsn["E6"].value, (int, float))
    assert str(ws_hsn["E8"].value).startswith("=SUM(")


# ---------------------------------------------------------------------------
# 3. Multi-Company CA Compliance Board & Strict Tenant Isolation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ca_compliance_board_and_tenant_isolation(
    m7a_session: AsyncSession, m7a_client: AsyncClient
) -> None:
    ctx_a = await _company_ctx(m7a_session, SEED_COMPANY_NAME)
    ctx_b = await _company_ctx(m7a_session, SECOND_COMPANY_NAME)
    cid_a = ctx_a["company"].id
    cid_b = ctx_b["company"].id

    # Mark Company A GSTR-1 as FILED for 102026; leave Company B unfiled
    r_snap = await m7a_client.post(
        "/api/v1/tax/india/portal-snapshots/102026",
        headers={"X-Company-Id": str(cid_a)},
        json={
            "snapshot_type": "GSTR1_FILED",
            "filing_status": "FILED",
            "filing_date": "2026-11-11",
            "arn": "AA0911260000001",
            "outward_taxable": "540000.0000",
            "outward_igst": "54000.0000",
        },
    )
    assert r_snap.status_code == 200, r_snap.text

    board_resp = await m7a_client.get(
        "/api/v1/tax/india/ca-compliance-board?period_mmyyyy=102026"
    )
    assert board_resp.status_code == 200, board_resp.text
    board = board_resp.json()

    rows_by_cid = {c["company_id"]: c for c in board["companies"]}
    assert cid_a in rows_by_cid and cid_b in rows_by_cid
    assert rows_by_cid[cid_a]["gstr1"]["status"] == "FILED"
    assert rows_by_cid[cid_b]["gstr1"]["status"] in (
        "PENDING",
        "OVERDUE",
        "IN_PROGRESS",
    )

    # Verify Company B YTD recon has ZERO snapshots from Company A
    ytd_b = await m7a_client.get(
        "/api/v1/tax/india/ytd-recon",
        headers={"X-Company-Id": str(cid_b)},
    )
    assert ytd_b.status_code == 200
    oct_b = next(m for m in ytd_b.json()["months"] if m["period_mmyyyy"] == "102026")
    assert oct_b["gstr1_status"] == "PENDING"
    assert oct_b["gstr1_taxable"] == "0.0000"

    # Verify Company B Columnar Register contains ZERO vouchers from Company A
    col_b = await m7a_client.get(
        "/api/v1/reports/columnar-register?register_type=SALES",
        headers={"X-Company-Id": str(cid_b)},
    )
    assert col_b.status_code == 200
    party_names_b = {r["party_name"] for r in col_b.json()["rows"]}
    assert "Apex Industrial Electricals Pvt. Ltd." not in party_names_b


# ---------------------------------------------------------------------------
# 4. Tally F8 Columnar Register Sales & Purchase Pivot Math
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_columnar_register_sales_and_purchase_pivot_math(
    m7a_session: AsyncSession, m7a_client: AsyncClient
) -> None:
    ctx = await _company_ctx(m7a_session, SEED_COMPANY_NAME)
    headers = {"X-Company-Id": str(ctx["company"].id)}
    ledgers = ctx["ledgers"]

    # Post Sales voucher: Taxable 100,000 + CGST 9,000 + SGST 9,000 + Round Off +0.50 = Gross 118,000.50
    v_sale = await m7a_client.post(
        "/api/v1/vouchers",
        headers=headers,
        json={
            "voucher_type": "SALES",
            "voucher_date": "2026-12-01",
            "reference_no": "COL-SAL-01",
            "narration": "Columnar Sales Test with Round Off",
            "lines": [
                {"ledger_id": ledgers["1101"].id, "debit_amount": "118000.5000", "credit_amount": "0.0000"},
                {"ledger_id": ledgers["4001"].id, "debit_amount": "0.0000", "credit_amount": "100000.0000"},
                {"ledger_id": ledgers["2101"].id, "debit_amount": "0.0000", "credit_amount": "9000.0000"},
                {"ledger_id": ledgers["2102"].id, "debit_amount": "0.0000", "credit_amount": "9000.0000"},
                {"ledger_id": ledgers["5301"].id, "debit_amount": "0.0000", "credit_amount": "0.5000"},
            ],
        },
    )
    assert v_sale.status_code == 201, v_sale.text

    # Post Purchase voucher with TDS: Taxable 50,000 + Input IGST 9,000 - TDS 1,000 = Gross Payable 58,000
    v_pur = await m7a_client.post(
        "/api/v1/vouchers",
        headers=headers,
        json={
            "voucher_type": "PURCHASE",
            "voucher_date": "2026-12-02",
            "reference_no": "COL-PUR-01",
            "narration": "Columnar Purchase Test with TDS 194C",
            "lines": [
                {"ledger_id": ledgers["5001"].id, "debit_amount": "50000.0000", "credit_amount": "0.0000"},
                {"ledger_id": ledgers["2113"].id, "debit_amount": "9000.0000", "credit_amount": "0.0000"},
                {"ledger_id": ledgers["2141"].id, "debit_amount": "0.0000", "credit_amount": "1000.0000"},
                {"ledger_id": ledgers["2001"].id, "debit_amount": "0.0000", "credit_amount": "58000.0000"},
            ],
        },
    )
    assert v_pur.status_code == 201, v_pur.text

    sal_col_resp = await m7a_client.get(
        "/api/v1/reports/columnar-register"
        "?register_type=SALES&include_gstin=true&include_pan=true&include_narration=true",
        headers=headers,
    )
    assert sal_col_resp.status_code == 200, sal_col_resp.text
    sal_col = sal_col_resp.json()
    assert len(sal_col["rows"]) >= 1

    sum_gross_rows = Decimal("0.0000")
    for row in sal_col["rows"]:
        dyn_sum = sum(
            (Decimal(v) for v in row["dynamic_values"].values()),
            Decimal("0.0000"),
        )
        assert dyn_sum == Decimal(row["gross_total"])
        sum_gross_rows += Decimal(row["gross_total"])
    assert sum_gross_rows == Decimal(sal_col["totals"]["gross_total"])

    pur_col_resp = await m7a_client.get(
        "/api/v1/reports/columnar-register"
        "?register_type=PURCHASE&from_date=2026-12-02&to_date=2026-12-02&include_gstr2b_status=true",
        headers=headers,
    )
    assert pur_col_resp.status_code == 200, pur_col_resp.text
    pur_col = pur_col_resp.json()
    assert len(pur_col["rows"]) == 1
    pur_row = pur_col["rows"][0]
    tds_key = f"ldg_{ledgers['2141'].id}"
    assert pur_row["dynamic_values"][tds_key] == "-1000.0000"
    assert sum(
        (Decimal(v) for v in pur_row["dynamic_values"].values()),
        Decimal("0.0000"),
    ) == Decimal("58000.0000")
    assert pur_row["gross_total"] == "58000.0000"


# ---------------------------------------------------------------------------
# 5. Universal Excel & CSV Export: Numeric Cells, =SUM(), Freeze Panes & Injection Defense
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_universal_excel_export_numeric_cells_sum_formulas_and_injection_defense(
    m7a_session: AsyncSession, m7a_client: AsyncClient
) -> None:
    ctx = await _company_ctx(m7a_session, SEED_COMPANY_NAME)
    headers = {"X-Company-Id": str(ctx["company"].id)}
    ledgers = ctx["ledgers"]

    malicious_narr = '=HYPERLINK("http://evil.example","Click")'
    malicious_note = "+SUM(A1:A5)"
    v_resp = await m7a_client.post(
        "/api/v1/vouchers",
        headers=headers,
        json={
            "voucher_type": "JOURNAL",
            "voucher_date": "2026-12-03",
            "reference_no": "SEC-TEST-01",
            "narration": malicious_narr,
            "lines": [
                {
                    "ledger_id": ledgers["5201"].id,
                    "debit_amount": "1500.0000",
                    "credit_amount": "0.0000",
                    "line_narration": malicious_note,
                },
                {
                    "ledger_id": ledgers["1001"].id,
                    "debit_amount": "0.0000",
                    "credit_amount": "1500.0000",
                },
            ],
        },
    )
    assert v_resp.status_code == 201, v_resp.text

    xlsx_resp = await m7a_client.post(
        "/api/v1/reports/export",
        headers=headers,
        json={
            "report_type": "DAY_BOOK",
            "format": "XLSX",
            "preset": "CA_AUDIT_DETAILED",
            "from_date": "2026-12-03",
            "to_date": "2026-12-03",
        },
    )
    assert xlsx_resp.status_code == 200
    assert (
        xlsx_resp.headers["content-type"]
        == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert xlsx_resp.headers["content-disposition"].endswith('.xlsx"')

    wb = openpyxl.load_workbook(io.BytesIO(xlsx_resp.content), data_only=False)
    ws = wb.active
    assert ws.freeze_panes is not None

    # Find header columns in row 5
    headers_map = {ws.cell(row=5, column=c).value: c for c in range(1, ws.max_column + 1)}
    dr_col = headers_map["Debit (₹)"]
    cr_col = headers_map["Credit (₹)"]
    narr_col = headers_map["Narration"]

    dr_cell = ws.cell(row=6, column=dr_col)
    cr_cell = ws.cell(row=7, column=cr_col)
    assert isinstance(dr_cell.value, (int, float))
    assert dr_cell.number_format == "#,##,##0.00"
    assert isinstance(cr_cell.value, (int, float))
    assert cr_cell.number_format == "#,##,##0.00"

    footer_row = ws.max_row
    assert str(ws.cell(row=footer_row, column=dr_col).value).startswith("=SUM(")
    assert str(ws.cell(row=footer_row, column=cr_col).value).startswith("=SUM(")

    narr_val = str(ws.cell(row=6, column=narr_col).value)
    assert narr_val.startswith("'=HYPERLINK(")
    assert not narr_val.startswith("=HYPERLINK(")

    # Companion CSV check
    csv_resp = await m7a_client.post(
        "/api/v1/reports/export",
        headers=headers,
        json={
            "report_type": "DAY_BOOK",
            "format": "CSV",
            "preset": "CA_AUDIT_DETAILED",
            "from_date": "2026-12-03",
            "to_date": "2026-12-03",
        },
    )
    assert csv_resp.status_code == 200
    csv_text = csv_resp.content.decode("utf-8-sig")
    assert "'=HYPERLINK(" in csv_text


# ---------------------------------------------------------------------------
# 6. Multi-Ledger Audit Pack (.xlsx): Index Hyperlinks & Sheet Name Sanitization
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_multi_ledger_audit_pack_xlsx_sheets_and_long_name_sanitization(
    m7a_session: AsyncSession, m7a_client: AsyncClient
) -> None:
    ctx = await _company_ctx(m7a_session, SEED_COMPANY_NAME)
    headers = {"X-Company-Id": str(ctx["company"].id)}
    ind_exp_grp_id = ctx["groups"]["GRP-IEXP"].id

    # Create two colliding 35+ char ledgers with forbidden Excel chars
    l1_resp = await m7a_client.post(
        "/api/v1/ledgers",
        headers=headers,
        json={
            "group_id": ind_exp_grp_id,
            "code": "5291",
            "name": "Office Maintenance & Utility Expense [North/Unit:1]",
            "opening_balance": "0.0000",
            "opening_dr_cr": "DR",
        },
    )
    assert l1_resp.status_code == 201, l1_resp.text
    l1_id = l1_resp.json()["id"]

    l2_resp = await m7a_client.post(
        "/api/v1/ledgers",
        headers=headers,
        json={
            "group_id": ind_exp_grp_id,
            "code": "5292",
            "name": "Office Maintenance & Utility Expense [North/Unit:2]",
            "opening_balance": "0.0000",
            "opening_dr_cr": "DR",
        },
    )
    assert l2_resp.status_code == 201, l2_resp.text
    l2_id = l2_resp.json()["id"]

    # Post balanced voucher touching both ledgers
    v_resp = await m7a_client.post(
        "/api/v1/vouchers",
        headers=headers,
        json={
            "voucher_type": "JOURNAL",
            "voucher_date": "2026-12-04",
            "reference_no": "PACK-01",
            "narration": "Audit pack allocation across units",
            "lines": [
                {"ledger_id": l1_id, "debit_amount": "5000.0000", "credit_amount": "0.0000"},
                {"ledger_id": l2_id, "debit_amount": "3000.0000", "credit_amount": "0.0000"},
                {"ledger_id": ctx["ledgers"]["1001"].id, "debit_amount": "0.0000", "credit_amount": "8000.0000"},
            ],
        },
    )
    assert v_resp.status_code == 201, v_resp.text

    pack_resp = await m7a_client.post(
        "/api/v1/reports/audit-pack-xlsx",
        headers=headers,
        json={
            "group_id": ind_exp_grp_id,
            "include_narration": True,
            "include_zero_ledgers": False,
        },
    )
    assert pack_resp.status_code == 200, pack_resp.text

    wb = openpyxl.load_workbook(io.BytesIO(pack_resp.content), data_only=False)
    assert wb.sheetnames[0] == "Index & Summary"
    assert len(wb.sheetnames) >= 3  # Index + at least 5201, 5291, 5292

    forbidden = set("[]:*?/\\")
    for sname in wb.sheetnames:
        assert len(sname) <= 31
        assert not (set(sname) & forbidden)

    ws_idx = wb["Index & Summary"]
    headers_map = {ws_idx.cell(row=5, column=c).value: c for c in range(1, ws_idx.max_column + 1)}
    link_col = headers_map["Go To Sheet"]
    op_dr_col = headers_map["Opening Dr (₹)"]

    linked_rows = 0
    for r in range(6, ws_idx.max_row):
        cell = ws_idx.cell(row=r, column=link_col)
        if cell.hyperlink is not None:
            linked_rows += 1
            target = str(cell.hyperlink.target or "")
            assert target.startswith("#'")
            sheet_ref = target.split("#'", 1)[1].split("'!", 1)[0].replace("''", "'")
            assert sheet_ref in wb.sheetnames
    assert linked_rows == len(wb.sheetnames) - 1

    footer_cell = ws_idx.cell(row=ws_idx.max_row, column=op_dr_col)
    assert str(footer_cell.value).startswith("=SUM(")
