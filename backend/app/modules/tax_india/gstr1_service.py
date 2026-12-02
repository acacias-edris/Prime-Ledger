from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.money import ZERO, quantize_money
from app.models.company import Company
from app.models.gst import HsnSacCode, HsnSacType
from app.models.inventory import InventoryItem
from app.models.invoicing import Invoice, InvoiceLine, InvoiceStatus, InvoiceType, SupplyType
from app.models.ledger import AccountGroup, Ledger
from app.modules.ledger.exceptions import AccountingError
from app.modules.ledger.service import _get_company
from app.modules.tax_india.schemas import (
    Gstr1SummaryResponse,
    Gstr1TableTotals,
    Gstr1ValidationResult,
    ValidationIssue,
)
from app.modules.tax_india.uqc_master import VALID_GST_UQC_CODES
from app.modules.tax_india.validators import (
    VALID_STATE_CODES,
    parse_return_period,
    to_gstn_2dp,
    validate_gstin,
)

B2CL_THRESHOLD = Decimal("100000.0000")
_EXPORT_SUPPLIES = {SupplyType.EXPORT_LUT.value, SupplyType.EXPORT_WPAY.value}
_SEZ_SUPPLIES = {SupplyType.SEZ_LUT.value, SupplyType.SEZ_WPAY.value}


def _inv_typ(supply_type: str) -> str:
    if supply_type == SupplyType.SEZ_WPAY.value:
        return "SEWP"
    if supply_type == SupplyType.SEZ_LUT.value:
        return "SEWOP"
    return "R"


def _is_outward_invoice(
    inv: Invoice,
    orig_types: dict[int, str],
    party_group_names: dict[int, str],
) -> bool:
    if inv.invoice_type == InvoiceType.SALES.value:
        return True
    if inv.invoice_type not in (InvoiceType.CREDIT_NOTE.value, InvoiceType.DEBIT_NOTE.value):
        return False
    if inv.original_invoice_id is not None and inv.original_invoice_id in orig_types:
        return orig_types[inv.original_invoice_id] == InvoiceType.SALES.value
    gname = (party_group_names.get(inv.party_ledger_id) or "").lower()
    return any(tok in gname for tok in ("debtor", "customer", "receivable"))


def _line_uqc(ln: InvoiceLine) -> str:
    raw = (ln.uqc_code or "").strip().upper()
    if raw:
        return raw
    if ln.unit is not None and ln.unit.uqc_code:
        return ln.unit.uqc_code.strip().upper()
    if ln.item is not None and ln.item.unit is not None and ln.item.unit.uqc_code:
        return ln.item.unit.uqc_code.strip().upper()
    return "NOS"


async def _load_outward_dataset(
    db: AsyncSession, company: Company, period: str
) -> tuple[list[Invoice], dict[str, HsnSacCode]]:
    period_start, period_end = parse_return_period(period)
    stmt = (
        select(Invoice)
        .options(
            selectinload(Invoice.lines).selectinload(InvoiceLine.unit),
            selectinload(Invoice.lines)
            .selectinload(InvoiceLine.item)
            .selectinload(InventoryItem.unit),
        )
        .where(
            Invoice.company_id == company.id,
            Invoice.invoice_date >= period_start,
            Invoice.invoice_date <= period_end,
            Invoice.invoice_type.in_(
                [
                    InvoiceType.SALES.value,
                    InvoiceType.CREDIT_NOTE.value,
                    InvoiceType.DEBIT_NOTE.value,
                ]
            ),
            Invoice.status.in_([InvoiceStatus.POSTED.value, InvoiceStatus.CANCELLED.value]),
        )
        .order_by(Invoice.invoice_date.asc(), Invoice.invoice_number.asc(), Invoice.id.asc())
    )
    candidates = list((await db.execute(stmt)).scalars().all())

    orig_ids = {inv.original_invoice_id for inv in candidates if inv.original_invoice_id is not None}
    orig_types: dict[int, str] = {}
    if orig_ids:
        orig_rows = (
            await db.execute(
                select(Invoice.id, Invoice.invoice_type).where(
                    Invoice.company_id == company.id,
                    Invoice.id.in_(orig_ids),
                )
            )
        ).all()
        orig_types = {int(row[0]): str(row[1]) for row in orig_rows}

    party_ids = {inv.party_ledger_id for inv in candidates}
    party_group_names: dict[int, str] = {}
    if party_ids:
        grp_rows = (
            await db.execute(
                select(Ledger.id, AccountGroup.name)
                .join(AccountGroup, Ledger.group_id == AccountGroup.id)
                .where(Ledger.company_id == company.id, Ledger.id.in_(party_ids))
            )
        ).all()
        party_group_names = {int(row[0]): str(row[1]) for row in grp_rows}

    outward = [
        inv for inv in candidates if _is_outward_invoice(inv, orig_types, party_group_names)
    ]

    hsn_rows = list(
        (
            await db.execute(
                select(HsnSacCode).where(HsnSacCode.company_id == company.id)
            )
        )
        .scalars()
        .all()
    )
    hsn_map = {h.code.strip().upper(): h for h in hsn_rows}
    return outward, hsn_map


def _validate_outward_invoices(
    company: Company, outward: list[Invoice], hsn_map: dict[str, HsnSacCode]
) -> Gstr1ValidationResult:
    errors: list[ValidationIssue] = []
    warnings: list[ValidationIssue] = []

    if not company.gstin or not validate_gstin(company.gstin):
        errors.append(
            ValidationIssue(
                code="INVALID_COMPANY_GSTIN",
                severity="ERROR",
                invoice_id=None,
                invoice_number=None,
                field="company.gstin",
                message=f"Company GSTIN '{company.gstin or ''}' is missing or fails Mod-36 check.",
            )
        )

    cancelled_count = sum(1 for inv in outward if inv.status == InvoiceStatus.CANCELLED.value)
    if cancelled_count > 0:
        warnings.append(
            ValidationIssue(
                code="CANCELLED_DOCS_PRESENT",
                severity="WARNING",
                invoice_id=None,
                invoice_number=None,
                field="doc_issue",
                message=f"{cancelled_count} cancelled outward document(s) will be reported in Table 13 doc_issue.",
            )
        )

    for inv in outward:
        if inv.status != InvoiceStatus.POSTED.value:
            continue

        gstin = (inv.party_gstin_snapshot or "").strip().upper()
        if gstin and not validate_gstin(gstin):
            errors.append(
                ValidationIssue(
                    code="INVALID_PARTY_GSTIN",
                    severity="ERROR",
                    invoice_id=inv.id,
                    invoice_number=inv.invoice_number,
                    field="party_gstin_snapshot",
                    message=f"Party GSTIN '{gstin}' on {inv.invoice_number} fails Mod-36 checksum validation.",
                )
            )

        pos = (inv.place_of_supply or "").strip()
        is_export = inv.supply_type in _EXPORT_SUPPLIES
        if pos not in VALID_STATE_CODES or (is_export and pos != "96") or (not is_export and pos == "96"):
            errors.append(
                ValidationIssue(
                    code="INVALID_POS",
                    severity="ERROR",
                    invoice_id=inv.id,
                    invoice_number=inv.invoice_number,
                    field="place_of_supply",
                    message=f"Invalid Place of Supply '{pos}' for supply_type={inv.supply_type}.",
                )
            )

        same_state = inv.origin_state_code == pos
        if same_state and quantize_money(inv.igst_total) > ZERO:
            errors.append(
                ValidationIssue(
                    code="TAX_TYPE_POS_MISMATCH",
                    severity="ERROR",
                    invoice_id=inv.id,
                    invoice_number=inv.invoice_number,
                    field="igst_total",
                    message="Intra-state supply cannot carry IGST.",
                )
            )
        if (not same_state) and inv.supply_type == SupplyType.REGULAR.value and (
            quantize_money(inv.cgst_total) > ZERO or quantize_money(inv.sgst_total) > ZERO
        ):
            errors.append(
                ValidationIssue(
                    code="TAX_TYPE_POS_MISMATCH",
                    severity="ERROR",
                    invoice_id=inv.id,
                    invoice_number=inv.invoice_number,
                    field="cgst_total",
                    message="Inter-state REGULAR supply cannot carry CGST/SGST.",
                )
            )

        if (
            inv.invoice_type == InvoiceType.SALES.value
            and inv.supply_type == SupplyType.REGULAR.value
            and not gstin
            and inv.is_inter_state
            and quantize_money(inv.grand_total) > B2CL_THRESHOLD
        ):
            warnings.append(
                ValidationIssue(
                    code="LARGE_B2C_INTERSTATE",
                    severity="WARNING",
                    invoice_id=inv.id,
                    invoice_number=inv.invoice_number,
                    field="grand_total",
                    message=f"Unregistered inter-state invoice exceeds Rs 1,00,000 ({inv.grand_total}); routed to Table 5 B2CL.",
                )
            )

        for ln in inv.lines:
            code = (ln.hsn_sac_code or "").strip().upper()
            if not code or not code.isdigit() or len(code) not in (4, 6, 8):
                errors.append(
                    ValidationIssue(
                        code="MISSING_HSN_SAC",
                        severity="ERROR",
                        invoice_id=inv.id,
                        invoice_number=inv.invoice_number,
                        field=f"lines[{ln.line_no}].hsn_sac_code",
                        message=f"Line #{ln.line_no} requires a valid 4, 6, or 8-digit HSN/SAC code.",
                    )
                )
                continue
            master = hsn_map.get(code)
            is_sac = code.startswith("99") or (
                master is not None and master.code_type == HsnSacType.SAC.value
            )
            eff_uqc = _line_uqc(ln)
            if is_sac and eff_uqc != "NA":
                errors.append(
                    ValidationIssue(
                        code="SAC_INVALID_UQC",
                        severity="ERROR",
                        invoice_id=inv.id,
                        invoice_number=inv.invoice_number,
                        field=f"lines[{ln.line_no}].uqc_code",
                        message=f"SAC service line #{ln.line_no} ({code}) must use uqc='NA'.",
                    )
                )
            elif eff_uqc not in VALID_GST_UQC_CODES:
                errors.append(
                    ValidationIssue(
                        code="INVALID_UQC",
                        severity="ERROR",
                        invoice_id=inv.id,
                        invoice_number=inv.invoice_number,
                        field=f"lines[{ln.line_no}].uqc_code",
                        message=f"Line #{ln.line_no} has invalid GST UQC '{eff_uqc}'.",
                    )
                )

    return Gstr1ValidationResult(
        is_valid=len(errors) == 0,
        blocking_errors=errors,
        warnings=warnings,
    )


def _group_rate_items(inv: Invoice) -> list[dict[str, Any]]:
    by_rate: dict[Decimal, list[InvoiceLine]] = defaultdict(list)
    for ln in inv.lines:
        rt = quantize_money(
            quantize_money(ln.cgst_rate)
            + quantize_money(ln.sgst_rate)
            + quantize_money(ln.igst_rate)
        )
        by_rate[rt].append(ln)

    items: list[dict[str, Any]] = []
    for idx, rt in enumerate(sorted(by_rate.keys()), start=1):
        lines = by_rate[rt]
        txval = quantize_money(sum((quantize_money(l.taxable_amount) for l in lines), ZERO))
        iamt = quantize_money(sum((quantize_money(l.igst_amount) for l in lines), ZERO))
        camt = quantize_money(sum((quantize_money(l.cgst_amount) for l in lines), ZERO))
        samt = quantize_money(sum((quantize_money(l.sgst_amount) for l in lines), ZERO))
        csamt = quantize_money(sum((quantize_money(l.cess_amount) for l in lines), ZERO))

        itm_det: dict[str, Any] = {
            "rt": to_gstn_2dp(rt),
            "txval": to_gstn_2dp(txval),
            "csamt": to_gstn_2dp(csamt),
        }
        if inv.is_inter_state or inv.supply_type in _EXPORT_SUPPLIES:
            itm_det["iamt"] = to_gstn_2dp(iamt)
        else:
            itm_det["camt"] = to_gstn_2dp(camt)
            itm_det["samt"] = to_gstn_2dp(samt)

        num = int(rt.quantize(Decimal("1"))) * 100 + idx
        items.append({"num": num, "itm_det": itm_det})
    return items


def _build_gstr1_payload_and_totals(
    company: Company,
    period: str,
    outward: list[Invoice],
    hsn_map: dict[str, HsnSacCode],
) -> tuple[dict[str, Any], dict[str, Gstr1TableTotals], int, int, int]:
    b2b_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
    b2cl_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
    b2cs_buckets: dict[tuple[str, str, Decimal], dict[str, Decimal]] = defaultdict(
        lambda: {"txval": ZERO, "iamt": ZERO, "camt": ZERO, "samt": ZERO, "csamt": ZERO}
    )
    cdnr_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
    exp_map: dict[str, list[dict[str, Any]]] = defaultdict(list)

    hsn_b2b_buckets: dict[tuple[str, str, Decimal], dict[str, Any]] = {}
    hsn_b2c_buckets: dict[tuple[str, str, Decimal], dict[str, Any]] = {}

    totals = {
        "b2b": {"count": 0, "tx": ZERO, "igst": ZERO, "cgst": ZERO, "sgst": ZERO, "cess": ZERO, "val": ZERO},
        "b2cl": {"count": 0, "tx": ZERO, "igst": ZERO, "cgst": ZERO, "sgst": ZERO, "cess": ZERO, "val": ZERO},
        "b2cs": {"count": 0, "tx": ZERO, "igst": ZERO, "cgst": ZERO, "sgst": ZERO, "cess": ZERO, "val": ZERO},
        "cdnr": {"count": 0, "tx": ZERO, "igst": ZERO, "cgst": ZERO, "sgst": ZERO, "cess": ZERO, "val": ZERO},
        "exp": {"count": 0, "tx": ZERO, "igst": ZERO, "cgst": ZERO, "sgst": ZERO, "cess": ZERO, "val": ZERO},
    }

    def _add_tot(bucket: str, inv: Invoice, sign: int = 1) -> None:
        m = Decimal(sign)
        totals[bucket]["count"] += 1
        totals[bucket]["tx"] += quantize_money(inv.taxable_total) * m
        totals[bucket]["igst"] += quantize_money(inv.igst_total) * m
        totals[bucket]["cgst"] += quantize_money(inv.cgst_total) * m
        totals[bucket]["sgst"] += quantize_money(inv.sgst_total) * m
        totals[bucket]["cess"] += quantize_money(inv.cess_total) * m
        totals[bucket]["val"] += quantize_money(inv.grand_total) * m

    doc_groups: dict[int, list[Invoice]] = defaultdict(list)

    for inv in outward:
        if inv.invoice_type == InvoiceType.SALES.value:
            doc_groups[1].append(inv)
        elif inv.invoice_type == InvoiceType.DEBIT_NOTE.value:
            doc_groups[4].append(inv)
        elif inv.invoice_type == InvoiceType.CREDIT_NOTE.value:
            doc_groups[5].append(inv)

        if inv.status != InvoiceStatus.POSTED.value:
            continue

        ctin = (inv.party_gstin_snapshot or "").strip().upper()
        pos = (inv.place_of_supply or "").strip().zfill(2)
        sign = -1 if inv.invoice_type == InvoiceType.CREDIT_NOTE.value else 1

        if inv.invoice_type == InvoiceType.SALES.value:
            if inv.supply_type in _EXPORT_SUPPLIES:
                exp_typ = "WPAY" if inv.supply_type == SupplyType.EXPORT_WPAY.value else "WOPAY"
                exp_items = []
                for idx, itm in enumerate(_group_rate_items(inv), start=1):
                    det = itm["itm_det"]
                    exp_items.append(
                        {
                            "txval": det["txval"],
                            "rt": det["rt"],
                            "iamt": det.get("iamt", 0.0),
                            "csamt": det["csamt"],
                        }
                    )
                exp_map[exp_typ].append(
                    {
                        "inum": inv.invoice_number,
                        "idt": inv.invoice_date.strftime("%d-%m-%Y"),
                        "val": to_gstn_2dp(quantize_money(inv.grand_total)),
                        "itms": exp_items,
                    }
                )
                _add_tot("exp", inv, 1)
            elif ctin and inv.supply_type in ({SupplyType.REGULAR.value} | _SEZ_SUPPLIES):
                b2b_map[ctin].append(
                    {
                        "inum": inv.invoice_number,
                        "idt": inv.invoice_date.strftime("%d-%m-%Y"),
                        "val": to_gstn_2dp(quantize_money(inv.grand_total)),
                        "pos": pos,
                        "rchrg": "Y" if inv.is_rcm else "N",
                        "inv_typ": _inv_typ(inv.supply_type),
                        "itms": _group_rate_items(inv),
                    }
                )
                _add_tot("b2b", inv, 1)
            elif (
                not ctin
                and inv.supply_type == SupplyType.REGULAR.value
                and inv.is_inter_state
                and quantize_money(inv.grand_total) > B2CL_THRESHOLD
            ):
                b2cl_items = []
                for itm in _group_rate_items(inv):
                    det = itm["itm_det"]
                    b2cl_items.append(
                        {
                            "num": itm["num"],
                            "itm_det": {
                                "rt": det["rt"],
                                "txval": det["txval"],
                                "iamt": det.get("iamt", 0.0),
                                "csamt": det["csamt"],
                            },
                        }
                    )
                b2cl_map[pos].append(
                    {
                        "inum": inv.invoice_number,
                        "idt": inv.invoice_date.strftime("%d-%m-%Y"),
                        "val": to_gstn_2dp(quantize_money(inv.grand_total)),
                        "itms": b2cl_items,
                    }
                )
                _add_tot("b2cl", inv, 1)
            elif not ctin and inv.supply_type == SupplyType.REGULAR.value:
                sply_ty = "INTER" if inv.is_inter_state else "INTRA"
                for ln in inv.lines:
                    rt = quantize_money(
                        quantize_money(ln.cgst_rate)
                        + quantize_money(ln.sgst_rate)
                        + quantize_money(ln.igst_rate)
                    )
                    b = b2cs_buckets[(sply_ty, pos, rt)]
                    b["txval"] += quantize_money(ln.taxable_amount)
                    b["iamt"] += quantize_money(ln.igst_amount)
                    b["camt"] += quantize_money(ln.cgst_amount)
                    b["samt"] += quantize_money(ln.sgst_amount)
                    b["csamt"] += quantize_money(ln.cess_amount)
                _add_tot("b2cs", inv, 1)

        elif inv.invoice_type in (InvoiceType.CREDIT_NOTE.value, InvoiceType.DEBIT_NOTE.value):
            if ctin:
                ntty = "C" if inv.invoice_type == InvoiceType.CREDIT_NOTE.value else "D"
                cdnr_map[ctin].append(
                    {
                        "ntty": ntty,
                        "nt_num": inv.invoice_number,
                        "nt_dt": inv.invoice_date.strftime("%d-%m-%Y"),
                        "val": to_gstn_2dp(quantize_money(inv.grand_total)),
                        "pos": pos,
                        "rchrg": "Y" if inv.is_rcm else "N",
                        "inv_typ": _inv_typ(inv.supply_type),
                        "itms": _group_rate_items(inv),
                    }
                )
                _add_tot("cdnr", inv, sign)
            elif inv.supply_type == SupplyType.REGULAR.value:
                sply_ty = "INTER" if inv.is_inter_state else "INTRA"
                m = Decimal(sign)
                for ln in inv.lines:
                    rt = quantize_money(
                        quantize_money(ln.cgst_rate)
                        + quantize_money(ln.sgst_rate)
                        + quantize_money(ln.igst_rate)
                    )
                    b = b2cs_buckets[(sply_ty, pos, rt)]
                    b["txval"] += quantize_money(ln.taxable_amount) * m
                    b["iamt"] += quantize_money(ln.igst_amount) * m
                    b["camt"] += quantize_money(ln.cgst_amount) * m
                    b["samt"] += quantize_money(ln.sgst_amount) * m
                    b["csamt"] += quantize_money(ln.cess_amount) * m
                _add_tot("b2cs", inv, sign)

        # HSN Table 12A (hsn_b2b) vs Table 12B (hsn_b2c) strict split
        is_b2b_hsn = bool(ctin) or inv.supply_type in (_EXPORT_SUPPLIES | _SEZ_SUPPLIES)
        target_hsn = hsn_b2b_buckets if is_b2b_hsn else hsn_b2c_buckets
        m = Decimal(sign)
        for ln in inv.lines:
            hsn_sc = (ln.hsn_sac_code or "0000").strip().upper()
            master = hsn_map.get(hsn_sc)
            is_sac = hsn_sc.startswith("99") or (
                master is not None and master.code_type == HsnSacType.SAC.value
            )
            raw_uqc = _line_uqc(ln)
            uqc = "NA" if is_sac else (raw_uqc if raw_uqc in VALID_GST_UQC_CODES else "NOS")
            qty_val = ZERO if is_sac else (quantize_money(ln.quantity) * m)
            rt = quantize_money(
                quantize_money(ln.cgst_rate)
                + quantize_money(ln.sgst_rate)
                + quantize_money(ln.igst_rate)
            )
            desc = (master.description if master else ln.description)[:30]
            hkey = (hsn_sc, uqc, rt)
            entry = target_hsn.get(hkey)
            if entry is None:
                entry = {
                    "desc": desc,
                    "is_sac": is_sac,
                    "qty": ZERO,
                    "txval": ZERO,
                    "iamt": ZERO,
                    "camt": ZERO,
                    "samt": ZERO,
                    "csamt": ZERO,
                }
                target_hsn[hkey] = entry
            entry["qty"] += qty_val
            entry["txval"] += quantize_money(ln.taxable_amount) * m
            entry["iamt"] += quantize_money(ln.igst_amount) * m
            entry["camt"] += quantize_money(ln.cgst_amount) * m
            entry["samt"] += quantize_money(ln.sgst_amount) * m
            entry["csamt"] += quantize_money(ln.cess_amount) * m

    b2b_list = [{"ctin": ctin, "inv": invs} for ctin, invs in sorted(b2b_map.items())]
    b2cl_list = [{"pos": pos, "inv": invs} for pos, invs in sorted(b2cl_map.items())]

    b2cs_list: list[dict[str, Any]] = []
    for (sply_ty, pos, rt), vals in sorted(b2cs_buckets.items()):
        row: dict[str, Any] = {
            "sply_ty": sply_ty,
            "typ": "OE",
            "pos": pos,
            "rt": to_gstn_2dp(rt),
            "txval": to_gstn_2dp(vals["txval"]),
        }
        if sply_ty == "INTER":
            row["iamt"] = to_gstn_2dp(vals["iamt"])
        else:
            row["camt"] = to_gstn_2dp(vals["camt"])
            row["samt"] = to_gstn_2dp(vals["samt"])
        row["csamt"] = to_gstn_2dp(vals["csamt"])
        b2cs_list.append(row)

    cdnr_list = [{"ctin": ctin, "nt": nts} for ctin, nts in sorted(cdnr_map.items())]
    exp_list = [{"exp_typ": etyp, "inv": invs} for etyp, invs in sorted(exp_map.items())]

    def _serialize_hsn(
        buckets: dict[tuple[str, str, Decimal], dict[str, Any]]
    ) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for idx, ((hsn_sc, uqc, rt), entry) in enumerate(sorted(buckets.items()), start=1):
            rows.append(
                {
                    "num": idx,
                    "hsn_sc": hsn_sc,
                    "desc": entry["desc"],
                    "uqc": uqc,
                    "qty": 0 if entry["is_sac"] else to_gstn_2dp(entry["qty"]),
                    "rt": to_gstn_2dp(rt),
                    "txval": to_gstn_2dp(entry["txval"]),
                    "iamt": to_gstn_2dp(entry["iamt"]),
                    "camt": to_gstn_2dp(entry["camt"]),
                    "samt": to_gstn_2dp(entry["samt"]),
                    "csamt": to_gstn_2dp(entry["csamt"]),
                }
            )
        return rows

    hsn_b2b = _serialize_hsn(hsn_b2b_buckets)
    hsn_b2c = _serialize_hsn(hsn_b2c_buckets)

    doc_det: list[dict[str, Any]] = []
    doc_total = 0
    doc_cancel = 0
    for doc_num in sorted(doc_groups.keys()):
        group = sorted(doc_groups[doc_num], key=lambda x: x.invoice_number)
        totnum = len(group)
        cancel = sum(1 for x in group if x.status == InvoiceStatus.CANCELLED.value)
        net_issue = totnum - cancel
        doc_total += totnum
        doc_cancel += cancel
        doc_det.append(
            {
                "doc_num": doc_num,
                "docs": [
                    {
                        "num": 1,
                        "from": group[0].invoice_number,
                        "to": group[-1].invoice_number,
                        "totnum": totnum,
                        "cancel": cancel,
                        "net_issue": net_issue,
                    }
                ],
            }
        )

    payload: dict[str, Any] = {
        "gstin": (company.gstin or "").strip().upper(),
        "fp": period.strip(),
        "version": "GST3.2.4",
        "hash": "hash",
        "b2b": b2b_list,
        "b2cl": b2cl_list,
        "b2cs": b2cs_list,
        "cdnr": cdnr_list,
        "exp": exp_list,
        "hsn": {
            "hsn_b2b": hsn_b2b,
            "hsn_b2c": hsn_b2c,
        },
        "doc_issue": {
            "doc_det": doc_det,
        },
    }

    table_totals = {
        k: Gstr1TableTotals(
            count=v["count"],
            taxable_value=quantize_money(v["tx"]),
            igst=quantize_money(v["igst"]),
            cgst=quantize_money(v["cgst"]),
            sgst=quantize_money(v["sgst"]),
            cess=quantize_money(v["cess"]),
            invoice_value=quantize_money(v["val"]),
        )
        for k, v in totals.items()
    }
    return payload, table_totals, doc_total, doc_cancel, doc_total - doc_cancel


async def validate_gstr1(
    db: AsyncSession, company_id: int | None, period: str
) -> Gstr1ValidationResult:
    company = await _get_company(db, company_id)
    outward, hsn_map = await _load_outward_dataset(db, company, period)
    return _validate_outward_invoices(company, outward, hsn_map)


async def get_gstr1_summary(
    db: AsyncSession, company_id: int | None, period: str
) -> Gstr1SummaryResponse:
    company = await _get_company(db, company_id)
    outward, hsn_map = await _load_outward_dataset(db, company, period)
    validation = _validate_outward_invoices(company, outward, hsn_map)
    payload, table_totals, doc_total, doc_cancel, doc_net = _build_gstr1_payload_and_totals(
        company, period, outward, hsn_map
    )
    return Gstr1SummaryResponse(
        company_id=company.id,
        company_gstin=(company.gstin or "").strip().upper(),
        return_period=period.strip(),
        validation=validation,
        b2b_summary=table_totals["b2b"],
        b2cl_summary=table_totals["b2cl"],
        b2cs_summary=table_totals["b2cs"],
        cdnr_summary=table_totals["cdnr"],
        exp_summary=table_totals["exp"],
        hsn_b2b_count=len(payload["hsn"]["hsn_b2b"]),
        hsn_b2c_count=len(payload["hsn"]["hsn_b2c"]),
        doc_issue_total=doc_total,
        doc_issue_cancelled=doc_cancel,
        doc_issue_net=doc_net,
        payload=payload,
    )


async def export_gstr1_json(
    db: AsyncSession, company_id: int | None, period: str, *, strict: bool = True
) -> dict[str, Any]:
    summary = await get_gstr1_summary(db, company_id, period)
    if strict and not summary.validation.is_valid:
        raise AccountingError(
            "GSTR-1 pre-export validation failed with blocking errors.",
            status_code=422,
            error_code="GSTR1_VALIDATION_FAILED",
            details={
                "errors": [err.model_dump() for err in summary.validation.blocking_errors]
            },
        )
    return summary.payload
