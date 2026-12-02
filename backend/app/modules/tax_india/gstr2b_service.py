from __future__ import annotations

import csv
import io
import json
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import begin_write_transaction
from app.core.money import ZERO, quantize_money
from app.models.invoicing import Invoice, InvoiceStatus, InvoiceType
from app.models.ledger import AccountGroup, Ledger
from app.models.tax_compliance import (
    Gstr2bDocCategory,
    Gstr2bReconStatus,
    Gstr2bRecord,
    ImsAction,
)
from app.modules.banking.parser import sanitize_csv_cell
from app.modules.ledger.exceptions import AccountingError, ResourceNotFoundError
from app.modules.ledger.service import _acquire_company_write_lock, _get_company
from app.modules.tax_india.schemas import (
    DraftPurchaseLinePrefill,
    DraftPurchasePayload,
    Gstr2bImportResponse,
    Gstr2bMissingIn2bItem,
    Gstr2bReconResponse,
    Gstr2bReconSummaryCounts,
    Gstr2bRecordRead,
    ImsActionUpdateRequest,
)
from app.modules.tax_india.validators import (
    normalize_invoice_no,
    normalize_invoice_no_exact,
    parse_return_period,
)

MAX_GSTR2B_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MB strict statutory upload guard


def _dec(val: Any) -> Decimal:
    if val is None or val == "":
        return ZERO
    if isinstance(val, Decimal):
        return quantize_money(val)
    return quantize_money(Decimal(str(val)))


def _parse_gstn_date(raw: Any, fallback: date) -> date:
    if not raw or not isinstance(raw, str):
        return fallback
    s = raw.strip()
    for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return fallback


def _extract_doc_amounts(doc: dict[str, Any]) -> tuple[Decimal, Decimal, Decimal, Decimal, Decimal, Decimal]:
    def _pick(keys: tuple[str, ...]) -> Decimal | None:
        for k in keys:
            if k in doc and doc[k] is not None:
                return _dec(doc[k])
        return None

    tx = _pick(("txval",))
    ig = _pick(("igst", "iamt"))
    cg = _pick(("cgst", "camt"))
    sg = _pick(("sgst", "samt"))
    cs = _pick(("cess", "csamt"))

    if tx is None and ("items" in doc or "itms" in doc):
        items = doc.get("items") or doc.get("itms") or []
        tx_acc = ZERO
        ig_acc = ZERO
        cg_acc = ZERO
        sg_acc = ZERO
        cs_acc = ZERO
        for item in items:
            det = item.get("itm_det", item)
            tx_acc += _dec(det.get("txval"))
            ig_acc += _dec(det.get("igst") if "igst" in det else det.get("iamt"))
            cg_acc += _dec(det.get("cgst") if "cgst" in det else det.get("camt"))
            sg_acc += _dec(det.get("sgst") if "sgst" in det else det.get("samt"))
            cs_acc += _dec(det.get("cess") if "cess" in det else det.get("csamt"))
        tx = quantize_money(tx_acc)
        ig = quantize_money(ig_acc) if ig is None else ig
        cg = quantize_money(cg_acc) if cg is None else cg
        sg = quantize_money(sg_acc) if sg is None else sg
        cs = quantize_money(cs_acc) if cs is None else cs

    tx_val = tx or ZERO
    ig_val = ig or ZERO
    cg_val = cg or ZERO
    sg_val = sg or ZERO
    cs_val = cs or ZERO
    inv_val = _pick(("val",))
    if inv_val is None:
        inv_val = quantize_money(tx_val + ig_val + cg_val + sg_val + cs_val)
    return tx_val, ig_val, cg_val, sg_val, cs_val, inv_val


def _parse_gstr2b_docdata(
    raw_bytes: bytes, default_date: date
) -> list[dict[str, Any]]:
    if len(raw_bytes) > MAX_GSTR2B_UPLOAD_BYTES:
        raise AccountingError(
            "GSTR-2B JSON exceeds maximum 5 MB file size limit.",
            status_code=413,
            error_code="PAYLOAD_TOO_LARGE",
        )
    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except Exception as exc:
        raise AccountingError(
            f"Invalid GSTR-2B JSON file: {exc}",
            status_code=422,
            error_code="INVALID_GSTR2B_JSON",
        ) from exc

    docdata = (
        parsed.get("data", {}).get("docdata")
        if isinstance(parsed.get("data"), dict)
        else None
    ) or parsed.get("docdata")
    if not isinstance(docdata, dict):
        raise AccountingError(
            "GSTR-2B JSON must contain 'data.docdata' or top-level 'docdata'.",
            status_code=422,
            error_code="MISSING_DOCDATA",
        )

    extracted: list[dict[str, Any]] = []

    for cat_key, cat_enum, list_key, num_key in (
        ("b2b", Gstr2bDocCategory.B2B.value, "inv", "inum"),
        ("b2ba", Gstr2bDocCategory.B2BA.value, "inv", "inum"),
        ("cdnr", Gstr2bDocCategory.CDNR.value, "nt", "ntnum"),
        ("cdnra", Gstr2bDocCategory.CDNRA.value, "nt", "ntnum"),
    ):
        suppliers = docdata.get(cat_key) or []
        if not isinstance(suppliers, list):
            continue
        for sup in suppliers:
            if not isinstance(sup, dict):
                continue
            ctin = str(sup.get("ctin", "")).strip().upper()
            trdnm = str(sup.get("trdnm") or sup.get("cname") or "").strip()[:160]
            sup_dt_raw = sup.get("supfildt")
            sup_filing_dt = (
                _parse_gstn_date(sup_dt_raw, default_date) if sup_dt_raw else None
            )
            docs = sup.get(list_key) or []
            for doc in docs:
                if not isinstance(doc, dict):
                    continue
                inv_no = str(doc.get(num_key) or doc.get("nt_num") or doc.get("inum") or "").strip()[:40]
                if not ctin or not inv_no:
                    continue
                inv_date = _parse_gstn_date(doc.get("dt") or doc.get("nt_dt"), default_date)
                tx, ig, cg, sg, cs, val = _extract_doc_amounts(doc)
                itc_avl = str(doc.get("itcavl", "Y")).strip().upper()[:1]
                if itc_avl not in ("Y", "N"):
                    itc_avl = "Y"
                rev_flag = str(doc.get("rev") or doc.get("rchrg") or "N").strip().upper() == "Y"
                inv_typ = str(doc.get("typ") or doc.get("ntty") or "R").strip()[:8]
                pos = str(doc.get("pos") or ctin[:2]).strip().zfill(2)[:8]

                extracted.append(
                    {
                        "doc_category": cat_enum,
                        "supplier_gstin": ctin,
                        "supplier_name": trdnm,
                        "supplier_filing_date": sup_filing_dt,
                        "invoice_no": inv_no,
                        "invoice_date": inv_date,
                        "invoice_type": inv_typ,
                        "place_of_supply": pos,
                        "is_reverse_charge": rev_flag,
                        "taxable_value": tx,
                        "igst_amount": ig,
                        "cgst_amount": cg,
                        "sgst_amount": sg,
                        "cess_amount": cs,
                        "invoice_value": val,
                        "itc_availability": itc_avl,
                        "itc_reason": (str(doc.get("rsn"))[:160] if doc.get("rsn") else None),
                        "source_type": (str(doc.get("srctyp"))[:24] if doc.get("srctyp") else None),
                        "irn": (str(doc.get("irn"))[:64] if doc.get("irn") else None),
                        "raw_payload_json": json.dumps(doc),
                    }
                )
    return extracted


async def _load_book_inward_invoices(
    db: AsyncSession, company_id: int, period_start: date, period_end: date
) -> list[Invoice]:
    stmt = (
        select(Invoice)
        .options(selectinload(Invoice.lines))
        .where(
            Invoice.company_id == company_id,
            Invoice.invoice_date >= period_start,
            Invoice.invoice_date <= period_end,
            Invoice.status == InvoiceStatus.POSTED.value,
            Invoice.invoice_type.in_(
                [InvoiceType.PURCHASE.value, InvoiceType.DEBIT_NOTE.value]
            ),
        )
        .order_by(Invoice.invoice_date.asc(), Invoice.id.asc())
    )
    candidates = list((await db.execute(stmt)).scalars().all())
    if not candidates:
        return []

    dn_orig_ids = {
        inv.original_invoice_id
        for inv in candidates
        if inv.invoice_type == InvoiceType.DEBIT_NOTE.value and inv.original_invoice_id is not None
    }
    orig_types: dict[int, str] = {}
    if dn_orig_ids:
        rows = (
            await db.execute(
                select(Invoice.id, Invoice.invoice_type).where(
                    Invoice.company_id == company_id,
                    Invoice.id.in_(dn_orig_ids),
                )
            )
        ).all()
        orig_types = {int(r[0]): str(r[1]) for r in rows}

    party_ids = {inv.party_ledger_id for inv in candidates}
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

    result: list[Invoice] = []
    for inv in candidates:
        if inv.invoice_type == InvoiceType.PURCHASE.value:
            result.append(inv)
        else:
            if inv.original_invoice_id is not None and inv.original_invoice_id in orig_types:
                if orig_types[inv.original_invoice_id] == InvoiceType.PURCHASE.value:
                    result.append(inv)
            else:
                gname = (group_names.get(inv.party_ledger_id) or "").lower()
                if "debtor" not in gname and "customer" not in gname:
                    result.append(inv)
    return result


def _build_draft_purchase_payload(rec: Gstr2bRecord) -> DraftPurchasePayload:
    tx = quantize_money(rec.taxable_value)
    ig = quantize_money(rec.igst_amount)
    cg = quantize_money(rec.cgst_amount)
    sg = quantize_money(rec.sgst_amount)
    cs = quantize_money(rec.cess_amount)

    def _infer_rate(tax: Decimal) -> Decimal:
        if tx <= ZERO or tax <= ZERO:
            return ZERO
        return ((tax * Decimal("100")) / tx).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        ).quantize(Decimal("0.0001"))

    return DraftPurchasePayload(
        supplier_gstin=rec.supplier_gstin,
        supplier_name=rec.supplier_name or rec.supplier_gstin,
        supplier_invoice_no=rec.invoice_no,
        supplier_invoice_date=rec.invoice_date,
        place_of_supply=rec.place_of_supply,
        is_rcm=bool(rec.is_reverse_charge),
        taxable_value=tx,
        igst_amount=ig,
        cgst_amount=cg,
        sgst_amount=sg,
        cess_amount=cs,
        lines=[
            DraftPurchaseLinePrefill(
                description=f"GSTR-2B Import: {rec.supplier_name or rec.supplier_gstin} ({rec.invoice_no})",
                hsn_sac_code=None,
                uqc_code="NOS",
                quantity=Decimal("1.0000"),
                unit_price=tx,
                cgst_rate=_infer_rate(cg),
                sgst_rate=_infer_rate(sg),
                igst_rate=_infer_rate(ig),
                cess_rate=_infer_rate(cs),
                is_itc_eligible=(rec.itc_availability == "Y"),
            )
        ],
    )


async def _run_reconciliation(
    db: AsyncSession,
    company_id: int,
    period: str,
    *,
    tolerance: Decimal,
) -> tuple[list[Gstr2bRecord], dict[int, Invoice], list[Invoice]]:
    period_start, period_end = parse_return_period(period)
    records = list(
        (
            await db.execute(
                select(Gstr2bRecord)
                .where(
                    Gstr2bRecord.company_id == company_id,
                    Gstr2bRecord.return_period == period,
                )
                .order_by(Gstr2bRecord.supplier_gstin.asc(), Gstr2bRecord.invoice_no.asc())
            )
        )
        .scalars()
        .all()
    )
    book_invoices = await _load_book_inward_invoices(
        db, company_id, period_start, period_end
    )

    exact_map: dict[tuple[str, str], list[Invoice]] = {}
    fuzzy_map: dict[tuple[str, str], list[Invoice]] = {}
    for inv in book_invoices:
        gstin = (inv.party_gstin_snapshot or "").strip().upper()
        if not gstin:
            continue
        for candidate_no in filter(None, {inv.supplier_invoice_no, inv.invoice_number}):
            ex_k = (gstin, normalize_invoice_no_exact(candidate_no))
            fz_k = (gstin, normalize_invoice_no(candidate_no))
            exact_map.setdefault(ex_k, []).append(inv)
            fuzzy_map.setdefault(fz_k, []).append(inv)

    consumed_book_ids: set[int] = set()
    matched_by_rec_id: dict[int, Invoice] = {}

    for rec in records:
        gstin = rec.supplier_gstin.strip().upper()
        ex_k = (gstin, normalize_invoice_no_exact(rec.invoice_no))
        fz_k = (gstin, normalize_invoice_no(rec.invoice_no))

        matched: Invoice | None = None
        for cand in exact_map.get(ex_k, []):
            if cand.id not in consumed_book_ids:
                matched = cand
                break
        if matched is None:
            for cand in fuzzy_map.get(fz_k, []):
                if cand.id not in consumed_book_ids:
                    matched = cand
                    break

        if matched is not None:
            consumed_book_ids.add(matched.id)
            matched_by_rec_id[rec.id] = matched
            rec.matched_invoice_id = matched.id
            rec.matched_voucher_id = matched.voucher_id
        else:
            rec.matched_invoice_id = None
            rec.matched_voucher_id = None

        portal_tax = quantize_money(
            quantize_money(rec.igst_amount)
            + quantize_money(rec.cgst_amount)
            + quantize_money(rec.sgst_amount)
            + quantize_money(rec.cess_amount)
        )

        if rec.ims_action == ImsAction.R.value:
            rec.recon_status = Gstr2bReconStatus.REJECTED_IMS.value
            rec.variance_amount = (
                quantize_money(portal_tax - quantize_money(matched.tax_total))
                if matched
                else portal_tax
            )
        elif rec.ims_action == ImsAction.P.value:
            rec.recon_status = Gstr2bReconStatus.PENDING_IMS.value
            rec.variance_amount = (
                quantize_money(portal_tax - quantize_money(matched.tax_total))
                if matched
                else portal_tax
            )
        elif matched is not None:
            taxable_diff = abs(
                quantize_money(rec.taxable_value) - quantize_money(matched.taxable_total)
            )
            igst_diff = abs(
                quantize_money(rec.igst_amount) - quantize_money(matched.igst_total)
            )
            cgst_diff = abs(
                quantize_money(rec.cgst_amount) - quantize_money(matched.cgst_total)
            )
            sgst_diff = abs(
                quantize_money(rec.sgst_amount) - quantize_money(matched.sgst_total)
            )
            total_tax_var = quantize_money(
                portal_tax - quantize_money(matched.tax_total)
            )
            if max(taxable_diff, igst_diff, cgst_diff, sgst_diff) <= quantize_money(tolerance):
                rec.recon_status = Gstr2bReconStatus.EXACT_MATCH.value
            else:
                rec.recon_status = Gstr2bReconStatus.VALUE_MISMATCH.value
            rec.variance_amount = total_tax_var
        else:
            rec.recon_status = Gstr2bReconStatus.MISSING_IN_BOOKS.value
            rec.variance_amount = portal_tax

    await db.flush()
    unmatched_book = [inv for inv in book_invoices if inv.id not in consumed_book_ids]
    return records, matched_by_rec_id, unmatched_book


def _serialize_recon_response(
    company_id: int,
    period: str,
    tolerance: Decimal,
    records: list[Gstr2bRecord],
    matched_by_rec_id: dict[int, Invoice],
    unmatched_book: list[Invoice],
) -> Gstr2bReconResponse:
    exact_cnt = 0
    mismatch_cnt = 0
    missing_books_cnt = 0
    rejected_cnt = 0
    pending_cnt = 0
    exact_tax = ZERO
    mismatch_var = ZERO
    missing_books_tax = ZERO
    eligible_itc_total = ZERO

    read_records: list[Gstr2bRecordRead] = []
    for rec in records:
        matched = matched_by_rec_id.get(rec.id)
        portal_tax = quantize_money(
            quantize_money(rec.igst_amount)
            + quantize_money(rec.cgst_amount)
            + quantize_money(rec.sgst_amount)
            + quantize_money(rec.cess_amount)
        )
        status_val = Gstr2bReconStatus(rec.recon_status)
        if status_val == Gstr2bReconStatus.EXACT_MATCH:
            exact_cnt += 1
            exact_tax = quantize_money(exact_tax + portal_tax)
        elif status_val == Gstr2bReconStatus.VALUE_MISMATCH:
            mismatch_cnt += 1
            mismatch_var = quantize_money(mismatch_var + abs(quantize_money(rec.variance_amount)))
        elif status_val == Gstr2bReconStatus.MISSING_IN_BOOKS:
            missing_books_cnt += 1
            missing_books_tax = quantize_money(missing_books_tax + portal_tax)
        elif status_val == Gstr2bReconStatus.REJECTED_IMS:
            rejected_cnt += 1
        elif status_val == Gstr2bReconStatus.PENDING_IMS:
            pending_cnt += 1

        if (
            not rec.is_reverse_charge
            and rec.itc_availability == "Y"
            and rec.ims_action in (ImsAction.A.value, ImsAction.NAT.value)
            and status_val in (Gstr2bReconStatus.EXACT_MATCH, Gstr2bReconStatus.VALUE_MISMATCH)
            and matched is not None
        ):
            sign = Decimal("-1") if rec.doc_category in ("CDNR", "CDNRA") else Decimal("1")
            eff_ig = min(quantize_money(rec.igst_amount), quantize_money(matched.igst_total))
            eff_cg = min(quantize_money(rec.cgst_amount), quantize_money(matched.cgst_total))
            eff_sg = min(quantize_money(rec.sgst_amount), quantize_money(matched.sgst_total))
            eff_cs = min(quantize_money(rec.cess_amount), quantize_money(matched.cess_total))
            eligible_itc_total = quantize_money(
                eligible_itc_total + (eff_ig + eff_cg + eff_sg + eff_cs) * sign
            )

        read_records.append(
            Gstr2bRecordRead(
                id=rec.id,
                company_id=rec.company_id,
                return_period=rec.return_period,
                doc_category=Gstr2bDocCategory(rec.doc_category),
                supplier_gstin=rec.supplier_gstin,
                supplier_name=rec.supplier_name,
                supplier_filing_date=rec.supplier_filing_date,
                invoice_no=rec.invoice_no,
                invoice_date=rec.invoice_date,
                invoice_type=rec.invoice_type,
                place_of_supply=rec.place_of_supply,
                is_reverse_charge=rec.is_reverse_charge,
                taxable_value=quantize_money(rec.taxable_value),
                igst_amount=quantize_money(rec.igst_amount),
                cgst_amount=quantize_money(rec.cgst_amount),
                sgst_amount=quantize_money(rec.sgst_amount),
                cess_amount=quantize_money(rec.cess_amount),
                invoice_value=quantize_money(rec.invoice_value),
                itc_availability=rec.itc_availability,
                itc_reason=rec.itc_reason,
                ims_action=ImsAction(rec.ims_action),
                ims_pending_periods=rec.ims_pending_periods,
                source_type=rec.source_type,
                irn=rec.irn,
                matched_voucher_id=rec.matched_voucher_id,
                matched_invoice_id=rec.matched_invoice_id,
                recon_status=status_val,
                variance_amount=quantize_money(rec.variance_amount),
                book_invoice_number=matched.invoice_number if matched else None,
                book_taxable_value=quantize_money(matched.taxable_total) if matched else ZERO,
                book_igst=quantize_money(matched.igst_total) if matched else ZERO,
                book_cgst=quantize_money(matched.cgst_total) if matched else ZERO,
                book_sgst=quantize_money(matched.sgst_total) if matched else ZERO,
                book_cess=quantize_money(matched.cess_total) if matched else ZERO,
                book_total_tax=quantize_money(matched.tax_total) if matched else ZERO,
                draft_purchase_payload=(
                    _build_draft_purchase_payload(rec)
                    if status_val == Gstr2bReconStatus.MISSING_IN_BOOKS
                    else None
                ),
            )
        )

    missing_2b_items: list[Gstr2bMissingIn2bItem] = []
    missing_2b_tax = ZERO
    for inv in unmatched_book:
        tax_tot = quantize_money(inv.tax_total)
        missing_2b_tax = quantize_money(missing_2b_tax + tax_tot)
        missing_2b_items.append(
            Gstr2bMissingIn2bItem(
                invoice_id=inv.id,
                invoice_number=inv.invoice_number,
                supplier_invoice_no=inv.supplier_invoice_no,
                invoice_date=inv.invoice_date,
                invoice_type=InvoiceType(inv.invoice_type),
                party_ledger_id=inv.party_ledger_id,
                supplier_gstin=inv.party_gstin_snapshot,
                supplier_name=inv.party_name_snapshot,
                place_of_supply=inv.place_of_supply,
                is_rcm=inv.is_rcm,
                taxable_total=quantize_money(inv.taxable_total),
                igst_total=quantize_money(inv.igst_total),
                cgst_total=quantize_money(inv.cgst_total),
                sgst_total=quantize_money(inv.sgst_total),
                cess_total=quantize_money(inv.cess_total),
                tax_total=tax_tot,
                grand_total=quantize_money(inv.grand_total),
            )
        )

    summary = Gstr2bReconSummaryCounts(
        exact_match=exact_cnt,
        value_mismatch=mismatch_cnt,
        missing_in_books=missing_books_cnt,
        missing_in_2b=len(missing_2b_items),
        rejected_ims=rejected_cnt,
        pending_ims=pending_cnt,
        exact_match_tax=exact_tax,
        value_mismatch_variance=mismatch_var,
        missing_in_books_tax=missing_books_tax,
        missing_in_2b_tax=missing_2b_tax,
        eligible_itc_total=max(ZERO, eligible_itc_total),
    )

    return Gstr2bReconResponse(
        company_id=company_id,
        return_period=period,
        tolerance=quantize_money(tolerance),
        summary=summary,
        records=read_records,
        missing_in_2b=missing_2b_items,
    )


async def import_gstr2b_json(
    db: AsyncSession,
    company_id: int | None,
    period: str,
    raw_bytes: bytes,
    *,
    tolerance: Decimal = Decimal("1.0000"),
) -> Gstr2bImportResponse:
    period_start, _period_end = parse_return_period(period)
    extracted = _parse_gstr2b_docdata(raw_bytes, period_start)

    await begin_write_transaction(db)
    try:
        company = await _get_company(db, company_id)
        await _acquire_company_write_lock(db, company.id)

        existing_rows = list(
            (
                await db.execute(
                    select(Gstr2bRecord).where(
                        Gstr2bRecord.company_id == company.id,
                        Gstr2bRecord.return_period == period,
                    )
                )
            )
            .scalars()
            .all()
        )
        by_key: dict[tuple[str, str, str], Gstr2bRecord] = {
            (r.doc_category, r.supplier_gstin, r.invoice_no): r for r in existing_rows
        }

        imported_cnt = 0
        updated_cnt = 0
        for row_data in extracted:
            key = (
                row_data["doc_category"],
                row_data["supplier_gstin"],
                row_data["invoice_no"],
            )
            existing = by_key.get(key)
            if existing is not None:
                for field, value in row_data.items():
                    setattr(existing, field, value)
                updated_cnt += 1
            else:
                rec = Gstr2bRecord(
                    company_id=company.id,
                    return_period=period,
                    ims_action=ImsAction.NAT.value,
                    ims_pending_periods=0,
                    recon_status=Gstr2bReconStatus.MISSING_IN_BOOKS.value,
                    variance_amount=ZERO,
                    **row_data,
                )
                db.add(rec)
                by_key[key] = rec
                imported_cnt += 1

        await db.flush()
        records, matched_by_id, unmatched = await _run_reconciliation(
            db, company.id, period, tolerance=tolerance
        )
        recon = _serialize_recon_response(
            company.id, period, tolerance, records, matched_by_id, unmatched
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    return Gstr2bImportResponse(
        imported_count=imported_cnt,
        updated_count=updated_cnt,
        reconciliation=recon,
    )


async def reconcile_gstr2b_period(
    db: AsyncSession,
    company_id: int | None,
    period: str,
    *,
    tolerance: Decimal = Decimal("1.0000"),
) -> Gstr2bReconResponse:
    parse_return_period(period)
    await begin_write_transaction(db)
    try:
        company = await _get_company(db, company_id)
        records, matched_by_id, unmatched = await _run_reconciliation(
            db, company.id, period, tolerance=tolerance
        )
        recon = _serialize_recon_response(
            company.id, period, tolerance, records, matched_by_id, unmatched
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return recon


async def get_gstr2b_reconciliation(
    db: AsyncSession,
    company_id: int | None,
    period: str,
    *,
    tolerance: Decimal = Decimal("1.0000"),
) -> Gstr2bReconResponse:
    return await reconcile_gstr2b_period(db, company_id, period, tolerance=tolerance)


async def update_ims_action(
    db: AsyncSession,
    company_id: int | None,
    record_id: int,
    payload: ImsActionUpdateRequest,
    *,
    tolerance: Decimal = Decimal("1.0000"),
) -> Gstr2bRecordRead:
    await begin_write_transaction(db)
    try:
        company = await _get_company(db, company_id)
        await _acquire_company_write_lock(db, company.id)

        rec = (
            await db.execute(
                select(Gstr2bRecord).where(
                    Gstr2bRecord.id == record_id,
                    Gstr2bRecord.company_id == company.id,
                )
            )
        ).scalar_one_or_none()
        if rec is None:
            raise ResourceNotFoundError(f"Gstr2bRecord id={record_id} not found.")

        new_action = payload.ims_action.value
        if new_action == ImsAction.P.value:
            if rec.is_reverse_charge:
                raise AccountingError(
                    "Reverse Charge (RCM) supplies bypass IMS and cannot be marked Pending.",
                    status_code=422,
                    error_code="IMS_RCM_PENDING_FORBIDDEN",
                )
            if rec.doc_category in (
                Gstr2bDocCategory.CDNR.value,
                Gstr2bDocCategory.CDNRA.value,
            ) and rec.ims_pending_periods >= 1:
                raise AccountingError(
                    "Inward Credit Notes can be kept Pending for a maximum of 1 tax period.",
                    status_code=422,
                    error_code="IMS_CDNR_PENDING_CAP_EXCEEDED",
                )
            if rec.ims_action != ImsAction.P.value:
                rec.ims_pending_periods += 1

        rec.ims_action = new_action
        period = rec.return_period
        await db.flush()

        records, matched_by_id, unmatched = await _run_reconciliation(
            db, company.id, period, tolerance=tolerance
        )
        recon = _serialize_recon_response(
            company.id, period, tolerance, records, matched_by_id, unmatched
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    for item in recon.records:
        if item.id == record_id:
            return item
    raise ResourceNotFoundError(f"Gstr2bRecord id={record_id} not found.")


async def export_gstr2b_mismatch_csv(
    db: AsyncSession,
    company_id: int | None,
    period: str,
    *,
    tolerance: Decimal = Decimal("1.0000"),
) -> str:
    recon = await reconcile_gstr2b_period(db, company_id, period, tolerance=tolerance)
    buf = io.StringIO()
    writer = csv.writer(buf)
    headers = [
        "Recon Status",
        "Doc Category",
        "Supplier GSTIN",
        "Supplier Name",
        "Invoice No",
        "Invoice Date",
        "IMS Action",
        "Portal Taxable",
        "Book Taxable",
        "Portal IGST",
        "Book IGST",
        "Portal CGST",
        "Book CGST",
        "Portal SGST",
        "Book SGST",
        "Tax Variance",
    ]
    writer.writerow([sanitize_csv_cell(h) for h in headers])

    for rec in recon.records:
        if rec.recon_status == Gstr2bReconStatus.EXACT_MATCH:
            continue
        row = [
            sanitize_csv_cell(rec.recon_status.value),
            sanitize_csv_cell(rec.doc_category.value),
            sanitize_csv_cell(rec.supplier_gstin),
            sanitize_csv_cell(rec.supplier_name),
            sanitize_csv_cell(rec.invoice_no),
            sanitize_csv_cell(rec.invoice_date.isoformat()),
            sanitize_csv_cell(rec.ims_action.value),
            sanitize_csv_cell(str(rec.taxable_value), is_numeric=True),
            sanitize_csv_cell(str(rec.book_taxable_value), is_numeric=True),
            sanitize_csv_cell(str(rec.igst_amount), is_numeric=True),
            sanitize_csv_cell(str(rec.book_igst), is_numeric=True),
            sanitize_csv_cell(str(rec.cgst_amount), is_numeric=True),
            sanitize_csv_cell(str(rec.book_cgst), is_numeric=True),
            sanitize_csv_cell(str(rec.sgst_amount), is_numeric=True),
            sanitize_csv_cell(str(rec.book_sgst), is_numeric=True),
            sanitize_csv_cell(str(rec.variance_amount), is_numeric=True),
        ]
        writer.writerow(row)

    for bk in recon.missing_in_2b:
        row = [
            sanitize_csv_cell(bk.recon_status.value),
            sanitize_csv_cell(bk.invoice_type.value),
            sanitize_csv_cell(bk.supplier_gstin or ""),
            sanitize_csv_cell(bk.supplier_name),
            sanitize_csv_cell(bk.supplier_invoice_no or bk.invoice_number),
            sanitize_csv_cell(bk.invoice_date.isoformat()),
            sanitize_csv_cell("N/A"),
            sanitize_csv_cell("0.0000", is_numeric=True),
            sanitize_csv_cell(str(bk.taxable_total), is_numeric=True),
            sanitize_csv_cell("0.0000", is_numeric=True),
            sanitize_csv_cell(str(bk.igst_total), is_numeric=True),
            sanitize_csv_cell("0.0000", is_numeric=True),
            sanitize_csv_cell(str(bk.cgst_total), is_numeric=True),
            sanitize_csv_cell("0.0000", is_numeric=True),
            sanitize_csv_cell(str(bk.sgst_total), is_numeric=True),
            sanitize_csv_cell(str(-quantize_money(bk.tax_total)), is_numeric=True),
        ]
        writer.writerow(row)

    return buf.getvalue()
