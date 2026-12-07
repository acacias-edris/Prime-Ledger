from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.money import ZERO, quantize_money
from app.models.invoicing import Invoice, InvoiceStatus
from app.models.ledger import (
    AccountGroup,
    AccountNature,
    DrCr,
    Ledger,
    Voucher,
    VoucherLine,
    VoucherStatus,
    VoucherType,
)
from app.models.tax_compliance import Gstr2bRecord
from app.modules.ledger import service as ledger_service
from app.modules.ledger.exceptions import InvalidVoucherError, ResourceNotFoundError
from app.modules.ledger.service import _get_company, get_active_company_and_fy
from app.modules.reporting.excel_exporter import (
    ColumnSpec,
    SheetSpec,
    build_csv_bytes,
    build_xlsx_workbook,
    escape_excel_sheet_ref,
    sanitize_sheet_name,
)
from app.modules.reporting.schemas import (
    AuditPackRequest,
    ColumnarColumnCategory,
    ColumnarDynamicColumn,
    ColumnarRegisterResponse,
    ColumnarRegisterType,
    ColumnarRowRead,
    ColumnarTotalsRead,
    ReportExportRequest,
)
from app.modules.tax_india import ytd_recon_service

_CATEGORY_ORDER: dict[ColumnarColumnCategory, int] = {
    "TAXABLE": 1,
    "CGST": 2,
    "SGST": 3,
    "IGST": 4,
    "CESS": 5,
    "OTHER_CHARGE": 6,
    "TDS": 7,
    "ROUND_OFF": 8,
}

_PARTY_ANCHOR_GROUPS = frozenset(
    {
        "Sundry Debtors",
        "Sundry Creditors",
        "Bank Accounts",
        "Bank OD A/c",
        "Cash-in-Hand",
    }
)


def _slugify(val: str) -> str:
    cleaned = re.sub(r"[^a-z0-9_-]+", "_", (val or "").lower()).strip("_")
    return cleaned or "company"


def _classify_ledger_category(ledger: Ledger) -> ColumnarColumnCategory:
    lname = (ledger.name or "").lower()
    gname = (ledger.group.name if ledger.group else "").lower()
    if "cgst" in lname:
        return "CGST"
    if "sgst" in lname or "utgst" in lname:
        return "SGST"
    if "igst" in lname:
        return "IGST"
    if "cess" in lname:
        return "CESS"
    if "tds" in lname:
        return "TDS"
    if "round off" in lname or "round-off" in lname or "roundoff" in lname:
        return "ROUND_OFF"
    if any(
        tok in lname
        for tok in ("freight", "packing", "discount", "forwarding", "courier", "handling", "other charge")
    ):
        return "OTHER_CHARGE"
    if ledger.group and ledger.group.nature in (
        AccountNature.INCOME.value,
        AccountNature.EXPENSE.value,
    ):
        return "TAXABLE"
    if "stock-in-hand" in gname or "stock-in-hand" in lname:
        return "TAXABLE"
    return "OTHER_CHARGE"


def _is_cogs_line(ln: VoucherLine) -> bool:
    lname = (ln.ledger.name if ln.ledger else "").lower()
    return lname in ("cost of goods sold", "cogs") or "cost of goods" in lname


def _is_inventory_line(ln: VoucherLine) -> bool:
    lname = (ln.ledger.name if ln.ledger else "").lower()
    gname = (ln.ledger.group.name if ln.ledger and ln.ledger.group else "").lower()
    return lname in ("stock-in-hand", "inventory") or gname == "stock-in-hand"


async def get_columnar_register(
    db: AsyncSession,
    company_id: int | None,
    *,
    register_type: ColumnarRegisterType,
    ledger_id: int | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    include_gstin: bool = True,
    include_pan: bool = False,
    include_ref_no: bool = True,
    include_pos: bool = True,
    include_qty: bool = False,
    include_narration: bool = False,
    include_gstr2b_status: bool = False,
) -> ColumnarRegisterResponse:
    anchor_dt = from_date or to_date
    company, fy = await get_active_company_and_fy(db, company_id, anchor_dt)
    eff_from = from_date or fy.start_date
    eff_to = to_date or fy.end_date
    if eff_from > eff_to:
        raise InvalidVoucherError("from_date must be on or before to_date.")

    target_ledger: Ledger | None = None
    if register_type == "LEDGER":
        if ledger_id is None:
            raise InvalidVoucherError(
                "ledger_id is required when register_type is LEDGER."
            )
        target_ledger = (
            await db.execute(
                select(Ledger)
                .options(selectinload(Ledger.group))
                .where(Ledger.id == ledger_id, Ledger.company_id == company.id)
            )
        ).scalar_one_or_none()
        if target_ledger is None:
            raise ResourceNotFoundError(f"Ledger id={ledger_id} not found.")

    v_stmt = (
        select(Voucher)
        .options(
            selectinload(Voucher.lines)
            .selectinload(VoucherLine.ledger)
            .selectinload(Ledger.group)
        )
        .where(
            Voucher.company_id == company.id,
            Voucher.status == VoucherStatus.POSTED.value,
            Voucher.voucher_date >= eff_from,
            Voucher.voucher_date <= eff_to,
        )
        .order_by(Voucher.voucher_date.asc(), Voucher.id.asc())
    )
    if register_type == "LEDGER":
        assert target_ledger is not None
        v_stmt = v_stmt.where(
            Voucher.id.in_(
                select(VoucherLine.voucher_id).where(
                    VoucherLine.ledger_id == target_ledger.id
                )
            )
        )
    else:
        v_stmt = v_stmt.where(Voucher.voucher_type == register_type)

    vouchers = list((await db.execute(v_stmt)).scalars().all())
    voucher_ids = [v.id for v in vouchers]

    inv_by_vid: dict[int, Invoice] = {}
    if voucher_ids:
        inv_rows = list(
            (
                await db.execute(
                    select(Invoice)
                    .options(selectinload(Invoice.lines))
                    .where(
                        Invoice.company_id == company.id,
                        Invoice.voucher_id.in_(voucher_ids),
                    )
                )
            )
            .scalars()
            .all()
        )
        inv_by_vid = {int(i.voucher_id): i for i in inv_rows if i.voucher_id is not None}

    inv_ids = [i.id for i in inv_by_vid.values()]
    gstr2b_by_vid: dict[int, Gstr2bRecord] = {}
    gstr2b_by_iid: dict[int, Gstr2bRecord] = {}
    if include_gstr2b_status and (voucher_ids or inv_ids):
        rec_rows = list(
            (
                await db.execute(
                    select(Gstr2bRecord).where(
                        Gstr2bRecord.company_id == company.id,
                        (
                            (Gstr2bRecord.matched_voucher_id.in_(voucher_ids))
                            if voucher_ids
                            else False
                        )
                        | (
                            (Gstr2bRecord.matched_invoice_id.in_(inv_ids))
                            if inv_ids
                            else False
                        ),
                    )
                )
            )
            .scalars()
            .all()
        )
        for rec in rec_rows:
            if rec.matched_voucher_id is not None:
                gstr2b_by_vid[int(rec.matched_voucher_id)] = rec
            if rec.matched_invoice_id is not None:
                gstr2b_by_iid[int(rec.matched_invoice_id)] = rec

    discovered_ledgers: dict[int, Ledger] = {}
    parsed_rows: list[dict[str, Any]] = []

    is_credit_normal_ledger = (
        target_ledger is not None
        and target_ledger.group is not None
        and target_ledger.group.nature
        in (
            AccountNature.LIABILITY.value,
            AccountNature.EQUITY.value,
            AccountNature.INCOME.value,
        )
    )

    for v in vouchers:
        inv = inv_by_vid.get(v.id)
        lines = list(v.lines or [])
        if not lines:
            continue

        # Identify anchor line(s)
        anchor_line_ids: set[int] = set()
        party_ledger: Ledger | None = None

        if register_type == "LEDGER":
            assert target_ledger is not None
            for ln in lines:
                if ln.ledger_id == target_ledger.id:
                    anchor_line_ids.add(ln.id)
            contra_party = next(
                (
                    ln.ledger
                    for ln in lines
                    if ln.id not in anchor_line_ids
                    and ln.ledger
                    and ln.ledger.group
                    and ln.ledger.group.name in _PARTY_ANCHOR_GROUPS
                ),
                None,
            )
            party_ledger = contra_party or target_ledger
        else:
            anchor_line: VoucherLine | None = None
            if inv is not None:
                anchor_line = next(
                    (ln for ln in lines if ln.ledger_id == inv.party_ledger_id),
                    None,
                )
            if anchor_line is None:
                anchor_line = next(
                    (
                        ln
                        for ln in lines
                        if ln.ledger
                        and ln.ledger.group
                        and ln.ledger.group.name in _PARTY_ANCHOR_GROUPS
                    ),
                    lines[0],
                )
            anchor_line_ids.add(anchor_line.id)
            party_ledger = anchor_line.ledger

        # Perpetual Inventory COGS pair guard on SALES / CREDIT_NOTE
        excluded_cogs_ids: set[int] = set()
        if register_type in ("SALES", "CREDIT_NOTE"):
            cogs_lines = [ln for ln in lines if ln.id not in anchor_line_ids and _is_cogs_line(ln)]
            inv_lines = [ln for ln in lines if ln.id not in anchor_line_ids and _is_inventory_line(ln)]
            if cogs_lines and inv_lines:
                if register_type == "SALES":
                    cogs_sum = quantize_money(sum((quantize_money(l.debit_amount) for l in cogs_lines), ZERO))
                    inv_sum = quantize_money(sum((quantize_money(l.credit_amount) for l in inv_lines), ZERO))
                else:
                    cogs_sum = quantize_money(sum((quantize_money(l.credit_amount) for l in cogs_lines), ZERO))
                    inv_sum = quantize_money(sum((quantize_money(l.debit_amount) for l in inv_lines), ZERO))
                if cogs_sum > ZERO and cogs_sum == inv_sum:
                    excluded_cogs_ids = {ln.id for ln in cogs_lines + inv_lines}

        anchor_dr = quantize_money(
            sum((quantize_money(ln.debit_amount) for ln in lines if ln.id in anchor_line_ids), ZERO)
        )
        anchor_cr = quantize_money(
            sum((quantize_money(ln.credit_amount) for ln in lines if ln.id in anchor_line_ids), ZERO)
        )

        # Sign convention so SUM(dynamic_values) == gross_total identically
        if register_type in ("SALES", "DEBIT_NOTE"):
            gross_total = quantize_money(anchor_dr - anchor_cr)
            dyn_sign_mode = "CR_MINUS_DR"
        elif register_type in ("PURCHASE", "CREDIT_NOTE"):
            gross_total = quantize_money(anchor_cr - anchor_dr)
            dyn_sign_mode = "DR_MINUS_CR"
        else:
            if is_credit_normal_ledger:
                gross_total = quantize_money(anchor_cr - anchor_dr)
                dyn_sign_mode = "DR_MINUS_CR"
            else:
                gross_total = quantize_money(anchor_dr - anchor_cr)
                dyn_sign_mode = "CR_MINUS_DR"

        row_dyn: dict[int, Decimal] = defaultdict(lambda: ZERO)
        for ln in lines:
            if ln.id in anchor_line_ids or ln.id in excluded_cogs_ids:
                continue
            if ln.ledger is not None:
                discovered_ledgers[ln.ledger_id] = ln.ledger
            dr = quantize_money(ln.debit_amount)
            cr = quantize_money(ln.credit_amount)
            val = (cr - dr) if dyn_sign_mode == "CR_MINUS_DR" else (dr - cr)
            row_dyn[ln.ledger_id] = quantize_money(row_dyn[ln.ledger_id] + val)

        # Metadata enrichment
        p_gstin: str | None = None
        if include_gstin:
            p_gstin = (
                (inv.party_gstin_snapshot if inv else None)
                or (party_ledger.party_gstin if party_ledger else None)
            )
        p_pan: str | None = None
        if include_pan:
            raw_pan = party_ledger.party_pan if party_ledger else None
            if raw_pan:
                p_pan = raw_pan.strip().upper()
            else:
                g_candidate = (
                    (inv.party_gstin_snapshot if inv else None)
                    or (party_ledger.party_gstin if party_ledger else None)
                    or ""
                ).strip().upper()
                if len(g_candidate) == 15:
                    p_pan = g_candidate[2:12]

        ref_no = (
            (v.reference_no or (inv.supplier_invoice_no if inv else None))
            if include_ref_no
            else None
        )
        pos = (
            (
                (inv.place_of_supply if inv else None)
                or (party_ledger.party_state_code if party_ledger else None)
            )
            if include_pos
            else None
        )

        qty_summary: str | None = None
        tot_qty = ZERO
        if include_qty and inv is not None and inv.lines:
            uqc_totals: dict[str, Decimal] = defaultdict(lambda: ZERO)
            for il in inv.lines:
                q_val = quantize_money(il.quantity)
                tot_qty = quantize_money(tot_qty + q_val)
                uqc_lbl = (il.uqc_code or "NOS").strip().upper()
                uqc_totals[uqc_lbl] = quantize_money(uqc_totals[uqc_lbl] + q_val)
            qty_summary = ", ".join(
                f"{q:.2f} {u}" for u, q in sorted(uqc_totals.items())
            )

        g2b_status: str | None = None
        if include_gstr2b_status:
            if v.voucher_type == VoucherType.PURCHASE.value:
                rec = gstr2b_by_vid.get(v.id) or (
                    gstr2b_by_iid.get(inv.id) if inv else None
                )
                g2b_status = rec.recon_status if rec is not None else "MISSING_IN_2B"
            else:
                g2b_status = "N/A"

        parsed_rows.append(
            {
                "voucher": v,
                "party_ledger": party_ledger,
                "party_name": (
                    inv.party_name_snapshot
                    if inv and inv.party_name_snapshot
                    else (party_ledger.name if party_ledger else "Party")
                ),
                "party_gstin": p_gstin,
                "party_pan": p_pan,
                "ref_no": ref_no,
                "pos": pos,
                "qty_summary": qty_summary,
                "tot_qty": tot_qty,
                "narration": v.narration if include_narration else None,
                "g2b_status": g2b_status,
                "row_dyn": row_dyn,
                "gross_total": gross_total,
            }
        )

    # Sort dynamic columns deterministically by category priority then ledger.code ASC
    dyn_cols: list[ColumnarDynamicColumn] = []
    for ldg in discovered_ledgers.values():
        cat = _classify_ledger_category(ldg)
        dyn_cols.append(
            ColumnarDynamicColumn(
                key=f"ldg_{ldg.id}",
                ledger_id=ldg.id,
                ledger_code=ldg.code,
                label=ldg.name,
                category=cat,
            )
        )
    dyn_cols.sort(key=lambda c: (_CATEGORY_ORDER[c.category], c.ledger_code, c.ledger_id))

    taxable_col_keys = {c.key for c in dyn_cols if c.category == "TAXABLE"}
    dyn_totals: dict[str, Decimal] = {c.key: ZERO for c in dyn_cols}
    tot_taxable = ZERO
    tot_gross = ZERO
    rows_out: list[ColumnarRowRead] = []

    for item in parsed_rows:
        v: Voucher = item["voucher"]
        row_dyn_map: dict[str, Decimal] = {}
        row_taxable = ZERO
        for col in dyn_cols:
            val = quantize_money(item["row_dyn"].get(col.ledger_id, ZERO))
            row_dyn_map[col.key] = val
            dyn_totals[col.key] = quantize_money(dyn_totals[col.key] + val)
            if col.key in taxable_col_keys:
                row_taxable = quantize_money(row_taxable + val)

        gross_val = quantize_money(item["gross_total"])
        tot_taxable = quantize_money(tot_taxable + row_taxable)
        tot_gross = quantize_money(tot_gross + gross_val)

        p_ldg: Ledger | None = item["party_ledger"]
        rows_out.append(
            ColumnarRowRead(
                voucher_id=v.id,
                voucher_date=v.voucher_date,
                voucher_number=v.voucher_number,
                voucher_type=v.voucher_type,
                party_ledger_id=p_ldg.id if p_ldg else 0,
                party_name=item["party_name"],
                party_gstin=item["party_gstin"],
                party_pan=item["party_pan"],
                ref_no=item["ref_no"],
                place_of_supply=item["pos"],
                quantity_summary=item["qty_summary"],
                total_quantity=item["tot_qty"],
                narration=item["narration"],
                gstr2b_status=item["g2b_status"],
                taxable_value=row_taxable,
                dynamic_values=row_dyn_map,
                gross_total=gross_val,
            )
        )

    return ColumnarRegisterResponse(
        company_id=company.id,
        register_type=register_type,
        ledger_id=target_ledger.id if target_ledger else None,
        ledger_name=target_ledger.name if target_ledger else None,
        from_date=eff_from,
        to_date=eff_to,
        dynamic_columns=dyn_cols,
        rows=rows_out,
        totals=ColumnarTotalsRead(
            taxable_value=tot_taxable,
            dynamic_totals=dyn_totals,
            gross_total=tot_gross,
            row_count=len(rows_out),
        ),
    )


def _apply_preset_toggles(req: ReportExportRequest) -> ReportExportRequest:
    if req.preset == "CUSTOM":
        return req
    overrides = req.model_fields_set
    data = req.model_dump()
    if req.preset == "GST_COLUMNAR":
        preset_defaults: dict[str, Any] = {
            "condensed_vs_detailed": "DETAILED",
            "show_party_gstin": True,
            "show_party_pan": True,
            "show_voucher_no": True,
            "show_qty": True,
            "show_gstr2b_status": True,
            "show_narration": False,
        }
    elif req.preset == "CA_AUDIT_DETAILED":
        preset_defaults = {
            "condensed_vs_detailed": "DETAILED",
            "show_narration": True,
            "show_voucher_no": True,
            "show_opening_balance": True,
            "show_running_balance": True,
            "show_party_gstin": True,
        }
    else:  # PARTY_CONFIRMATION
        preset_defaults = {
            "condensed_vs_detailed": "CONDENSED",
            "show_voucher_no": True,
            "show_opening_balance": True,
            "show_running_balance": True,
            "show_narration": False,
            "show_party_gstin": False,
            "show_party_pan": False,
            "show_gstr2b_status": False,
        }
    for k, v in preset_defaults.items():
        if k not in overrides:
            data[k] = v
    return ReportExportRequest(**data)


async def export_universal_report(
    db: AsyncSession,
    company_id: int | None,
    payload: ReportExportRequest,
) -> tuple[bytes, str, str]:
    req = _apply_preset_toggles(payload)
    company, fy = await get_active_company_and_fy(db, company_id)
    eff_from = req.from_date or fy.start_date
    eff_to = req.to_date or fy.end_date
    period_label = f"{eff_from.isoformat()} to {eff_to.isoformat()}"

    sheet: SheetSpec

    if req.report_type == "COLUMNAR":
        reg_type: ColumnarRegisterType = req.register_type or "SALES"
        col_data = await get_columnar_register(
            db,
            company.id,
            register_type=reg_type,
            ledger_id=req.ledger_id,
            from_date=eff_from,
            to_date=eff_to,
            include_gstin=req.show_party_gstin,
            include_pan=req.show_party_pan,
            include_ref_no=True,
            include_pos=True,
            include_qty=req.show_qty,
            include_narration=req.show_narration,
            include_gstr2b_status=req.show_gstr2b_status,
        )
        cols: list[ColumnSpec] = [
            ColumnSpec("voucher_date", "Date", "date", width_hint=13),
        ]
        if req.show_voucher_no:
            cols.append(ColumnSpec("voucher_number", "Voucher No", "text", width_hint=18))
        cols.append(ColumnSpec("party_name", "Party Name", "text", width_hint=28))
        if req.show_party_gstin:
            cols.append(ColumnSpec("party_gstin", "Party GSTIN", "text", width_hint=18))
        if req.show_party_pan:
            cols.append(ColumnSpec("party_pan", "Party PAN", "text", width_hint=14))
        cols.append(ColumnSpec("ref_no", "Ref No", "text", width_hint=16))
        cols.append(ColumnSpec("place_of_supply", "POS", "text", width_hint=10))
        if req.show_qty:
            cols.append(ColumnSpec("quantity_summary", "Qty / UQC", "text", width_hint=16))
        if req.show_gstr2b_status:
            cols.append(ColumnSpec("gstr2b_status", "GSTR-2B Status", "text", width_hint=18))
        if req.show_narration:
            cols.append(ColumnSpec("narration", "Narration", "text", width_hint=32))
        for dc in col_data.dynamic_columns:
            cols.append(ColumnSpec(dc.key, dc.label, "money", sum_in_footer=True))
        cols.append(ColumnSpec("gross_total", "Gross Total (₹)", "money", sum_in_footer=True))

        rows: list[dict[str, Any]] = []
        for r in col_data.rows:
            rd: dict[str, Any] = {
                "voucher_date": r.voucher_date,
                "voucher_number": r.voucher_number,
                "party_name": r.party_name,
                "party_gstin": r.party_gstin or "",
                "party_pan": r.party_pan or "",
                "ref_no": r.ref_no or "",
                "place_of_supply": r.place_of_supply or "",
                "quantity_summary": r.quantity_summary or "",
                "gstr2b_status": r.gstr2b_status or "",
                "narration": r.narration or "",
                "gross_total": r.gross_total,
            }
            for k, v in r.dynamic_values.items():
                rd[k] = v
            rows.append(rd)

        sheet = SheetSpec(
            title=f"{reg_type.title()} Columnar",
            report_title=f"Columnar Register — {reg_type.replace('_', ' ')}",
            company_name=company.legal_name,
            company_gstin=company.gstin,
            fy_label=fy.label,
            period_label=period_label,
            columns=cols,
            rows=rows,
            footer_label="Grand Total",
            use_sum_formulas=True,
        )

    elif req.report_type == "LEDGER_STATEMENT":
        if req.ledger_id is None:
            raise InvalidVoucherError("ledger_id is required for LEDGER_STATEMENT export.")
        stmt_data = await ledger_service.get_ledger_statement(
            db,
            req.ledger_id,
            company_id=company.id,
            from_date=eff_from,
            to_date=eff_to,
        )
        party_ldg = await db.get(Ledger, req.ledger_id)
        cols = [ColumnSpec("voucher_date", "Date", "date", width_hint=13)]
        if req.show_voucher_no:
            cols.append(ColumnSpec("voucher_number", "Voucher No", "text", width_hint=18))
        cols.extend(
            [
                ColumnSpec("voucher_type", "Type", "text", width_hint=12),
                ColumnSpec("particulars", "Particulars", "text", width_hint=30),
            ]
        )
        if req.show_party_gstin and party_ldg and party_ldg.party_gstin:
            cols.append(ColumnSpec("party_gstin", "Party GSTIN", "text", width_hint=18))
        if req.show_narration:
            cols.append(ColumnSpec("narration", "Narration", "text", width_hint=32))
        cols.extend(
            [
                ColumnSpec("debit_amount", "Debit (₹)", "money", sum_in_footer=True),
                ColumnSpec("credit_amount", "Credit (₹)", "money", sum_in_footer=True),
            ]
        )
        if req.show_running_balance:
            cols.append(ColumnSpec("running_balance", "Running Bal (₹)", "money"))
            cols.append(ColumnSpec("running_dr_cr", "Dr/Cr", "text", width_hint=10))

        rows = []
        if req.show_opening_balance and stmt_data.opening_balance > ZERO:
            op_dr = stmt_data.opening_balance if stmt_data.opening_dr_cr == DrCr.DR else ZERO
            op_cr = stmt_data.opening_balance if stmt_data.opening_dr_cr == DrCr.CR else ZERO
            rows.append(
                {
                    "voucher_date": stmt_data.from_date,
                    "voucher_number": "OPENING",
                    "voucher_type": "B/F",
                    "particulars": "Opening Balance b/f",
                    "party_gstin": party_ldg.party_gstin if party_ldg else "",
                    "narration": "Opening balance brought forward",
                    "debit_amount": op_dr,
                    "credit_amount": op_cr,
                    "running_balance": stmt_data.opening_balance,
                    "running_dr_cr": stmt_data.opening_dr_cr.value,
                }
            )
        for ent in stmt_data.entries:
            rows.append(
                {
                    "voucher_date": ent.voucher_date,
                    "voucher_number": ent.voucher_number,
                    "voucher_type": ent.voucher_type.value,
                    "particulars": ent.particulars,
                    "party_gstin": party_ldg.party_gstin if party_ldg else "",
                    "narration": ent.narration,
                    "debit_amount": ent.debit_amount,
                    "credit_amount": ent.credit_amount,
                    "running_balance": ent.running_balance,
                    "running_dr_cr": ent.running_dr_cr.value,
                }
            )
        sheet = SheetSpec(
            title=f"{stmt_data.ledger_code} {stmt_data.ledger_name}",
            report_title=f"Ledger Statement — {stmt_data.ledger_code} · {stmt_data.ledger_name}",
            company_name=company.legal_name,
            company_gstin=company.gstin,
            fy_label=fy.label,
            period_label=period_label,
            columns=cols,
            rows=rows,
            footer_label="Period / Closing Totals",
            use_sum_formulas=True,
        )

    elif req.report_type == "DAY_BOOK":
        v_type = VoucherType(req.voucher_type) if req.voucher_type else None
        v_status = VoucherStatus(req.status) if req.status else None
        db_data = await ledger_service.get_day_book(
            db,
            company_id=company.id,
            from_date=req.from_date,
            to_date=req.to_date,
            voucher_type=v_type,
            status=v_status,
            search=req.search,
        )
        cols = [ColumnSpec("voucher_date", "Date", "date", width_hint=13)]
        if req.show_voucher_no:
            cols.append(ColumnSpec("voucher_number", "Voucher No", "text", width_hint=18))
        cols.append(ColumnSpec("voucher_type", "Type", "text", width_hint=13))
        if req.condensed_vs_detailed == "DETAILED":
            cols.append(ColumnSpec("ledger_code", "Code", "text", width_hint=10))
            cols.append(ColumnSpec("ledger_name", "Ledger Account", "text", width_hint=28))
        else:
            cols.append(ColumnSpec("particulars", "Particulars", "text", width_hint=30))
        if req.show_narration:
            cols.append(ColumnSpec("narration", "Narration", "text", width_hint=36))
        cols.extend(
            [
                ColumnSpec("debit_amount", "Debit (₹)", "money", sum_in_footer=True),
                ColumnSpec("credit_amount", "Credit (₹)", "money", sum_in_footer=True),
                ColumnSpec("status", "Status", "text", width_hint=12),
            ]
        )

        rows = []
        for v in db_data.vouchers:
            if req.condensed_vs_detailed == "DETAILED":
                for ln in v.lines:
                    narr_text = (
                        f"{v.narration} | {ln.line_narration}"
                        if ln.line_narration and v.narration
                        else (ln.line_narration or v.narration)
                    )
                    rows.append(
                        {
                            "voucher_date": v.voucher_date,
                            "voucher_number": v.voucher_number,
                            "voucher_type": v.voucher_type.value,
                            "ledger_code": ln.ledger_code,
                            "ledger_name": ln.ledger_name,
                            "narration": narr_text,
                            "debit_amount": ln.debit_amount,
                            "credit_amount": ln.credit_amount,
                            "status": v.status.value,
                        }
                    )
            else:
                rows.append(
                    {
                        "voucher_date": v.voucher_date,
                        "voucher_number": v.voucher_number,
                        "voucher_type": v.voucher_type.value,
                        "particulars": v.particulars,
                        "narration": v.narration,
                        "debit_amount": v.total_debit,
                        "credit_amount": v.total_credit,
                        "status": v.status.value,
                    }
                )
        sheet = SheetSpec(
            title="Day Book",
            report_title=f"Day Book Register ({req.condensed_vs_detailed.title()})",
            company_name=company.legal_name,
            company_gstin=company.gstin,
            fy_label=fy.label,
            period_label=period_label,
            columns=cols,
            rows=rows,
            footer_label="Day Book Total",
            use_sum_formulas=True,
        )

    elif req.report_type == "TRIAL_BALANCE":
        tb = await ledger_service.get_trial_balance(
            db,
            company_id=company.id,
            from_date=eff_from,
            to_date=eff_to,
            include_zero=req.include_zero_balances,
        )
        if req.condensed_vs_detailed == "CONDENSED":
            cols = [
                ColumnSpec("group_name", "Account Group", "text", width_hint=28),
                ColumnSpec("nature", "Nature", "text", width_hint=12),
                ColumnSpec("opening_debit", "Opening Dr (₹)", "money", sum_in_footer=True),
                ColumnSpec("opening_credit", "Opening Cr (₹)", "money", sum_in_footer=True),
                ColumnSpec("period_debit", "Period Dr (₹)", "money", sum_in_footer=True),
                ColumnSpec("period_credit", "Period Cr (₹)", "money", sum_in_footer=True),
                ColumnSpec("closing_debit", "Closing Dr (₹)", "money", sum_in_footer=True),
                ColumnSpec("closing_credit", "Closing Cr (₹)", "money", sum_in_footer=True),
            ]
            rows = [
                {
                    "group_name": g.group_name,
                    "nature": g.nature.value,
                    "opening_debit": g.opening_debit,
                    "opening_credit": g.opening_credit,
                    "period_debit": g.period_debit,
                    "period_credit": g.period_credit,
                    "closing_debit": g.closing_debit,
                    "closing_credit": g.closing_credit,
                }
                for g in tb.groups
            ]
        else:
            cols = [
                ColumnSpec("ledger_code", "Code", "text", width_hint=12),
                ColumnSpec("ledger_name", "Ledger Account", "text", width_hint=30),
                ColumnSpec("group_name", "Account Group", "text", width_hint=22),
                ColumnSpec("opening_debit", "Opening Dr (₹)", "money", sum_in_footer=True),
                ColumnSpec("opening_credit", "Opening Cr (₹)", "money", sum_in_footer=True),
                ColumnSpec("period_debit", "Period Dr (₹)", "money", sum_in_footer=True),
                ColumnSpec("period_credit", "Period Cr (₹)", "money", sum_in_footer=True),
                ColumnSpec("closing_debit", "Closing Dr (₹)", "money", sum_in_footer=True),
                ColumnSpec("closing_credit", "Closing Cr (₹)", "money", sum_in_footer=True),
            ]
            rows = [
                {
                    "ledger_code": r.ledger_code,
                    "ledger_name": r.ledger_name,
                    "group_name": r.group_name,
                    "opening_debit": r.opening_debit,
                    "opening_credit": r.opening_credit,
                    "period_debit": r.period_debit,
                    "period_credit": r.period_credit,
                    "closing_debit": r.closing_debit,
                    "closing_credit": r.closing_credit,
                }
                for r in tb.rows
            ]
        sheet = SheetSpec(
            title="Trial Balance",
            report_title=f"Trial Balance ({req.condensed_vs_detailed.title()})",
            company_name=company.legal_name,
            company_gstin=company.gstin,
            fy_label=fy.label,
            period_label=period_label,
            columns=cols,
            rows=rows,
            footer_label="Grand Totals",
            use_sum_formulas=True,
        )

    elif req.report_type == "PROFIT_LOSS":
        pl = await ledger_service.get_profit_loss(
            db,
            company_id=company.id,
            from_date=eff_from,
            to_date=eff_to,
        )
        cols = [
            ColumnSpec("section", "Section", "text", width_hint=20),
            ColumnSpec("ledger_code", "Code", "text", width_hint=12),
            ColumnSpec("ledger_name", "Account", "text", width_hint=32),
            ColumnSpec("group_name", "Group", "text", width_hint=22),
            ColumnSpec("amount", "Amount (₹)", "money", sum_in_footer=True),
        ]
        rows = []
        for sec_lbl, items in (
            ("Direct Income", pl.direct_income),
            ("Direct Expenses", pl.direct_expenses),
            ("Indirect Income", pl.indirect_income),
            ("Indirect Expenses", pl.indirect_expenses),
        ):
            for it in items:
                rows.append(
                    {
                        "section": sec_lbl,
                        "ledger_code": it.ledger_code,
                        "ledger_name": it.ledger_name,
                        "group_name": it.group_name,
                        "amount": it.amount,
                    }
                )
        rows.append(
            {
                "section": "Summary",
                "ledger_code": "GP",
                "ledger_name": "Gross Profit / (Loss)",
                "group_name": "Trading Account",
                "amount": pl.gross_profit,
            }
        )
        rows.append(
            {
                "section": "Summary",
                "ledger_code": "NP",
                "ledger_name": "Net Profit / (Loss)",
                "group_name": "Profit & Loss",
                "amount": pl.net_profit,
            }
        )
        sheet = SheetSpec(
            title="Profit & Loss",
            report_title="Trading & Profit & Loss Statement",
            company_name=company.legal_name,
            company_gstin=company.gstin,
            fy_label=fy.label,
            period_label=period_label,
            columns=cols,
            rows=rows,
            footer_label="Net Profit / (Loss)",
            use_sum_formulas=False,
            explicit_totals={"amount": pl.net_profit},
        )

    elif req.report_type == "BALANCE_SHEET":
        bs = await ledger_service.get_balance_sheet(
            db,
            company_id=company.id,
            as_of_date=eff_to,
            from_date=eff_from,
        )
        cols = [
            ColumnSpec("side", "Statement Side", "text", width_hint=20),
            ColumnSpec("group_name", "Account Group", "text", width_hint=26),
            ColumnSpec("ledger_code", "Code", "text", width_hint=12),
            ColumnSpec("ledger_name", "Ledger Account", "text", width_hint=32),
            ColumnSpec("amount", "Amount (₹)", "money", sum_in_footer=True),
        ]
        rows = []
        for side_lbl, grp_list in (
            ("Equity", bs.equity),
            ("Liabilities", bs.liabilities),
            ("Assets", bs.assets),
        ):
            for grp in grp_list:
                for it in grp.ledgers:
                    rows.append(
                        {
                            "side": side_lbl,
                            "group_name": grp.group_name,
                            "ledger_code": it.ledger_code,
                            "ledger_name": it.ledger_name,
                            "amount": it.amount,
                        }
                    )
        rows.append(
            {
                "side": "Equity",
                "group_name": "Current Period P&L",
                "ledger_code": "NP",
                "ledger_name": "Current Period Net Profit / (Loss)",
                "amount": bs.current_period_net_profit,
            }
        )
        sheet = SheetSpec(
            title="Balance Sheet",
            report_title=f"Balance Sheet (As of {bs.as_of_date.isoformat()})",
            company_name=company.legal_name,
            company_gstin=company.gstin,
            fy_label=fy.label,
            period_label=bs.as_of_date.isoformat(),
            columns=cols,
            rows=rows,
            footer_label="Total Assets",
            use_sum_formulas=False,
            explicit_totals={"amount": bs.total_assets},
        )

    else:  # YTD_GST_RECON
        ytd = await ytd_recon_service.get_ytd_gst_recon(
            db,
            company.id,
            fiscal_year_id=req.fiscal_year_id,
        )
        cols = [
            ColumnSpec("month_label", "Month", "text", width_hint=12),
            ColumnSpec("books_outward_tax", "Books Outward Tax (₹)", "money", sum_in_footer=True),
            ColumnSpec("gstr1_tax", "GSTR-1 Tax (₹)", "money", sum_in_footer=True),
            ColumnSpec("gstr3b_outward_tax", "GSTR-3B Tax (₹)", "money", sum_in_footer=True),
            ColumnSpec("diff_1_vs_3b_tax", "1 vs 3B Diff (₹)", "money", sum_in_footer=True),
            ColumnSpec("drc_01b_flag", "DRC-01B Risk", "text", width_hint=14),
            ColumnSpec("books_itc_total", "Books ITC (₹)", "money", sum_in_footer=True),
            ColumnSpec("gstr2b_itc_total", "GSTR-2B ITC (₹)", "money", sum_in_footer=True),
            ColumnSpec("gstr2a_itc_total", "GSTR-2A ITC (₹)", "money", sum_in_footer=True),
            ColumnSpec("gstr3b_itc_total", "GSTR-3B ITC (₹)", "money", sum_in_footer=True),
            ColumnSpec("diff_3b_vs_2b_itc", "3B vs 2B Diff (₹)", "money", sum_in_footer=True),
            ColumnSpec("drc_01c_flag", "DRC-01C Risk", "text", width_hint=14),
        ]
        rows = [
            {
                "month_label": m.month_label,
                "books_outward_tax": m.books_outward_tax,
                "gstr1_tax": m.gstr1_tax,
                "gstr3b_outward_tax": m.gstr3b_outward_tax,
                "diff_1_vs_3b_tax": m.diff_1_vs_3b_tax,
                "drc_01b_flag": "RISK (Rule 88C)" if m.drc_01b_risk else "OK",
                "books_itc_total": m.books_itc_total,
                "gstr2b_itc_total": m.gstr2b_itc_total,
                "gstr2a_itc_total": m.gstr2a_itc_total,
                "gstr3b_itc_total": m.gstr3b_itc_total,
                "diff_3b_vs_2b_itc": m.diff_3b_vs_2b_itc,
                "drc_01c_flag": "RISK (Rule 88D)" if m.drc_01c_risk else "OK",
            }
            for m in ytd.months
        ]
        sheet = SheetSpec(
            title="YTD GST Recon",
            report_title=f"12-Month YTD GST Reconciliation ({ytd.fiscal_year_label})",
            company_name=company.legal_name,
            company_gstin=company.gstin,
            fy_label=ytd.fiscal_year_label,
            period_label=ytd.fiscal_year_label,
            columns=cols,
            rows=rows,
            footer_label="YTD Total",
            use_sum_formulas=True,
        )

    c_slug = _slugify(company.legal_name)
    r_slug = req.report_type.lower()
    ext = "xlsx" if req.format == "XLSX" else "csv"
    filename = f"{c_slug}_{r_slug}_{eff_from.isoformat()}_{eff_to.isoformat()}.{ext}"

    if req.format == "XLSX":
        content = build_xlsx_workbook([sheet])
        media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        content = build_csv_bytes(sheet)
        media_type = "text/csv; charset=utf-8"

    return content, media_type, filename


async def export_audit_pack_xlsx(
    db: AsyncSession,
    company_id: int | None,
    payload: AuditPackRequest,
) -> tuple[bytes, str]:
    company, fy = await get_active_company_and_fy(db, company_id)
    eff_from = payload.from_date or fy.start_date
    eff_to = payload.to_date or fy.end_date
    if eff_from > eff_to:
        raise InvalidVoucherError("from_date must be on or before to_date.")
    period_label = f"{eff_from.isoformat()} to {eff_to.isoformat()}"

    group_label = "custom"
    if payload.group_id is not None:
        all_groups = list(
            (
                await db.execute(
                    select(AccountGroup).where(AccountGroup.company_id == company.id)
                )
            )
            .scalars()
            .all()
        )
        groups_by_id = {g.id: g for g in all_groups}
        root_grp = groups_by_id.get(payload.group_id)
        if root_grp is None:
            raise ResourceNotFoundError(
                f"AccountGroup id={payload.group_id} not found for company."
            )
        group_label = _slugify(root_grp.name)

        children_map: dict[int | None, list[int]] = defaultdict(list)
        for g in all_groups:
            children_map[g.parent_id].append(g.id)

        target_group_ids: set[int] = set()
        stack = [root_grp.id]
        while stack:
            curr = stack.pop()
            if curr in target_group_ids:
                continue
            target_group_ids.add(curr)
            stack.extend(children_map.get(curr, []))

        ledgers = list(
            (
                await db.execute(
                    select(Ledger)
                    .options(selectinload(Ledger.group))
                    .where(
                        Ledger.company_id == company.id,
                        Ledger.is_active.is_(True),
                        Ledger.group_id.in_(target_group_ids),
                    )
                    .order_by(Ledger.code.asc())
                )
            )
            .scalars()
            .all()
        )
    else:
        req_ids = list(dict.fromkeys(payload.ledger_ids or []))
        ledgers = list(
            (
                await db.execute(
                    select(Ledger)
                    .options(selectinload(Ledger.group))
                    .where(
                        Ledger.company_id == company.id,
                        Ledger.id.in_(req_ids),
                    )
                    .order_by(Ledger.code.asc())
                )
            )
            .scalars()
            .all()
        )

    if not ledgers:
        raise ResourceNotFoundError("No matching ledgers found for Audit Pack export.")

    statements = []
    for ldg in ledgers:
        stmt = await ledger_service.get_ledger_statement(
            db,
            ldg.id,
            company_id=company.id,
            from_date=eff_from,
            to_date=eff_to,
        )
        statements.append((ldg, stmt))

    if not payload.include_zero_ledgers:
        non_zero = [
            pair
            for pair in statements
            if pair[1].opening_balance > ZERO or len(pair[1].entries) > 0
        ]
        if non_zero:
            statements = non_zero

    used_names: set[str] = {"index & summary"}
    child_sheets: list[SheetSpec] = []
    index_rows: list[dict[str, Any]] = []
    index_hyperlinks: dict[int, tuple[str, str]] = {}

    for idx, (ldg, stmt) in enumerate(statements):
        sheet_title = sanitize_sheet_name(f"{ldg.code} {ldg.name}", used_names)
        escaped_target = f"#'{escape_excel_sheet_ref(sheet_title)}'!A1"
        index_hyperlinks[idx] = ("go_to_sheet", escaped_target)

        op_dr = stmt.opening_balance if stmt.opening_dr_cr == DrCr.DR else ZERO
        op_cr = stmt.opening_balance if stmt.opening_dr_cr == DrCr.CR else ZERO
        cl_dr = stmt.closing_balance if stmt.closing_dr_cr == DrCr.DR else ZERO
        cl_cr = stmt.closing_balance if stmt.closing_dr_cr == DrCr.CR else ZERO

        index_rows.append(
            {
                "code": stmt.ledger_code,
                "ledger_name": stmt.ledger_name,
                "group_name": stmt.group_name,
                "opening_dr": op_dr,
                "opening_cr": op_cr,
                "period_dr": stmt.period_debit,
                "period_cr": stmt.period_credit,
                "closing_dr": cl_dr,
                "closing_cr": cl_cr,
                "txns": len(stmt.entries),
                "go_to_sheet": f"Open {sheet_title}",
            }
        )

        c_cols: list[ColumnSpec] = [
            ColumnSpec("voucher_date", "Date", "date", width_hint=13),
            ColumnSpec("voucher_number", "Voucher No", "text", width_hint=18),
            ColumnSpec("voucher_type", "Voucher Type", "text", width_hint=13),
            ColumnSpec("particulars", "Particulars", "text", width_hint=28),
        ]
        if payload.include_narration:
            c_cols.append(ColumnSpec("narration", "Narration", "text", width_hint=32))
        c_cols.extend(
            [
                ColumnSpec("debit_amount", "Debit (₹)", "money", sum_in_footer=True),
                ColumnSpec("credit_amount", "Credit (₹)", "money", sum_in_footer=True),
                ColumnSpec("running_balance", "Running Balance (₹)", "money"),
                ColumnSpec("running_dr_cr", "Dr/Cr", "text", width_hint=8),
            ]
        )

        c_rows: list[dict[str, Any]] = []
        if stmt.opening_balance > ZERO:
            c_rows.append(
                {
                    "voucher_date": stmt.from_date,
                    "voucher_number": "OPENING",
                    "voucher_type": "B/F",
                    "particulars": "Opening Balance b/f",
                    "narration": "Opening balance brought forward",
                    "debit_amount": op_dr,
                    "credit_amount": op_cr,
                    "running_balance": stmt.opening_balance,
                    "running_dr_cr": stmt.opening_dr_cr.value,
                }
            )
        for ent in stmt.entries:
            c_rows.append(
                {
                    "voucher_date": ent.voucher_date,
                    "voucher_number": ent.voucher_number,
                    "voucher_type": ent.voucher_type.value,
                    "particulars": ent.particulars,
                    "narration": ent.narration,
                    "debit_amount": ent.debit_amount,
                    "credit_amount": ent.credit_amount,
                    "running_balance": ent.running_balance,
                    "running_dr_cr": ent.running_dr_cr.value,
                }
            )

        child_sheets.append(
            SheetSpec(
                title=sheet_title,
                report_title=f"Ledger Statement — {stmt.ledger_code} · {stmt.ledger_name}",
                company_name=company.legal_name,
                company_gstin=company.gstin,
                fy_label=fy.label,
                period_label=period_label,
                columns=c_cols,
                rows=c_rows,
                footer_label="Ledger Totals",
                use_sum_formulas=True,
                back_link_sheet="Index & Summary",
            )
        )

    index_sheet = SheetSpec(
        title="Index & Summary",
        report_title=f"Multi-Ledger Audit Pack — {len(child_sheets)} Ledgers",
        company_name=company.legal_name,
        company_gstin=company.gstin,
        fy_label=fy.label,
        period_label=period_label,
        columns=[
            ColumnSpec("code", "Code", "text", width_hint=10),
            ColumnSpec("ledger_name", "Ledger Name", "text", width_hint=30),
            ColumnSpec("group_name", "Account Group", "text", width_hint=22),
            ColumnSpec("opening_dr", "Opening Dr (₹)", "money", sum_in_footer=True),
            ColumnSpec("opening_cr", "Opening Cr (₹)", "money", sum_in_footer=True),
            ColumnSpec("period_dr", "Period Dr (₹)", "money", sum_in_footer=True),
            ColumnSpec("period_cr", "Period Cr (₹)", "money", sum_in_footer=True),
            ColumnSpec("closing_dr", "Closing Dr (₹)", "money", sum_in_footer=True),
            ColumnSpec("closing_cr", "Closing Cr (₹)", "money", sum_in_footer=True),
            ColumnSpec("txns", "Txns", "int", width_hint=10, sum_in_footer=True),
            ColumnSpec("go_to_sheet", "Go To Sheet", "text", width_hint=24),
        ],
        rows=index_rows,
        footer_label="Audit Pack Totals",
        use_sum_formulas=True,
        row_hyperlinks=index_hyperlinks,
    )

    xlsx_bytes = build_xlsx_workbook([index_sheet, *child_sheets])
    filename = (
        f"{_slugify(company.legal_name)}_audit_pack_{group_label}_"
        f"{eff_from.isoformat()}_{eff_to.isoformat()}.xlsx"
    )
    return xlsx_bytes, filename
