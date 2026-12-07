from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import ZERO, quantize_money
from app.models.company import FiscalYear
from app.models.invoicing import Invoice, InvoiceStatus, InvoiceType
from app.models.ledger import Ledger
from app.models.tax_compliance import Gstr2bReconStatus, Gstr2bRecord, ImsAction
from app.modules.ledger.exceptions import ResourceNotFoundError
from app.modules.ledger.service import _get_company
from app.modules.tax_india.schemas import (
    VendorGradeRead,
    VendorGradesResponse,
    VendorGradeType,
    VendorRiskInvoiceRead,
)
from app.modules.tax_india.validators import normalize_invoice_no


def _assign_vendor_grade(
    *,
    match_rate: Decimal,
    missing_in_2b_count: int,
) -> VendorGradeType:
    if missing_in_2b_count >= 2 or match_rate < Decimal("60.0000"):
        return "HOLD_RISK"
    if match_rate >= Decimal("95.0000"):
        return "A"
    if match_rate >= Decimal("80.0000"):
        return "B"
    return "C"


async def get_vendor_grades(
    db: AsyncSession,
    company_id: int,
    *,
    fiscal_year_id: int | None = None,
) -> VendorGradesResponse:
    company = await _get_company(db, company_id)

    stmt = select(Invoice).where(
        Invoice.company_id == company.id,
        Invoice.invoice_type == InvoiceType.PURCHASE.value,
        Invoice.status == InvoiceStatus.POSTED.value,
        Invoice.tax_total > 0,
    )
    if fiscal_year_id is not None:
        fy = await db.get(FiscalYear, fiscal_year_id)
        if fy is None or fy.company_id != company.id:
            raise ResourceNotFoundError(
                f"FiscalYear id={fiscal_year_id} not found for company."
            )
        stmt = stmt.where(
            Invoice.invoice_date >= fy.start_date,
            Invoice.invoice_date <= fy.end_date,
        )

    stmt = stmt.order_by(Invoice.invoice_date.desc(), Invoice.id.desc())
    purchases = list((await db.execute(stmt)).scalars().all())

    if not purchases:
        return VendorGradesResponse(
            company_id=company.id,
            total_vendors_scored=0,
            total_gst_at_risk=ZERO,
            vendors=[],
        )

    party_ids = sorted({inv.party_ledger_id for inv in purchases})
    ledgers_by_id = {
        l.id: l
        for l in (
            await db.execute(
                select(Ledger).where(
                    Ledger.company_id == company.id,
                    Ledger.id.in_(party_ids),
                )
            )
        )
        .scalars()
        .all()
    }

    records_2b = list(
        (
            await db.execute(
                select(Gstr2bRecord).where(Gstr2bRecord.company_id == company.id)
            )
        )
        .scalars()
        .all()
    )
    rec_by_inv_id: dict[int, Gstr2bRecord] = {}
    rec_by_gstin_doc: dict[tuple[str, str], Gstr2bRecord] = {}
    for rec in records_2b:
        if rec.matched_invoice_id is not None:
            rec_by_inv_id.setdefault(rec.matched_invoice_id, rec)
        norm_doc = normalize_invoice_no(rec.invoice_no)
        if rec.supplier_gstin and norm_doc:
            rec_by_gstin_doc.setdefault(
                (rec.supplier_gstin.strip().upper(), norm_doc), rec
            )

    grouped: dict[int, list[Invoice]] = defaultdict(list)
    for inv in purchases:
        grouped[inv.party_ledger_id].append(inv)

    vendors_out: list[VendorGradeRead] = []
    total_gst_at_risk = ZERO

    for vendor_id, inv_list in grouped.items():
        ldg = ledgers_by_id.get(vendor_id)
        exact_matches = 0
        mismatched_bills = 0
        missing_in_2b_count = 0
        vendor_risk = ZERO
        risk_invoices: list[VendorRiskInvoiceRead] = []

        for inv in inv_list:
            matched_rec = rec_by_inv_id.get(inv.id)
            if matched_rec is None:
                gstin = (inv.party_gstin_snapshot or "").strip().upper()
                norm_bill = normalize_invoice_no(
                    inv.supplier_invoice_no or inv.invoice_number
                )
                if gstin and norm_bill:
                    matched_rec = rec_by_gstin_doc.get((gstin, norm_bill))

            inv_tax = quantize_money(inv.tax_total)
            if (
                matched_rec is None
                or matched_rec.recon_status == Gstr2bReconStatus.MISSING_IN_2B.value
                or matched_rec.ims_action == ImsAction.R.value
            ):
                missing_in_2b_count += 1
                vendor_risk = quantize_money(vendor_risk + inv_tax)
                risk_invoices.append(
                    VendorRiskInvoiceRead(
                        invoice_id=inv.id,
                        invoice_number=inv.invoice_number,
                        supplier_invoice_no=inv.supplier_invoice_no,
                        invoice_date=inv.invoice_date,
                        tax_amount=inv_tax,
                        issue_type="MISSING_IN_2B",
                        gst_at_risk=inv_tax,
                    )
                )
            elif matched_rec.recon_status == Gstr2bReconStatus.VALUE_MISMATCH.value:
                mismatched_bills += 1
                var_abs = quantize_money(abs(quantize_money(matched_rec.variance_amount)))
                vendor_risk = quantize_money(vendor_risk + var_abs)
                risk_invoices.append(
                    VendorRiskInvoiceRead(
                        invoice_id=inv.id,
                        invoice_number=inv.invoice_number,
                        supplier_invoice_no=inv.supplier_invoice_no,
                        invoice_date=inv.invoice_date,
                        tax_amount=inv_tax,
                        issue_type="VALUE_MISMATCH",
                        gst_at_risk=var_abs,
                    )
                )
            elif matched_rec.recon_status == Gstr2bReconStatus.EXACT_MATCH.value:
                exact_matches += 1
            else:
                # Pending IMS / partial: treat conservatively as unresolved risk without counting as exact match
                missing_in_2b_count += 1
                vendor_risk = quantize_money(vendor_risk + inv_tax)
                risk_invoices.append(
                    VendorRiskInvoiceRead(
                        invoice_id=inv.id,
                        invoice_number=inv.invoice_number,
                        supplier_invoice_no=inv.supplier_invoice_no,
                        invoice_date=inv.invoice_date,
                        tax_amount=inv_tax,
                        issue_type="MISSING_IN_2B",
                        gst_at_risk=inv_tax,
                    )
                )

        total_bills = len(inv_list)
        match_rate = (
            quantize_money(
                (Decimal(exact_matches) / Decimal(total_bills)) * Decimal("100")
            )
            if total_bills > 0
            else ZERO
        )
        grade = _assign_vendor_grade(
            match_rate=match_rate,
            missing_in_2b_count=missing_in_2b_count,
        )
        total_gst_at_risk = quantize_money(total_gst_at_risk + vendor_risk)
        vendors_out.append(
            VendorGradeRead(
                vendor_ledger_id=vendor_id,
                vendor_name=ldg.name if ldg else inv_list[0].party_name_snapshot,
                vendor_gstin=(
                    ldg.party_gstin if ldg else inv_list[0].party_gstin_snapshot
                ),
                party_phone=ldg.party_phone if ldg else None,
                is_msme_vendor=bool(ldg.is_msme_vendor) if ldg else False,
                msme_udyam_no=ldg.msme_udyam_no if ldg else None,
                grade=grade,
                match_rate=match_rate,
                total_bills=total_bills,
                exact_matches=exact_matches,
                mismatched_bills=mismatched_bills,
                missing_in_2b_count=missing_in_2b_count,
                gst_at_risk=vendor_risk,
                missing_invoices=risk_invoices,
            )
        )

    vendors_out.sort(key=lambda v: (-v.gst_at_risk, v.match_rate, v.vendor_name))
    return VendorGradesResponse(
        company_id=company.id,
        total_vendors_scored=len(vendors_out),
        total_gst_at_risk=total_gst_at_risk,
        vendors=vendors_out,
    )
