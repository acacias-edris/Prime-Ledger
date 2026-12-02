from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import quantize_money
from app.models.audit import AuditEntityType
from app.models.automation import OcrDocument, OcrDocumentStatus, RecurringFrequency, RecurringTemplate
from app.models.tax_compliance import Gstr2bRecord
from app.modules.audit import service as audit_service
from app.modules.automation.ocr_service import _serialize_ocr_doc
from app.modules.automation.schemas import (
    VoucherXRayRead,
    XRayGstr2bSummary,
    XRayOcrSummary,
    XRayRecurringSummary,
)
from app.modules.ledger import service as ledger_service


async def get_voucher_xray(
    db: AsyncSession, company_id: int, voucher_id: int
) -> VoucherXRayRead:
    voucher_read = await ledger_service.get_voucher(
        db, voucher_id, company_id=company_id
    )

    ocr_summary: XRayOcrSummary | None = None
    if voucher_read.source_ocr_doc_id is not None:
        doc = (
            await db.execute(
                select(OcrDocument).where(
                    OcrDocument.id == voucher_read.source_ocr_doc_id,
                    OcrDocument.company_id == company_id,
                )
            )
        ).scalar_one_or_none()
        if doc is not None:
            doc_read = _serialize_ocr_doc(doc)
            ocr_summary = XRayOcrSummary(
                id=doc_read.id,
                file_name=doc_read.file_name,
                mime_type=doc_read.mime_type,
                status=OcrDocumentStatus(doc_read.status),
                confidence_score=doc_read.confidence_score,
                preview_url=doc_read.preview_url,
                extracted=doc_read.extracted,
            )

    recurring_summary: XRayRecurringSummary | None = None
    if voucher_read.source_recurring_id is not None:
        tpl = (
            await db.execute(
                select(RecurringTemplate).where(
                    RecurringTemplate.id == voucher_read.source_recurring_id,
                    RecurringTemplate.company_id == company_id,
                )
            )
        ).scalar_one_or_none()
        if tpl is not None:
            recurring_summary = XRayRecurringSummary(
                id=tpl.id,
                name=tpl.name,
                frequency=RecurringFrequency(tpl.frequency),
                next_run_date=tpl.next_run_date,
            )

    audit_history = await audit_service.get_entity_audit_log(
        db,
        AuditEntityType.VOUCHER,
        voucher_read.id,
        company_id=company_id,
    )

    gstr2b_summary: XRayGstr2bSummary | None = None
    gstr_conds = [Gstr2bRecord.matched_voucher_id == voucher_read.id]
    if voucher_read.invoice_id is not None:
        gstr_conds.append(Gstr2bRecord.matched_invoice_id == voucher_read.invoice_id)

    gstr_rec = (
        await db.execute(
            select(Gstr2bRecord)
            .where(
                Gstr2bRecord.company_id == company_id,
                (gstr_conds[0] if len(gstr_conds) == 1 else (gstr_conds[0] | gstr_conds[1])),
            )
            .order_by(Gstr2bRecord.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    if gstr_rec is not None:
        gstr2b_summary = XRayGstr2bSummary(
            record_id=gstr_rec.id,
            return_period=gstr_rec.return_period,
            match_status=gstr_rec.recon_status,
            supplier_gstin=gstr_rec.supplier_gstin,
            invoice_no=gstr_rec.invoice_no,
            portal_taxable_value=quantize_money(gstr_rec.taxable_value),
            books_taxable_value=quantize_money(
                gstr_rec.taxable_value - gstr_rec.variance_amount
            ),
            ims_action=gstr_rec.ims_action,
        )

    return VoucherXRayRead(
        voucher=voucher_read,
        ocr_document=ocr_summary,
        audit_history=audit_history,
        gstr2b_status=gstr2b_summary,
        recurring_template=recurring_summary,
    )
