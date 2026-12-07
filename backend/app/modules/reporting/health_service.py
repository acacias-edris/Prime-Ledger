from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.money import ZERO, quantize_money
from app.models.banking import BankAccount, BankStatementLine, StatementLineStatus
from app.models.company import FiscalYear
from app.models.invoicing import Invoice, InvoiceStatus, InvoiceType
from app.models.ledger import (
    AccountGroup,
    AccountNature,
    Ledger,
    Voucher,
    VoucherLine,
    VoucherStatus,
    VoucherType,
)
from app.models.tax_compliance import Gstr2bReconStatus, Gstr2bRecord, ImsAction
from app.modules.ledger import service as ledger_service
from app.modules.ledger.service import (
    _fetch_posted_sums_by_ledger,
    get_active_company_and_fy,
)
from app.modules.reporting.schemas import (
    CleanupRadarResponse,
    CleanupRadarSummary,
    HealthCheckItemRead,
    HealthDrilldownRecord,
)

_BILL_TOKEN_RE = re.compile(r"[A-Z]+|\d+")


def normalize_bill_ref(raw: str | None) -> str:
    """
    Canonical invoice reference normalizer for duplicate vendor bill detection:
      "INV-0042" -> ["INV", "0042"] -> "INV42"
      "INV/42"   -> ["INV", "42"]   -> "INV42"
    """
    if not raw:
        return ""
    tokens = _BILL_TOKEN_RE.findall(raw.strip().upper())
    normalized: list[str] = []
    for tok in tokens:
        if tok.isdigit():
            normalized.append(tok.lstrip("0") or "0")
        else:
            normalized.append(tok)
    return "".join(normalized)


async def _compute_unpaid_purchase_amounts(
    db: AsyncSession,
    company_id: int,
    purchase_invoices: list[Invoice],
    ref_date: date,
) -> dict[int, Decimal]:
    """
    Computes remaining unpaid payable per POSTED PURCHASE invoice as of `ref_date`
    using FIFO settlement per vendor ledger against POSTED PAYMENT debits and DEBIT_NOTE totals.
    """
    if not purchase_invoices:
        return {}

    party_ids = sorted({inv.party_ledger_id for inv in purchase_invoices})

    # Debit Notes explicitly linked to an original purchase invoice reduce that bill first
    dn_rows = list(
        (
            await db.execute(
                select(Invoice).where(
                    Invoice.company_id == company_id,
                    Invoice.invoice_type == InvoiceType.DEBIT_NOTE.value,
                    Invoice.status == InvoiceStatus.POSTED.value,
                    Invoice.invoice_date <= ref_date,
                    Invoice.party_ledger_id.in_(party_ids),
                )
            )
        )
        .scalars()
        .all()
    )
    linked_dn_by_orig: dict[int, Decimal] = defaultdict(lambda: ZERO)
    unlinked_dn_by_party: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for dn in dn_rows:
        amt = quantize_money(dn.grand_total)
        if dn.original_invoice_id is not None:
            linked_dn_by_orig[dn.original_invoice_id] += amt
        else:
            unlinked_dn_by_party[dn.party_ledger_id] += amt

    # Posted PAYMENT / JOURNAL debits (excluding voucher IDs belonging to Invoices) settled on vendor ledger
    inv_voucher_ids_rows = (
        await db.execute(
            select(Invoice.voucher_id).where(
                Invoice.company_id == company_id,
                Invoice.voucher_id.isnot(None),
            )
        )
    ).scalars().all()
    inv_voucher_ids = {int(vid) for vid in inv_voucher_ids_rows if vid is not None}

    stmt_lines = (
        select(
            VoucherLine.ledger_id,
            VoucherLine.voucher_id,
            VoucherLine.debit_amount,
        )
        .join(Voucher, VoucherLine.voucher_id == Voucher.id)
        .where(
            Voucher.company_id == company_id,
            Voucher.status == VoucherStatus.POSTED.value,
            Voucher.voucher_date <= ref_date,
            Voucher.voucher_type.in_(
                [VoucherType.PAYMENT.value, VoucherType.JOURNAL.value]
            ),
            VoucherLine.ledger_id.in_(party_ids),
            VoucherLine.debit_amount > 0,
        )
    )
    pay_rows = (await db.execute(stmt_lines)).all()

    settled_pool: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for lid, vid, dr_amt in pay_rows:
        if int(vid) in inv_voucher_ids:
            continue
        settled_pool[int(lid)] += quantize_money(dr_amt)
    for pid, dn_amt in unlinked_dn_by_party.items():
        settled_pool[pid] += dn_amt

    # Group all company purchase invoices up to ref_date per vendor FIFO (oldest first)
    all_pur_rows = list(
        (
            await db.execute(
                select(Invoice)
                .where(
                    Invoice.company_id == company_id,
                    Invoice.invoice_type == InvoiceType.PURCHASE.value,
                    Invoice.status == InvoiceStatus.POSTED.value,
                    Invoice.invoice_date <= ref_date,
                    Invoice.party_ledger_id.in_(party_ids),
                )
                .order_by(Invoice.invoice_date.asc(), Invoice.id.asc())
            )
        )
        .scalars()
        .all()
    )

    by_party: dict[int, list[Invoice]] = defaultdict(list)
    for inv in all_pur_rows:
        by_party[inv.party_ledger_id].append(inv)

    unpaid_map: dict[int, Decimal] = {}
    for pid, invs in by_party.items():
        pool = quantize_money(settled_pool.get(pid, ZERO))
        for inv in invs:
            net_bill = max(
                ZERO,
                quantize_money(inv.grand_total - linked_dn_by_orig.get(inv.id, ZERO)),
            )
            if pool >= net_bill:
                pool = quantize_money(pool - net_bill)
                unpaid_map[inv.id] = ZERO
            else:
                unpaid_map[inv.id] = quantize_money(net_bill - pool)
                pool = ZERO

    return unpaid_map


async def get_cleanup_radar(
    db: AsyncSession,
    company_id: int,
    *,
    from_date: date | None = None,
    to_date: date | None = None,
    as_of_date: date | None = None,
) -> CleanupRadarResponse:
    anchor = to_date or from_date
    company, active_fy = await get_active_company_and_fy(db, company_id, anchor)
    eff_from = from_date or active_fy.start_date
    eff_to = to_date or active_fy.end_date
    ref_date = as_of_date or (to_date if to_date is not None else date.today())

    tb = await ledger_service.get_trial_balance(
        db,
        company_id=company.id,
        from_date=eff_from,
        to_date=eff_to,
        include_zero=False,
    )
    groups = list(
        (
            await db.execute(
                select(AccountGroup).where(AccountGroup.company_id == company.id)
            )
        )
        .scalars()
        .all()
    )
    groups_by_id = {g.id: g for g in groups}

    # 1. NEGATIVE_CASH_OR_BANK
    neg_cash_records: list[HealthDrilldownRecord] = []
    neg_cash_impact = ZERO
    for row in tb.rows:
        grp = groups_by_id.get(row.group_id)
        if grp is None or grp.code not in ("GRP-CASH", "GRP-BANK"):
            continue
        cr_amt = quantize_money(row.closing_credit)
        if cr_amt > ZERO:
            neg_cash_impact += cr_amt
            neg_cash_records.append(
                HealthDrilldownRecord(
                    entity_type="LEDGER",
                    entity_id=row.ledger_id,
                    ledger_id=row.ledger_id,
                    title=row.ledger_name,
                    subtitle=f"{row.group_name} ({row.ledger_code}) overdrawn with Credit balance",
                    record_date=eff_to,
                    amount=cr_amt,
                )
            )

    check_neg_cash = HealthCheckItemRead(
        code="NEGATIVE_CASH_OR_BANK",
        severity="CRITICAL",
        status="FLAGGED" if neg_cash_records else "PASS",
        title="Negative Cash or Bank Balance",
        description="Flags Cash-in-Hand or Bank ledgers showing an abnormal Credit closing balance.",
        count=len(neg_cash_records),
        impact_amount=quantize_money(neg_cash_impact),
        drilldown_records=neg_cash_records,
    )

    # 2. UNCLEARED_SUSPENSE
    suspense_records: list[HealthDrilldownRecord] = []
    suspense_impact = ZERO
    for row in tb.rows:
        lname = row.ledger_name.lower()
        gname = row.group_name.lower()
        if any(
            kw in lname or kw in gname
            for kw in ("suspense", "clearing", "opening balance diff")
        ):
            dr_amt = quantize_money(row.closing_debit)
            cr_amt = quantize_money(row.closing_credit)
            amt = dr_amt if dr_amt > ZERO else cr_amt
            side = "DR" if dr_amt > ZERO else "CR"
            if amt > ZERO:
                suspense_impact += amt
                suspense_records.append(
                    HealthDrilldownRecord(
                        entity_type="LEDGER",
                        entity_id=row.ledger_id,
                        ledger_id=row.ledger_id,
                        title=row.ledger_name,
                        subtitle=f"{row.group_name} · Uncleared {side} balance",
                        record_date=eff_to,
                        amount=amt,
                    )
                )

    check_suspense = HealthCheckItemRead(
        code="UNCLEARED_SUSPENSE",
        severity="CRITICAL",
        status="FLAGGED" if suspense_records else "PASS",
        title="Uncleared Suspense / Clearing Accounts",
        description="Flags suspense, clearing, or opening difference ledgers holding non-zero balances.",
        count=len(suspense_records),
        impact_amount=quantize_money(suspense_impact),
        drilldown_records=suspense_records,
    )

    # 3. DUPLICATE_VENDOR_BILLS
    period_purchases = list(
        (
            await db.execute(
                select(Invoice)
                .where(
                    Invoice.company_id == company.id,
                    Invoice.invoice_type == InvoiceType.PURCHASE.value,
                    Invoice.status == InvoiceStatus.POSTED.value,
                    Invoice.invoice_date >= eff_from,
                    Invoice.invoice_date <= eff_to,
                )
                .order_by(Invoice.invoice_date.asc(), Invoice.id.asc())
            )
        )
        .scalars()
        .all()
    )
    dup_groups: dict[tuple[str, str], list[Invoice]] = defaultdict(list)
    for inv in period_purchases:
        vendor_key = (
            (inv.party_gstin_snapshot or "").strip().upper()
            or f"LDG:{inv.party_ledger_id}"
        )
        bill_key = normalize_bill_ref(inv.supplier_invoice_no or inv.invoice_number)
        if bill_key:
            dup_groups[(vendor_key, bill_key)].append(inv)

    dup_records: list[HealthDrilldownRecord] = []
    dup_impact = ZERO
    for (_, bill_key), inv_list in dup_groups.items():
        if len(inv_list) < 2:
            continue
        for dup_inv in inv_list[1:]:
            amt = quantize_money(dup_inv.grand_total)
            dup_impact += amt
            dup_records.append(
                HealthDrilldownRecord(
                    entity_type="INVOICE",
                    entity_id=dup_inv.id,
                    voucher_id=dup_inv.voucher_id,
                    ledger_id=dup_inv.party_ledger_id,
                    title=f"{dup_inv.party_name_snapshot} · {dup_inv.supplier_invoice_no or dup_inv.invoice_number}",
                    subtitle=f"Normalized ref '{bill_key}' collides with {inv_list[0].invoice_number}",
                    reference_no=dup_inv.invoice_number,
                    record_date=dup_inv.invoice_date,
                    amount=amt,
                )
            )

    check_dup_bills = HealthCheckItemRead(
        code="DUPLICATE_VENDOR_BILLS",
        severity="CRITICAL",
        status="FLAGGED" if dup_records else "PASS",
        title="Duplicate Vendor Bill Numbers",
        description="Detects same-vendor purchase bills whose normalized invoice numbers collide (e.g., INV-0042 vs INV/42).",
        count=len(dup_records),
        impact_amount=quantize_money(dup_impact),
        drilldown_records=dup_records,
    )

    # 4. EXPENSE_OUTLIER_3X
    window_days = max((eff_to - eff_from).days, 0)
    prior_end = eff_from - timedelta(days=1)
    prior_start = prior_end - timedelta(days=window_days)

    curr_sums = await _fetch_posted_sums_by_ledger(
        db, company.id, from_date=eff_from, to_date=eff_to
    )
    prev_sums = await _fetch_posted_sums_by_ledger(
        db, company.id, from_date=prior_start, to_date=prior_end
    )
    exp_ledgers = list(
        (
            await db.execute(
                select(Ledger)
                .join(AccountGroup, Ledger.group_id == AccountGroup.id)
                .options(selectinload(Ledger.group))
                .where(
                    Ledger.company_id == company.id,
                    AccountGroup.nature == AccountNature.EXPENSE.value,
                )
            )
        )
        .scalars()
        .all()
    )
    outlier_records: list[HealthDrilldownRecord] = []
    outlier_impact = ZERO
    for ldg in exp_ledgers:
        c_dr, c_cr = curr_sums.get(ldg.id, (ZERO, ZERO))
        p_dr, p_cr = prev_sums.get(ldg.id, (ZERO, ZERO))
        curr_net = quantize_money(c_dr - c_cr)
        prev_net = quantize_money(p_dr - p_cr)
        if prev_net > ZERO and curr_net > quantize_money(prev_net * Decimal("3.0000")):
            excess = quantize_money(curr_net - prev_net)
            outlier_impact += excess
            ratio = (curr_net / prev_net).quantize(Decimal("0.1"))
            outlier_records.append(
                HealthDrilldownRecord(
                    entity_type="LEDGER",
                    entity_id=ldg.id,
                    ledger_id=ldg.id,
                    title=ldg.name,
                    subtitle=f"{ratio}x prior period (₹{prev_net} -> ₹{curr_net})",
                    record_date=eff_to,
                    amount=excess,
                    metadata={"prior_spend": str(prev_net), "current_spend": str(curr_net)},
                )
            )

    check_outliers = HealthCheckItemRead(
        code="EXPENSE_OUTLIER_3X",
        severity="WARNING",
        status="FLAGGED" if outlier_records else "PASS",
        title="Expense Outliers (> 3× Prior Window)",
        description="Flags Expense ledgers spending over 3x the preceding equal-length date window.",
        count=len(outlier_records),
        impact_amount=quantize_money(outlier_impact),
        drilldown_records=outlier_records,
    )

    # Load all POSTED PURCHASE invoices up to ref_date for checks 5 & 6
    all_pur_upto_ref = list(
        (
            await db.execute(
                select(Invoice)
                .where(
                    Invoice.company_id == company.id,
                    Invoice.invoice_type == InvoiceType.PURCHASE.value,
                    Invoice.status == InvoiceStatus.POSTED.value,
                    Invoice.invoice_date <= ref_date,
                )
                .order_by(Invoice.invoice_date.asc(), Invoice.id.asc())
            )
        )
        .scalars()
        .all()
    )
    unpaid_map = await _compute_unpaid_purchase_amounts(
        db, company.id, all_pur_upto_ref, ref_date
    )

    party_ledgers = {
        l.id: l
        for l in (
            await db.execute(
                select(Ledger).where(Ledger.company_id == company.id)
            )
        )
        .scalars()
        .all()
    }

    # 5. RULE_37_180_DAY_CLIFF (+ Sec 16(4) prior-FY Nov 30 cutoff countdown)
    r37_records: list[HealthDrilldownRecord] = []
    r37_impact = ZERO
    r37_critical = False

    for inv in all_pur_upto_ref:
        if not inv.is_itc_eligible or quantize_money(inv.tax_total) <= ZERO:
            continue
        unpaid = unpaid_map.get(inv.id, ZERO)
        if unpaid <= ZERO:
            continue
        days_aged = (ref_date - inv.invoice_date).days
        if days_aged >= 150:
            if days_aged >= 180:
                r37_critical = True
            itc_risk = quantize_money(inv.tax_total)
            r37_impact += itc_risk
            pldg = party_ledgers.get(inv.party_ledger_id)
            r37_records.append(
                HealthDrilldownRecord(
                    entity_type="INVOICE",
                    entity_id=inv.id,
                    voucher_id=inv.voucher_id,
                    ledger_id=inv.party_ledger_id,
                    title=f"{inv.party_name_snapshot} · {inv.supplier_invoice_no or inv.invoice_number}",
                    subtitle=(
                        f"Rule 37: Unpaid {days_aged}d / 180d cliff "
                        f"(Unpaid ₹{unpaid})"
                    ),
                    reference_no=inv.invoice_number,
                    record_date=inv.invoice_date,
                    amount=itc_risk,
                    days_aged=days_aged,
                    limit_days=180,
                    party_phone=pldg.party_phone if pldg else None,
                )
            )

    # Sec 16(4) addendum for prior FY
    fys = list(
        (
            await db.execute(
                select(FiscalYear)
                .where(FiscalYear.company_id == company.id)
                .order_by(FiscalYear.start_date.asc())
            )
        )
        .scalars()
        .all()
    )
    prior_fys = [fy for fy in fys if fy.end_date < active_fy.start_date]
    if prior_fys:
        prior_fy = prior_fys[-1]
        nov_30 = date(prior_fy.end_date.year, 11, 30)
        if ref_date <= nov_30:
            days_to_nov_30 = (nov_30 - ref_date).days
            matched_inv_ids = set(
                int(mid)
                for mid in (
                    await db.execute(
                        select(Gstr2bRecord.matched_invoice_id).where(
                            Gstr2bRecord.company_id == company.id,
                            Gstr2bRecord.matched_invoice_id.isnot(None),
                            Gstr2bRecord.recon_status == Gstr2bReconStatus.EXACT_MATCH.value,
                            Gstr2bRecord.ims_action != ImsAction.R.value,
                        )
                    )
                )
                .scalars()
                .all()
                if mid is not None
            )
            already_r37_ids = {rec.entity_id for rec in r37_records}
            for inv in all_pur_upto_ref:
                if (
                    prior_fy.start_date <= inv.invoice_date <= prior_fy.end_date
                    and inv.is_itc_eligible
                    and quantize_money(inv.tax_total) > ZERO
                    and inv.id not in matched_inv_ids
                ):
                    if days_to_nov_30 <= 30:
                        r37_critical = True
                    itc_risk = quantize_money(inv.tax_total)
                    if inv.id not in already_r37_ids:
                        r37_impact += itc_risk
                    pldg = party_ledgers.get(inv.party_ledger_id)
                    r37_records.append(
                        HealthDrilldownRecord(
                            entity_type="INVOICE",
                            entity_id=inv.id,
                            voucher_id=inv.voucher_id,
                            ledger_id=inv.party_ledger_id,
                            title=f"{inv.party_name_snapshot} · {inv.supplier_invoice_no or inv.invoice_number}",
                            subtitle=(
                                f"Sec 16(4) Cutoff: Unmatched {prior_fy.label} bill · "
                                f"{days_to_nov_30}d to 30-Nov deadline"
                            ),
                            reference_no=inv.invoice_number,
                            record_date=inv.invoice_date,
                            amount=itc_risk,
                            days_aged=days_to_nov_30,
                            limit_days=30,
                            party_phone=pldg.party_phone if pldg else None,
                            metadata={"days_to_nov_30": days_to_nov_30},
                        )
                    )

    check_rule37 = HealthCheckItemRead(
        code="RULE_37_180_DAY_CLIFF",
        severity="CRITICAL" if r37_critical else "WARNING",
        status="FLAGGED" if r37_records else "PASS",
        title="Rule 37 (180-Day Unpaid) & Sec 16(4) Cutoff",
        description="Flags ITC-eligible supplier bills unpaid >= 150 days (180d reversal risk) and prior-FY unmatched bills nearing Nov 30.",
        count=len(r37_records),
        impact_amount=quantize_money(r37_impact),
        drilldown_records=r37_records,
    )

    # 6. MSME_43BH_45_DAY_CLIFF
    msme_records: list[HealthDrilldownRecord] = []
    msme_impact = ZERO
    msme_critical = False
    for inv in all_pur_upto_ref:
        pldg = party_ledgers.get(inv.party_ledger_id)
        if pldg is None or not pldg.is_msme_vendor:
            continue
        unpaid = unpaid_map.get(inv.id, ZERO)
        if unpaid <= ZERO:
            continue
        limit_days = min(int(pldg.msme_payment_terms_days or 45), 45)
        days_aged = (ref_date - inv.invoice_date).days
        if days_aged >= 30:
            if days_aged > limit_days:
                msme_critical = True
            msme_impact += unpaid
            msme_records.append(
                HealthDrilldownRecord(
                    entity_type="INVOICE",
                    entity_id=inv.id,
                    voucher_id=inv.voucher_id,
                    ledger_id=inv.party_ledger_id,
                    title=f"{inv.party_name_snapshot} · {inv.supplier_invoice_no or inv.invoice_number}",
                    subtitle=(
                        f"Sec 43B(h): {days_aged}d aged / {limit_days}d cap "
                        f"({pldg.msme_udyam_no or 'Udyam Registered'})"
                    ),
                    reference_no=inv.invoice_number,
                    record_date=inv.invoice_date,
                    amount=unpaid,
                    days_aged=days_aged,
                    limit_days=limit_days,
                    msme_udyam_no=pldg.msme_udyam_no,
                    party_phone=pldg.party_phone,
                )
            )

    check_msme = HealthCheckItemRead(
        code="MSME_43BH_45_DAY_CLIFF",
        severity="CRITICAL" if msme_critical else "WARNING",
        status="FLAGGED" if msme_records else "PASS",
        title="MSME Sec 43B(h) 45-Day Payment Shield",
        description="Flags unpaid Micro & Small Enterprise bills approaching or past their 45-day tax deductibility cap.",
        count=len(msme_records),
        impact_amount=quantize_money(msme_impact),
        drilldown_records=msme_records,
    )

    # 7. UNRECONCILED_BANK_ITEMS
    bank_lines = list(
        (
            await db.execute(
                select(BankStatementLine)
                .join(BankAccount, BankStatementLine.bank_account_id == BankAccount.id)
                .options(selectinload(BankStatementLine.bank_account))
                .where(
                    BankAccount.company_id == company.id,
                    BankStatementLine.status.in_(
                        [
                            StatementLineStatus.UNRECONCILED.value,
                            StatementLineStatus.PARTIAL.value,
                        ]
                    ),
                    BankStatementLine.txn_date <= ref_date,
                )
                .order_by(BankStatementLine.txn_date.asc(), BankStatementLine.id.asc())
            )
        )
        .scalars()
        .all()
    )
    bank_records: list[HealthDrilldownRecord] = []
    bank_impact = ZERO
    for bl in bank_lines:
        days_aged = (ref_date - bl.txn_date).days
        if days_aged > 15:
            rem = quantize_money(bl.remaining_amount)
            bank_impact += rem
            b_name = bl.bank_account.bank_name if bl.bank_account else "Bank"
            bank_records.append(
                HealthDrilldownRecord(
                    entity_type="BANK_LINE",
                    entity_id=bl.id,
                    ledger_id=bl.bank_account.ledger_id if bl.bank_account else None,
                    title=f"{b_name} · {bl.narration[:60]}",
                    subtitle=f"{bl.status} for {days_aged}d (Ref: {bl.extracted_ref or bl.raw_ref_no or 'N/A'})",
                    reference_no=bl.extracted_ref or bl.raw_ref_no or None,
                    record_date=bl.txn_date,
                    amount=rem,
                    days_aged=days_aged,
                )
            )

    check_bank = HealthCheckItemRead(
        code="UNRECONCILED_BANK_ITEMS",
        severity="WARNING",
        status="FLAGGED" if bank_records else "PASS",
        title="Aging Unreconciled Bank Entries (> 15d)",
        description="Flags bank statement lines still UNRECONCILED or PARTIAL more than 15 days after transaction date.",
        count=len(bank_records),
        impact_amount=quantize_money(bank_impact),
        drilldown_records=bank_records,
    )

    checks = [
        check_neg_cash,
        check_suspense,
        check_dup_bills,
        check_outliers,
        check_rule37,
        check_msme,
        check_bank,
    ]
    flagged = [c for c in checks if c.status == "FLAGGED"]
    summary = CleanupRadarSummary(
        critical_count=sum(1 for c in flagged if c.severity == "CRITICAL"),
        warning_count=sum(1 for c in flagged if c.severity == "WARNING"),
        info_count=sum(1 for c in flagged if c.severity == "INFO"),
        passed_checks=sum(1 for c in checks if c.status == "PASS"),
        total_checks=len(checks),
    )
    return CleanupRadarResponse(
        company_id=company.id,
        from_date=eff_from,
        to_date=eff_to,
        as_of_date=ref_date,
        summary=summary,
        checks=checks,
    )
