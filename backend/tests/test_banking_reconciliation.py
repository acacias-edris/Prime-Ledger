from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.banking import (
    BankAccount,
    BankStatementLine,
    CsvPreset,
    MatchMethod,
    PaymentMode,
    ReconciliationMatch,
    StatementLineStatus,
)
from app.models.company import Company
from app.models.ledger import Ledger, Voucher, VoucherLine
from app.modules.banking.parser import IndianBankCsvParser, sanitize_csv_cell
from app.seed.dummy_company import seed_dummy_company

FIXTURE_CSV = Path(__file__).resolve().parent / "fixtures" / "synthetic_hdfc_statement.csv"


async def _get_seeded_bank_account(client: AsyncClient) -> dict:
    resp = await client.get("/api/v1/banking/accounts")
    assert resp.status_code == 200, resp.text
    accounts = resp.json()
    assert len(accounts) >= 1
    return next(a for a in accounts if a["ledger_code"] == "1010")


async def _get_ledgers_by_code(client: AsyncClient) -> dict[str, dict]:
    resp = await client.get("/api/v1/ledgers")
    assert resp.status_code == 200, resp.text
    return {l["code"]: l for l in resp.json()}


@pytest.mark.asyncio
async def test_csv_parser_indian_banks_formats_and_size_guard(
    client: AsyncClient,
) -> None:
    """Tests HDFC/SBI/ICICI/Axis CSV parsing, regex ref extraction, >5MB 413 guard, and formula neutralization."""
    parser = IndianBankCsvParser()

    # 1. Synthetic HDFC fixture (6-line preamble, ******** dividers, Indian commas, summary footer)
    hdfc_bytes = FIXTURE_CSV.read_bytes()
    hdfc_rows = parser.parse(hdfc_bytes, preset=CsvPreset.HDFC)
    assert len(hdfc_rows) == 11
    assert hdfc_rows[0].txn_date == date(2026, 10, 5)
    assert hdfc_rows[0].deposit == Decimal("50000.0000")
    assert hdfc_rows[0].extracted_ref == "SLIP-4011"

    neft_row = hdfc_rows[1]
    assert neft_row.payment_mode == PaymentMode.NEFT
    assert neft_row.extracted_ref == "HDFCN5202610181104"
    assert neft_row.withdrawal == Decimal("250000.0000")

    imps_row = hdfc_rows[3]
    assert imps_row.payment_mode == PaymentMode.IMPS
    assert imps_row.extracted_ref == "630911223344"

    upi_row = hdfc_rows[5]
    assert upi_row.payment_mode == PaymentMode.UPI
    assert upi_row.extracted_ref == "628812345678"
    assert upi_row.deposit == Decimal("125000.5000")

    chq_row = hdfc_rows[6]
    assert chq_row.payment_mode == PaymentMode.CHEQUE
    assert chq_row.extracted_ref == "451234"
    assert chq_row.withdrawal == Decimal("15000.0000")

    # 2. SBI DD-MMM-YYYY format with UTF-8 BOM
    sbi_csv = (
        "\ufeffAccount Statement - SBI\n"
        "Txn Date,Value Date,Description,Ref No./Cheque No.,Debit,Credit,Balance\n"
        '15-Oct-2026,15-Oct-2026,RTGS-SBINR52026101500123456-SUPPLIER,SBINR52026101500123456,"1,10,000.00",,"4,50,000.00 Cr"\n'
        '16 Oct 2026,16 Oct 2026,UPI/DR/711223344556/VENDOR/OK,,500.00,,449500.00\n'
    ).encode("utf-8")
    sbi_rows = parser.parse(sbi_csv, preset=CsvPreset.SBI)
    assert len(sbi_rows) == 2
    assert sbi_rows[0].payment_mode == PaymentMode.RTGS
    assert sbi_rows[0].extracted_ref == "SBINR52026101500123456"
    assert sbi_rows[0].withdrawal == Decimal("110000.0000")
    assert sbi_rows[0].closing_balance == Decimal("450000.0000")
    assert sbi_rows[1].payment_mode == PaymentMode.UPI
    assert sbi_rows[1].extracted_ref == "711223344556"

    # 3. ICICI reverse-chronological single Amount + DR/CR flag
    icici_csv = (
        "Transaction Date,Transaction Remarks,Cheque Number,Transaction Amount(INR),Cr/Dr,Balance(INR)\n"
        '20/11/2026,UPI/CR/998877665544/CLIENT,,25000.00,CR,"5,25,000.00"\n'
        '10/11/2026,CLG CHEQUE 0000987654,0000987654,"12,500.00",DR,"5,00,000.00"\n'
    ).encode("utf-8")
    icici_rows = parser.parse(icici_csv, preset=CsvPreset.ICICI)
    assert len(icici_rows) == 2
    # Must be normalized to chronological ascending order
    assert icici_rows[0].txn_date == date(2026, 11, 10)
    assert icici_rows[0].withdrawal == Decimal("12500.0000")
    assert icici_rows[0].payment_mode == PaymentMode.CHEQUE
    assert icici_rows[0].extracted_ref == "987654"
    assert icici_rows[1].txn_date == date(2026, 11, 20)
    assert icici_rows[1].deposit == Decimal("25000.0000")
    assert icici_rows[1].extracted_ref == "998877665544"

    # 4. Axis cp1252 encoded bytes with smart-dash (0x96 byte via U+2013) and £ symbol
    axis_text = (
        "Tran Date,Particulars,Chq No,Debit,Credit,Balance\n"
        "14-11-2026,NEFT/ICICH26288998877 \u2013 GBP FX FEE \xa3 10,,1050.00,,48950.00\n"
    )
    axis_bytes = axis_text.encode("cp1252")
    assert b"\x96" in axis_bytes
    axis_rows = parser.parse(axis_bytes, preset=CsvPreset.AXIS)
    assert len(axis_rows) == 1
    assert axis_rows[0].payment_mode == PaymentMode.NEFT
    assert axis_rows[0].extracted_ref == "ICICH26288998877"
    assert axis_rows[0].withdrawal == Decimal("1050.0000")

    # 5. Streaming > 5 MB size guard -> HTTP 413
    account = await _get_seeded_bank_account(client)
    oversized = b"Date,Narration,Withdrawal,Deposit\n" + (b"01/11/2026,TEST,100.00,0\n" * 220000)
    assert len(oversized) > 5 * 1024 * 1024
    resp_413 = await client.post(
        f"/api/v1/banking/accounts/{account['id']}/import-csv",
        files={"file": ("huge.csv", oversized, "text/csv")},
        data={"preset": "AUTO"},
    )
    assert resp_413.status_code == 413, resp_413.text
    assert resp_413.json()["error_code"] == "PAYLOAD_TOO_LARGE"

    # 6. CSV export formula-injection sanitization
    assert sanitize_csv_cell("=CMD|' /C calc'!A0") == "'=CMD|' /C calc'!A0"
    assert sanitize_csv_cell("+SUM(A1:A2)") == "'+SUM(A1:A2)"
    assert sanitize_csv_cell("-2+3") == "'-2+3"
    assert sanitize_csv_cell("@SUM(1,2)") == "'@SUM(1,2)"
    assert sanitize_csv_cell("-1250.0000", is_numeric=True) == "-1250.0000"


@pytest.mark.asyncio
async def test_idempotent_csv_reupload_and_identical_intraday_charges(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    """Verifies identical intra-day charges both insert via occurrence_seq while re-uploads yield 0 duplicates."""
    # Re-seed idempotency check
    rerun = await seed_dummy_company(db_session)
    assert rerun["bank_accounts_created"] == 0

    account = await _get_seeded_bank_account(client)
    csv_bytes = FIXTURE_CSV.read_bytes()

    res1 = await client.post(
        f"/api/v1/banking/accounts/{account['id']}/import-csv",
        files={"file": ("hdfc.csv", csv_bytes, "text/csv")},
        data={"preset": "HDFC", "auto_reconcile": "false"},
    )
    assert res1.status_code == 201, res1.text
    b1 = res1.json()
    assert b1["total_parsed"] == 11
    assert b1["inserted_rows"] == 11
    assert b1["skipped_duplicates"] == 0

    # Verify both identical ₹118.00 intra-day charges were inserted
    lines_resp = await client.get(
        f"/api/v1/banking/accounts/{account['id']}/statement-lines"
    )
    assert lines_resp.status_code == 200
    items = lines_resp.json()["items"]
    sms_rows = [r for r in items if r["withdrawal"] == "118.0000"]
    assert len(sms_rows) == 2
    assert sms_rows[0]["row_hash"] != sms_rows[1]["row_hash"]

    # Re-upload exact same file -> 0 inserted, 11 skipped
    res2 = await client.post(
        f"/api/v1/banking/accounts/{account['id']}/import-csv",
        files={"file": ("hdfc.csv", csv_bytes, "text/csv")},
        data={"preset": "HDFC"},
    )
    assert res2.status_code == 201
    b2 = res2.json()
    assert b2["inserted_rows"] == 0
    assert b2["skipped_duplicates"] == 11

    # Overlapping slice of last 4 rows (including both ₹118.00 charges) -> 0 inserted, 4 skipped
    overlap_csv = (
        "Date,Narration,Chq./Ref.No.,Value Dt,Withdrawal Amt.,Deposit Amt.,Closing Balance\n"
        '18/11/2026,NEFT CR-HDFCN263229900112-BATCH COLLECTION,HDFCN263229900112,18/11/2026,,"30,000.00","16,71,900.50"\n'
        '24/11/2026,NEFT/SMS/ACCOUNT MAINT CHARGES,CHG26112401,24/11/2026,"590.00",,"16,71,310.50"\n'
        '25/11/2026,SMS ALERT CHG NOV 2026,,25/11/2026,"118.00",,"16,71,074.50"\n'
        '25/11/2026,SMS ALERT CHG NOV 2026,,25/11/2026,"118.00",,"16,71,074.50"\n'
    ).encode("utf-8")
    res3 = await client.post(
        f"/api/v1/banking/accounts/{account['id']}/import-csv",
        files={"file": ("overlap.csv", overlap_csv, "text/csv")},
        data={"preset": "HDFC"},
    )
    assert res3.status_code == 201
    b3 = res3.json()
    assert b3["inserted_rows"] == 0
    assert b3["skipped_duplicates"] == 4


@pytest.mark.asyncio
async def test_mirror_polarity_enforcement(
    client: AsyncClient,
) -> None:
    """Rejects Deposit <-> Credit and Withdrawal <-> Debit polarity mismatches with HTTP 422 POLARITY_MISMATCH."""
    account = await _get_seeded_bank_account(client)
    imp = await client.post(
        f"/api/v1/banking/accounts/{account['id']}/import-csv",
        files={"file": ("hdfc.csv", FIXTURE_CSV.read_bytes(), "text/csv")},
        data={"preset": "HDFC"},
    )
    assert imp.status_code == 201

    lines = (
        await client.get(f"/api/v1/banking/accounts/{account['id']}/statement-lines")
    ).json()["items"]
    deposit_line = next(r for r in lines if r["deposit"] == "50000.0000")
    withdrawal_line = next(r for r in lines if r["withdrawal"] == "250000.0000")

    vouchers = (await client.get("/api/v1/vouchers")).json()["vouchers"]
    # Credit on 1010 (PAY/26-27/0001) & Debit on 1010 (CON/26-27/0001)
    pay_v = next(v for v in vouchers if v["voucher_number"] == "PAY/26-27/0001")
    pay_credit_line = next(
        ln for ln in pay_v["lines"] if ln["ledger_code"] == "1010" and Decimal(ln["credit_amount"]) > 0
    )
    con_v = next(v for v in vouchers if v["voucher_number"] == "CON/26-27/0001")
    con_debit_line = next(
        ln for ln in con_v["lines"] if ln["ledger_code"] == "1010" and Decimal(ln["debit_amount"]) > 0
    )

    # 1. Deposit > 0 matched to Credit > 0 -> 422 POLARITY_MISMATCH
    bad1 = await client.post(
        "/api/v1/banking/matches",
        json={
            "statement_line_id": deposit_line["id"],
            "allocations": [
                {"voucher_line_id": pay_credit_line["id"], "matched_amount": "50000.0000"}
            ],
        },
    )
    assert bad1.status_code == 422
    assert bad1.json()["error_code"] == "POLARITY_MISMATCH"

    # 2. Withdrawal > 0 matched to Debit > 0 -> 422 POLARITY_MISMATCH
    bad2 = await client.post(
        "/api/v1/banking/matches",
        json={
            "statement_line_id": withdrawal_line["id"],
            "allocations": [
                {"voucher_line_id": con_debit_line["id"], "matched_amount": "50000.0000"}
            ],
        },
    )
    assert bad2.status_code == 422
    assert bad2.json()["error_code"] == "POLARITY_MISMATCH"


@pytest.mark.asyncio
async def test_auto_reconcile_unambiguous_vs_ambiguous_tie(
    client: AsyncClient,
) -> None:
    """Auto-reconciles unambiguous 100-score matches and safely skips ambiguous 100-score ties."""
    ledgers = await _get_ledgers_by_code(client)
    # Create a dedicated Bank OD ledger + BankAccount so test cases are 100% isolated
    grp_resp = await client.get("/api/v1/account-groups")
    bank_grp = next(g for g in grp_resp.json() if g["name"] == "Bank Accounts")
    new_bank_ledger = (
        await client.post(
            "/api/v1/ledgers",
            json={
                "group_id": bank_grp["id"],
                "code": "1015",
                "name": "ICICI Test Recon Bank",
                "opening_balance": "0.0000",
                "opening_dr_cr": "DR",
            },
        )
    ).json()
    bank_acct = (
        await client.post(
            "/api/v1/banking/accounts",
            json={
                "ledger_id": new_bank_ledger["id"],
                "bank_name": "ICICI Bank",
                "account_holder_name": "Bharat Hardware & Exports Pvt. Ltd.",
                "account_number_masked": "XXXXXX9102",
                "ifsc_or_routing_code": "ICIC0000456",
                "default_csv_preset": "ICICI",
            },
        )
    ).json()

    # 1 unambiguous receipt + 2 identical tied receipts competing for 1 statement line
    for ref, narration in [
        ("ICICH26310111222", "Unique RTGS receipt"),
        ("ICICH26310999888", "Tied receipt A"),
        ("ICICH26310999888", "Tied receipt B"),
    ]:
        amt = "42000.0000" if ref == "ICICH26310111222" else "17500.0000"
        v_resp = await client.post(
            "/api/v1/vouchers",
            json={
                "voucher_type": "RECEIPT",
                "voucher_date": "2026-11-10",
                "reference_no": ref,
                "narration": narration,
                "lines": [
                    {"ledger_id": new_bank_ledger["id"], "debit_amount": amt, "credit_amount": "0.0000"},
                    {"ledger_id": ledgers["1101"]["id"], "debit_amount": "0.0000", "credit_amount": amt},
                ],
            },
        )
        assert v_resp.status_code == 201

    csv_payload = (
        "Date,Narration,Chq./Ref.No.,Withdrawal Amt.,Deposit Amt.,Closing Balance\n"
        '10/11/2026,NEFT CR-ICICH26310111222-APEX,ICICH26310111222,,42000.00,42000.00\n'
        '11/11/2026,NEFT CR-ICICH26310999888-TIED,ICICH26310999888,,17500.00,59500.00\n'
    ).encode("utf-8")
    imp = await client.post(
        f"/api/v1/banking/accounts/{bank_acct['id']}/import-csv",
        files={"file": ("tie.csv", csv_payload, "text/csv")},
        data={"preset": "AUTO"},
    )
    assert imp.status_code == 201

    auto_resp = await client.post(
        f"/api/v1/banking/accounts/{bank_acct['id']}/auto-reconcile",
        json={"date_window_days": 3},
    )
    assert auto_resp.status_code == 200, auto_resp.text
    body = auto_resp.json()
    assert body["matched_count"] == 1
    assert body["skipped_ambiguous"] >= 1

    lines = (
        await client.get(f"/api/v1/banking/accounts/{bank_acct['id']}/statement-lines")
    ).json()["items"]
    unique_line = next(r for r in lines if r["deposit"] == "42000.0000")
    tied_line = next(r for r in lines if r["deposit"] == "17500.0000")

    assert unique_line["status"] == "RECONCILED"
    assert unique_line["matches"][0]["match_method"] == "AUTO_REF"
    assert unique_line["matches"][0]["confidence_score"] == 100

    assert tied_line["status"] == "UNRECONCILED"
    assert tied_line["matches"] == []


@pytest.mark.asyncio
async def test_split_allocations_and_over_allocation_guards(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    """Tests 1:N split, N:1 split, API 422 over-allocation guards, and ORM before_flush safety net."""
    account = await _get_seeded_bank_account(client)
    ledgers = await _get_ledgers_by_code(client)

    # Create 2 receipts (18,000 + 12,000 = 30,000) for 1:N split, and 1 receipt (10,000) for N:1 split
    r18 = (
        await client.post(
            "/api/v1/vouchers",
            json={
                "voucher_type": "RECEIPT",
                "voucher_date": "2026-11-17",
                "narration": "Batch tranche A",
                "lines": [
                    {"ledger_id": ledgers["1010"]["id"], "debit_amount": "18000.0000", "credit_amount": "0.0000"},
                    {"ledger_id": ledgers["1101"]["id"], "debit_amount": "0.0000", "credit_amount": "18000.0000"},
                ],
            },
        )
    ).json()
    r12 = (
        await client.post(
            "/api/v1/vouchers",
            json={
                "voucher_type": "RECEIPT",
                "voucher_date": "2026-11-18",
                "narration": "Batch tranche B",
                "lines": [
                    {"ledger_id": ledgers["1010"]["id"], "debit_amount": "12000.0000", "credit_amount": "0.0000"},
                    {"ledger_id": ledgers["1102"]["id"], "debit_amount": "0.0000", "credit_amount": "12000.0000"},
                ],
            },
        )
    ).json()
    r10 = (
        await client.post(
            "/api/v1/vouchers",
            json={
                "voucher_type": "RECEIPT",
                "voucher_date": "2026-11-21",
                "narration": "Single invoice settled in 2 gateway tranches",
                "lines": [
                    {"ledger_id": ledgers["1010"]["id"], "debit_amount": "10000.0000", "credit_amount": "0.0000"},
                    {"ledger_id": ledgers["1101"]["id"], "debit_amount": "0.0000", "credit_amount": "10000.0000"},
                ],
            },
        )
    ).json()

    r18_vl = next(ln for ln in r18["lines"] if ln["ledger_code"] == "1010")
    r12_vl = next(ln for ln in r12["lines"] if ln["ledger_code"] == "1010")
    r10_vl = next(ln for ln in r10["lines"] if ln["ledger_code"] == "1010")

    csv_bytes = (
        "Date,Narration,Chq./Ref.No.,Withdrawal Amt.,Deposit Amt.,Closing Balance\n"
        "18/11/2026,NEFT CR-HDFCN263229900112-BATCH COLLECTION,HDFCN263229900112,,30000.00,\n"
        "21/11/2026,UPI/CR/632510000001/TRANCHE 1,632510000001,,4000.00,\n"
        "21/11/2026,UPI/CR/632510000002/TRANCHE 2,632510000002,,6000.00,\n"
    ).encode("utf-8")
    imp = await client.post(
        f"/api/v1/banking/accounts/{account['id']}/import-csv",
        files={"file": ("splits.csv", csv_bytes, "text/csv")},
        data={"preset": "HDFC"},
    )
    assert imp.status_code == 201

    lines = (
        await client.get(f"/api/v1/banking/accounts/{account['id']}/statement-lines")
    ).json()["items"]
    s30 = next(r for r in lines if r["deposit"] == "30000.0000")
    s4 = next(r for r in lines if r["deposit"] == "4000.0000")
    s6 = next(r for r in lines if r["deposit"] == "6000.0000")

    # 1:N Split Match (30,000 -> 18,000 + 12,000)
    res_1n = await client.post(
        "/api/v1/banking/matches",
        json={
            "statement_line_id": s30["id"],
            "allocations": [
                {"voucher_line_id": r18_vl["id"], "matched_amount": "18000.0000"},
                {"voucher_line_id": r12_vl["id"], "matched_amount": "12000.0000"},
            ],
        },
    )
    assert res_1n.status_code == 201, res_1n.text
    b_1n = res_1n.json()
    assert b_1n["status"] == "RECONCILED"
    assert b_1n["allocated_amount"] == "30000.0000"
    assert all(m["match_method"] == "SPLIT" for m in b_1n["matches"])

    # N:1 Split Match (4,000 + 6,000 -> 10,000)
    res_n1_a = await client.post(
        "/api/v1/banking/matches",
        json={
            "statement_line_id": s4["id"],
            "allocations": [{"voucher_line_id": r10_vl["id"], "matched_amount": "4000.0000"}],
        },
    )
    assert res_n1_a.status_code == 201, res_n1_a.text
    assert res_n1_a.json()["status"] == "RECONCILED"

    # Attempt over-allocating book line (> 6,000 remaining on r10_vl) -> HTTP 422
    over_book = await client.post(
        "/api/v1/banking/matches",
        json={
            "statement_line_id": s6["id"],
            "allocations": [{"voucher_line_id": r10_vl["id"], "matched_amount": "6001.0000"}],
        },
    )
    assert over_book.status_code == 422

    # Valid N:1 completion (6,000)
    res_n1_b = await client.post(
        "/api/v1/banking/matches",
        json={
            "statement_line_id": s6["id"],
            "allocations": [{"voucher_line_id": r10_vl["id"], "matched_amount": "6000.0000"}],
        },
    )
    assert res_n1_b.status_code == 201
    assert res_n1_b.json()["status"] == "RECONCILED"

    # Attempt statement over-allocation via API -> HTTP 422
    extra_r = (
        await client.post(
            "/api/v1/vouchers",
            json={
                "voucher_type": "RECEIPT",
                "voucher_date": "2026-11-21",
                "narration": "Extra receipt for over-alloc check",
                "lines": [
                    {"ledger_id": ledgers["1010"]["id"], "debit_amount": "5000.0000", "credit_amount": "0.0000"},
                    {"ledger_id": ledgers["1101"]["id"], "debit_amount": "0.0000", "credit_amount": "5000.0000"},
                ],
            },
        )
    ).json()
    extra_vl = next(ln for ln in extra_r["lines"] if ln["ledger_code"] == "1010")

    over_stmt = await client.post(
        "/api/v1/banking/matches",
        json={
            "statement_line_id": s6["id"],
            "allocations": [{"voucher_line_id": extra_vl["id"], "matched_amount": "1.0000"}],
        },
    )
    assert over_stmt.status_code == 422
    assert over_stmt.json()["error_code"] == "OVER_ALLOCATION"

    # Direct ORM before_flush over-allocation guard
    stmt_orm = (
        await db_session.execute(
            select(BankStatementLine)
            .options(selectinload(BankStatementLine.matches))
            .where(BankStatementLine.id == s6["id"])
        )
    ).scalar_one()
    company = (await db_session.execute(select(Company))).scalar_one()
    bad_match = ReconciliationMatch(
        company_id=company.id,
        statement_line=stmt_orm,
        voucher_line_id=extra_vl["id"],
        matched_amount=Decimal("100.0000"),
        match_method=MatchMethod.MANUAL.value,
        confidence_score=0,
    )
    db_session.add(bad_match)
    with pytest.raises(ValueError):
        await db_session.flush()
    await db_session.rollback()


@pytest.mark.asyncio
async def test_quick_add_voucher_atomic_post_and_reconcile(
    client: AsyncClient,
) -> None:
    """Tests single-offset Payment Quick-Add and net-of-fee Receipt Quick-Add preserving TB equilibrium."""
    account = await _get_seeded_bank_account(client)
    ledgers = await _get_ledgers_by_code(client)

    csv_bytes = (
        "Date,Narration,Chq./Ref.No.,Withdrawal Amt.,Deposit Amt.,Closing Balance\n"
        "24/11/2026,NEFT/SMS/ACCOUNT MAINT CHARGES,CHG26112401,590.00,,1671310.50\n"
        "25/11/2026,NEFT CR NET SETTLEMENT RAZORPAY,RZPN26112501,,9882.00,1681192.50\n"
    ).encode("utf-8")
    imp = await client.post(
        f"/api/v1/banking/accounts/{account['id']}/import-csv",
        files={"file": ("qa.csv", csv_bytes, "text/csv")},
        data={"preset": "HDFC"},
    )
    assert imp.status_code == 201

    lines = (
        await client.get(f"/api/v1/banking/accounts/{account['id']}/statement-lines")
    ).json()["items"]
    charge_line = next(r for r in lines if r["withdrawal"] == "590.0000")
    net_receipt_line = next(r for r in lines if r["deposit"] == "9882.0000")

    # 1. Direct Bank Charge Withdrawal (590.00 -> Office/Bank Expense Dr 590.00)
    qa1 = await client.post(
        f"/api/v1/banking/statement-lines/{charge_line['id']}/quick-add",
        json={
            "voucher_type": "PAYMENT",
            "offset_lines": [
                {
                    "ledger_id": ledgers["5201"]["id"],
                    "debit_amount": "590.0000",
                    "credit_amount": "0.0000",
                    "line_narration": "Bank account maintenance charge",
                }
            ],
        },
    )
    assert qa1.status_code == 201, qa1.text
    b1 = qa1.json()
    assert b1["voucher"]["status"] == "POSTED"
    assert b1["voucher"]["total_debit"] == "590.0000"
    assert b1["voucher"]["total_credit"] == "590.0000"
    assert b1["statement_line"]["status"] == "RECONCILED"
    assert b1["statement_line"]["allocated_amount"] == "590.0000"

    # 2. Net Receipt Minus Gateway Fee (Bank Dr 9882 + Expense Dr 118 = Customer Cr 10000)
    qa2 = await client.post(
        f"/api/v1/banking/statement-lines/{net_receipt_line['id']}/quick-add",
        json={
            "voucher_type": "RECEIPT",
            "offset_lines": [
                {
                    "ledger_id": ledgers["1101"]["id"],
                    "debit_amount": "0.0000",
                    "credit_amount": "10000.0000",
                    "line_narration": "Gross invoice collection",
                },
                {
                    "ledger_id": ledgers["5201"]["id"],
                    "debit_amount": "118.0000",
                    "credit_amount": "0.0000",
                    "line_narration": "Gateway convenience charge",
                },
            ],
        },
    )
    assert qa2.status_code == 201, qa2.text
    b2 = qa2.json()
    assert b2["voucher"]["total_debit"] == "10000.0000"
    assert b2["voucher"]["total_credit"] == "10000.0000"
    assert b2["statement_line"]["status"] == "RECONCILED"
    assert b2["statement_line"]["allocated_amount"] == "9882.0000"

    # 3. Verify Trial Balance equilibrium remains exact
    tb = (await client.get("/api/v1/reports/trial-balance")).json()
    assert tb["is_balanced"] is True
    assert tb["difference"] == "0.0000"


@pytest.mark.asyncio
async def test_unmatch_restores_partial_and_unreconciled_state(
    client: AsyncClient,
) -> None:
    """Tests DELETE /matches/{id} transitions RECONCILED -> PARTIAL -> UNRECONCILED cleanly."""
    account = await _get_seeded_bank_account(client)
    ledgers = await _get_ledgers_by_code(client)

    v1 = (
        await client.post(
            "/api/v1/vouchers",
            json={
                "voucher_type": "RECEIPT",
                "voucher_date": "2026-11-18",
                "narration": "Part 1",
                "lines": [
                    {"ledger_id": ledgers["1010"]["id"], "debit_amount": "18000.0000", "credit_amount": "0.0000"},
                    {"ledger_id": ledgers["1101"]["id"], "debit_amount": "0.0000", "credit_amount": "18000.0000"},
                ],
            },
        )
    ).json()
    v2 = (
        await client.post(
            "/api/v1/vouchers",
            json={
                "voucher_type": "RECEIPT",
                "voucher_date": "2026-11-18",
                "narration": "Part 2",
                "lines": [
                    {"ledger_id": ledgers["1010"]["id"], "debit_amount": "12000.0000", "credit_amount": "0.0000"},
                    {"ledger_id": ledgers["1102"]["id"], "debit_amount": "0.0000", "credit_amount": "12000.0000"},
                ],
            },
        )
    ).json()
    vl1 = next(ln for ln in v1["lines"] if ln["ledger_code"] == "1010")
    vl2 = next(ln for ln in v2["lines"] if ln["ledger_code"] == "1010")

    csv_bytes = (
        "Date,Narration,Chq./Ref.No.,Withdrawal Amt.,Deposit Amt.,Closing Balance\n"
        "18/11/2026,NEFT BATCH 30K,REF30K,,30000.00,\n"
    ).encode("utf-8")
    await client.post(
        f"/api/v1/banking/accounts/{account['id']}/import-csv",
        files={"file": ("split.csv", csv_bytes, "text/csv")},
        data={"preset": "HDFC"},
    )
    stmt_line = (
        await client.get(f"/api/v1/banking/accounts/{account['id']}/statement-lines")
    ).json()["items"][0]

    matched = (
        await client.post(
            "/api/v1/banking/matches",
            json={
                "statement_line_id": stmt_line["id"],
                "allocations": [
                    {"voucher_line_id": vl1["id"], "matched_amount": "18000.0000"},
                    {"voucher_line_id": vl2["id"], "matched_amount": "12000.0000"},
                ],
            },
        )
    ).json()
    assert matched["status"] == "RECONCILED"
    m1_id, m2_id = matched["matches"][0]["id"], matched["matches"][1]["id"]

    # Delete first match -> PARTIAL with 12,000.0000 allocated
    after_first = await client.delete(f"/api/v1/banking/matches/{m1_id}")
    assert after_first.status_code == 200, after_first.text
    b1 = after_first.json()
    assert b1["status"] == "PARTIAL"
    assert b1["allocated_amount"] == "12000.0000"
    assert b1["remaining_amount"] == "18000.0000"

    # Delete second match -> UNRECONCILED with 0.0000 allocated
    after_second = await client.delete(f"/api/v1/banking/matches/{m2_id}")
    assert after_second.status_code == 200, after_second.text
    b2 = after_second.json()
    assert b2["status"] == "UNRECONCILED"
    assert b2["allocated_amount"] == "0.0000"
    assert b2["remaining_amount"] == "30000.0000"
    assert b2["matches"] == []


@pytest.mark.asyncio
async def test_formal_brs_equation_and_csv_export(
    client: AsyncClient,
) -> None:
    """Verifies formal BRS arithmetic with all 4 timing categories active + formula-safe CSV export."""
    account = await _get_seeded_bank_account(client)

    # Import full synthetic HDFC statement and auto-reconcile unambiguous 100-score pairs
    imp = await client.post(
        f"/api/v1/banking/accounts/{account['id']}/import-csv",
        files={"file": ("hdfc.csv", FIXTURE_CSV.read_bytes(), "text/csv")},
        data={"preset": "HDFC", "auto_reconcile": "true"},
    )
    assert imp.status_code == 201, imp.text
    imp_body = imp.json()
    assert imp_body["inserted_rows"] == 11
    assert imp_body["auto_reconciled"] == 4  # CON/0001, PAY/0001, RCP/0001, RCP/0002

    # Also upload a statement line with a formula-like prefix to verify CSV export sanitization
    formula_csv = (
        "Date,Narration,Chq./Ref.No.,Withdrawal Amt.,Deposit Amt.,Closing Balance\n"
        '26/11/2026,"=HYPERLINK(""http://evil"") TEST BANK CREDIT",FORMULA1,,100.00,"16,71,174.50"\n'
    ).encode("utf-8")
    imp2 = await client.post(
        f"/api/v1/banking/accounts/{account['id']}/import-csv",
        files={"file": ("formula.csv", formula_csv, "text/csv")},
        data={"preset": "HDFC"},
    )
    assert imp2.status_code == 201

    brs_resp = await client.get(
        f"/api/v1/banking/accounts/{account['id']}/brs",
        params={"as_of_date": "2026-11-30"},
    )
    assert brs_resp.status_code == 200, brs_resp.text
    brs = brs_resp.json()

    # Confirm all 4 timing-difference schedules are populated simultaneously
    assert len(brs["uncleared_payments"]) >= 2
    assert len(brs["uncleared_deposits"]) >= 1
    assert len(brs["direct_bank_credits"]) >= 3
    assert len(brs["direct_bank_debits"]) >= 4

    # Exact 4-decimal BRS identity check
    books_signed = Decimal(brs["books_balance_signed"])
    add_payments = Decimal(brs["total_uncleared_payments"])
    less_deposits = Decimal(brs["total_uncleared_deposits"])
    add_credits = Decimal(brs["total_direct_bank_credits"])
    less_debits = Decimal(brs["total_direct_bank_debits"])
    computed_bank = Decimal(brs["computed_bank_balance"])

    assert (
        books_signed + add_payments - less_deposits + add_credits - less_debits
        == computed_bank
    )
    assert brs["statement_closing_balance"] == "1671174.5000"
    assert brs["reconciliation_variance"] == "0.0000"
    assert brs["is_reconciled"] is True

    # Verify CSV export sanitizes dangerous formula prefixes
    csv_resp = await client.get(
        f"/api/v1/banking/accounts/{account['id']}/brs/export-csv",
        params={"as_of_date": "2026-11-30"},
    )
    assert csv_resp.status_code == 200
    assert csv_resp.headers["content-type"].startswith("text/csv")
    csv_text = csv_resp.text
    assert "'=HYPERLINK" in csv_text
    for line in csv_text.splitlines():
        for cell in line.split(","):
            stripped = cell.strip('"')
            if stripped:
                assert not stripped.startswith(("=", "+", "@"))


@pytest.mark.asyncio
async def test_double_allocation_live_guard_and_auto_reconcile_idempotency(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    """
    Regression suite for Finding 1:
      1. A statement line fully matched against Voucher A must not accept a second
         allocation against Voucher B.
      2. Even if cached allocated_amount/status is artificially stale in SQL, the live
         SQL SUM(matched_amount) guard blocks double-allocation in allocate, auto-reconcile,
         and quick-add.
      3. Running auto-reconcile a second time excludes already-reconciled lines.
    """
    ledgers = await _get_ledgers_by_code(client)
    grp_resp = await client.get("/api/v1/account-groups")
    bank_grp = next(g for g in grp_resp.json() if g["name"] == "Bank Accounts")
    od_ledger = (
        await client.post(
            "/api/v1/ledgers",
            json={
                "group_id": bank_grp["id"],
                "code": "1016",
                "name": "Axis Live-Guard Bank",
                "opening_balance": "0.0000",
                "opening_dr_cr": "DR",
            },
        )
    ).json()
    bank_acct = (
        await client.post(
            "/api/v1/banking/accounts",
            json={
                "ledger_id": od_ledger["id"],
                "bank_name": "Axis Bank",
                "account_holder_name": "Bharat Hardware & Exports Pvt. Ltd.",
                "account_number_masked": "XXXXXX7744",
                "ifsc_or_routing_code": "UTIB0000774",
                "default_csv_preset": "AXIS",
            },
        )
    ).json()

    # Two identical receipts on the same bank ledger (only 1st matched, 2nd still open)
    va = (
        await client.post(
            "/api/v1/vouchers",
            json={
                "voucher_type": "RECEIPT",
                "voucher_date": "2026-11-12",
                "reference_no": "UTIBH26316118100",
                "narration": "Receipt A 118100",
                "lines": [
                    {"ledger_id": od_ledger["id"], "debit_amount": "118100.0000", "credit_amount": "0.0000"},
                    {"ledger_id": ledgers["1101"]["id"], "debit_amount": "0.0000", "credit_amount": "118100.0000"},
                ],
            },
        )
    ).json()
    vb = (
        await client.post(
            "/api/v1/vouchers",
            json={
                "voucher_type": "RECEIPT",
                "voucher_date": "2026-11-12",
                "reference_no": "UTIBH26316118100",
                "narration": "Receipt B 118100",
                "lines": [
                    {"ledger_id": od_ledger["id"], "debit_amount": "118100.0000", "credit_amount": "0.0000"},
                    {"ledger_id": ledgers["1102"]["id"], "debit_amount": "0.0000", "credit_amount": "118100.0000"},
                ],
            },
        )
    ).json()
    vl_a = next(ln for ln in va["lines"] if ln["ledger_code"] == "1016")
    vl_b = next(ln for ln in vb["lines"] if ln["ledger_code"] == "1016")

    csv_bytes = (
        "Tran Date,Particulars,Chq No,Debit,Credit,Balance\n"
        '12-11-2026,NEFT/UTIBH26316118100/PARTY,UTIBH26316118100,,"1,18,100.00","1,18,100.00"\n'
    ).encode("utf-8")
    imp = await client.post(
        f"/api/v1/banking/accounts/{bank_acct['id']}/import-csv",
        files={"file": ("axis.csv", csv_bytes, "text/csv")},
        data={"preset": "AXIS"},
    )
    assert imp.status_code == 201
    stmt_line = (
        await client.get(f"/api/v1/banking/accounts/{bank_acct['id']}/statement-lines")
    ).json()["items"][0]

    # 1. Match full 118,100 against Voucher A -> succeeds and syncs status/allocated_amount
    m1 = await client.post(
        "/api/v1/banking/matches",
        json={
            "statement_line_id": stmt_line["id"],
            "allocations": [{"voucher_line_id": vl_a["id"], "matched_amount": "118100.0000"}],
        },
    )
    assert m1.status_code == 201, m1.text
    assert m1.json()["status"] == "RECONCILED"
    assert m1.json()["allocated_amount"] == "118100.0000"
    assert m1.json()["remaining_amount"] == "0.0000"

    # 2. Second allocation on same statement line -> 422 OVER_ALLOCATION
    m2 = await client.post(
        "/api/v1/banking/matches",
        json={
            "statement_line_id": stmt_line["id"],
            "allocations": [{"voucher_line_id": vl_b["id"], "matched_amount": "118100.0000"}],
        },
    )
    assert m2.status_code == 422
    assert m2.json()["error_code"] == "OVER_ALLOCATION"

    # 3. Repeated auto-reconcile must ignore already-reconciled line
    auto1 = await client.post(
        f"/api/v1/banking/accounts/{bank_acct['id']}/auto-reconcile",
        json={"date_window_days": 3},
    )
    assert auto1.status_code == 200
    assert auto1.json()["matched_count"] == 0
    assert stmt_line["id"] not in auto1.json()["matched_ids"]

    # 4. Simulate stale cache directly in SQL (allocated_amount=0, status=UNRECONCILED):
    # live SQL SUM guard must STILL reject manual match, quick-add, and auto-reconcile.
    await db_session.execute(
        update(BankStatementLine)
        .where(BankStatementLine.id == stmt_line["id"])
        .values(allocated_amount=Decimal("0.0000"), status=StatementLineStatus.UNRECONCILED.value)
    )
    await db_session.commit()

    m3 = await client.post(
        "/api/v1/banking/matches",
        json={
            "statement_line_id": stmt_line["id"],
            "allocations": [{"voucher_line_id": vl_b["id"], "matched_amount": "118100.0000"}],
        },
    )
    assert m3.status_code == 422
    assert m3.json()["error_code"] == "OVER_ALLOCATION"

    qa_dup = await client.post(
        f"/api/v1/banking/statement-lines/{stmt_line['id']}/quick-add",
        json={
            "voucher_type": "RECEIPT",
            "offset_lines": [
                {
                    "ledger_id": ledgers["1102"]["id"],
                    "debit_amount": "0.0000",
                    "credit_amount": "118100.0000",
                }
            ],
        },
    )
    assert qa_dup.status_code == 422

    # Verify auto_reconcile skips stmt_line even with status UNRECONCILED when live_alloc > 0
    auto2 = await client.post(
        f"/api/v1/banking/accounts/{bank_acct['id']}/auto-reconcile",
        json={"date_window_days": 3},
    )
    assert auto2.status_code == 200
    assert auto2.json()["matched_count"] == 0
    assert stmt_line["id"] not in auto2.json()["matched_ids"]


@pytest.mark.asyncio
async def test_overdraft_bank_od_brs_polarity_and_parser_drcr_periods(
    client: AsyncClient,
) -> None:
    """
    Verifies Bank OD A/c (CREDIT-normal overdraft ledger) BRS polarity end-to-end
    with ledger_service._opening_signed / _split_signed_balance and 'Dr.'/'Cr.' CSV periods.
    """
    ledgers = await _get_ledgers_by_code(client)
    grp_resp = await client.get("/api/v1/account-groups")
    od_grp = next(g for g in grp_resp.json() if g["name"] == "Bank OD A/c")

    # Overdraft opening balance: ₹1,00,000.00 Cr (signed -100,000.0000)
    od_ledger = (
        await client.post(
            "/api/v1/ledgers",
            json={
                "group_id": od_grp["id"],
                "code": "1025",
                "name": "SBI Overdraft Facility",
                "opening_balance": "100000.0000",
                "opening_dr_cr": "CR",
            },
        )
    ).json()
    od_acct = (
        await client.post(
            "/api/v1/banking/accounts",
            json={
                "ledger_id": od_ledger["id"],
                "bank_name": "SBI OD",
                "account_holder_name": "Bharat Hardware & Exports Pvt. Ltd.",
                "account_number_masked": "XXXXXX3399",
                "ifsc_or_routing_code": "SBIN0000339",
                "default_csv_preset": "SBI",
            },
        )
    ).json()

    # Record an issued cheque payment of 25,000 (uncleared as of statement date) -> books = -1,25,000 (Cr)
    pay = await client.post(
        "/api/v1/vouchers",
        json={
            "voucher_type": "PAYMENT",
            "voucher_date": "2026-11-20",
            "reference_no": "ODCHQ7001",
            "narration": "Uncleared cheque issued on OD account",
            "lines": [
                {"ledger_id": ledgers["2101"]["id"], "debit_amount": "25000.0000", "credit_amount": "0.0000"},
                {"ledger_id": od_ledger["id"], "debit_amount": "0.0000", "credit_amount": "25000.0000"},
            ],
        },
    )
    assert pay.status_code == 201, pay.text

    # Statement has two cleared entries netting back to opening -1,00,000.00 Cr,
    # recorded with Dr. / Cr. trailing periods:
    # Opening -1,00,000 -> Deposit +15,000 -> -85,000 -> Withdrawal 15,000 -> -1,00,000.00 Dr.
    od_csv = (
        "Transaction Date,Transaction Remarks,Ref No.,Transaction Amount(INR),Cr/Dr,Balance(INR)\n"
        '18/11/2026,NEFT CR-ODTEST1001,ODTEST1001,"15,000.00",Cr.,"85,000.00 Dr."\n'
        '19/11/2026,NEFT DR-ODTEST1002,ODTEST1002,"15,000.00",Dr.,"1,00,000.00 Dr."\n'
    ).encode("utf-8")
    imp = await client.post(
        f"/api/v1/banking/accounts/{od_acct['id']}/import-csv",
        files={"file": ("od.csv", od_csv, "text/csv")},
        data={"preset": "AUTO"},
    )
    assert imp.status_code == 201, imp.text

    # Create matching books receipt & payment for those two statement lines and auto-reconcile
    for vtype, ref, dr, cr in [
        ("RECEIPT", "ODTEST1001", "15000.0000", "0.0000"),
        ("PAYMENT", "ODTEST1002", "0.0000", "15000.0000"),
    ]:
        counter_code = "1101" if vtype == "RECEIPT" else "2101"
        v = await client.post(
            "/api/v1/vouchers",
            json={
                "voucher_type": vtype,
                "voucher_date": "2026-11-18",
                "reference_no": ref,
                "narration": f"OD cleared {ref}",
                "lines": [
                    {"ledger_id": od_ledger["id"], "debit_amount": dr, "credit_amount": cr},
                    {"ledger_id": ledgers[counter_code]["id"], "debit_amount": cr, "credit_amount": dr},
                ],
            },
        )
        assert v.status_code == 201

    auto_od = await client.post(
        f"/api/v1/banking/accounts/{od_acct['id']}/auto-reconcile",
        json={"date_window_days": 3},
    )
    assert auto_od.status_code == 200
    assert auto_od.json()["matched_count"] == 2

    brs_od = (
        await client.get(
            f"/api/v1/banking/accounts/{od_acct['id']}/brs",
            params={"as_of_date": "2026-11-30"},
        )
    ).json()
    assert brs_od["books_balance_dr_cr"] == "CR"
    assert brs_od["books_balance"] == "125000.0000"
    assert brs_od["books_balance_signed"] == "-125000.0000"
    assert brs_od["total_uncleared_payments"] == "25000.0000"
    assert brs_od["computed_bank_balance"] == "-100000.0000"
    assert brs_od["statement_closing_balance"] == "-100000.0000"
    assert brs_od["reconciliation_variance"] == "0.0000"
    assert brs_od["is_reconciled"] is True
