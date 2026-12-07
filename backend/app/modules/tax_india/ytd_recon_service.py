from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import begin_write_transaction
from app.core.money import ZERO, quantize_money
from app.core.tenancy import bind_postgres_rls_company
from app.models.audit import AuditActionType, AuditEntityType
from app.models.auth import CompanyMembership
from app.models.company import Company, FiscalYear
from app.models.gst_recon import (
    GstFilingStatus,
    GstPortalSnapshot,
    GstPortalSnapshotType,
    Gstr2aRecord,
)
from app.models.invoicing import Invoice, InvoiceStatus, InvoiceType
from app.models.ledger import AccountGroup, Ledger, Voucher, VoucherStatus, VoucherType
from app.models.tax_compliance import Gstr2bReconStatus, Gstr2bRecord, ImsAction, TdsDeduction
from app.modules.audit.service import record_audit_event
from app.modules.ledger import service as ledger_service
from app.modules.ledger.exceptions import AccountingError, ResourceNotFoundError
from app.modules.ledger.service import _acquire_company_write_lock, _get_company
from app.modules.tax_india.schemas import (
    CaCompanyComplianceRow,
    CaComplianceBoardResponse,
    CaCompliancePillarRead,
    CaComplianceSummaryCounts,
    GstPortalSnapshotRead,
    Gstr2aImportResponse,
    LateFiler2aItem,
    PortalLedgerMirrorHead,
    PortalLedgerMirrorRead,
    PortalSnapshotUpsertRequest,
    TimeBarAlertRead,
    YtdGstReconResponse,
    YtdReconMonthRow,
    YtdReconTotalsRow,
)
from app.modules.tax_india.validators import normalize_gst_invoice_no, parse_return_period

MAX_GST_JSON_BYTES = 5 * 1024 * 1024  # 5 MB strict statutory payload limit

_MONTH_ABBR = (
    "",
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)


def _dec(val: Any) -> Decimal:
    if val is None or val == "":
        return ZERO
    if isinstance(val, Decimal):
        return quantize_money(val)
    if isinstance(val, bool):
        return ZERO
    return quantize_money(Decimal(str(val)))


def _parse_date_opt(raw: Any) -> date | None:
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip()
    for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _month_iter_for_fy(fy: FiscalYear) -> list[tuple[str, str, date, date]]:
    """Generates exact ordered list of 12 (MMYYYY, 'Apr 2026', start_date, end_date) for an FY."""
    result: list[tuple[str, str, date, date]] = []
    cur_y = fy.start_date.year
    cur_m = fy.start_date.month
    while True:
        last_day = calendar.monthrange(cur_y, cur_m)[1]
        m_start = date(cur_y, cur_m, 1)
        m_end = date(cur_y, cur_m, last_day)
        if m_start > fy.end_date:
            break
        mmyyyy = f"{cur_m:02d}{cur_y}"
        label = f"{_MONTH_ABBR[cur_m]} {cur_y}"
        result.append((mmyyyy, label, m_start, m_end))
        if cur_m == 12:
            cur_y += 1
            cur_m = 1
        else:
            cur_m += 1
        if len(result) >= 24:
            break
    return result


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


def _extract_gstr1_totals_from_json(gstn: dict[str, Any]) -> dict[str, Decimal]:
    tx = ig = cg = sg = cs = ZERO

    def _sum_items(items: list[Any], sign: Decimal = Decimal("1")) -> None:
        nonlocal tx, ig, cg, sg, cs
        for itm in items:
            if not isinstance(itm, dict):
                continue
            det = itm.get("itm_det", itm)
            if not isinstance(det, dict):
                continue
            tx = quantize_money(tx + _dec(det.get("txval")) * sign)
            ig = quantize_money(ig + _dec(det.get("iamt", det.get("igst"))) * sign)
            cg = quantize_money(cg + _dec(det.get("camt", det.get("cgst"))) * sign)
            sg = quantize_money(sg + _dec(det.get("samt", det.get("sgst"))) * sign)
            cs = quantize_money(cs + _dec(det.get("csamt", det.get("cess"))) * sign)

    for sup in gstn.get("b2b") or []:
        if isinstance(sup, dict):
            for inv in sup.get("inv") or []:
                if isinstance(inv, dict):
                    _sum_items(inv.get("itms") or [])

    for pos_blk in gstn.get("b2cl") or []:
        if isinstance(pos_blk, dict):
            for inv in pos_blk.get("inv") or []:
                if isinstance(inv, dict):
                    _sum_items(inv.get("itms") or [])

    b2cs_rows = gstn.get("b2cs") or []
    if isinstance(b2cs_rows, list):
        _sum_items(b2cs_rows)

    for exp_blk in gstn.get("exp") or []:
        if isinstance(exp_blk, dict):
            for inv in exp_blk.get("inv") or []:
                if isinstance(inv, dict):
                    _sum_items(inv.get("itms") or [])

    for sup in gstn.get("cdnr") or []:
        if isinstance(sup, dict):
            for nt in sup.get("nt") or []:
                if isinstance(nt, dict):
                    ntty = str(nt.get("ntty", "C")).strip().upper()
                    sign = Decimal("-1") if ntty == "C" else Decimal("1")
                    _sum_items(nt.get("itms") or [], sign)

    for nt in gstn.get("cdnur") or []:
        if isinstance(nt, dict):
            ntty = str(nt.get("ntty", "C")).strip().upper()
            sign = Decimal("-1") if ntty == "C" else Decimal("1")
            _sum_items(nt.get("itms") or [], sign)

    return {
        "outward_taxable": tx,
        "outward_igst": ig,
        "outward_cgst": cg,
        "outward_sgst": sg,
        "outward_cess": cs,
    }


def _extract_gstr3b_totals_from_json(gstn: dict[str, Any]) -> dict[str, Decimal]:
    root = gstn.get("data", gstn) if isinstance(gstn.get("data"), dict) else gstn
    sup = root.get("sup_details") or {}
    out_tx = out_ig = out_cg = out_sg = out_cs = ZERO
    if isinstance(sup, dict):
        for sec_key in ("osup_det", "osup_zero", "osup_nil_exmp", "isup_rev"):
            sec = sup.get(sec_key)
            if isinstance(sec, dict):
                out_tx = quantize_money(out_tx + _dec(sec.get("txval")))
                out_ig = quantize_money(out_ig + _dec(sec.get("iamt")))
                out_cg = quantize_money(out_cg + _dec(sec.get("camt")))
                out_sg = quantize_money(out_sg + _dec(sec.get("samt")))
                out_cs = quantize_money(out_cs + _dec(sec.get("csamt")))

    itc_elg = root.get("itc_elg") or {}
    itc_ig = itc_cg = itc_sg = itc_cs = ZERO
    if isinstance(itc_elg, dict):
        itc_net = itc_elg.get("itc_net")
        if isinstance(itc_net, dict):
            itc_ig = _dec(itc_net.get("iamt"))
            itc_cg = _dec(itc_net.get("camt"))
            itc_sg = _dec(itc_net.get("samt"))
            itc_cs = _dec(itc_net.get("csamt"))
        else:
            for item in itc_elg.get("itc_avl") or []:
                if isinstance(item, dict):
                    itc_ig = quantize_money(itc_ig + _dec(item.get("iamt")))
                    itc_cg = quantize_money(itc_cg + _dec(item.get("camt")))
                    itc_sg = quantize_money(itc_sg + _dec(item.get("samt")))
                    itc_cs = quantize_money(itc_cs + _dec(item.get("csamt")))
            for item in itc_elg.get("itc_rev") or []:
                if isinstance(item, dict):
                    itc_ig = quantize_money(itc_ig - _dec(item.get("iamt")))
                    itc_cg = quantize_money(itc_cg - _dec(item.get("camt")))
                    itc_sg = quantize_money(itc_sg - _dec(item.get("samt")))
                    itc_cs = quantize_money(itc_cs - _dec(item.get("csamt")))

    return {
        "outward_taxable": out_tx,
        "outward_igst": out_ig,
        "outward_cgst": out_cg,
        "outward_sgst": out_sg,
        "outward_cess": out_cs,
        "itc_igst": max(ZERO, itc_ig),
        "itc_cgst": max(ZERO, itc_cg),
        "itc_sgst": max(ZERO, itc_sg),
        "itc_cess": max(ZERO, itc_cs),
    }


def _extract_portal_ledger_from_json(gstn: dict[str, Any]) -> dict[str, Decimal]:
    root = gstn.get("data", gstn) if isinstance(gstn.get("data"), dict) else gstn

    def _pick_bal(direct_key: str, nested_key: str) -> Decimal:
        if direct_key in root and root[direct_key] is not None:
            return _dec(root[direct_key])
        nested = root.get(nested_key)
        if isinstance(nested, dict):
            return _dec(nested.get("tot_rng_bal"))
        return ZERO

    return {
        "cash_ledger_balance": _pick_bal("cash_ledger_balance", "cash_bal"),
        "credit_ledger_balance": _pick_bal("credit_ledger_balance", "itc_bal"),
        "liability_ledger_balance": _pick_bal("liability_ledger_balance", "liab_bal"),
    }


def _snapshot_audit_dict(snap: GstPortalSnapshot) -> dict[str, Any]:
    return {
        "period_mmyyyy": snap.period_mmyyyy,
        "snapshot_type": snap.snapshot_type,
        "filing_status": snap.filing_status,
        "filing_date": snap.filing_date.isoformat() if snap.filing_date else None,
        "arn": snap.arn,
        "outward_taxable": quantize_money(snap.outward_taxable),
        "outward_igst": quantize_money(snap.outward_igst),
        "outward_cgst": quantize_money(snap.outward_cgst),
        "outward_sgst": quantize_money(snap.outward_sgst),
        "outward_cess": quantize_money(snap.outward_cess),
        "itc_igst": quantize_money(snap.itc_igst),
        "itc_cgst": quantize_money(snap.itc_cgst),
        "itc_sgst": quantize_money(snap.itc_sgst),
        "itc_cess": quantize_money(snap.itc_cess),
        "cash_ledger_balance": quantize_money(snap.cash_ledger_balance),
        "credit_ledger_balance": quantize_money(snap.credit_ledger_balance),
        "liability_ledger_balance": quantize_money(snap.liability_ledger_balance),
    }


async def upsert_portal_snapshot(
    db: AsyncSession,
    company_id: int | None,
    period: str,
    payload: PortalSnapshotUpsertRequest,
) -> GstPortalSnapshotRead:
    period_clean = (period or "").strip()
    period_start, _period_end = parse_return_period(period_clean)

    await begin_write_transaction(db)
    try:
        company = await _get_company(db, company_id)
        await _acquire_company_write_lock(db, company.id)

        fy = (
            await db.execute(
                select(FiscalYear).where(
                    FiscalYear.company_id == company.id,
                    FiscalYear.start_date <= period_start,
                    FiscalYear.end_date >= period_start,
                )
            )
        ).scalar_one_or_none()
        if fy is None:
            raise AccountingError(
                f"No fiscal year configured for company covering period {period_clean}.",
                status_code=422,
                error_code="FISCAL_YEAR_NOT_FOUND",
            )

        fields: dict[str, Any] = {
            "outward_taxable": quantize_money(payload.outward_taxable),
            "outward_igst": quantize_money(payload.outward_igst),
            "outward_cgst": quantize_money(payload.outward_cgst),
            "outward_sgst": quantize_money(payload.outward_sgst),
            "outward_cess": quantize_money(payload.outward_cess),
            "itc_igst": quantize_money(payload.itc_igst),
            "itc_cgst": quantize_money(payload.itc_cgst),
            "itc_sgst": quantize_money(payload.itc_sgst),
            "itc_cess": quantize_money(payload.itc_cess),
            "cash_ledger_balance": quantize_money(payload.cash_ledger_balance),
            "credit_ledger_balance": quantize_money(payload.credit_ledger_balance),
            "liability_ledger_balance": quantize_money(payload.liability_ledger_balance),
        }

        raw_json_str: str | None = None
        if payload.gstn_json is not None:
            raw_json_str = json.dumps(payload.gstn_json)
            if payload.snapshot_type == GstPortalSnapshotType.GSTR1_FILED:
                fields.update(_extract_gstr1_totals_from_json(payload.gstn_json))
            elif payload.snapshot_type == GstPortalSnapshotType.GSTR3B_FILED:
                fields.update(_extract_gstr3b_totals_from_json(payload.gstn_json))
            elif payload.snapshot_type == GstPortalSnapshotType.PORTAL_LEDGER:
                fields.update(_extract_portal_ledger_from_json(payload.gstn_json))

        resolved_status = payload.filing_status
        if resolved_status is None:
            resolved_status = (
                GstFilingStatus.FILED
                if payload.gstn_json is not None
                else GstFilingStatus.PENDING
            )

        existing = (
            await db.execute(
                select(GstPortalSnapshot).where(
                    GstPortalSnapshot.company_id == company.id,
                    GstPortalSnapshot.period_mmyyyy == period_clean,
                    GstPortalSnapshot.snapshot_type == payload.snapshot_type.value,
                )
            )
        ).scalar_one_or_none()

        arn_clean = payload.arn.strip()[:32] if payload.arn and payload.arn.strip() else None

        if existing is not None:
            before_snap = _snapshot_audit_dict(existing)
            existing.fiscal_year_id = fy.id
            existing.filing_status = resolved_status.value
            existing.filing_date = payload.filing_date
            existing.arn = arn_clean
            for k, v in fields.items():
                setattr(existing, k, v)
            if raw_json_str is not None:
                existing.raw_json = raw_json_str
            await db.flush()
            snap = existing
            action_type = AuditActionType.UPDATE.value
        else:
            before_snap = None
            snap = GstPortalSnapshot(
                company_id=company.id,
                fiscal_year_id=fy.id,
                period_mmyyyy=period_clean,
                snapshot_type=payload.snapshot_type.value,
                filing_status=resolved_status.value,
                filing_date=payload.filing_date,
                arn=arn_clean,
                raw_json=raw_json_str,
                **fields,
            )
            db.add(snap)
            await db.flush()
            action_type = AuditActionType.CREATE.value

        await record_audit_event(
            db,
            company_id=company.id,
            entity_type=AuditEntityType.GST_PORTAL_SNAPSHOT.value,
            entity_id=snap.id,
            entity_ref=f"{snap.snapshot_type}-{period_clean}",
            action_type=action_type,
            before_snapshot=before_snap,
            after_snapshot=_snapshot_audit_dict(snap),
            effective_date=payload.filing_date or period_start,
            edit_reason=f"Portal snapshot {snap.snapshot_type} for {period_clean}",
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    await db.refresh(snap)
    return GstPortalSnapshotRead.model_validate(snap)


def _parse_gstr2a_payload(raw_bytes: bytes, default_date: date) -> list[dict[str, Any]]:
    if len(raw_bytes) > MAX_GST_JSON_BYTES:
        raise AccountingError(
            "GSTR-2A JSON exceeds maximum 5 MB file size limit.",
            status_code=413,
            error_code="PAYLOAD_TOO_LARGE",
        )
    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except Exception as exc:
        raise AccountingError(
            f"Invalid GSTR-2A JSON file: {exc}",
            status_code=422,
            error_code="INVALID_GSTR2A_JSON",
        ) from exc

    if not isinstance(parsed, dict):
        raise AccountingError(
            "GSTR-2A JSON root must be a JSON object.",
            status_code=422,
            error_code="INVALID_GSTR2A_JSON",
        )

    root = parsed.get("data", parsed) if isinstance(parsed.get("data"), dict) else parsed
    extracted: list[dict[str, Any]] = []

    for section_key in ("b2b", "b2ba"):
        suppliers = root.get(section_key) or []
        if not isinstance(suppliers, list):
            continue
        for sup in suppliers:
            if not isinstance(sup, dict):
                continue
            ctin = str(sup.get("ctin", "")).strip().upper()[:15]
            trdnm = str(sup.get("trdnm") or sup.get("cname") or "").strip()[:160] or None
            cfs_raw = str(sup.get("cfs") or sup.get("cfs3b") or "Y").strip().upper()[:1]
            cfs = cfs_raw if cfs_raw in ("Y", "N") else "Y"
            sup_fldtr1 = _parse_date_opt(sup.get("fldtr1") or sup.get("supfildt"))

            for inv in sup.get("inv") or []:
                if not isinstance(inv, dict):
                    continue
                inum = str(inv.get("inum") or "").strip()[:64]
                if not ctin or not inum:
                    continue
                norm_no = normalize_gst_invoice_no(inum)[:64]
                inv_date = _parse_date_opt(inv.get("idt") or inv.get("dt")) or default_date
                inv_fldtr1 = _parse_date_opt(inv.get("fldtr1")) or sup_fldtr1

                tx = ig = cg = sg = cs = ZERO
                items = inv.get("itms") or inv.get("items") or []
                if isinstance(items, list) and items:
                    for itm in items:
                        if not isinstance(itm, dict):
                            continue
                        det = itm.get("itm_det", itm)
                        if not isinstance(det, dict):
                            continue
                        tx = quantize_money(tx + _dec(det.get("txval")))
                        ig = quantize_money(ig + _dec(det.get("iamt", det.get("igst"))))
                        cg = quantize_money(cg + _dec(det.get("camt", det.get("cgst"))))
                        sg = quantize_money(sg + _dec(det.get("samt", det.get("sgst"))))
                        cs = quantize_money(cs + _dec(det.get("csamt", det.get("cess"))))
                else:
                    tx = _dec(inv.get("txval"))
                    ig = _dec(inv.get("iamt", inv.get("igst")))
                    cg = _dec(inv.get("camt", inv.get("cgst")))
                    sg = _dec(inv.get("samt", inv.get("sgst")))
                    cs = _dec(inv.get("csamt", inv.get("cess")))

                extracted.append(
                    {
                        "supplier_gstin": ctin,
                        "supplier_name": trdnm,
                        "invoice_number": inum,
                        "normalized_invoice_no": norm_no,
                        "invoice_date": inv_date,
                        "taxable_value": tx,
                        "igst_amount": ig,
                        "cgst_amount": cg,
                        "sgst_amount": sg,
                        "cess_amount": cs,
                        "counterparty_filing_status": cfs,
                        "gstr1_filing_date": inv_fldtr1,
                    }
                )

    return extracted


async def import_gstr2a_json(
    db: AsyncSession,
    company_id: int | None,
    period: str,
    raw_bytes: bytes,
) -> Gstr2aImportResponse:
    period_clean = (period or "").strip()
    period_start, _period_end = parse_return_period(period_clean)
    extracted = _parse_gstr2a_payload(raw_bytes, period_start)

    await begin_write_transaction(db)
    try:
        company = await _get_company(db, company_id)
        await _acquire_company_write_lock(db, company.id)

        existing_rows = list(
            (
                await db.execute(
                    select(Gstr2aRecord).where(
                        Gstr2aRecord.company_id == company.id,
                        Gstr2aRecord.period_mmyyyy == period_clean,
                    )
                )
            )
            .scalars()
            .all()
        )
        by_key: dict[tuple[str, str], Gstr2aRecord] = {
            (r.supplier_gstin.upper(), r.normalized_invoice_no): r
            for r in existing_rows
        }

        imported_cnt = 0
        updated_cnt = 0
        for row_data in extracted:
            key = (row_data["supplier_gstin"], row_data["normalized_invoice_no"])
            existing = by_key.get(key)
            if existing is not None:
                existing.supplier_name = row_data["supplier_name"]
                existing.invoice_number = row_data["invoice_number"]
                existing.invoice_date = row_data["invoice_date"]
                existing.taxable_value = row_data["taxable_value"]
                existing.igst_amount = row_data["igst_amount"]
                existing.cgst_amount = row_data["cgst_amount"]
                existing.sgst_amount = row_data["sgst_amount"]
                existing.cess_amount = row_data["cess_amount"]
                existing.counterparty_filing_status = row_data["counterparty_filing_status"]
                existing.gstr1_filing_date = row_data["gstr1_filing_date"]
                updated_cnt += 1
            else:
                rec = Gstr2aRecord(
                    company_id=company.id,
                    period_mmyyyy=period_clean,
                    **row_data,
                )
                db.add(rec)
                by_key[key] = rec
                imported_cnt += 1

        await db.flush()
        all_rows = list(by_key.values())
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    tot_tx = quantize_money(sum((quantize_money(r.taxable_value) for r in all_rows), ZERO))
    tot_ig = quantize_money(sum((quantize_money(r.igst_amount) for r in all_rows), ZERO))
    tot_cg = quantize_money(sum((quantize_money(r.cgst_amount) for r in all_rows), ZERO))
    tot_sg = quantize_money(sum((quantize_money(r.sgst_amount) for r in all_rows), ZERO))
    tot_cs = quantize_money(sum((quantize_money(r.cess_amount) for r in all_rows), ZERO))
    tot_tax = quantize_money(tot_ig + tot_cg + tot_sg + tot_cs)

    return Gstr2aImportResponse(
        period_mmyyyy=period_clean,
        imported_count=imported_cnt,
        updated_count=updated_cnt,
        total_records=len(all_rows),
        total_taxable=tot_tx,
        total_igst=tot_ig,
        total_cgst=tot_cg,
        total_sgst=tot_sg,
        total_cess=tot_cs,
        total_tax=tot_tax,
    )


async def _resolve_company_fy(
    db: AsyncSession, company_id: int, fiscal_year_id: int | None
) -> FiscalYear:
    if fiscal_year_id is not None:
        fy = (
            await db.execute(
                select(FiscalYear).where(
                    FiscalYear.id == fiscal_year_id,
                    FiscalYear.company_id == company_id,
                )
            )
        ).scalar_one_or_none()
        if fy is None:
            raise ResourceNotFoundError(
                f"FiscalYear id={fiscal_year_id} not found for company."
            )
        return fy

    fys = list(
        (
            await db.execute(
                select(FiscalYear)
                .where(FiscalYear.company_id == company_id)
                .order_by(FiscalYear.start_date.desc())
            )
        )
        .scalars()
        .all()
    )
    if not fys:
        raise ResourceNotFoundError("No fiscal year configured for company.")
    today = date.today()
    for fy in fys:
        if fy.start_date <= today <= fy.end_date:
            return fy
    return fys[0]


async def get_ytd_gst_recon(
    db: AsyncSession,
    company_id: int | None,
    *,
    fiscal_year_id: int | None = None,
) -> YtdGstReconResponse:
    company = await _get_company(db, company_id)
    fy = await _resolve_company_fy(db, company.id, fiscal_year_id)
    month_specs = _month_iter_for_fy(fy)
    fy_periods = [m[0] for m in month_specs]

    # 1. Batched load: POSTED invoices in FY
    invoices = list(
        (
            await db.execute(
                select(Invoice)
                .options(selectinload(Invoice.lines))
                .where(
                    Invoice.company_id == company.id,
                    Invoice.status == InvoiceStatus.POSTED.value,
                    Invoice.invoice_date >= fy.start_date,
                    Invoice.invoice_date <= fy.end_date,
                )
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

    # 2. Batched load: Portal Snapshots
    snaps = list(
        (
            await db.execute(
                select(GstPortalSnapshot).where(
                    GstPortalSnapshot.company_id == company.id,
                    GstPortalSnapshot.period_mmyyyy.in_(fy_periods),
                )
            )
        )
        .scalars()
        .all()
    )
    snaps_by_key: dict[tuple[str, str], GstPortalSnapshot] = {
        (s.period_mmyyyy, s.snapshot_type): s for s in snaps
    }

    # 3. Batched load: GSTR-2B Records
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
    recs_2b_by_period: dict[str, list[Gstr2bRecord]] = defaultdict(list)
    for r2b in recs_2b:
        recs_2b_by_period[r2b.return_period].append(r2b)

    # 4. Batched load: GSTR-2A Records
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
    recs_2a_by_period: dict[str, list[Gstr2aRecord]] = defaultdict(list)
    for r2a in recs_2a:
        recs_2a_by_period[r2a.period_mmyyyy].append(r2a)

    # Bucket invoices by MMYYYY
    invs_by_period: dict[str, list[Invoice]] = defaultdict(list)
    for inv in invoices:
        p = f"{inv.invoice_date.month:02d}{inv.invoice_date.year}"
        invs_by_period[p].append(inv)

    months_out: list[YtdReconMonthRow] = []
    drc_01b_months: list[str] = []
    drc_01c_months: list[str] = []
    late_filers: list[LateFiler2aItem] = []

    tot_books_out_tx = tot_books_out_tax = ZERO
    tot_g1_tx = tot_g1_tax = ZERO
    tot_g3b_out_tx = tot_g3b_out_tax = ZERO
    tot_books_itc = tot_2b_itc = tot_2a_itc = tot_3b_itc = ZERO

    for period_mmyyyy, month_label, _m_start, _m_end in month_specs:
        m_invs = invs_by_period.get(period_mmyyyy, [])
        books_out_tx = ZERO
        books_out_tax = ZERO
        books_itc = ZERO

        for inv in m_invs:
            is_out = _is_outward_invoice(inv, orig_types, party_group_names)
            if is_out and not inv.is_rcm:
                sign = (
                    Decimal("-1")
                    if inv.invoice_type == InvoiceType.CREDIT_NOTE.value
                    else Decimal("1")
                )
                books_out_tx = quantize_money(books_out_tx + quantize_money(inv.taxable_total) * sign)
                inv_tax = quantize_money(
                    quantize_money(inv.igst_total)
                    + quantize_money(inv.cgst_total)
                    + quantize_money(inv.sgst_total)
                    + quantize_money(inv.cess_total)
                )
                books_out_tax = quantize_money(books_out_tax + inv_tax * sign)
            elif inv.invoice_type == InvoiceType.PURCHASE.value:
                if inv.is_itc_eligible:
                    for ln in inv.lines:
                        if ln.is_itc_eligible:
                            ln_tax = (
                                quantize_money(ln.igst_amount)
                                + quantize_money(ln.cgst_amount)
                                + quantize_money(ln.sgst_amount)
                                + quantize_money(ln.cess_amount)
                            )
                            books_itc = quantize_money(books_itc + ln_tax)
            elif inv.invoice_type == InvoiceType.DEBIT_NOTE.value and not is_out:
                if inv.is_itc_eligible:
                    for ln in inv.lines:
                        if ln.is_itc_eligible:
                            ln_tax = (
                                quantize_money(ln.igst_amount)
                                + quantize_money(ln.cgst_amount)
                                + quantize_money(ln.sgst_amount)
                                + quantize_money(ln.cess_amount)
                            )
                            books_itc = quantize_money(books_itc - ln_tax)

        g1_snap = snaps_by_key.get((period_mmyyyy, GstPortalSnapshotType.GSTR1_FILED.value))
        g3b_snap = snaps_by_key.get((period_mmyyyy, GstPortalSnapshotType.GSTR3B_FILED.value))

        g1_tx = quantize_money(g1_snap.outward_taxable) if g1_snap else ZERO
        g1_tax = (
            quantize_money(
                quantize_money(g1_snap.outward_igst)
                + quantize_money(g1_snap.outward_cgst)
                + quantize_money(g1_snap.outward_sgst)
                + quantize_money(g1_snap.outward_cess)
            )
            if g1_snap
            else ZERO
        )
        g1_status = (
            GstFilingStatus(g1_snap.filing_status) if g1_snap else GstFilingStatus.PENDING
        )

        g3b_out_tx = quantize_money(g3b_snap.outward_taxable) if g3b_snap else ZERO
        g3b_out_tax = (
            quantize_money(
                quantize_money(g3b_snap.outward_igst)
                + quantize_money(g3b_snap.outward_cgst)
                + quantize_money(g3b_snap.outward_sgst)
                + quantize_money(g3b_snap.outward_cess)
            )
            if g3b_snap
            else ZERO
        )
        g3b_status = (
            GstFilingStatus(g3b_snap.filing_status) if g3b_snap else GstFilingStatus.PENDING
        )

        diff_books_1 = quantize_money(books_out_tax - g1_tax)
        diff_1_3b = quantize_money(g1_tax - g3b_out_tax)
        drc_01b_risk = (
            g1_snap is not None and g3b_snap is not None and diff_1_3b > ZERO
        )
        if drc_01b_risk:
            drc_01b_months.append(period_mmyyyy)

        m_2b = recs_2b_by_period.get(period_mmyyyy, [])
        g2b_itc = ZERO
        keys_2b: set[tuple[str, str]] = set()
        for r2b in m_2b:
            keys_2b.add(
                (r2b.supplier_gstin.strip().upper(), normalize_gst_invoice_no(r2b.invoice_no))
            )
            if r2b.itc_availability == "Y" and r2b.ims_action != ImsAction.R.value:
                sign = Decimal("-1") if r2b.doc_category in ("CDNR", "CDNRA") else Decimal("1")
                r_tax = (
                    quantize_money(r2b.igst_amount)
                    + quantize_money(r2b.cgst_amount)
                    + quantize_money(r2b.sgst_amount)
                    + quantize_money(r2b.cess_amount)
                )
                g2b_itc = quantize_money(g2b_itc + r_tax * sign)

        m_2a = recs_2a_by_period.get(period_mmyyyy, [])
        g2a_itc = ZERO
        m_late_cnt = 0
        for r2a in m_2a:
            r2a_tax = quantize_money(
                quantize_money(r2a.igst_amount)
                + quantize_money(r2a.cgst_amount)
                + quantize_money(r2a.sgst_amount)
                + quantize_money(r2a.cess_amount)
            )
            g2a_itc = quantize_money(g2a_itc + r2a_tax)
            k2a = (r2a.supplier_gstin.strip().upper(), r2a.normalized_invoice_no)
            if k2a not in keys_2b:
                m_late_cnt += 1
                late_filers.append(
                    LateFiler2aItem(
                        period_mmyyyy=period_mmyyyy,
                        supplier_gstin=r2a.supplier_gstin,
                        supplier_name=r2a.supplier_name,
                        invoice_number=r2a.invoice_number,
                        invoice_date=r2a.invoice_date,
                        taxable_value=quantize_money(r2a.taxable_value),
                        total_itc=r2a_tax,
                        counterparty_filing_status=r2a.counterparty_filing_status,
                        gstr1_filing_date=r2a.gstr1_filing_date,
                        reason=(
                            "Present in GSTR-2A but absent in GSTR-2B "
                            "(likely filed after 11th cutoff — ITC deferred to next period)"
                        ),
                    )
                )

        g3b_itc = (
            quantize_money(
                quantize_money(g3b_snap.itc_igst)
                + quantize_money(g3b_snap.itc_cgst)
                + quantize_money(g3b_snap.itc_sgst)
                + quantize_money(g3b_snap.itc_cess)
            )
            if g3b_snap
            else ZERO
        )
        diff_3b_2b = quantize_money(g3b_itc - g2b_itc)
        diff_books_2b = quantize_money(books_itc - g2b_itc)
        drc_01c_risk = g3b_snap is not None and diff_3b_2b > ZERO
        if drc_01c_risk:
            drc_01c_months.append(period_mmyyyy)

        months_out.append(
            YtdReconMonthRow(
                period_mmyyyy=period_mmyyyy,
                month_label=month_label,
                books_outward_taxable=books_out_tx,
                books_outward_tax=books_out_tax,
                gstr1_taxable=g1_tx,
                gstr1_tax=g1_tax,
                gstr1_status=g1_status,
                gstr3b_outward_taxable=g3b_out_tx,
                gstr3b_outward_tax=g3b_out_tax,
                gstr3b_status=g3b_status,
                diff_books_vs_1_tax=diff_books_1,
                diff_1_vs_3b_tax=diff_1_3b,
                drc_01b_risk=drc_01b_risk,
                books_itc_total=books_itc,
                gstr2b_itc_total=g2b_itc,
                gstr2a_itc_total=g2a_itc,
                gstr3b_itc_total=g3b_itc,
                diff_3b_vs_2b_itc=diff_3b_2b,
                diff_books_vs_2b_itc=diff_books_2b,
                drc_01c_risk=drc_01c_risk,
                late_filer_count=m_late_cnt,
            )
        )

        tot_books_out_tx = quantize_money(tot_books_out_tx + books_out_tx)
        tot_books_out_tax = quantize_money(tot_books_out_tax + books_out_tax)
        tot_g1_tx = quantize_money(tot_g1_tx + g1_tx)
        tot_g1_tax = quantize_money(tot_g1_tax + g1_tax)
        tot_g3b_out_tx = quantize_money(tot_g3b_out_tx + g3b_out_tx)
        tot_g3b_out_tax = quantize_money(tot_g3b_out_tax + g3b_out_tax)
        tot_books_itc = quantize_money(tot_books_itc + books_itc)
        tot_2b_itc = quantize_money(tot_2b_itc + g2b_itc)
        tot_2a_itc = quantize_money(tot_2a_itc + g2a_itc)
        tot_3b_itc = quantize_money(tot_3b_itc + g3b_itc)

    ytd_totals = YtdReconTotalsRow(
        books_outward_taxable=tot_books_out_tx,
        books_outward_tax=tot_books_out_tax,
        gstr1_taxable=tot_g1_tx,
        gstr1_tax=tot_g1_tax,
        gstr3b_outward_taxable=tot_g3b_out_tx,
        gstr3b_outward_tax=tot_g3b_out_tax,
        diff_books_vs_1_tax=quantize_money(tot_books_out_tax - tot_g1_tax),
        diff_1_vs_3b_tax=quantize_money(tot_g1_tax - tot_g3b_out_tax),
        books_itc_total=tot_books_itc,
        gstr2b_itc_total=tot_2b_itc,
        gstr2a_itc_total=tot_2a_itc,
        gstr3b_itc_total=tot_3b_itc,
        diff_3b_vs_2b_itc=quantize_money(tot_3b_itc - tot_2b_itc),
        diff_books_vs_2b_itc=quantize_money(tot_books_itc - tot_2b_itc),
    )

    # Portal Electronic Ledger Mirror
    portal_ledger_snaps = [
        s for s in snaps if s.snapshot_type == GstPortalSnapshotType.PORTAL_LEDGER.value
    ]
    latest_ledger_snap: GstPortalSnapshot | None = None
    if portal_ledger_snaps:
        latest_ledger_snap = max(
            portal_ledger_snaps,
            key=lambda s: (int(s.period_mmyyyy[2:]), int(s.period_mmyyyy[:2])),
        )

    tb = await ledger_service.get_trial_balance(
        db,
        company_id=company.id,
        from_date=fy.start_date,
        to_date=fy.end_date,
        include_zero=True,
    )
    books_cash = ZERO
    books_credit = ZERO
    books_liab = ZERO
    for row in tb.rows:
        lname = row.ledger_name.lower()
        signed = quantize_money(row.closing_debit - row.closing_credit)
        if "electronic cash" in lname or "gst cash" in lname:
            books_cash = quantize_money(books_cash + signed)
        elif any(tok in lname for tok in ("input igst", "input cgst", "input sgst", "input cess")):
            books_credit = quantize_money(books_credit + signed)
        elif any(tok in lname for tok in ("output igst", "output cgst", "output sgst", "output cess")):
            books_liab = quantize_money(books_liab - signed)

    def _build_mirror_head(
        head_label: str, portal_val: Decimal, books_val: Decimal
    ) -> PortalLedgerMirrorHead:
        if latest_ledger_snap is None:
            return PortalLedgerMirrorHead(
                head=head_label,
                portal_balance=ZERO,
                books_gl_balance=books_val,
                variance=quantize_money(ZERO - books_val),
                status="NO_SNAPSHOT",
            )
        var = quantize_money(portal_val - books_val)
        return PortalLedgerMirrorHead(
            head=head_label,
            portal_balance=portal_val,
            books_gl_balance=books_val,
            variance=var,
            status="MATCHED" if var == ZERO else "VARIANCE",
        )

    mirror = PortalLedgerMirrorRead(
        snapshot_period=latest_ledger_snap.period_mmyyyy if latest_ledger_snap else None,
        cash=_build_mirror_head(
            "Electronic Cash Ledger",
            quantize_money(latest_ledger_snap.cash_ledger_balance)
            if latest_ledger_snap
            else ZERO,
            books_cash,
        ),
        credit=_build_mirror_head(
            "Electronic Credit Ledger (ITC)",
            quantize_money(latest_ledger_snap.credit_ledger_balance)
            if latest_ledger_snap
            else ZERO,
            books_credit,
        ),
        liability=_build_mirror_head(
            "Electronic Liability Register",
            quantize_money(latest_ledger_snap.liability_ledger_balance)
            if latest_ledger_snap
            else ZERO,
            books_liab,
        ),
    )

    return YtdGstReconResponse(
        company_id=company.id,
        company_gstin=company.gstin,
        fiscal_year_id=fy.id,
        fiscal_year_label=fy.label,
        months=months_out,
        ytd_totals=ytd_totals,
        drc_01b_risk_months=drc_01b_months,
        drc_01c_risk_months=drc_01c_months,
        late_filing_2a_only=late_filers,
        portal_ledger_mirror=mirror,
    )


def _default_prev_month_mmyyyy(today: date) -> str:
    if today.month == 1:
        return f"12{today.year - 1}"
    return f"{today.month - 1:02d}{today.year}"


def _next_month_ym(period_mmyyyy: str) -> tuple[int, int]:
    m = int(period_mmyyyy[:2])
    y = int(period_mmyyyy[2:])
    if m == 12:
        return y + 1, 1
    return y, m + 1


async def get_ca_compliance_board(
    db: AsyncSession,
    *,
    user_id: int,
    period_mmyyyy: str | None = None,
) -> CaComplianceBoardResponse:
    today = date.today()
    eff_period = (period_mmyyyy or _default_prev_month_mmyyyy(today)).strip()
    period_start, period_end = parse_return_period(eff_period)
    period_month = period_start.month
    next_y, next_m = _next_month_ym(eff_period)

    due_gstr1 = date(next_y, next_m, 11)
    due_ims = date(next_y, next_m, 14)
    due_gstr3b = date(next_y, next_m, 20)
    due_tds = date(next_y, 4, 30) if period_month == 3 else date(next_y, next_m, 7)

    companies = list(
        (
            await db.execute(
                select(Company)
                .join(
                    CompanyMembership,
                    CompanyMembership.company_id == Company.id,
                )
                .where(
                    Company.is_active.is_(True),
                    Company.country_code == "IN",
                    CompanyMembership.user_id == user_id,
                    CompanyMembership.is_active.is_(True),
                )
                .order_by(Company.name.asc())
            )
        )
        .scalars()
        .all()
    )
    if not companies:
        return CaComplianceBoardResponse(
            period_mmyyyy=eff_period,
            as_of_date=today,
            summary_counts=CaComplianceSummaryCounts(
                total_companies=0,
                fully_filed=0,
                overdue_returns=0,
                time_bar_warnings=0,
            ),
            companies=[],
        )

    snap_map: dict[tuple[int, str, str], GstPortalSnapshot] = {}
    recs_2b_by_cid: dict[int, list[Gstr2bRecord]] = defaultdict(list)
    tds_by_cid: dict[int, list[TdsDeduction]] = defaultdict(list)
    setoff_cids: set[int] = set()
    inv_periods_by_cid: dict[int, set[str]] = defaultdict(set)
    outward_period_cids: set[int] = set()

    # Query per authorized company after binding PostgreSQL RLS context
    for comp in companies:
        await bind_postgres_rls_company(db, comp.id)

        comp_snaps = list(
            (
                await db.execute(
                    select(GstPortalSnapshot).where(
                        GstPortalSnapshot.company_id == comp.id,
                        GstPortalSnapshot.snapshot_type.in_(
                            [
                                GstPortalSnapshotType.GSTR1_FILED.value,
                                GstPortalSnapshotType.GSTR3B_FILED.value,
                            ]
                        ),
                    )
                )
            )
            .scalars()
            .all()
        )
        for s in comp_snaps:
            snap_map[(s.company_id, s.period_mmyyyy, s.snapshot_type)] = s

        comp_2b = list(
            (
                await db.execute(
                    select(Gstr2bRecord).where(
                        Gstr2bRecord.company_id == comp.id,
                        Gstr2bRecord.return_period == eff_period,
                    )
                )
            )
            .scalars()
            .all()
        )
        recs_2b_by_cid[comp.id].extend(comp_2b)

        comp_tds = list(
            (
                await db.execute(
                    select(TdsDeduction).where(
                        TdsDeduction.company_id == comp.id,
                        TdsDeduction.is_cancelled.is_(False),
                        TdsDeduction.deduction_date >= period_start,
                        TdsDeduction.deduction_date <= period_end,
                    )
                )
            )
            .scalars()
            .all()
        )
        tds_by_cid[comp.id].extend(comp_tds)

        comp_setoffs = list(
            (
                await db.execute(
                    select(Voucher.company_id).where(
                        Voucher.company_id == comp.id,
                        Voucher.voucher_type == VoucherType.TAX_SETOFF.value,
                        Voucher.reference_no == f"GSTR3B-{eff_period}",
                        Voucher.status == VoucherStatus.POSTED.value,
                    )
                )
            )
            .scalars()
            .all()
        )
        setoff_cids.update(int(cid) for cid in comp_setoffs)

        comp_invs = (
            await db.execute(
                select(
                    Invoice.company_id,
                    Invoice.invoice_date,
                    Invoice.invoice_type,
                ).where(
                    Invoice.company_id == comp.id,
                    Invoice.status == InvoiceStatus.POSTED.value,
                )
            )
        ).all()
        for inv_cid, inv_dt, inv_type in comp_invs:
            p_str = f"{inv_dt.month:02d}{inv_dt.year}"
            inv_periods_by_cid[int(inv_cid)].add(p_str)
            if p_str == eff_period and inv_type in (
                InvoiceType.SALES.value,
                InvoiceType.CREDIT_NOTE.value,
                InvoiceType.DEBIT_NOTE.value,
            ):
                outward_period_cids.add(int(inv_cid))

    rows_out: list[CaCompanyComplianceRow] = []
    fully_filed_cnt = 0
    overdue_returns_cnt = 0
    time_bar_warnings_cnt = 0

    for comp in companies:
        g1_snap = snap_map.get(
            (comp.id, eff_period, GstPortalSnapshotType.GSTR1_FILED.value)
        )
        g3b_snap = snap_map.get(
            (comp.id, eff_period, GstPortalSnapshotType.GSTR3B_FILED.value)
        )

        # 1. GSTR-1
        if g1_snap and g1_snap.filing_status == GstFilingStatus.FILED.value:
            g1_pillar = CaCompliancePillarRead(
                status="FILED",
                due_date=due_gstr1,
                filing_date=g1_snap.filing_date,
                arn_or_ref=g1_snap.arn,
                days_delta=(due_gstr1 - today).days,
            )
        else:
            has_activity = (
                g1_snap is not None
                and g1_snap.filing_status == GstFilingStatus.IN_PROGRESS.value
            ) or (comp.id in outward_period_cids)
            st = (
                "OVERDUE"
                if today > due_gstr1
                else ("IN_PROGRESS" if has_activity else "PENDING")
            )
            g1_pillar = CaCompliancePillarRead(
                status=st,
                due_date=due_gstr1,
                days_delta=(due_gstr1 - today).days,
            )

        # 2. IMS Cutoff
        c_2b = recs_2b_by_cid.get(comp.id, [])
        if (g3b_snap and g3b_snap.filing_status == GstFilingStatus.FILED.value) or (
            len(c_2b) > 0
            and not any(
                r.ims_action == ImsAction.NAT.value
                and r.recon_status == Gstr2bReconStatus.MISSING_IN_BOOKS.value
                for r in c_2b
            )
        ):
            ims_pillar = CaCompliancePillarRead(
                status="FILED",
                due_date=due_ims,
                days_delta=(due_ims - today).days,
                note=f"{len(c_2b)} 2B docs cleared" if c_2b else "Cleared via GSTR-3B",
            )
        else:
            st = (
                "OVERDUE"
                if today > due_ims
                else ("IN_PROGRESS" if len(c_2b) > 0 else "PENDING")
            )
            ims_pillar = CaCompliancePillarRead(
                status=st,
                due_date=due_ims,
                days_delta=(due_ims - today).days,
                note=f"{len(c_2b)} 2B docs" if c_2b else None,
            )

        # 3. GSTR-3B
        if g3b_snap and g3b_snap.filing_status == GstFilingStatus.FILED.value:
            g3b_pillar = CaCompliancePillarRead(
                status="FILED",
                due_date=due_gstr3b,
                filing_date=g3b_snap.filing_date,
                arn_or_ref=g3b_snap.arn,
                days_delta=(due_gstr3b - today).days,
            )
        else:
            has_3b_prog = (
                g3b_snap is not None
                and g3b_snap.filing_status == GstFilingStatus.IN_PROGRESS.value
            ) or (comp.id in setoff_cids)
            st = (
                "OVERDUE"
                if today > due_gstr3b
                else ("IN_PROGRESS" if has_3b_prog else "PENDING")
            )
            g3b_pillar = CaCompliancePillarRead(
                status=st,
                due_date=due_gstr3b,
                days_delta=(due_gstr3b - today).days,
            )

        # 4. TDS ITNS 281
        c_tds = tds_by_cid.get(comp.id, [])
        if len(c_tds) == 0:
            tds_pillar = CaCompliancePillarRead(
                status="FILED",
                due_date=due_tds,
                days_delta=(due_tds - today).days,
                note="Nil TDS",
            )
        else:
            deposited = [d for d in c_tds if d.challan_no and d.challan_no.strip()]
            if len(deposited) == len(c_tds):
                tds_pillar = CaCompliancePillarRead(
                    status="FILED",
                    due_date=due_tds,
                    filing_date=max(
                        (d.challan_date for d in deposited if d.challan_date),
                        default=None,
                    ),
                    arn_or_ref=deposited[0].challan_no,
                    days_delta=(due_tds - today).days,
                )
            elif len(deposited) > 0:
                tds_pillar = CaCompliancePillarRead(
                    status="OVERDUE" if today > due_tds else "IN_PROGRESS",
                    due_date=due_tds,
                    days_delta=(due_tds - today).days,
                    note=f"{len(deposited)}/{len(c_tds)} deposited",
                )
            else:
                tds_pillar = CaCompliancePillarRead(
                    status="OVERDUE" if today > due_tds else "PENDING",
                    due_date=due_tds,
                    days_delta=(due_tds - today).days,
                    note=f"{len(c_tds)} pending",
                )

        # 5. 3-Year Statutory Filing Time-Bar Detector (Finance Act 2023)
        periods_to_check = set(inv_periods_by_cid.get(comp.id, set())) | {eff_period}
        alerts: list[TimeBarAlertRead] = []
        for p_str in sorted(periods_to_check, key=lambda s: (int(s[2:]), int(s[:2]))):
            ny, nm = _next_month_ym(p_str)
            for ret_type, snap_type, due_day in (
                ("GSTR1", GstPortalSnapshotType.GSTR1_FILED.value, 11),
                ("GSTR3B", GstPortalSnapshotType.GSTR3B_FILED.value, 20),
            ):
                sn = snap_map.get((comp.id, p_str, snap_type))
                if sn is not None and sn.filing_status == GstFilingStatus.FILED.value:
                    continue
                due_dt = date(ny, nm, due_day)
                bar_dt = date(due_dt.year + 3, due_dt.month, min(due_dt.day, 28))
                days_rem = (bar_dt - today).days
                if days_rem <= 180:
                    alerts.append(
                        TimeBarAlertRead(
                            return_type=ret_type,
                            period_mmyyyy=p_str,
                            due_date=due_dt,
                            time_bar_date=bar_dt,
                            days_remaining=days_rem,
                            severity="TIME_BARRED" if days_rem <= 0 else "APPROACHING_3YR_BAR",
                        )
                    )

        pillars = (g1_pillar, ims_pillar, g3b_pillar, tds_pillar)
        if all(p.status == "FILED" for p in pillars):
            fully_filed_cnt += 1
        overdue_returns_cnt += sum(1 for p in pillars if p.status == "OVERDUE")
        time_bar_warnings_cnt += len(alerts)

        rows_out.append(
            CaCompanyComplianceRow(
                company_id=comp.id,
                company_name=comp.legal_name,
                gstin=comp.gstin,
                state_code=comp.state_code,
                gstr1=g1_pillar,
                ims=ims_pillar,
                gstr3b=g3b_pillar,
                tds_281=tds_pillar,
                time_bar_alerts=alerts,
            )
        )

    return CaComplianceBoardResponse(
        period_mmyyyy=eff_period,
        as_of_date=today,
        summary_counts=CaComplianceSummaryCounts(
            total_companies=len(rows_out),
            fully_filed=fully_filed_cnt,
            overdue_returns=overdue_returns_cnt,
            time_bar_warnings=time_bar_warnings_cnt,
        ),
        companies=rows_out,
    )
