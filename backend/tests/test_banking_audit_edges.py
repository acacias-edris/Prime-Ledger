from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.banking import PaymentMode
from app.models.company import Company
from app.models.ledger import DrCr, VoucherStatus, VoucherType
from app.modules.banking import service as banking_service
from app.modules.banking.exceptions import CsvParseError
from app.modules.banking.parser import (
    IndianBankCsvParser,
    parse_indian_decimal,
    sanitize_csv_cell,
)
from app.modules.banking.schemas import BankAccountCreate
from app.modules.ledger import service as ledger_service
from app.modules.ledger.schemas import (
    LedgerCreate,
    VoucherCreate,
    VoucherLineCreate,
)


def test_parser_indian_od_formats_zero_ref_and_formula_injection() -> None:
    # 1. OD balance variants: '(Dr)', 'Dr.', and '₹(500.00)'
    assert parse_indian_decimal("5,00,000.00 (Dr)", allow_drcr_sign=True) == Decimal("-500000.0000")
    assert parse_indian_decimal("Dr. 1,25,000.50", allow_drcr_sign=True) == Decimal("-125000.5000")
    assert parse_indian_decimal("₹(500.00)", allow_drcr_sign=True) == Decimal("-500.0000")

    # 2. Formula injection bypasses (leading space + minus/pipe, embedded newline)
    assert sanitize_csv_cell(" -1+1+cmd|' /C calc'!A0").startswith("'")
    assert sanitize_csv_cell(" |cmd").startswith("'")
    assert sanitize_csv_cell("\n-1+1").startswith("'")
    sanitized_multiline = sanitize_csv_cell('Vendor\n=HYPERLINK("http://evil")')
    assert "\n" not in sanitized_multiline
    assert "\r" not in sanitize_csv_cell("Line1\r=SUM(A1)")
    assert sanitize_csv_cell("-1250.0000", is_numeric=True) == "-1250.0000"

    # 3. Single-day reverse-chronological CSV + zero-padded '000000000000' ref column
    # Chronological reality: Txn 1 (UPI -1,000 -> -500,000), Txn 2 (SMS -17.70 -> -500,017.70)
    rev_csv = (
        "Date,Narration,Chq./Ref.No.,Withdrawal Amt.,Deposit Amt.,Closing Balance\n"
        '25/11/2026,SMS ALERT CHARGES,000000000000,17.70,,"5,00,017.70 (Dr)"\n'
        '25/11/2026,UPI/432912345678/VENDOR/OKHDFC,000000000000,1000.00,,"5,00,000.00 (Dr)"\n'
    ).encode("utf-8")
    rows = IndianBankCsvParser().parse(rev_csv)
    assert len(rows) == 2
    assert rows[0].payment_mode == PaymentMode.UPI
    assert rows[0].extracted_ref == "432912345678"
    assert rows[1].payment_mode == PaymentMode.OTHER
    assert rows[1].closing_balance == Decimal("-500017.7000")

    # 4. Mid-statement corrupted date with valid money MUST raise CsvParseError
    bad_mid_csv = (
        "Date,Narration,Withdrawal Amt.,Deposit Amt.,Closing Balance\n"
        "24/11/2026,VALID ROW,100.00,,900.00\n"
        "99/99/2026,CORRUPTED ROW WITH MONEY,500.00,,400.00\n"
        "25/11/2026,NEXT VALID ROW,50.00,,350.00\n"
    ).encode("utf-8")
    with pytest.raises(CsvParseError):
        IndianBankCsvParser().parse(bad_mid_csv)

    # 5. Trailing non-date disclaimer row WITHOUT monetary values still skips cleanly
    disclaimer_csv = (
        "Date,Narration,Withdrawal Amt.,Deposit Amt.,Closing Balance\n"
        "24/11/2026,VALID ROW,100.00,,900.00\n"
        "Certified True Electronic Copy,,,,\n"
    ).encode("utf-8")
    ok_rows = IndianBankCsvParser().parse(disclaimer_csv)
    assert len(ok_rows) == 1


@pytest.mark.asyncio
async def test_bank_od_overdraft_brs_ignored_step_e_and_no_year_ref_false_automatch(
    db_session: AsyncSession,
) -> None:
    """
    Verifies:
      1. Credit-balance Bank OD A/c reconciles to 0.0000 variance.
      2. A 4-digit cheque ref '002026' -> '2026' does NOT falsely auto-reconcile against an
         unrelated voucher whose narration mentions the year '2026'.
      3. compute_brs Step E excludes IGNORED statement lines when selecting closing balance.
    """
    company = (await db_session.execute(select(Company))).scalar_one()
    company_id = company.id
    groups = await ledger_service.list_account_groups(db_session, company_id=company_id)
    od_group = next(g for g in groups if g.name == "Bank OD A/c")
    exp_ledger = next(
        l for l in await ledger_service.list_ledgers(db_session, company_id=company_id)
        if l.code == "5201"
    )

    od_ledger = await ledger_service.create_ledger(
        db_session,
        LedgerCreate(
            group_id=od_group.id,
            code="1099",
            name="SBI Cash Credit OD A/c",
            opening_balance=Decimal("500000.0000"),
            opening_dr_cr=DrCr.CR,
        ),
        company_id=company_id,
    )
    od_bank = await banking_service.create_bank_account(
        db_session,
        BankAccountCreate(
            ledger_id=od_ledger.id,
            bank_name="State Bank of India",
            account_holder_name="Bharat Hardware & Exports Pvt. Ltd.",
            account_number_masked="XXXXXX9012",
            ifsc_or_routing_code="SBIN0001234",
        ),
        company_id=company_id,
    )

    # Book entry mentioning year '2026' in narration (NOT a cheque ref), same amount 10,000
    await ledger_service.create_voucher(
        db_session,
        VoucherCreate(
            voucher_type=VoucherType.PAYMENT,
            voucher_date=date(2026, 11, 20),
            reference_no="NEFT-UNRELATED",
            narration="November 2026 depot power payment",
            status=VoucherStatus.POSTED,
            lines=[
                VoucherLineCreate(ledger_id=exp_ledger.id, debit_amount=Decimal("10000.0000")),
                VoucherLineCreate(ledger_id=od_ledger.id, credit_amount=Decimal("10000.0000")),
            ],
        ),
        company_id=company_id,
    )

    # Statement has cheque #002026 for 10,000 + OD interest 500 + later duplicate line to be IGNORED
    od_csv = (
        "Date,Narration,Chq./Ref.No.,Withdrawal Amt.,Deposit Amt.,Closing Balance\n"
        '20/11/2026,CLG CHQ PAYMENT,002026,10000.00,,"5,10,000.00 Dr"\n'
        '21/11/2026,OD INTEREST DEBIT,000000000000,500.00,,"5,10,500.00 Dr"\n'
        '22/11/2026,DUPLICATE ROW TO IGNORE,000000000000,999.00,,"9,99,999.00 Dr"\n'
    ).encode("utf-8")
    imp = await banking_service.import_bank_statement(
        db_session, od_bank.id, od_csv, auto_reconcile=True, company_id=company_id
    )
    assert imp.auto_reconciled == 0

    stmt_page = await banking_service.list_statement_lines(
        db_session, od_bank.id, company_id=company_id
    )
    dup_line = next(ln for ln in stmt_page.items if ln.withdrawal == Decimal("999.0000"))
    await banking_service.set_statement_line_ignored(
        db_session, dup_line.id, True, company_id=company_id
    )

    brs = await banking_service.compute_brs(
        db_session, od_bank.id, as_of_date=date(2026, 11, 25), company_id=company_id
    )
    assert brs.books_balance_signed == Decimal("-510000.0000")
    assert brs.statement_closing_balance == Decimal("-510500.0000")
    assert brs.computed_bank_balance == Decimal("-510500.0000")
    assert brs.reconciliation_variance == Decimal("0.0000")
    assert brs.is_reconciled is True


@pytest.mark.asyncio
async def test_cancelled_voucher_blocked_while_reconciled_and_allowed_after_unmatch(
    client: AsyncClient,
) -> None:
    """
    Regression for A-03: Cancelling a reconciled voucher (create_reversal=False) must return
    HTTP 409 VOUCHER_RECONCILED until bank reconciliation matches are unmatched.
    """
    acct = next(
        a for a in (await client.get("/api/v1/banking/accounts")).json()
        if a["ledger_code"] == "1010"
    )
    ledgers = {l["code"]: l for l in (await client.get("/api/v1/ledgers")).json()}

    voucher = (
        await client.post(
            "/api/v1/vouchers",
            json={
                "voucher_type": "PAYMENT",
                "voucher_date": "2026-11-22",
                "reference_no": "CANCELTEST1",
                "narration": "Protected reconciled payment",
                "lines": [
                    {"ledger_id": ledgers["5201"]["id"], "debit_amount": "2500.0000", "credit_amount": "0.0000"},
                    {"ledger_id": ledgers["1010"]["id"], "debit_amount": "0.0000", "credit_amount": "2500.0000"},
                ],
            },
        )
    ).json()
    bank_vl = next(ln for ln in voucher["lines"] if ln["ledger_code"] == "1010")

    csv_bytes = (
        "Date,Narration,Chq./Ref.No.,Withdrawal Amt.,Deposit Amt.,Closing Balance\n"
        "22/11/2026,NEFT/CANCELTEST1,CANCELTEST1,2500.00,,100000.00\n"
    ).encode("utf-8")
    await client.post(
        f"/api/v1/banking/accounts/{acct['id']}/import-csv",
        files={"file": ("cancel_guard.csv", csv_bytes, "text/csv")},
        data={"preset": "HDFC"},
    )
    stmt_line = (
        await client.get(f"/api/v1/banking/accounts/{acct['id']}/statement-lines")
    ).json()["items"][0]

    matched = (
        await client.post(
            "/api/v1/banking/matches",
            json={
                "statement_line_id": stmt_line["id"],
                "allocations": [{"voucher_line_id": bank_vl["id"], "matched_amount": "2500.0000"}],
            },
        )
    ).json()
    match_id = matched["matches"][0]["id"]

    # Direct cancellation must be rejected with HTTP 409 while match exists
    cancel_blocked = await client.post(
        f"/api/v1/vouchers/{voucher['id']}/cancel",
        json={"reason": "Entered in error", "create_reversal": False},
    )
    assert cancel_blocked.status_code == 409
    assert cancel_blocked.json()["error_code"] == "VOUCHER_RECONCILED"

    # Unmatch first, then soft cancellation succeeds cleanly
    unmatch = await client.delete(f"/api/v1/banking/matches/{match_id}")
    assert unmatch.status_code == 200
    assert unmatch.json()["status"] == "UNRECONCILED"

    cancel_ok = await client.post(
        f"/api/v1/vouchers/{voucher['id']}/cancel",
        json={"reason": "Entered in error", "create_reversal": False},
    )
    assert cancel_ok.status_code == 200
    assert cancel_ok.json()["action"] == "CANCELLED"
