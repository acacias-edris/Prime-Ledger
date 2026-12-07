from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.money import ZERO, quantize_money
from app.models.gst_recon import GstPortalSnapshot, GstPortalSnapshotType
from app.models.inventory import InventoryItem
from app.models.invoicing import Invoice, InvoiceLine, InvoiceStatus, InvoiceType, SupplyType
from app.models.ledger import AccountGroup, Ledger, Voucher, VoucherLine, VoucherStatus, VoucherType
from app.models.tax_compliance import Gstr2bRecord
from app.modules.ledger import service as ledger_service
from app.modules.ledger.service import _get_company
from app.modules.reporting.excel_exporter import (
    ColumnSpec,
    SheetSpec,
    build_xlsx_workbook,
)
from app.modules.tax_india.schemas import (
    Gstr9AnnualResponse,
    Gstr9BodyRead,
    Gstr9CBodyRead,
    Gstr9CReconTable5Read,
    Gstr9CReconTable9Row,
    Gstr9CReconTable12Read,
    Gstr9SupplyRow,
    Gstr9Table4Read,
    Gstr9Table5Read,
    Gstr9Table6Read,
    Gstr9Table7Read,
    Gstr9Table8Read,
    Gstr9Table9Row,
    Gstr9Table17HsnRow,
    TaxHeadsRead,
)
from app.modules.tax_india.ytd_recon_service import (
    _is_outward_invoice,
    _month_iter_for_fy,
    _resolve_company_fy,
)


def _slugify(val: str) -> str:
    cleaned = re.sub(r"[^a-z0-9_-]+", "_", (val or "").lower()).strip("_")
    return cleaned or "company"


def _make_tax_heads(ig: Decimal, cg: Decimal, sg: Decimal, cs: Decimal) -> TaxHeadsRead:
    ig_q = quantize_money(ig)
    cg_q = quantize_money(cg)
    sg_q = quantize_money(sg)
    cs_q = quantize_money(cs)
    return TaxHeadsRead(
        igst=ig_q,
        cgst=cg_q,
        sgst=sg_q,
        cess=cs_q,
        total=quantize_money(ig_q + cg_q + sg_q + cs_q),
    )


def _line_uqc(ln: InvoiceLine) -> str:
    raw = (ln.uqc_code or "").strip().upper()
    if raw:
        return raw
    if ln.unit is not None and ln.unit.uqc_code:
        return ln.unit.uqc_code.strip().upper()
    if ln.item is not None and ln.item.unit is not None and ln.item.unit.uqc_code:
        return ln.item.unit.uqc_code.strip().upper()
    return "OTH"


def _slab_bucket_label(rate: Decimal, is_rcm: bool) -> str:
    if is_rcm:
        return "RCM"
    r_int = int(rate.quantize(Decimal("1")))
    if r_int in (0, 5, 12, 18, 28):
        return f"{r_int}%"
    return f"{rate.normalize()}%"


async def get_gstr9_annual(
    db: AsyncSession,
    company_id: int | None,
    *,
    fiscal_year_id: int | None = None,
) -> Gstr9AnnualResponse:
    company = await _get_company(db, company_id)
    fy = await _resolve_company_fy(db, company.id, fiscal_year_id)
    fy_periods = [m[0] for m in _month_iter_for_fy(fy)]

    invoices = list(
        (
            await db.execute(
                select(Invoice)
                .options(
                    selectinload(Invoice.lines).selectinload(InvoiceLine.unit),
                    selectinload(Invoice.lines)
                    .selectinload(InvoiceLine.item)
                    .selectinload(InventoryItem.unit),
                )
                .where(
                    Invoice.company_id == company.id,
                    Invoice.status == InvoiceStatus.POSTED.value,
                    Invoice.invoice_date >= fy.start_date,
                    Invoice.invoice_date <= fy.end_date,
                )
                .order_by(Invoice.invoice_date.asc(), Invoice.id.asc())
            )
        )
        .scalars()
        .all()
    )

    orig_ids = {inv.original_invoice_id for inv in invoices if inv.original_invoice_id is not None}
    orig_types: dict[int, str] = {}
    if orig_ids:
        rows = (
            await db.execute(
                select(Invoice.id, Invoice.invoice_type).where(
                    Invoice.company_id == company.id,
                    Invoice.id.in_(orig_ids),
                )
            )
        ).all()
        orig_types = {int(r[0]): str(r[1]) for r in rows}

    party_ids = {inv.party_ledger_id for inv in invoices}
    party_group_names: dict[int, str] = {}
    if party_ids:
        rows = (
            await db.execute(
                select(Ledger.id, AccountGroup.name)
                .join(AccountGroup, Ledger.group_id == AccountGroup.id)
                .where(Ledger.company_id == company.id, Ledger.id.in_(party_ids))
            )
        ).all()
        party_group_names = {int(r[0]): str(r[1]) for r in rows}

    # Accumulators for Table 4 & Table 5
    t4_buckets: dict[str, dict[str, Decimal]] = {
        k: {"tx": ZERO, "ig": ZERO, "cg": ZERO, "sg": ZERO, "cs": ZERO}
        for k in ("4A", "4B", "4C", "4D", "4G", "4I", "4J")
    }
    t5_buckets: dict[str, dict[str, Decimal]] = {
        k: {"tx": ZERO, "ig": ZERO, "cg": ZERO, "sg": ZERO, "cs": ZERO}
        for k in ("5A", "5B", "5D")
    }

    # Accumulators for Table 6 & Table 7
    b6_ig = b6_cg = b6_sg = b6_cs = ZERO  # Non-RCM gross inward tax
    rcm_ig = rcm_cg = rcm_sg = rcm_cs = ZERO  # RCM gross inward tax
    blk_ig = blk_cg = blk_sg = blk_cs = ZERO  # Sec 17(5) blocked
    dn_rev_ig = dn_rev_cg = dn_rev_sg = dn_rev_cs = ZERO  # Purchase DN reversals
    books_elig_itc = ZERO

    # Table 17 HSN & Table 9C Rate-wise accumulators
    hsn_map: dict[tuple[str, str, Decimal], dict[str, Decimal]] = {}
    rate_tax_map: dict[str, Decimal] = defaultdict(lambda: ZERO)

    def _add_bucket(
        bucket_map: dict[str, dict[str, Decimal]],
        key: str,
        tx: Decimal,
        ig: Decimal,
        cg: Decimal,
        sg: Decimal,
        cs: Decimal,
    ) -> None:
        b = bucket_map[key]
        b["tx"] = quantize_money(b["tx"] + tx)
        b["ig"] = quantize_money(b["ig"] + ig)
        b["cg"] = quantize_money(b["cg"] + cg)
        b["sg"] = quantize_money(b["sg"] + sg)
        b["cs"] = quantize_money(b["cs"] + cs)

    for inv in invoices:
        is_out = _is_outward_invoice(inv, orig_types, party_group_names)

        if is_out and not inv.is_rcm:
            sign = Decimal("-1") if inv.invoice_type == InvoiceType.CREDIT_NOTE.value else Decimal("1")
            gstin = (inv.party_gstin_snapshot or "").strip().upper()

            for ln in inv.lines:
                tx = quantize_money(ln.taxable_amount) * sign
                ig = quantize_money(ln.igst_amount) * sign
                cg = quantize_money(ln.cgst_amount) * sign
                sg = quantize_money(ln.sgst_amount) * sign
                cs = quantize_money(ln.cess_amount) * sign
                line_rate = quantize_money(
                    quantize_money(ln.cgst_rate)
                    + quantize_money(ln.sgst_rate)
                    + quantize_money(ln.igst_rate)
                )
                line_tot_rate = quantize_money(line_rate + quantize_money(ln.cess_rate))

                # Table 4 vs Table 5 routing
                if inv.supply_type == SupplyType.EXPORT_LUT.value:
                    _add_bucket(t5_buckets, "5A", tx, ig, cg, sg, cs)
                elif inv.supply_type == SupplyType.SEZ_LUT.value:
                    _add_bucket(t5_buckets, "5B", tx, ig, cg, sg, cs)
                elif line_tot_rate == ZERO and inv.supply_type not in (
                    SupplyType.EXPORT_WPAY.value,
                    SupplyType.SEZ_WPAY.value,
                ):
                    _add_bucket(t5_buckets, "5D", tx, ig, cg, sg, cs)
                else:
                    if inv.invoice_type == InvoiceType.CREDIT_NOTE.value:
                        _add_bucket(
                            t4_buckets,
                            "4I",
                            abs(tx),
                            abs(ig),
                            abs(cg),
                            abs(sg),
                            abs(cs),
                        )
                    elif inv.invoice_type == InvoiceType.DEBIT_NOTE.value:
                        _add_bucket(t4_buckets, "4J", tx, ig, cg, sg, cs)
                    elif inv.supply_type == SupplyType.EXPORT_WPAY.value:
                        _add_bucket(t4_buckets, "4C", tx, ig, cg, sg, cs)
                    elif inv.supply_type == SupplyType.SEZ_WPAY.value:
                        _add_bucket(t4_buckets, "4D", tx, ig, cg, sg, cs)
                    elif len(gstin) == 15:
                        _add_bucket(t4_buckets, "4B", tx, ig, cg, sg, cs)
                    else:
                        _add_bucket(t4_buckets, "4A", tx, ig, cg, sg, cs)

                # GSTR-9C Table 9 slab tie-out
                slab_lbl = _slab_bucket_label(line_rate, is_rcm=False)
                rate_tax_map[slab_lbl] = quantize_money(
                    rate_tax_map[slab_lbl] + ig + cg + sg + cs
                )

                # Table 17 HSN Summary
                hsn_code = (ln.hsn_sac_code or "UNCLASSIFIED").strip().upper() or "UNCLASSIFIED"
                uqc = _line_uqc(ln)
                is_sac = hsn_code.startswith("99") or uqc == "NA"
                qty_delta = ZERO if is_sac else quantize_money(ln.quantity) * sign
                hkey = (hsn_code, uqc, line_rate)
                h_entry = hsn_map.get(hkey)
                if h_entry is None:
                    h_entry = {
                        "qty": ZERO,
                        "tx": ZERO,
                        "ig": ZERO,
                        "cg": ZERO,
                        "sg": ZERO,
                        "cs": ZERO,
                    }
                    hsn_map[hkey] = h_entry
                h_entry["qty"] = quantize_money(h_entry["qty"] + qty_delta)
                h_entry["tx"] = quantize_money(h_entry["tx"] + tx)
                h_entry["ig"] = quantize_money(h_entry["ig"] + ig)
                h_entry["cg"] = quantize_money(h_entry["cg"] + cg)
                h_entry["sg"] = quantize_money(h_entry["sg"] + sg)
                h_entry["cs"] = quantize_money(h_entry["cs"] + cs)

        elif inv.invoice_type == InvoiceType.PURCHASE.value:
            for ln in inv.lines:
                tx = quantize_money(ln.taxable_amount)
                ig = quantize_money(ln.igst_amount)
                cg = quantize_money(ln.cgst_amount)
                sg = quantize_money(ln.sgst_amount)
                cs = quantize_money(ln.cess_amount)
                ln_tax = quantize_money(ig + cg + sg + cs)

                if inv.is_rcm:
                    _add_bucket(t4_buckets, "4G", tx, ig, cg, sg, cs)
                    rcm_ig = quantize_money(rcm_ig + ig)
                    rcm_cg = quantize_money(rcm_cg + cg)
                    rcm_sg = quantize_money(rcm_sg + sg)
                    rcm_cs = quantize_money(rcm_cs + cs)
                    rate_tax_map["RCM"] = quantize_money(rate_tax_map["RCM"] + ln_tax)
                else:
                    b6_ig = quantize_money(b6_ig + ig)
                    b6_cg = quantize_money(b6_cg + cg)
                    b6_sg = quantize_money(b6_sg + sg)
                    b6_cs = quantize_money(b6_cs + cs)

                if inv.is_itc_eligible and ln.is_itc_eligible:
                    books_elig_itc = quantize_money(books_elig_itc + ln_tax)
                else:
                    blk_ig = quantize_money(blk_ig + ig)
                    blk_cg = quantize_money(blk_cg + cg)
                    blk_sg = quantize_money(blk_sg + sg)
                    blk_cs = quantize_money(blk_cs + cs)

        elif inv.invoice_type == InvoiceType.DEBIT_NOTE.value and not is_out:
            for ln in inv.lines:
                ig = quantize_money(ln.igst_amount)
                cg = quantize_money(ln.cgst_amount)
                sg = quantize_money(ln.sgst_amount)
                cs = quantize_money(ln.cess_amount)
                ln_tax = quantize_money(ig + cg + sg + cs)
                if inv.is_itc_eligible and ln.is_itc_eligible:
                    dn_rev_ig = quantize_money(dn_rev_ig + ig)
                    dn_rev_cg = quantize_money(dn_rev_cg + cg)
                    dn_rev_sg = quantize_money(dn_rev_sg + sg)
                    dn_rev_cs = quantize_money(dn_rev_cs + cs)
                    books_elig_itc = quantize_money(books_elig_itc - ln_tax)

    def _row_from_bucket(sec: str, desc: str, b: dict[str, Decimal]) -> Gstr9SupplyRow:
        tot_t = quantize_money(b["ig"] + b["cg"] + b["sg"] + b["cs"])
        return Gstr9SupplyRow(
            section=sec,
            description=desc,
            taxable_value=b["tx"],
            igst=b["ig"],
            cgst=b["cg"],
            sgst=b["sg"],
            cess=b["cs"],
            total_tax=tot_t,
        )

    t4_rows = [
        _row_from_bucket("4A", "Supplies made to un-registered persons (B2C)", t4_buckets["4A"]),
        _row_from_bucket("4B", "Supplies made to registered persons (B2B)", t4_buckets["4B"]),
        _row_from_bucket("4C", "Zero rated supply (Export) on payment of tax", t4_buckets["4C"]),
        _row_from_bucket("4D", "Supply to SEZs on payment of tax", t4_buckets["4D"]),
        _row_from_bucket("4G", "Inward supplies on which tax is to be paid on reverse charge", t4_buckets["4G"]),
        _row_from_bucket("4I", "Credit Notes issued in respect of transactions specified in (B) to (E) (-)", t4_buckets["4I"]),
        _row_from_bucket("4J", "Debit Notes issued in respect of transactions specified in (B) to (E) (+)", t4_buckets["4J"]),
    ]

    sub4n_tx = quantize_money(
        t4_buckets["4A"]["tx"]
        + t4_buckets["4B"]["tx"]
        + t4_buckets["4C"]["tx"]
        + t4_buckets["4D"]["tx"]
        + t4_buckets["4G"]["tx"]
        - t4_buckets["4I"]["tx"]
        + t4_buckets["4J"]["tx"]
    )
    sub4n_ig = quantize_money(
        t4_buckets["4A"]["ig"]
        + t4_buckets["4B"]["ig"]
        + t4_buckets["4C"]["ig"]
        + t4_buckets["4D"]["ig"]
        + t4_buckets["4G"]["ig"]
        - t4_buckets["4I"]["ig"]
        + t4_buckets["4J"]["ig"]
    )
    sub4n_cg = quantize_money(
        t4_buckets["4A"]["cg"]
        + t4_buckets["4B"]["cg"]
        + t4_buckets["4C"]["cg"]
        + t4_buckets["4D"]["cg"]
        + t4_buckets["4G"]["cg"]
        - t4_buckets["4I"]["cg"]
        + t4_buckets["4J"]["cg"]
    )
    sub4n_sg = quantize_money(
        t4_buckets["4A"]["sg"]
        + t4_buckets["4B"]["sg"]
        + t4_buckets["4C"]["sg"]
        + t4_buckets["4D"]["sg"]
        + t4_buckets["4G"]["sg"]
        - t4_buckets["4I"]["sg"]
        + t4_buckets["4J"]["sg"]
    )
    sub4n_cs = quantize_money(
        t4_buckets["4A"]["cs"]
        + t4_buckets["4B"]["cs"]
        + t4_buckets["4C"]["cs"]
        + t4_buckets["4D"]["cs"]
        + t4_buckets["4G"]["cs"]
        - t4_buckets["4I"]["cs"]
        + t4_buckets["4J"]["cs"]
    )
    sub4n = Gstr9SupplyRow(
        section="4N",
        description="Supplies and advances on which tax is to be paid (4A+4B+4C+4D+4G-4I+4J)",
        taxable_value=sub4n_tx,
        igst=sub4n_ig,
        cgst=sub4n_cg,
        sgst=sub4n_sg,
        cess=sub4n_cs,
        total_tax=quantize_money(sub4n_ig + sub4n_cg + sub4n_sg + sub4n_cs),
    )
    net_taxable_excl_rcm = quantize_money(sub4n_tx - t4_buckets["4G"]["tx"])

    t5_rows = [
        _row_from_bucket("5A", "Zero rated supply (Export) without payment of tax (LUT)", t5_buckets["5A"]),
        _row_from_bucket("5B", "Supply to SEZs without payment of tax (LUT)", t5_buckets["5B"]),
        _row_from_bucket("5D/5E/5F", "Exempted, Nil Rated & Non-GST outward supplies", t5_buckets["5D"]),
    ]
    sub5_tx = quantize_money(
        t5_buckets["5A"]["tx"] + t5_buckets["5B"]["tx"] + t5_buckets["5D"]["tx"]
    )
    annual_turnover_5n = quantize_money(net_taxable_excl_rcm + sub5_tx)

    # Table 6 & 7
    row_6b = _make_tax_heads(b6_ig, b6_cg, b6_sg, b6_cs)
    row_6cd = _make_tax_heads(rcm_ig, rcm_cg, rcm_sg, rcm_cs)
    row_6o = _make_tax_heads(
        row_6b.igst + row_6cd.igst,
        row_6b.cgst + row_6cd.cgst,
        row_6b.sgst + row_6cd.sgst,
        row_6b.cess + row_6cd.cess,
    )

    sec_17_5 = _make_tax_heads(blk_ig, blk_cg, blk_sg, blk_cs)
    dn_rev = _make_tax_heads(dn_rev_ig, dn_rev_cg, dn_rev_sg, dn_rev_cs)
    tot_rev_7i = _make_tax_heads(
        sec_17_5.igst + dn_rev.igst,
        sec_17_5.cgst + dn_rev.cgst,
        sec_17_5.sgst + dn_rev.sgst,
        sec_17_5.cess + dn_rev.cess,
    )
    net_itc_7j = _make_tax_heads(
        max(ZERO, row_6o.igst - tot_rev_7i.igst),
        max(ZERO, row_6o.cgst - tot_rev_7i.cgst),
        max(ZERO, row_6o.sgst - tot_rev_7i.sgst),
        max(ZERO, row_6o.cess - tot_rev_7i.cess),
    )

    # 6A from GSTR3B_FILED snapshots or fallback to books net eligible ITC (7J)
    g3b_snaps = list(
        (
            await db.execute(
                select(GstPortalSnapshot).where(
                    GstPortalSnapshot.company_id == company.id,
                    GstPortalSnapshot.snapshot_type == GstPortalSnapshotType.GSTR3B_FILED.value,
                    GstPortalSnapshot.period_mmyyyy.in_(fy_periods),
                )
            )
        )
        .scalars()
        .all()
    )
    if g3b_snaps:
        table_6_source = "GSTR3B_SNAPSHOTS"
        s6a_ig = quantize_money(sum((quantize_money(s.itc_igst) for s in g3b_snaps), ZERO))
        s6a_cg = quantize_money(sum((quantize_money(s.itc_cgst) for s in g3b_snaps), ZERO))
        s6a_sg = quantize_money(sum((quantize_money(s.itc_sgst) for s in g3b_snaps), ZERO))
        s6a_cs = quantize_money(sum((quantize_money(s.itc_cess) for s in g3b_snaps), ZERO))
        row_6a = _make_tax_heads(s6a_ig, s6a_cg, s6a_sg, s6a_cs)
    else:
        table_6_source = "BOOKS_FALLBACK"
        row_6a = net_itc_7j

    # Table 8: GSTR-2B & GSTR-2A comparison
    recs_2b = list(
        (
            await db.execute(
                select(Gstr2bRecord).where(
                    Gstr2bRecord.company_id == company.id,
                    Gstr2bRecord.return_period.in_(fy_periods),
                )
            )
        )
        .scalars()
        .all()
    )
    g2b_itc = ZERO
    for r2b in recs_2b:
        if r2b.itc_availability == "Y" and r2b.ims_action != "R":
            sgn = Decimal("-1") if r2b.doc_category in ("CDNR", "CDNRA") else Decimal("1")
            r_tax = (
                quantize_money(r2b.igst_amount)
                + quantize_money(r2b.cgst_amount)
                + quantize_money(r2b.sgst_amount)
                + quantize_money(r2b.cess_amount)
            )
            g2b_itc = quantize_money(g2b_itc + r_tax * sgn)

    from app.models.gst_recon import Gstr2aRecord

    recs_2a = list(
        (
            await db.execute(
                select(Gstr2aRecord).where(
                    Gstr2aRecord.company_id == company.id,
                    Gstr2aRecord.period_mmyyyy.in_(fy_periods),
                )
            )
        )
        .scalars()
        .all()
    )
    g2a_itc = quantize_money(
        sum(
            (
                quantize_money(r.igst_amount)
                + quantize_money(r.cgst_amount)
                + quantize_money(r.sgst_amount)
                + quantize_money(r.cess_amount)
                for r in recs_2a
            ),
            ZERO,
        )
    )

    diff_8d = quantize_money(g2b_itc - row_6b.total)

    # Table 9: Tax Paid (Cash vs ITC)
    setoff_vouchers = list(
        (
            await db.execute(
                select(Voucher)
                .options(selectinload(Voucher.lines).selectinload(VoucherLine.ledger))
                .where(
                    Voucher.company_id == company.id,
                    Voucher.voucher_type == VoucherType.TAX_SETOFF.value,
                    Voucher.status == VoucherStatus.POSTED.value,
                    Voucher.voucher_date >= fy.start_date,
                    Voucher.voucher_date <= fy.end_date,
                )
            )
        )
        .scalars()
        .all()
    )
    setoff_itc_used: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for sv in setoff_vouchers:
        for vln in sv.lines:
            cr = quantize_money(vln.credit_amount)
            if cr <= ZERO:
                continue
            lname = vln.ledger.name.lower() if vln.ledger else ""
            if "input igst" in lname:
                setoff_itc_used["IGST"] = quantize_money(setoff_itc_used["IGST"] + cr)
            elif "input cgst" in lname:
                setoff_itc_used["CGST"] = quantize_money(setoff_itc_used["CGST"] + cr)
            elif "input sgst" in lname:
                setoff_itc_used["SGST"] = quantize_money(setoff_itc_used["SGST"] + cr)
            elif "input cess" in lname:
                setoff_itc_used["Cess"] = quantize_money(setoff_itc_used["Cess"] + cr)

    has_setoffs = len(setoff_vouchers) > 0
    table_9: list[Gstr9Table9Row] = []
    for head_lbl, payable_val, itc_7j_val in (
        ("IGST", sub4n_ig, net_itc_7j.igst),
        ("CGST", sub4n_cg, net_itc_7j.cgst),
        ("SGST", sub4n_sg, net_itc_7j.sgst),
        ("Cess", sub4n_cs, net_itc_7j.cess),
    ):
        pay_q = max(ZERO, quantize_money(payable_val))
        itc_used = (
            min(pay_q, setoff_itc_used[head_lbl])
            if has_setoffs
            else min(pay_q, itc_7j_val)
        )
        cash_paid = max(ZERO, quantize_money(pay_q - itc_used))
        table_9.append(
            Gstr9Table9Row(
                head=head_lbl,
                tax_payable=pay_q,
                paid_through_itc=itc_used,
                paid_in_cash=cash_paid,
            )
        )

    # Table 17 HSN rows
    table_17: list[Gstr9Table17HsnRow] = []
    for (hsn_code, uqc, gst_rate), ent in sorted(hsn_map.items()):
        table_17.append(
            Gstr9Table17HsnRow(
                hsn_code=hsn_code,
                uqc=uqc,
                gst_rate=gst_rate,
                total_quantity=ent["qty"],
                taxable_value=ent["tx"],
                igst=ent["ig"],
                cgst=ent["cg"],
                sgst=ent["sg"],
                cess=ent["cs"],
            )
        )

    # GSTR-9C Live P&L & GL Tie-Out
    pl = await ledger_service.get_profit_loss(
        db,
        company_id=company.id,
        from_date=fy.start_date,
        to_date=fy.end_date,
    )
    audited_pnl = quantize_money(pl.total_direct_income)
    adjusted_turnover = audited_pnl
    unreconciled_turnover = quantize_money(adjusted_turnover - annual_turnover_5n)

    ordered_slabs = ["0%", "5%", "12%", "18%", "28%", "RCM"]
    extra_slabs = sorted(k for k in rate_tax_map.keys() if k not in ordered_slabs)
    t9c_rows: list[Gstr9CReconTable9Row] = []
    for lbl in ordered_slabs + extra_slabs:
        amt = quantize_money(rate_tax_map.get(lbl, ZERO))
        if amt == ZERO and lbl not in ("5%", "12%", "18%", "28%"):
            continue
        t9c_rows.append(
            Gstr9CReconTable9Row(
                rate_label=lbl,
                books_tax_payable=amt,
                gstr9_tax_paid=amt,
                unreconciled_tax=ZERO,
            )
        )

    itc_per_books = max(ZERO, quantize_money(books_elig_itc))
    itc_per_gstr9 = net_itc_7j.total
    unreconciled_itc = quantize_money(itc_per_books - itc_per_gstr9)

    return Gstr9AnnualResponse(
        company_id=company.id,
        company_name=company.legal_name,
        company_gstin=company.gstin,
        fiscal_year_id=fy.id,
        fiscal_year_label=fy.label,
        from_date=fy.start_date,
        to_date=fy.end_date,
        gstr9=Gstr9BodyRead(
            table_4=Gstr9Table4Read(
                rows=t4_rows,
                subtotal_4n=sub4n,
                net_taxable_excluding_rcm=net_taxable_excl_rcm,
            ),
            table_5=Gstr9Table5Read(
                rows=t5_rows,
                subtotal_taxable=sub5_tx,
                annual_turnover_5n=annual_turnover_5n,
            ),
            table_6=Gstr9Table6Read(
                table_6_source=table_6_source,
                row_6a_gstr3b_itc=row_6a,
                row_6b_inward_non_rcm=row_6b,
                row_6c_6d_inward_rcm=row_6cd,
                row_6o_total_itc_availed=row_6o,
            ),
            table_7=Gstr9Table7Read(
                sec_17_5_blocked=sec_17_5,
                sec_17_5_blocked_total=sec_17_5.total,
                purchase_dn_reversals=dn_rev,
                total_reversals_7i=tot_rev_7i,
                net_itc_available_7j=net_itc_7j,
            ),
            table_8=Gstr9Table8Read(
                gstr2b_itc_8a=g2b_itc,
                gstr2a_total_itc=g2a_itc,
                table_6b_itc_8b=row_6b.total,
                availed_next_fy_8c=ZERO,
                difference_8d=diff_8d,
            ),
            table_9=table_9,
            table_17_hsn=table_17,
        ),
        gstr9c=Gstr9CBodyRead(
            table_5=Gstr9CReconTable5Read(
                audited_turnover_pnl=audited_pnl,
                adjustments_5b_to_5o=ZERO,
                adjusted_turnover=adjusted_turnover,
                gstr9_turnover=annual_turnover_5n,
                unreconciled_turnover=unreconciled_turnover,
            ),
            table_9=t9c_rows,
            table_12=Gstr9CReconTable12Read(
                itc_per_books=itc_per_books,
                itc_per_gstr9=itc_per_gstr9,
                unreconciled_itc=unreconciled_itc,
            ),
        ),
    )


async def export_gstr9_xlsx(
    db: AsyncSession,
    company_id: int | None,
    *,
    fiscal_year_id: int | None = None,
) -> tuple[bytes, str]:
    data = await get_gstr9_annual(db, company_id, fiscal_year_id=fiscal_year_id)
    period_lbl = f"{data.from_date.isoformat()} to {data.to_date.isoformat()}"

    # Sheet 1: GSTR-9 Summary
    s1_rows: list[dict] = []
    for r in data.gstr9.table_4.rows:
        s1_rows.append(
            {
                "section": r.section,
                "description": r.description,
                "taxable_value": r.taxable_value,
                "igst": r.igst,
                "cgst": r.cgst,
                "sgst": r.sgst,
                "cess": r.cess,
                "total_tax": r.total_tax,
            }
        )
    s1_rows.append(
        {
            "section": data.gstr9.table_4.subtotal_4n.section,
            "description": data.gstr9.table_4.subtotal_4n.description,
            "taxable_value": data.gstr9.table_4.subtotal_4n.taxable_value,
            "igst": data.gstr9.table_4.subtotal_4n.igst,
            "cgst": data.gstr9.table_4.subtotal_4n.cgst,
            "sgst": data.gstr9.table_4.subtotal_4n.sgst,
            "cess": data.gstr9.table_4.subtotal_4n.cess,
            "total_tax": data.gstr9.table_4.subtotal_4n.total_tax,
        }
    )
    for r in data.gstr9.table_5.rows:
        s1_rows.append(
            {
                "section": r.section,
                "description": r.description,
                "taxable_value": r.taxable_value,
                "igst": r.igst,
                "cgst": r.cgst,
                "sgst": r.sgst,
                "cess": r.cess,
                "total_tax": r.total_tax,
            }
        )
    s1_rows.extend(
        [
            {
                "section": "5N",
                "description": "Total Turnover per GSTR-9 (4N excl. RCM + Table 5)",
                "taxable_value": data.gstr9.table_5.annual_turnover_5n,
                "igst": ZERO,
                "cgst": ZERO,
                "sgst": ZERO,
                "cess": ZERO,
                "total_tax": ZERO,
            },
            {
                "section": "6A",
                "description": f"ITC Availed as per GSTR-3B ({data.gstr9.table_6.table_6_source})",
                "taxable_value": ZERO,
                "igst": data.gstr9.table_6.row_6a_gstr3b_itc.igst,
                "cgst": data.gstr9.table_6.row_6a_gstr3b_itc.cgst,
                "sgst": data.gstr9.table_6.row_6a_gstr3b_itc.sgst,
                "cess": data.gstr9.table_6.row_6a_gstr3b_itc.cess,
                "total_tax": data.gstr9.table_6.row_6a_gstr3b_itc.total,
            },
            {
                "section": "6B",
                "description": "Inward supplies (other than imports and RCM)",
                "taxable_value": ZERO,
                "igst": data.gstr9.table_6.row_6b_inward_non_rcm.igst,
                "cgst": data.gstr9.table_6.row_6b_inward_non_rcm.cgst,
                "sgst": data.gstr9.table_6.row_6b_inward_non_rcm.sgst,
                "cess": data.gstr9.table_6.row_6b_inward_non_rcm.cess,
                "total_tax": data.gstr9.table_6.row_6b_inward_non_rcm.total,
            },
            {
                "section": "6C/6D",
                "description": "Inward supplies liable to reverse charge (RCM)",
                "taxable_value": ZERO,
                "igst": data.gstr9.table_6.row_6c_6d_inward_rcm.igst,
                "cgst": data.gstr9.table_6.row_6c_6d_inward_rcm.cgst,
                "sgst": data.gstr9.table_6.row_6c_6d_inward_rcm.sgst,
                "cess": data.gstr9.table_6.row_6c_6d_inward_rcm.cess,
                "total_tax": data.gstr9.table_6.row_6c_6d_inward_rcm.total,
            },
            {
                "section": "7E",
                "description": "Ineligible / Sec 17(5) Blocked Credits",
                "taxable_value": ZERO,
                "igst": data.gstr9.table_7.sec_17_5_blocked.igst,
                "cgst": data.gstr9.table_7.sec_17_5_blocked.cgst,
                "sgst": data.gstr9.table_7.sec_17_5_blocked.sgst,
                "cess": data.gstr9.table_7.sec_17_5_blocked.cess,
                "total_tax": data.gstr9.table_7.sec_17_5_blocked.total,
            },
            {
                "section": "7J",
                "description": "Net ITC Available for Utilization (6O - 7I)",
                "taxable_value": ZERO,
                "igst": data.gstr9.table_7.net_itc_available_7j.igst,
                "cgst": data.gstr9.table_7.net_itc_available_7j.cgst,
                "sgst": data.gstr9.table_7.net_itc_available_7j.sgst,
                "cess": data.gstr9.table_7.net_itc_available_7j.cess,
                "total_tax": data.gstr9.table_7.net_itc_available_7j.total,
            },
        ]
    )

    sheet1 = SheetSpec(
        title="GSTR-9 Summary",
        report_title=f"Form GSTR-9 Annual Return Summary ({data.fiscal_year_label})",
        company_name=data.company_name,
        company_gstin=data.company_gstin,
        fy_label=data.fiscal_year_label,
        period_label=period_lbl,
        columns=[
            ColumnSpec("section", "Section", "text", width_hint=12),
            ColumnSpec("description", "Description", "text", width_hint=42),
            ColumnSpec("taxable_value", "Taxable Value (₹)", "money", sum_in_footer=True),
            ColumnSpec("igst", "IGST (₹)", "money", sum_in_footer=True),
            ColumnSpec("cgst", "CGST (₹)", "money", sum_in_footer=True),
            ColumnSpec("sgst", "SGST (₹)", "money", sum_in_footer=True),
            ColumnSpec("cess", "Cess (₹)", "money", sum_in_footer=True),
            ColumnSpec("total_tax", "Total Tax (₹)", "money", sum_in_footer=True),
        ],
        rows=s1_rows,
        footer_label="GSTR-9 Summary Total",
        use_sum_formulas=False,
        explicit_totals={
            "taxable_value": data.gstr9.table_5.annual_turnover_5n,
            "igst": data.gstr9.table_4.subtotal_4n.igst,
            "cgst": data.gstr9.table_4.subtotal_4n.cgst,
            "sgst": data.gstr9.table_4.subtotal_4n.sgst,
            "cess": data.gstr9.table_4.subtotal_4n.cess,
            "total_tax": data.gstr9.table_4.subtotal_4n.total_tax,
        },
    )

    # Sheet 2: GSTR-9C Turnover & ITC Recon
    s2_rows: list[dict] = [
        {
            "table_ref": "Table 5A",
            "particulars": "Turnover (including exports) as per audited P&L",
            "books_amount": data.gstr9c.table_5.audited_turnover_pnl,
            "gstr9_amount": ZERO,
            "variance": ZERO,
        },
        {
            "table_ref": "Table 5P/5Q/5R",
            "particulars": "Annual Turnover Tie-Out (Adjusted P&L vs GSTR-9 5N)",
            "books_amount": data.gstr9c.table_5.adjusted_turnover,
            "gstr9_amount": data.gstr9c.table_5.gstr9_turnover,
            "variance": data.gstr9c.table_5.unreconciled_turnover,
        },
    ]
    for tr in data.gstr9c.table_9:
        s2_rows.append(
            {
                "table_ref": f"Table 9 ({tr.rate_label})",
                "particulars": f"Rate-wise Tax Payable Tie-Out ({tr.rate_label})",
                "books_amount": tr.books_tax_payable,
                "gstr9_amount": tr.gstr9_tax_paid,
                "variance": tr.unreconciled_tax,
            }
        )
    s2_rows.append(
        {
            "table_ref": "Table 12E/12F/12G",
            "particulars": "ITC Tie-Out (Books Eligible ITC vs GSTR-9 Table 7J)",
            "books_amount": data.gstr9c.table_12.itc_per_books,
            "gstr9_amount": data.gstr9c.table_12.itc_per_gstr9,
            "variance": data.gstr9c.table_12.unreconciled_itc,
        }
    )

    sheet2 = SheetSpec(
        title="GSTR-9C Turnover & ITC Recon",
        report_title=f"Form GSTR-9C Reconciliation Statement ({data.fiscal_year_label})",
        company_name=data.company_name,
        company_gstin=data.company_gstin,
        fy_label=data.fiscal_year_label,
        period_label=period_lbl,
        columns=[
            ColumnSpec("table_ref", "Table Ref", "text", width_hint=18),
            ColumnSpec("particulars", "Particulars", "text", width_hint=42),
            ColumnSpec("books_amount", "Per Books / P&L (₹)", "money", sum_in_footer=True),
            ColumnSpec("gstr9_amount", "Per GSTR-9 (₹)", "money", sum_in_footer=True),
            ColumnSpec("variance", "Unreconciled Diff (₹)", "money", sum_in_footer=True),
        ],
        rows=s2_rows,
        footer_label="GSTR-9C Net Variance",
        use_sum_formulas=False,
        explicit_totals={
            "books_amount": data.gstr9c.table_5.adjusted_turnover,
            "gstr9_amount": data.gstr9c.table_5.gstr9_turnover,
            "variance": quantize_money(
                data.gstr9c.table_5.unreconciled_turnover
                + data.gstr9c.table_12.unreconciled_itc
            ),
        },
    )

    # Sheet 3: Table 17 HSN
    s3_rows = [
        {
            "hsn_code": r.hsn_code,
            "uqc": r.uqc,
            "gst_rate": quantize_money(r.gst_rate / Decimal("100")),
            "total_quantity": r.total_quantity,
            "taxable_value": r.taxable_value,
            "igst": r.igst,
            "cgst": r.cgst,
            "sgst": r.sgst,
            "cess": r.cess,
        }
        for r in data.gstr9.table_17_hsn
    ]
    sheet3 = SheetSpec(
        title="Table 17 HSN",
        report_title=f"GSTR-9 Table 17 — Outward HSN Summary ({data.fiscal_year_label})",
        company_name=data.company_name,
        company_gstin=data.company_gstin,
        fy_label=data.fiscal_year_label,
        period_label=period_lbl,
        columns=[
            ColumnSpec("hsn_code", "HSN / SAC", "text", width_hint=14),
            ColumnSpec("uqc", "UQC", "text", width_hint=10),
            ColumnSpec("gst_rate", "GST Rate %", "percent", width_hint=12),
            ColumnSpec("total_quantity", "Total Qty", "qty", sum_in_footer=True),
            ColumnSpec("taxable_value", "Taxable Value (₹)", "money", sum_in_footer=True),
            ColumnSpec("igst", "IGST (₹)", "money", sum_in_footer=True),
            ColumnSpec("cgst", "CGST (₹)", "money", sum_in_footer=True),
            ColumnSpec("sgst", "SGST (₹)", "money", sum_in_footer=True),
            ColumnSpec("cess", "Cess (₹)", "money", sum_in_footer=True),
        ],
        rows=s3_rows,
        footer_label="Table 17 Total",
        use_sum_formulas=True,
    )

    xlsx_bytes = build_xlsx_workbook([sheet1, sheet2, sheet3])
    filename = f"{_slugify(data.company_name)}_gstr9_9c_{_slugify(data.fiscal_year_label)}.xlsx"
    return xlsx_bytes, filename
