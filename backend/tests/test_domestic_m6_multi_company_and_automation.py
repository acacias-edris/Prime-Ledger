from __future__ import annotations

import hashlib
from decimal import Decimal
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.audit import AuditEntityType, AuditLog
from app.models.automation import CategorizationRule, OcrDocumentStatus
from app.models.banking import BankAccount, BankStatementLine, StatementLineStatus
from app.models.ledger import Voucher, VoucherStatus


def _pick_ledger(
    ledgers: list[dict], *, code: str | None = None, name_substr: str | None = None
) -> dict:
    for lg in ledgers:
        if code and lg["code"] == code:
            return lg
        if name_substr and name_substr.lower() in lg["name"].lower():
            return lg
    raise AssertionError(f"Ledger not found (code={code}, name_substr={name_substr})")


@pytest.mark.asyncio
async def test_strict_multi_company_tenant_isolation(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """Two Indian companies share zero vouchers, trial balance, banking, or cross-tenant FKs."""
    ctx_a = await client.get("/api/v1/company")
    assert ctx_a.status_code == 200
    company_a = ctx_a.json()
    company_a_id = company_a["id"]
    assert company_a["base_currency"] == "INR"

    # Bootstrap Company B (Maharashtra, state_code=27, valid Mod-36 GSTIN)
    create_b = await client.post(
        "/api/v1/companies",
        json={
            "name": "Deccan Precision Components",
            "legal_name": "Deccan Precision Components Pvt. Ltd.",
            "gstin": "27AAACD1234F1Z7",
            "state_code": "27",
            "fy_start_year": 2026,
            "address": "MIDC Chakan, Pune, Maharashtra 410501",
        },
    )
    assert create_b.status_code == 201, create_b.text
    company_b = create_b.json()
    company_b_id = company_b["id"]
    assert company_b_id != company_a_id
    assert company_b["base_currency"] == "INR"
    assert company_b["number_format"] == "INDIAN_LAKH"
    assert company_b["active_fiscal_year"]["label"] == "FY 2026-27"

    headers_a = {"X-Company-Id": str(company_a_id)}
    headers_b = {"X-Company-Id": str(company_b_id)}

    # Unknown / unauthorized X-Company-Id rejects cleanly with 403 COMPANY_ACCESS_DENIED (M8 F1/F11)
    missing = await client.get("/api/v1/company", headers={"X-Company-Id": "999999"})
    assert missing.status_code == 403
    assert missing.json()["detail"]["error_code"] == "COMPANY_ACCESS_DENIED"

    ledgers_a = (await client.get("/api/v1/ledgers", headers=headers_a)).json()
    ledgers_b = (await client.get("/api/v1/ledgers", headers=headers_b)).json()
    assert len(ledgers_a) > 0
    assert len(ledgers_b) > 0
    assert {lg["id"] for lg in ledgers_a}.isdisjoint({lg["id"] for lg in ledgers_b})

    cash_a = _pick_ledger(ledgers_a, code="1001")
    sales_a = _pick_ledger(ledgers_a, code="4001")
    cash_b = _pick_ledger(ledgers_b, code="1001")

    # Post an isolated voucher in Company A
    post_a = await client.post(
        "/api/v1/vouchers",
        headers=headers_a,
        json={
            "voucher_type": "RECEIPT",
            "voucher_date": "2026-08-12",
            "reference_no": "ISOLATION-A-001",
            "narration": "Company A tenant isolation receipt",
            "status": "POSTED",
            "lines": [
                {
                    "ledger_id": cash_a["id"],
                    "debit_amount": "15000.0000",
                    "credit_amount": "0.0000",
                    "line_narration": "Cash received A",
                },
                {
                    "ledger_id": sales_a["id"],
                    "debit_amount": "0.0000",
                    "credit_amount": "15000.0000",
                    "line_narration": "Sales A",
                },
            ],
        },
    )
    assert post_a.status_code == 201, post_a.text
    voucher_a_id = post_a.json()["id"]

    # Company B cannot list or fetch Company A's voucher
    daybook_b = (await client.get("/api/v1/reports/day-book", headers=headers_b)).json()
    assert all(v["id"] != voucher_a_id for v in daybook_b["vouchers"])
    direct_fetch_b = await client.get(f"/api/v1/vouchers/{voucher_a_id}", headers=headers_b)
    assert direct_fetch_b.status_code == 404

    # Trial balance totals stay isolated
    tb_a = (await client.get("/api/v1/reports/trial-balance", headers=headers_a)).json()
    tb_b = (await client.get("/api/v1/reports/trial-balance", headers=headers_b)).json()
    assert Decimal(tb_a["total_debit"]) > Decimal("0")
    assert Decimal(tb_b["total_debit"]) == Decimal("0.0000")

    # Cross-tenant ledger FK injection (Company B voucher referencing Company A ledger) fails cleanly
    cross_fk = await client.post(
        "/api/v1/vouchers",
        headers=headers_b,
        json={
            "voucher_type": "JOURNAL",
            "voucher_date": "2026-08-12",
            "reference_no": "CROSS-FK-ATTEMPT",
            "narration": "Cross tenant hijack attempt",
            "status": "POSTED",
            "lines": [
                {"ledger_id": cash_b["id"], "debit_amount": "100.0000", "credit_amount": "0.0000"},
                {"ledger_id": cash_a["id"], "debit_amount": "0.0000", "credit_amount": "100.0000"},
            ],
        },
    )
    assert cross_fk.status_code in (400, 404, 422)


@pytest.mark.asyncio
async def test_multi_fy_lock_and_carry_forward(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """Create FY 2027-28, run idempotent carry-forward without double-counting, enforce period lock & close."""
    ctx = (await client.get("/api/v1/company")).json()
    company_id = ctx["id"]
    fy_2026_id = ctx["active_fiscal_year"]["id"]

    # Overlapping FY 2026 rejected
    overlap = await client.post("/api/v1/fiscal-years", json={"fy_start_year": 2026})
    assert overlap.status_code == 422

    ledgers = (await client.get("/api/v1/ledgers")).json()
    cash = _pick_ledger(ledgers, code="1001")
    sales = _pick_ledger(ledgers, code="4001")

    # Lock FY 2026-27 through 2026-10-31 BEFORE carry-forward
    lock_res = await client.patch(
        f"/api/v1/fiscal-years/{fy_2026_id}/lock",
        json={"lock_date": "2026-10-31", "is_closed": False, "reason": "H1 GSTR audit freeze"},
    )
    assert lock_res.status_code == 200
    assert lock_res.json()["lock_date"] == "2026-10-31"

    # Posting on or before lock_date is rejected (422)
    locked_post = await client.post(
        "/api/v1/vouchers",
        json={
            "voucher_type": "RECEIPT",
            "voucher_date": "2026-10-15",
            "narration": "Blocked backdated receipt",
            "status": "POSTED",
            "lines": [
                {"ledger_id": cash["id"], "debit_amount": "500.0000", "credit_amount": "0.0000"},
                {"ledger_id": sales["id"], "debit_amount": "0.0000", "credit_amount": "500.0000"},
            ],
        },
    )
    assert locked_post.status_code == 422

    # Posting after lock_date inside open FY succeeds
    open_post = await client.post(
        "/api/v1/vouchers",
        json={
            "voucher_type": "RECEIPT",
            "voucher_date": "2026-11-05",
            "narration": "Post-lock November receipt",
            "status": "POSTED",
            "lines": [
                {"ledger_id": cash["id"], "debit_amount": "500.0000", "credit_amount": "0.0000"},
                {"ledger_id": sales["id"], "debit_amount": "0.0000", "credit_amount": "500.0000"},
            ],
        },
    )
    assert open_post.status_code == 201

    # Create FY 2027-28 (2027-04-01 .. 2028-03-31)
    create_fy = await client.post("/api/v1/fiscal-years", json={"fy_start_year": 2027})
    assert create_fy.status_code == 201, create_fy.text
    fy_2027 = create_fy.json()
    assert fy_2027["label"] == "FY 2027-28"
    assert fy_2027["start_date"] == "2027-04-01"
    assert fy_2027["end_date"] == "2028-03-31"

    # Carry forward FY 2026-27 -> FY 2027-28 (also locks FY 2026-27 automatically)
    cf_res = await client.post(
        f"/api/v1/fiscal-years/{fy_2026_id}/carry-forward",
        json={"target_fiscal_year_id": fy_2027["id"]},
    )
    assert cf_res.status_code == 200, cf_res.text
    cf_body = cf_res.json()
    assert cf_body["difference"] == "0.0000"
    assert Decimal(cf_body["total_opening_dr"]) == Decimal(cf_body["total_opening_cr"])
    assert Decimal(cf_body["total_opening_dr"]) > Decimal("0")

    # Idempotent repeat returns the exact same opening voucher without duplication
    cf_repeat = await client.post(
        f"/api/v1/fiscal-years/{fy_2026_id}/carry-forward",
        json={"target_fiscal_year_id": fy_2027["id"]},
    )
    assert cf_repeat.status_code == 200
    assert cf_repeat.json()["opening_voucher_id"] == cf_body["opening_voucher_id"]

    # Trial balance as of 2027-04-01 stays balanced without double-counting OPENING-CF voucher
    tb_next = (
        await client.get(
            "/api/v1/reports/trial-balance",
            params={"from_date": "2027-04-01", "to_date": "2028-03-31"},
        )
    ).json()
    assert Decimal(tb_next["difference"]) == Decimal("0.0000")

    # Post-carry-forward posting into source FY 2026-27 is now blocked automatically (422)
    post_cf_blocked = await client.post(
        "/api/v1/vouchers",
        json={
            "voucher_type": "RECEIPT",
            "voucher_date": "2026-11-20",
            "narration": "Should be rejected after carry-forward lock",
            "status": "POSTED",
            "lines": [
                {"ledger_id": cash["id"], "debit_amount": "500.0000", "credit_amount": "0.0000"},
                {"ledger_id": sales["id"], "debit_amount": "0.0000", "credit_amount": "500.0000"},
            ],
        },
    )
    assert post_cf_blocked.status_code == 422

    # Hard close FY 2026-27 -> persists is_closed=True and remains locked
    close_res = await client.patch(
        f"/api/v1/fiscal-years/{fy_2026_id}/lock",
        json={"is_closed": True, "reason": "Annual accounts finalized"},
    )
    assert close_res.status_code == 200
    assert close_res.json()["is_closed"] is True

    closed_post = await client.post(
        "/api/v1/vouchers",
        json={
            "voucher_type": "RECEIPT",
            "voucher_date": "2026-11-21",
            "narration": "Should be rejected in closed FY",
            "status": "POSTED",
            "lines": [
                {"ledger_id": cash["id"], "debit_amount": "500.0000", "credit_amount": "0.0000"},
                {"ledger_id": sales["id"], "debit_amount": "0.0000", "credit_amount": "500.0000"},
            ],
        },
    )
    assert closed_post.status_code == 422

    fy_audits = list(
        (
            await db_session.execute(
                select(AuditLog).where(
                    AuditLog.company_id == company_id,
                    AuditLog.entity_type == AuditEntityType.FISCAL_YEAR.value,
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(fy_audits) >= 2


@pytest.mark.asyncio
async def test_bank_categorization_rules_engine(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """Rule dry-run has zero side effects; Banking suggestions surface rule; apply-batch creates GST voucher & reconciles."""
    bank_acc = (await db_session.execute(select(BankAccount).limit(1))).scalar_one()
    ledgers = (await client.get("/api/v1/ledgers")).json()
    expense_ledger = _pick_ledger(ledgers, code="5201")

    csv_payload = (
        "Date,Narration,Chq./Ref.No.,Value Dt,Withdrawal Amt.,Deposit Amt.,Closing Balance\n"
        "18/08/2026,RAZORPAY FEE AUG SETTLEMENT,UTR991822,18/08/2026,1180.00,,540000.00\n"
    )
    imp = await client.post(
        f"/api/v1/banking/accounts/{bank_acc.id}/import-csv",
        files={"file": ("hdfc_aug.csv", csv_payload.encode(), "text/csv")},
        data={"preset": "HDFC", "auto_reconcile": "false"},
    )
    assert imp.status_code == 201, imp.text

    line = (
        await db_session.execute(
            select(BankStatementLine)
            .where(BankStatementLine.narration.contains("RAZORPAY FEE AUG"))
            .limit(1)
        )
    ).scalar_one()
    assert line.status == StatementLineStatus.UNRECONCILED.value

    create_rule = await client.post(
        "/api/v1/automation/rules",
        json={
            "name": "Razorpay Gateway Fee (18% GST)",
            "priority": 10,
            "direction": "DEBIT",
            "match_field": "NARRATION",
            "match_operator": "CONTAINS",
            "match_pattern": "RAZORPAY",
            "target_ledger_id": expense_ledger["id"],
            "default_gst_rate": "18.0000",
            "is_reverse_charge": False,
            "narration_template": "Gateway charges auto-booked via rule",
            "is_active": True,
        },
    )
    assert create_rule.status_code == 201, create_rule.text
    rule_id = create_rule.json()["id"]

    # Banking suggestions surface explainable suggested_rule
    sugg = await client.get(
        f"/api/v1/banking/accounts/{bank_acc.id}/suggestions",
        params={"statement_line_id": line.id},
    )
    assert sugg.status_code == 200, sugg.text
    sugg_items = sugg.json()
    line_sugg = next(item for item in sugg_items if item["statement_line_id"] == line.id)
    suggested_rule = line_sugg["suggested_rule"]
    assert suggested_rule is not None
    assert suggested_rule["rule_id"] == rule_id
    assert "contains" in suggested_rule["explanation"].lower()

    # Dry run previews without mutating DB
    before_v_count = len((await db_session.execute(select(Voucher))).scalars().all())
    dry_run = await client.post(
        "/api/v1/automation/rules/dry-run",
        json={"rule_id": rule_id, "bank_account_id": bank_acc.id},
    )
    assert dry_run.status_code == 200, dry_run.text
    assert dry_run.json()["matched_count"] >= 1
    assert any(p["statement_line_id"] == line.id for p in dry_run.json()["previews"])
    after_dry_v_count = len((await db_session.execute(select(Voucher))).scalars().all())
    assert after_dry_v_count == before_v_count

    # Apply batch creates balanced GST voucher and reconciles line
    applied = await client.post(
        "/api/v1/automation/rules/apply-batch",
        json={"items": [{"statement_line_id": line.id, "rule_id": rule_id}]},
    )
    assert applied.status_code == 200, applied.text
    app_data = applied.json()
    assert app_data["applied_count"] == 1
    voucher_id = app_data["voucher_ids"][0]

    v_res = await client.get(f"/api/v1/vouchers/{voucher_id}")
    assert v_res.status_code == 200
    v_body = v_res.json()
    assert v_body["status"] == "POSTED"
    assert v_body["total_debit"] == "1180.0000"
    assert v_body["total_credit"] == "1180.0000"
    assert len(v_body["lines"]) >= 3

    await db_session.refresh(line)
    assert line.status == StatementLineStatus.RECONCILED.value

    rule_row = (
        await db_session.execute(select(CategorizationRule).where(CategorizationRule.id == rule_id))
    ).scalar_one()
    assert rule_row.hit_count == 1


@pytest.mark.asyncio
async def test_recurring_vouchers_idempotency_and_month_end_clamping(
    client: AsyncClient,
) -> None:
    """Monthly recurring template on day 31 clamps 2027-01-31 -> 2027-02-28 -> 2027-03-31 without duplicates."""
    ledgers = (await client.get("/api/v1/ledgers")).json()
    rent = _pick_ledger(ledgers, code="5201")
    bank = _pick_ledger(ledgers, code="1010")

    create_tpl = await client.post(
        "/api/v1/automation/recurring",
        json={
            "name": "Warehouse Monthly Rent",
            "voucher_type": "PAYMENT",
            "frequency": "MONTHLY",
            "interval_count": 1,
            "day_of_month": 31,
            "start_date": "2027-01-31",
            "auto_post": False,
            "reference_no": "RENT-BLR",
            "narration": "Monthly warehouse rent accrual",
            "lines": [
                {
                    "ledger_id": rent["id"],
                    "debit_amount": "25000.0000",
                    "credit_amount": "0.0000",
                },
                {
                    "ledger_id": bank["id"],
                    "debit_amount": "0.0000",
                    "credit_amount": "25000.0000",
                },
            ],
        },
    )
    assert create_tpl.status_code == 201, create_tpl.text
    tpl = create_tpl.json()
    assert tpl["next_run_date"] == "2027-01-31"

    # Run Jan 31 -> creates 1 DRAFT voucher, clamps next_run_date to Feb 28 (non-leap year 2027)
    run_jan = await client.post(
        "/api/v1/automation/recurring/run-due",
        json={"as_of_date": "2027-01-31"},
    )
    assert run_jan.status_code == 200, run_jan.text
    assert run_jan.json()["created_vouchers"] == 1
    jan_voucher_id = run_jan.json()["voucher_ids"][0]

    jan_v = (await client.get(f"/api/v1/vouchers/{jan_voucher_id}")).json()
    assert jan_v["status"] == "DRAFT"
    assert jan_v["voucher_date"] == "2027-01-31"
    assert jan_v["source_recurring_id"] == tpl["id"]

    # Second run on same date is idempotent -> 0 created
    run_jan_again = await client.post(
        "/api/v1/automation/recurring/run-due",
        json={"as_of_date": "2027-01-31"},
    )
    assert run_jan_again.status_code == 200
    assert run_jan_again.json()["created_vouchers"] == 0

    tpl_after_jan = next(
        t for t in (await client.get("/api/v1/automation/recurring")).json() if t["id"] == tpl["id"]
    )
    assert tpl_after_jan["next_run_date"] == "2027-02-28"

    # Run Feb 28 -> creates Feb voucher and advances next_run_date back to Mar 31
    run_feb = await client.post(
        "/api/v1/automation/recurring/run-due",
        json={"as_of_date": "2027-02-28"},
    )
    assert run_feb.status_code == 200
    assert run_feb.json()["created_vouchers"] == 1

    tpl_after_feb = next(
        t for t in (await client.get("/api/v1/automation/recurring")).json() if t["id"] == tpl["id"]
    )
    assert tpl_after_feb["next_run_date"] == "2027-03-31"


@pytest.mark.asyncio
async def test_ocr_gst_bill_inbox_validation_and_draft_conversion(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """OCR upload validates 10 MB size / magic bytes / SHA-256 duplicates, isolates tenant downloads, and creates DRAFT."""
    monkeypatch.setattr(get_settings(), "uploads_dir", str(tmp_path))

    # 1. Oversize (> 10 MB) -> 413
    oversize_bytes = b"\x89PNG\r\n\x1a\n" + (b"\x00" * (10 * 1024 * 1024 + 32))
    res_big = await client.post(
        "/api/v1/automation/ocr/upload",
        files={"file": ("huge_bill.png", oversize_bytes, "image/png")},
    )
    assert res_big.status_code == 413

    # 2. Invalid magic bytes disguised as PDF -> 415
    res_bad = await client.post(
        "/api/v1/automation/ocr/upload",
        files={"file": ("spoofed.pdf", b"NOT_A_REAL_PDF_FILE", "application/pdf")},
    )
    assert res_bad.status_code == 415

    # 3. Valid PNG upload -> 201 NEEDS_REVIEW, SHA-256 captured, zero vouchers auto-posted
    png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRSYNTHETIC_INVOICE_BYTES"
    expected_sha = hashlib.sha256(png_bytes).hexdigest()
    before_v = len((await client.get("/api/v1/reports/day-book")).json()["vouchers"])

    upload_ok = await client.post(
        "/api/v1/automation/ocr/upload",
        files={"file": ("vendor_gst_bill_01.png", png_bytes, "image/png")},
    )
    assert upload_ok.status_code == 201, upload_ok.text
    doc = upload_ok.json()
    assert doc["status"] == OcrDocumentStatus.NEEDS_REVIEW.value
    assert doc["file_sha256"] == expected_sha
    assert doc["extracted"] is not None
    assert doc["linked_voucher_id"] is None

    after_upload_v = len((await client.get("/api/v1/reports/day-book")).json()["vouchers"])
    assert after_upload_v == before_v

    # 4. Duplicate upload of exact same bytes -> 409 Conflict
    dup_res = await client.post(
        "/api/v1/automation/ocr/upload",
        files={"file": ("vendor_gst_bill_dup.png", png_bytes, "image/png")},
    )
    assert dup_res.status_code == 409

    # 5. Tenant file download check
    file_ok = await client.get(doc["preview_url"])
    assert file_ok.status_code == 200
    assert file_ok.content == png_bytes

    comp_b = (
        await client.post(
            "/api/v1/companies",
            json={
                "name": "OCR Isolated Co",
                "legal_name": "OCR Isolated Co Pvt Ltd",
                "state_code": "27",
                "fy_start_year": 2026,
            },
        )
    ).json()
    file_forbidden = await client.get(
        doc["preview_url"], headers={"X-Company-Id": str(comp_b["id"])}
    )
    assert file_forbidden.status_code == 404

    # 6. Edit extracted fields & convert to balanced DRAFT purchase voucher
    updated_extracted = dict(doc["extracted"])
    updated_extracted["supplier_name"] = "Edited Apex Tooling Pvt Ltd"
    updated_extracted["taxable_value"] = "10000.0000"
    updated_extracted["cgst_amount"] = "900.0000"
    updated_extracted["sgst_amount"] = "900.0000"
    updated_extracted["igst_amount"] = "0.0000"
    updated_extracted["grand_total"] = "11800.0000"

    patch_res = await client.patch(
        f"/api/v1/automation/ocr/documents/{doc['id']}",
        json={"extracted": updated_extracted},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["extracted"]["supplier_name"] == "Edited Apex Tooling Pvt Ltd"

    ledgers = (await client.get("/api/v1/ledgers")).json()
    vendor = _pick_ledger(ledgers, code="2001")
    purchase = _pick_ledger(ledgers, code="5001")

    conv_res = await client.post(
        f"/api/v1/automation/ocr/documents/{doc['id']}/create-draft",
        json={
            "vendor_ledger_id": vendor["id"],
            "expense_ledger_id": purchase["id"],
            "voucher_date": "2026-08-22",
            "narration": "OCR verified draft bill conversion",
        },
    )
    assert conv_res.status_code == 201, conv_res.text
    conv_body = conv_res.json()
    assert conv_body["document"]["status"] == OcrDocumentStatus.CONVERTED.value
    assert conv_body["voucher"]["status"] == VoucherStatus.DRAFT.value
    assert conv_body["voucher"]["source_ocr_doc_id"] == doc["id"]
    assert conv_body["voucher"]["total_debit"] == "11800.0000"
    assert conv_body["voucher"]["total_credit"] == "11800.0000"


@pytest.mark.asyncio
async def test_xray_endpoint_and_india_sandbox_adapters(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Voucher X-Ray combines GL lines, OCR bill attachment, and MCA audit diffs; Setu AA & GSP sandbox adapters work idempotently."""
    monkeypatch.setattr(get_settings(), "uploads_dir", str(tmp_path))

    # Upload & convert OCR bill to get full X-Ray linkage
    png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRXRAY_LINKED_BILL"
    doc = (
        await client.post(
            "/api/v1/automation/ocr/upload",
            files={"file": ("xray_bill.png", png_bytes, "image/png")},
        )
    ).json()
    ledgers = (await client.get("/api/v1/ledgers")).json()
    vendor = _pick_ledger(ledgers, code="2001")
    purchase = _pick_ledger(ledgers, code="5001")

    conv = (
        await client.post(
            f"/api/v1/automation/ocr/documents/{doc['id']}/create-draft",
            json={
                "vendor_ledger_id": vendor["id"],
                "expense_ledger_id": purchase["id"],
                "voucher_date": "2026-08-25",
            },
        )
    ).json()
    voucher_id = conv["voucher"]["id"]

    # Edit draft voucher to generate version_seq=2 audit entry
    edit_res = await client.put(
        f"/api/v1/vouchers/{voucher_id}",
        json={
            "expected_version_seq": conv["voucher"]["version_seq"],
            "edit_reason": "Post-OCR manager narration verification",
            "voucher_date": "2026-08-25",
            "reference_no": conv["voucher"]["reference_no"],
            "narration": "Verified against signed bill scan",
            "lines": [
                {
                    "ledger_id": ln["ledger_id"],
                    "debit_amount": ln["debit_amount"],
                    "credit_amount": ln["credit_amount"],
                    "line_narration": ln["line_narration"],
                }
                for ln in conv["voucher"]["lines"]
            ],
        },
    )
    assert edit_res.status_code == 200, edit_res.text

    xray_res = await client.get(f"/api/v1/vouchers/{voucher_id}/xray")
    assert xray_res.status_code == 200, xray_res.text
    xray = xray_res.json()
    assert xray["voucher"]["id"] == voucher_id
    assert xray["ocr_document"] is not None
    assert xray["ocr_document"]["id"] == doc["id"]
    assert xray["ocr_document"]["preview_url"].endswith(f"/{doc['id']}/file")
    assert len(xray["audit_history"]) >= 2
    assert xray["audit_history"][0]["version_seq"] > xray["audit_history"][1]["version_seq"]

    # Integrations status cleanly reports SANDBOX mode without keys
    status_res = await client.get("/api/v1/automation/integrations/status")
    assert status_res.status_code == 200
    keys = {item["key"]: item for item in status_res.json()["integrations"]}
    assert keys["setu_aa"]["mode"] == "SANDBOX"
    assert keys["india_gsp"]["mode"] == "SANDBOX"

    # Setu AA Sandbox consent & idempotent sync
    bank_acc = (await db_session.execute(select(BankAccount).limit(1))).scalar_one()
    consent = await client.post(
        f"/api/v1/automation/integrations/setu/consent/{bank_acc.id}"
    )
    assert consent.status_code == 200
    assert consent.json()["mode"] == "SANDBOX"

    sync1 = await client.post(
        f"/api/v1/automation/integrations/setu/sync-sandbox/{bank_acc.id}"
    )
    assert sync1.status_code == 200, sync1.text
    sync1_body = sync1.json()
    assert sync1_body["source_type"] == "SETU_AA"
    assert sync1_body["inserted_rows"] > 0

    sync2 = await client.post(
        f"/api/v1/automation/integrations/setu/sync-sandbox/{bank_acc.id}"
    )
    assert sync2.status_code == 200
    assert sync2.json()["inserted_rows"] == 0
    assert sync2.json()["skipped_duplicates"] == sync1_body["inserted_rows"]

    # India GSP sandbox lookup: valid Mod-36 GSTIN -> 200, malformed -> 422
    gsp_ok = await client.post(
        "/api/v1/automation/integrations/gsp/gstin-lookup/27AAACD1234F1Z7"
    )
    assert gsp_ok.status_code == 200, gsp_ok.text
    assert gsp_ok.json()["state_code"] == "27"
    assert gsp_ok.json()["status"] == "ACTIVE"

    gsp_bad = await client.post(
        "/api/v1/automation/integrations/gsp/gstin-lookup/27INVALID0000Z0"
    )
    assert gsp_bad.status_code == 422
