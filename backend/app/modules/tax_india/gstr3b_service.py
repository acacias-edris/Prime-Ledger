from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import begin_write_transaction
from app.core.money import ZERO, quantize_money
from app.models.invoicing import Invoice, InvoiceStatus, InvoiceType, SupplyType
from app.models.ledger import (
    AccountGroup,
    Ledger,
    Voucher,
    VoucherStatus,
    VoucherType,
)
from app.models.tax_compliance import (
    Gstr2bReconStatus,
    Gstr2bRecord,
    ImsAction,
)
from app.modules.ledger import service as ledger_service
from app.modules.ledger.exceptions import AccountingError, ResourceNotFoundError
from app.modules.ledger.schemas import VoucherCreate, VoucherLineCreate
from app.modules.ledger.service import _acquire_company_write_lock, _get_company
from app.modules.tax_india.schemas import (
    Gstr3bComputationResponse,
    Gstr3bJournalPreviewLine,
    Gstr3bPostSetoffResponse,
    Gstr3bTable31Row,
    ItcSetoffMatrixRead,
    TaxHeadsRead,
)
from app.modules.tax_india.validators import parse_return_period

RULE_86B_TURNOVER_THRESHOLD = Decimal("5000000.0000")
_ZERO_RATED_SUPPLIES = {
    SupplyType.EXPORT_LUT.value,
    SupplyType.EXPORT_WPAY.value,
    SupplyType.SEZ_LUT.value,
    SupplyType.SEZ_WPAY.value,
}


@dataclass(frozen=True)
class TaxHeads:
    igst: Decimal = ZERO
    cgst: Decimal = ZERO
    sgst: Decimal = ZERO
    cess: Decimal = ZERO

    def __post_init__(self) -> None:
        object.__setattr__(self, "igst", quantize_money(self.igst))
        object.__setattr__(self, "cgst", quantize_money(self.cgst))
        object.__setattr__(self, "sgst", quantize_money(self.sgst))
        object.__setattr__(self, "cess", quantize_money(self.cess))

    @property
    def total(self) -> Decimal:
        return quantize_money(self.igst + self.cgst + self.sgst + self.cess)

    def __add__(self, other: "TaxHeads") -> "TaxHeads":
        return TaxHeads(
            igst=self.igst + other.igst,
            cgst=self.cgst + other.cgst,
            sgst=self.sgst + other.sgst,
            cess=self.cess + other.cess,
        )

    def to_read(self) -> TaxHeadsRead:
        return TaxHeadsRead(
            igst=self.igst,
            cgst=self.cgst,
            sgst=self.sgst,
            cess=self.cess,
            total=self.total,
        )


@dataclass(frozen=True)
class ItcSetoffMatrix:
    igst_to_igst: Decimal
    igst_to_cgst: Decimal
    igst_to_sgst: Decimal
    cgst_to_cgst: Decimal
    cgst_to_igst: Decimal
    cgst_to_sgst: Decimal
    sgst_to_sgst: Decimal
    sgst_to_igst: Decimal
    sgst_to_cgst: Decimal
    cess_to_cess: Decimal
    closing_itc: TaxHeads
    cash_normal: TaxHeads
    cash_rcm: TaxHeads
    total_cash_payable: TaxHeads
    rule_86b_triggered: bool
    monthly_taxable_turnover: Decimal
    max_itc_cap: Decimal
    total_itc_used: Decimal
    min_cash_required: Decimal

    def to_read(self) -> ItcSetoffMatrixRead:
        return ItcSetoffMatrixRead(
            igst_to_igst=self.igst_to_igst,
            igst_to_cgst=self.igst_to_cgst,
            igst_to_sgst=self.igst_to_sgst,
            cgst_to_cgst=self.cgst_to_cgst,
            cgst_to_igst=self.cgst_to_igst,
            cgst_to_sgst=self.cgst_to_sgst,
            sgst_to_sgst=self.sgst_to_sgst,
            sgst_to_igst=self.sgst_to_igst,
            sgst_to_cgst=self.sgst_to_cgst,
            cess_to_cess=self.cess_to_cess,
            closing_itc=self.closing_itc.to_read(),
            cash_normal=self.cash_normal.to_read(),
            cash_rcm=self.cash_rcm.to_read(),
            total_cash_payable=self.total_cash_payable.to_read(),
            rule_86b_triggered=self.rule_86b_triggered,
            monthly_taxable_turnover=self.monthly_taxable_turnover,
            max_itc_cap=self.max_itc_cap,
            total_itc_used=self.total_itc_used,
            min_cash_required=self.min_cash_required,
        )


def solve_itc_setoff(
    *,
    output_normal: TaxHeads,
    output_rcm: TaxHeads,
    available_itc: TaxHeads,
    monthly_taxable_turnover: Decimal,
) -> ItcSetoffMatrix:
    """
    Pure, stateless CGST Rule 88A / Sections 49A & 49B + Rule 86B solver using exact Decimal.
    """
    out_ig = quantize_money(output_normal.igst)
    out_cg = quantize_money(output_normal.cgst)
    out_sg = quantize_money(output_normal.sgst)
    out_cs = quantize_money(output_normal.cess)

    av_ig = quantize_money(available_itc.igst)
    av_cg = quantize_money(available_itc.cgst)
    av_sg = quantize_money(available_itc.sgst)
    av_cs = quantize_money(available_itc.cess)

    # Step 1: Input IGST -> Output IGST (mandatory first)
    igst_to_igst = min(av_ig, out_ig)
    av_ig = quantize_money(av_ig - igst_to_igst)
    out_ig = quantize_money(out_ig - igst_to_igst)

    # Step 2: Exhaust ALL remaining Input IGST -> Output CGST & SGST (optimal shortfall-first)
    shortfall_cg = max(ZERO, quantize_money(out_cg - av_cg))
    shortfall_sg = max(ZERO, quantize_money(out_sg - av_sg))

    # Pass 2a: Eliminate CGST/SGST cash shortfalls & avoid stranding credit
    igst_to_cgst_1 = min(av_ig, shortfall_cg)
    av_ig = quantize_money(av_ig - igst_to_cgst_1)
    out_cg = quantize_money(out_cg - igst_to_cgst_1)

    igst_to_sgst_1 = min(av_ig, shortfall_sg)
    av_ig = quantize_money(av_ig - igst_to_sgst_1)
    out_sg = quantize_money(out_sg - igst_to_sgst_1)

    # Pass 2b: Mandatory Rule 88A exhaustion of remaining Input IGST before touching CGST/SGST ITC
    igst_to_cgst_2 = min(av_ig, out_cg)
    av_ig = quantize_money(av_ig - igst_to_cgst_2)
    out_cg = quantize_money(out_cg - igst_to_cgst_2)

    igst_to_sgst_2 = min(av_ig, out_sg)
    av_ig = quantize_money(av_ig - igst_to_sgst_2)
    out_sg = quantize_money(out_sg - igst_to_sgst_2)

    igst_to_cgst = quantize_money(igst_to_cgst_1 + igst_to_cgst_2)
    igst_to_sgst = quantize_money(igst_to_sgst_1 + igst_to_sgst_2)

    if av_ig > ZERO and (out_ig > ZERO or out_cg > ZERO or out_sg > ZERO):
        raise AssertionError("Rule 88A invariant violated: Input IGST not exhausted.")

    # Step 3: Input CGST -> Output CGST, then Output IGST (NEVER Output SGST)
    cgst_to_cgst = ZERO
    cgst_to_igst = ZERO
    cgst_to_sgst = ZERO
    if av_ig == ZERO:
        cgst_to_cgst = min(av_cg, out_cg)
        av_cg = quantize_money(av_cg - cgst_to_cgst)
        out_cg = quantize_money(out_cg - cgst_to_cgst)

        cgst_to_igst = min(av_cg, out_ig)
        av_cg = quantize_money(av_cg - cgst_to_igst)
        out_ig = quantize_money(out_ig - cgst_to_igst)

    # Step 4: Input SGST -> Output SGST, then Output IGST (NEVER Output CGST)
    sgst_to_sgst = ZERO
    sgst_to_igst = ZERO
    sgst_to_cgst = ZERO
    if av_ig == ZERO:
        sgst_to_sgst = min(av_sg, out_sg)
        av_sg = quantize_money(av_sg - sgst_to_sgst)
        out_sg = quantize_money(out_sg - sgst_to_sgst)

        sgst_to_igst = min(av_sg, out_ig)
        av_sg = quantize_money(av_sg - sgst_to_igst)
        out_ig = quantize_money(out_ig - sgst_to_igst)

    # Step 5: Input Cess -> Output Cess ONLY
    cess_to_cess = min(av_cs, out_cs)
    av_cs = quantize_money(av_cs - cess_to_cess)
    out_cs = quantize_money(out_cs - cess_to_cess)

    # Step 6: Rule 86B (99% cap when monthly Table 3.1(a) taxable turnover > Rs 50 Lakh)
    # Compensation Cess has its own self-contained credit/liability pool (Cess ITC can
    # ONLY be used against Cess output) and is OUTSIDE Rule 86B's CGST/SGST/IGST scope.
    turnover_q = quantize_money(monthly_taxable_turnover)
    rule_86b_triggered = turnover_q > RULE_86B_TURNOVER_THRESHOLD
    total_normal_out_gst_only = quantize_money(
        output_normal.igst + output_normal.cgst + output_normal.sgst
    )
    max_itc_cap = (
        quantize_money(total_normal_out_gst_only * Decimal("0.99"))
        if rule_86b_triggered
        else total_normal_out_gst_only
    )

    alloc = {
        "igst_to_igst": igst_to_igst,
        "igst_to_cgst": igst_to_cgst,
        "igst_to_sgst": igst_to_sgst,
        "cgst_to_cgst": cgst_to_cgst,
        "cgst_to_igst": cgst_to_igst,
        "cgst_to_sgst": cgst_to_sgst,
        "sgst_to_sgst": sgst_to_sgst,
        "sgst_to_igst": sgst_to_igst,
        "sgst_to_cgst": sgst_to_cgst,
    }
    avail_rem = {"igst": av_ig, "cgst": av_cg, "sgst": av_sg, "cess": av_cs}
    out_rem = {"igst": out_ig, "cgst": out_cg, "sgst": out_sg, "cess": out_cs}

    total_itc_used = quantize_money(sum(alloc.values(), ZERO))
    if rule_86b_triggered and total_itc_used > max_itc_cap:
        excess = quantize_money(total_itc_used - max_itc_cap)
        rollback_order = (
            ("sgst_to_igst", "sgst", "igst"),
            ("cgst_to_igst", "cgst", "igst"),
            ("sgst_to_sgst", "sgst", "sgst"),
            ("cgst_to_cgst", "cgst", "cgst"),
            ("igst_to_sgst", "igst", "sgst"),
            ("igst_to_cgst", "igst", "cgst"),
            ("igst_to_igst", "igst", "igst"),
        )
        for key, src_head, dst_head in rollback_order:
            if excess <= ZERO:
                break
            used_here = alloc[key]
            if used_here <= ZERO:
                continue
            trim = min(excess, used_here)
            alloc[key] = quantize_money(used_here - trim)
            avail_rem[src_head] = quantize_money(avail_rem[src_head] + trim)
            out_rem[dst_head] = quantize_money(out_rem[dst_head] + trim)
            excess = quantize_money(excess - trim)
        total_itc_used = quantize_money(sum(alloc.values(), ZERO))

    alloc["cess_to_cess"] = cess_to_cess
    total_itc_used = quantize_money(total_itc_used + cess_to_cess)

    closing_itc = TaxHeads(**avail_rem)
    cash_normal = TaxHeads(**out_rem)
    cash_rcm = TaxHeads(
        igst=output_rcm.igst,
        cgst=output_rcm.cgst,
        sgst=output_rcm.sgst,
        cess=output_rcm.cess,
    )
    total_cash_payable = cash_normal + cash_rcm

    return ItcSetoffMatrix(
        igst_to_igst=alloc["igst_to_igst"],
        igst_to_cgst=alloc["igst_to_cgst"],
        igst_to_sgst=alloc["igst_to_sgst"],
        cgst_to_cgst=alloc["cgst_to_cgst"],
        cgst_to_igst=alloc["cgst_to_igst"],
        cgst_to_sgst=alloc["cgst_to_sgst"],
        sgst_to_sgst=alloc["sgst_to_sgst"],
        sgst_to_igst=alloc["sgst_to_igst"],
        sgst_to_cgst=alloc["sgst_to_cgst"],
        cess_to_cess=alloc["cess_to_cess"],
        closing_itc=closing_itc,
        cash_normal=cash_normal,
        cash_rcm=cash_rcm,
        total_cash_payable=total_cash_payable,
        rule_86b_triggered=rule_86b_triggered,
        monthly_taxable_turnover=turnover_q,
        max_itc_cap=max_itc_cap,
        total_itc_used=total_itc_used,
        min_cash_required=total_cash_payable.total,
    )


async def _compute_gstr3b_internal(
    db: AsyncSession, company_id: int, company_gstin: str, period: str
) -> tuple[Gstr3bComputationResponse, TaxHeads, TaxHeads, ItcSetoffMatrix, date]:
    period_start, period_end = parse_return_period(period)

    invoices = list(
        (
            await db.execute(
                select(Invoice)
                .options(selectinload(Invoice.lines))
                .where(
                    Invoice.company_id == company_id,
                    Invoice.invoice_date >= period_start,
                    Invoice.invoice_date <= period_end,
                    Invoice.status == InvoiceStatus.POSTED.value,
                )
            )
        )
        .scalars()
        .all()
    )

    # Identify original invoice types for Credit/Debit Notes
    orig_ids = {inv.original_invoice_id for inv in invoices if inv.original_invoice_id is not None}
    orig_types: dict[int, str] = {}
    if orig_ids:
        rows = (
            await db.execute(
                select(Invoice.id, Invoice.invoice_type).where(
                    Invoice.company_id == company_id,
                    Invoice.id.in_(orig_ids),
                )
            )
        ).all()
        orig_types = {int(r[0]): str(r[1]) for r in rows}

    party_ids = {inv.party_ledger_id for inv in invoices}
    group_names: dict[int, str] = {}
    if party_ids:
        rows = (
            await db.execute(
                select(Ledger.id, AccountGroup.name)
                .join(AccountGroup, Ledger.group_id == AccountGroup.id)
                .where(Ledger.company_id == company_id, Ledger.id.in_(party_ids))
            )
        ).all()
        group_names = {int(r[0]): str(r[1]) for r in rows}

    def _is_outward(inv: Invoice) -> bool:
        if inv.invoice_type == InvoiceType.SALES.value:
            return True
        if inv.invoice_type not in (InvoiceType.CREDIT_NOTE.value, InvoiceType.DEBIT_NOTE.value):
            return False
        if inv.original_invoice_id is not None and inv.original_invoice_id in orig_types:
            return orig_types[inv.original_invoice_id] == InvoiceType.SALES.value
        gname = (group_names.get(inv.party_ledger_id) or "").lower()
        return any(tok in gname for tok in ("debtor", "customer", "receivable"))

    # Table 3.1
    t31a_tx = t31a_ig = t31a_cg = t31a_sg = t31a_cs = ZERO
    t31b_tx = t31b_ig = t31b_cs = ZERO
    t31c_tx = ZERO
    t31d_tx = t31d_ig = t31d_cg = t31d_sg = t31d_cs = ZERO

    # RCM Table 4A(3) & Sec 17(5) blocked tracking
    rcm_4a_ig = rcm_4a_cg = rcm_4a_sg = rcm_4a_cs = ZERO
    t4b_ig = t4b_cg = t4b_sg = t4b_cs = ZERO

    for inv in invoices:
        if _is_outward(inv):
            sign = Decimal("-1") if inv.invoice_type == InvoiceType.CREDIT_NOTE.value else Decimal("1")
            if inv.supply_type in _ZERO_RATED_SUPPLIES:
                t31b_tx += quantize_money(inv.taxable_total) * sign
                t31b_ig += quantize_money(inv.igst_total) * sign
                t31b_cs += quantize_money(inv.cess_total) * sign
            elif not inv.is_rcm:
                if inv.lines:
                    for ln in inv.lines:
                        line_rate = (
                            quantize_money(ln.cgst_rate)
                            + quantize_money(ln.sgst_rate)
                            + quantize_money(ln.igst_rate)
                            + quantize_money(ln.cess_rate)
                        )
                        if line_rate == ZERO:
                            t31c_tx += quantize_money(ln.taxable_amount) * sign
                        else:
                            t31a_tx += quantize_money(ln.taxable_amount) * sign
                            t31a_ig += quantize_money(ln.igst_amount) * sign
                            t31a_cg += quantize_money(ln.cgst_amount) * sign
                            t31a_sg += quantize_money(ln.sgst_amount) * sign
                            t31a_cs += quantize_money(ln.cess_amount) * sign
                elif quantize_money(inv.tax_total) == ZERO:
                    t31c_tx += quantize_money(inv.taxable_total) * sign
                else:
                    t31a_tx += quantize_money(inv.taxable_total) * sign
                    t31a_ig += quantize_money(inv.igst_total) * sign
                    t31a_cg += quantize_money(inv.cgst_total) * sign
                    t31a_sg += quantize_money(inv.sgst_total) * sign
                    t31a_cs += quantize_money(inv.cess_total) * sign
        elif inv.invoice_type == InvoiceType.PURCHASE.value and inv.is_rcm:
            t31d_tx += quantize_money(inv.taxable_total)
            t31d_ig += quantize_money(inv.igst_total)
            t31d_cg += quantize_money(inv.cgst_total)
            t31d_sg += quantize_money(inv.sgst_total)
            t31d_cs += quantize_money(inv.cess_total)
            # Table 4A(3) reports gross RCM inward tax; blocked Sec 17(5) lines/header go to Table 4B.
            rcm_4a_ig += quantize_money(inv.igst_total)
            rcm_4a_cg += quantize_money(inv.cgst_total)
            rcm_4a_sg += quantize_money(inv.sgst_total)
            rcm_4a_cs += quantize_money(inv.cess_total)
            for ln in inv.lines:
                if not (inv.is_itc_eligible and ln.is_itc_eligible):
                    t4b_ig += quantize_money(ln.igst_amount)
                    t4b_cg += quantize_money(ln.cgst_amount)
                    t4b_sg += quantize_money(ln.sgst_amount)
                    t4b_cs += quantize_money(ln.cess_amount)
        elif inv.invoice_type == InvoiceType.DEBIT_NOTE.value and not _is_outward(inv):
            # Purchase Debit Note (return) reverses claimed ITC via Table 4B
            for ln in inv.lines:
                if inv.is_itc_eligible and ln.is_itc_eligible:
                    t4b_ig += quantize_money(ln.igst_amount)
                    t4b_cg += quantize_money(ln.cgst_amount)
                    t4b_sg += quantize_money(ln.sgst_amount)
                    t4b_cs += quantize_money(ln.cess_amount)

    # Table 4A(5): Strictly GSTR-2B driven (B2B/B2BA add, CDNR/CDNRA subtract, MIN(portal, book) on mismatch)
    recs = list(
        (
            await db.execute(
                select(Gstr2bRecord)
                .options(selectinload(Gstr2bRecord.matched_invoice).selectinload(Invoice.lines))
                .where(
                    Gstr2bRecord.company_id == company_id,
                    Gstr2bRecord.return_period == period,
                    Gstr2bRecord.is_reverse_charge.is_(False),
                    Gstr2bRecord.itc_availability == "Y",
                    Gstr2bRecord.ims_action.in_([ImsAction.A.value, ImsAction.NAT.value]),
                    Gstr2bRecord.recon_status.in_(
                        [
                            Gstr2bReconStatus.EXACT_MATCH.value,
                            Gstr2bReconStatus.VALUE_MISMATCH.value,
                        ]
                    ),
                )
            )
        )
        .scalars()
        .all()
    )

    b2b_4a_ig = b2b_4a_cg = b2b_4a_sg = b2b_4a_cs = ZERO
    for rec in recs:
        matched = rec.matched_invoice
        if matched is None:
            continue
        sign = Decimal("-1") if rec.doc_category in ("CDNR", "CDNRA") else Decimal("1")

        # Sec 16(2)(aa) conservatism on VALUE_MISMATCH (and matched invoices)
        eff_ig = min(quantize_money(rec.igst_amount), quantize_money(matched.igst_total))
        eff_cg = min(quantize_money(rec.cgst_amount), quantize_money(matched.cgst_total))
        eff_sg = min(quantize_money(rec.sgst_amount), quantize_money(matched.sgst_total))
        eff_cs = min(quantize_money(rec.cess_amount), quantize_money(matched.cess_total))

        b2b_4a_ig += eff_ig * sign
        b2b_4a_cg += eff_cg * sign
        b2b_4a_sg += eff_sg * sign
        b2b_4a_cs += eff_cs * sign

        # Route any Sec 17(5) blocked portion of this matched invoice to Table 4B(1)
        if not matched.is_itc_eligible:
            t4b_ig += eff_ig * sign
            t4b_cg += eff_cg * sign
            t4b_sg += eff_sg * sign
            t4b_cs += eff_cs * sign
        else:
            blk_ig = quantize_money(
                sum((quantize_money(l.igst_amount) for l in matched.lines if not l.is_itc_eligible), ZERO)
            )
            blk_cg = quantize_money(
                sum((quantize_money(l.cgst_amount) for l in matched.lines if not l.is_itc_eligible), ZERO)
            )
            blk_sg = quantize_money(
                sum((quantize_money(l.sgst_amount) for l in matched.lines if not l.is_itc_eligible), ZERO)
            )
            blk_cs = quantize_money(
                sum((quantize_money(l.cess_amount) for l in matched.lines if not l.is_itc_eligible), ZERO)
            )
            t4b_ig += min(eff_ig, blk_ig) * sign
            t4b_cg += min(eff_cg, blk_cg) * sign
            t4b_sg += min(eff_sg, blk_sg) * sign
            t4b_cs += min(eff_cs, blk_cs) * sign

    table_4a_3 = TaxHeads(rcm_4a_ig, rcm_4a_cg, rcm_4a_sg, rcm_4a_cs)
    table_4a_5 = TaxHeads(
        max(ZERO, b2b_4a_ig),
        max(ZERO, b2b_4a_cg),
        max(ZERO, b2b_4a_sg),
        max(ZERO, b2b_4a_cs),
    )
    table_4a_total = table_4a_3 + table_4a_5
    table_4b = TaxHeads(
        max(ZERO, t4b_ig),
        max(ZERO, t4b_cg),
        max(ZERO, t4b_sg),
        max(ZERO, t4b_cs),
    )
    table_4c = TaxHeads(
        igst=max(ZERO, quantize_money(table_4a_total.igst - table_4b.igst)),
        cgst=max(ZERO, quantize_money(table_4a_total.cgst - table_4b.cgst)),
        sgst=max(ZERO, quantize_money(table_4a_total.sgst - table_4b.sgst)),
        cess=max(ZERO, quantize_money(table_4a_total.cess - table_4b.cess)),
    )

    output_normal = TaxHeads(
        igst=max(ZERO, quantize_money(t31a_ig + t31b_ig)),
        cgst=max(ZERO, quantize_money(t31a_cg)),
        sgst=max(ZERO, quantize_money(t31a_sg)),
        cess=max(ZERO, quantize_money(t31a_cs + t31b_cs)),
    )
    output_rcm = TaxHeads(
        igst=max(ZERO, quantize_money(t31d_ig)),
        cgst=max(ZERO, quantize_money(t31d_cg)),
        sgst=max(ZERO, quantize_money(t31d_sg)),
        cess=max(ZERO, quantize_money(t31d_cs)),
    )

    matrix = solve_itc_setoff(
        output_normal=output_normal,
        output_rcm=output_rcm,
        available_itc=table_4c,
        monthly_taxable_turnover=max(ZERO, quantize_money(t31a_tx)),
    )

    ref_no = f"GSTR3B-{period}"
    existing_voucher = (
        await db.execute(
            select(Voucher).where(
                Voucher.company_id == company_id,
                Voucher.voucher_type == VoucherType.TAX_SETOFF.value,
                Voucher.reference_no == ref_no,
                Voucher.status == VoucherStatus.POSTED.value,
            )
        )
    ).scalar_one_or_none()

    preview: list[Gstr3bJournalPreviewLine] = []
    if output_normal.igst > ZERO:
        preview.append(
            Gstr3bJournalPreviewLine(
                ledger_name="Output IGST",
                side="DR",
                amount=output_normal.igst,
                note=f"Clear Outward IGST ({period})",
            )
        )
    if output_normal.cgst > ZERO:
        preview.append(
            Gstr3bJournalPreviewLine(
                ledger_name="Output CGST",
                side="DR",
                amount=output_normal.cgst,
                note=f"Clear Outward CGST ({period})",
            )
        )
    if output_normal.sgst > ZERO:
        preview.append(
            Gstr3bJournalPreviewLine(
                ledger_name="Output SGST",
                side="DR",
                amount=output_normal.sgst,
                note=f"Clear Outward SGST ({period})",
            )
        )
    if output_normal.cess > ZERO:
        preview.append(
            Gstr3bJournalPreviewLine(
                ledger_name="Output Cess",
                side="DR",
                amount=output_normal.cess,
                note=f"Clear Outward Cess ({period})",
            )
        )
    for head_label, amt in (
        ("IGST", output_rcm.igst),
        ("CGST", output_rcm.cgst),
        ("SGST", output_rcm.sgst),
        ("Cess", output_rcm.cess),
    ):
        if amt > ZERO:
            preview.append(
                Gstr3bJournalPreviewLine(
                    ledger_name=f"Output {head_label} (RCM Cash)",
                    side="DR",
                    amount=amt,
                    note=f"Clear RCM {head_label} liability ({period})",
                )
            )

    used_ig = quantize_money(
        matrix.igst_to_igst + matrix.igst_to_cgst + matrix.igst_to_sgst
    )
    used_cg = quantize_money(matrix.cgst_to_cgst + matrix.cgst_to_igst)
    used_sg = quantize_money(matrix.sgst_to_sgst + matrix.sgst_to_igst)
    used_cs = quantize_money(matrix.cess_to_cess)
    if used_ig > ZERO:
        preview.append(
            Gstr3bJournalPreviewLine(
                ledger_name="Input IGST",
                side="CR",
                amount=used_ig,
                note="Rule 88A Input IGST ITC utilized",
            )
        )
    if used_cg > ZERO:
        preview.append(
            Gstr3bJournalPreviewLine(
                ledger_name="Input CGST",
                side="CR",
                amount=used_cg,
                note="Sec 49 Input CGST ITC utilized",
            )
        )
    if used_sg > ZERO:
        preview.append(
            Gstr3bJournalPreviewLine(
                ledger_name="Input SGST",
                side="CR",
                amount=used_sg,
                note="Sec 49 Input SGST ITC utilized",
            )
        )
    if used_cs > ZERO:
        preview.append(
            Gstr3bJournalPreviewLine(
                ledger_name="Input Cess",
                side="CR",
                amount=used_cs,
                note="Input Cess ITC utilized",
            )
        )
    if matrix.total_cash_payable.total > ZERO:
        preview.append(
            Gstr3bJournalPreviewLine(
                ledger_name="GST Electronic Cash Ledger Payable",
                side="CR",
                amount=matrix.total_cash_payable.total,
                note=f"Net GST cash payable incl. RCM & Rule 86B ({period})",
            )
        )

    resp = Gstr3bComputationResponse(
        company_id=company_id,
        company_gstin=company_gstin,
        return_period=period,
        period_start=period_start,
        period_end=period_end,
        table_3_1a=Gstr3bTable31Row(
            section="3.1(a)",
            label="Outward taxable supplies (other than zero rated, nil rated and exempted)",
            taxable_value=quantize_money(t31a_tx),
            igst=quantize_money(t31a_ig),
            cgst=quantize_money(t31a_cg),
            sgst=quantize_money(t31a_sg),
            cess=quantize_money(t31a_cs),
        ),
        table_3_1b=Gstr3bTable31Row(
            section="3.1(b)",
            label="Outward taxable supplies (zero rated)",
            taxable_value=quantize_money(t31b_tx),
            igst=quantize_money(t31b_ig),
            cgst=ZERO,
            sgst=ZERO,
            cess=quantize_money(t31b_cs),
        ),
        table_3_1c=Gstr3bTable31Row(
            section="3.1(c)",
            label="Other outward supplies (Nil rated, exempted)",
            taxable_value=quantize_money(t31c_tx),
            igst=ZERO,
            cgst=ZERO,
            sgst=ZERO,
            cess=ZERO,
        ),
        table_3_1d=Gstr3bTable31Row(
            section="3.1(d)",
            label="Inward supplies (liable to reverse charge)",
            taxable_value=quantize_money(t31d_tx),
            igst=quantize_money(t31d_ig),
            cgst=quantize_money(t31d_cg),
            sgst=quantize_money(t31d_sg),
            cess=quantize_money(t31d_cs),
        ),
        table_4a_3=table_4a_3.to_read(),
        table_4a_5=table_4a_5.to_read(),
        table_4a_total=table_4a_total.to_read(),
        table_4b=table_4b.to_read(),
        table_4c=table_4c.to_read(),
        setoff_matrix=matrix.to_read(),
        already_posted_voucher_id=existing_voucher.id if existing_voucher else None,
        already_posted_voucher_number=existing_voucher.voucher_number if existing_voucher else None,
        journal_preview=preview,
    )
    return resp, output_normal, output_rcm, matrix, period_end


async def compute_gstr3b(
    db: AsyncSession, company_id: int | None, period: str
) -> Gstr3bComputationResponse:
    company = await _get_company(db, company_id)
    resp, _on, _orcm, _mx, _pend = await _compute_gstr3b_internal(
        db, company.id, (company.gstin or "").strip().upper(), period.strip()
    )
    return resp


async def _resolve_or_create_duty_ledger(
    db: AsyncSession, company_id: int, preferred_code: str, name: str
) -> Ledger:
    existing = (
        await db.execute(
            select(Ledger).where(
                Ledger.company_id == company_id,
                Ledger.name == name,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    duty_grp = (
        await db.execute(
            select(AccountGroup).where(
                AccountGroup.company_id == company_id,
                AccountGroup.code == "GRP-DUTY",
            )
        )
    ).scalar_one_or_none()
    if duty_grp is None:
        raise ResourceNotFoundError(
            f"Duties & Taxes group GRP-DUTY missing for company id={company_id}."
        )
    used_codes = set(
        (await db.execute(select(Ledger.code).where(Ledger.company_id == company_id)))
        .scalars()
        .all()
    )
    code = preferred_code
    if code in used_codes:
        idx = 90
        while f"21{idx}" in used_codes:
            idx += 1
        code = f"21{idx}"

    ledger = Ledger(
        company_id=company_id,
        group_id=duty_grp.id,
        code=code,
        name=name,
        opening_balance=ZERO,
        opening_dr_cr="CR",
        is_system_ledger=True,
        is_active=True,
    )
    db.add(ledger)
    await db.flush()
    return ledger


async def post_gstr3b_setoff(
    db: AsyncSession, company_id: int | None, period: str
) -> Gstr3bPostSetoffResponse:
    period_clean = period.strip()
    ref_no = f"GSTR3B-{period_clean}"

    await begin_write_transaction(db)
    try:
        company = await _get_company(db, company_id)
        await _acquire_company_write_lock(db, company.id)

        existing = (
            await db.execute(
                select(Voucher).where(
                    Voucher.company_id == company.id,
                    Voucher.voucher_type == VoucherType.TAX_SETOFF.value,
                    Voucher.reference_no == ref_no,
                    Voucher.status == VoucherStatus.POSTED.value,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise AccountingError(
                f"GSTR-3B tax set-off voucher ({existing.voucher_number}) is already posted for period {period_clean}.",
                status_code=409,
                error_code="GSTR3B_SETOFF_ALREADY_POSTED",
            )

        _comp, output_normal, output_rcm, matrix, period_end = await _compute_gstr3b_internal(
            db, company.id, (company.gstin or "").strip().upper(), period_clean
        )
        total_liability = quantize_money(output_normal.total + output_rcm.total)
        if total_liability <= ZERO:
            raise AccountingError(
                "No output GST liability to set off for this period.",
                status_code=422,
                error_code="NO_TAX_LIABILITY",
            )

        ledgers = list(
            (await db.execute(select(Ledger).where(Ledger.company_id == company.id)))
            .scalars()
            .all()
        )
        by_name = {l.name: l for l in ledgers}

        voucher_lines: list[VoucherLineCreate] = []

        # Debits: clear normal Output GST ledgers
        for name, code, amt, note in (
            ("Output IGST", "2133", output_normal.igst, f"Clear Output IGST {period_clean}"),
            ("Output CGST", "2131", output_normal.cgst, f"Clear Output CGST {period_clean}"),
            ("Output SGST", "2132", output_normal.sgst, f"Clear Output SGST {period_clean}"),
            ("Output Cess", "2135", output_normal.cess, f"Clear Output Cess {period_clean}"),
        ):
            if amt > ZERO:
                ldg = by_name.get(name) or await _resolve_or_create_duty_ledger(
                    db, company.id, code, name
                )
                by_name[name] = ldg
                voucher_lines.append(
                    VoucherLineCreate(
                        ledger_id=ldg.id, debit_amount=amt, credit_amount=ZERO, line_narration=note
                    )
                )

        # Debits: clear RCM Output Tax ledgers (100% cash)
        for head_name, code, amt in (
            ("Output IGST (RCM Cash)", "2138", output_rcm.igst),
            ("Output CGST (RCM Cash)", "2136", output_rcm.cgst),
            ("Output SGST (RCM Cash)", "2137", output_rcm.sgst),
            ("Output Cess (RCM Cash)", "2139", output_rcm.cess),
        ):
            if amt > ZERO:
                ldg = (
                    by_name.get(head_name)
                    or by_name.get("RCM Output Tax Payable")
                    or await _resolve_or_create_duty_ledger(db, company.id, code, head_name)
                )
                voucher_lines.append(
                    VoucherLineCreate(
                        ledger_id=ldg.id,
                        debit_amount=amt,
                        credit_amount=ZERO,
                        line_narration=f"Clear {head_name} {period_clean}",
                    )
                )

        # Credits: consume Input ITC ledgers
        used_ig = quantize_money(
            matrix.igst_to_igst + matrix.igst_to_cgst + matrix.igst_to_sgst
        )
        used_cg = quantize_money(matrix.cgst_to_cgst + matrix.cgst_to_igst)
        used_sg = quantize_money(matrix.sgst_to_sgst + matrix.sgst_to_igst)
        used_cs = quantize_money(matrix.cess_to_cess)

        for name, code, amt, note in (
            ("Input IGST", "2123", used_ig, f"Rule 88A Input IGST utilized {period_clean}"),
            ("Input CGST", "2121", used_cg, f"Sec 49 Input CGST utilized {period_clean}"),
            ("Input SGST", "2122", used_sg, f"Sec 49 Input SGST utilized {period_clean}"),
            ("Input Cess", "2124", used_cs, f"Input Cess utilized {period_clean}"),
        ):
            if amt > ZERO:
                ldg = by_name.get(name) or await _resolve_or_create_duty_ledger(
                    db, company.id, code, name
                )
                by_name[name] = ldg
                voucher_lines.append(
                    VoucherLineCreate(
                        ledger_id=ldg.id, debit_amount=ZERO, credit_amount=amt, line_narration=note
                    )
                )

        # Credit: Net Cash Ledger Payable (if > 0)
        if matrix.total_cash_payable.total > ZERO:
            cash_ldg = by_name.get(
                "GST Electronic Cash Ledger Payable"
            ) or await _resolve_or_create_duty_ledger(
                db, company.id, "2120", "GST Electronic Cash Ledger Payable"
            )
            voucher_lines.append(
                VoucherLineCreate(
                    ledger_id=cash_ldg.id,
                    debit_amount=ZERO,
                    credit_amount=matrix.total_cash_payable.total,
                    line_narration=f"Net GST cash payable ({period_clean})",
                )
            )

        total_dr = quantize_money(sum((ln.debit_amount for ln in voucher_lines), ZERO))
        total_cr = quantize_money(sum((ln.credit_amount for ln in voucher_lines), ZERO))
        if total_dr != total_cr or total_dr <= ZERO:
            raise AccountingError(
                f"Internal TAX_SETOFF imbalance: Dr {total_dr} != Cr {total_cr}.",
                status_code=422,
                error_code="SETOFF_IMBALANCE",
            )

        v_read = await ledger_service.create_voucher(
            db,
            VoucherCreate(
                voucher_type=VoucherType.TAX_SETOFF,
                voucher_date=period_end,
                reference_no=ref_no,
                narration=f"GSTR-3B ITC Set-Off & Net Cash Liability ({period_clean})",
                status=VoucherStatus.POSTED,
                lines=voucher_lines,
            ),
            company_id=company.id,
            commit=False,
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    return Gstr3bPostSetoffResponse(
        voucher_id=v_read.id,
        voucher_number=v_read.voucher_number,
        voucher_type=v_read.voucher_type.value,
        voucher_date=v_read.voucher_date,
        reference_no=v_read.reference_no or ref_no,
        total_debit=v_read.total_debit,
        total_credit=v_read.total_credit,
        cash_payable_total=matrix.total_cash_payable.total,
    )
