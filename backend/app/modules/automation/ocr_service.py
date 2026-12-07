from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date, timedelta
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
from uuid import uuid4

from fastapi import UploadFile
import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import begin_write_transaction
from app.core.money import ZERO, quantize_money
from app.models.audit import AuditActionType, AuditEntityType
from app.models.automation import OcrDocument, OcrDocumentStatus, OcrProviderType
from app.models.company import Company
from app.models.ledger import Ledger, VoucherStatus, VoucherType
from app.modules.audit.service import record_audit_event
from app.modules.automation.schemas import (
    ExtractedGstBillLine,
    ExtractedGstBillSchema,
    OcrCreateDraftRequest,
    OcrCreateDraftResponse,
    OcrDocumentRead,
    OcrDocumentUpdateRequest,
)
from app.modules.ledger import service as ledger_service
from app.modules.ledger.exceptions import (
    AccountingError,
    DuplicateResourceError,
    InvalidVoucherError,
    ResourceNotFoundError,
)
from app.modules.ledger.schemas import VoucherCreate, VoucherLineCreate
from app.modules.tax_india.validators import compute_gstin_check_char

MAX_OCR_BYTES = 10 * 1024 * 1024  # 10 MB hard ceiling

ALLOWED_MIME_TYPES: frozenset[str] = frozenset(
    {"application/pdf", "image/jpeg", "image/png", "image/webp"}
)

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


class OcrConfigurationError(AccountingError):
    status_code = 503
    error_code = "OCR_NOT_CONFIGURED"


def _validate_magic_bytes(mime_type: str, data: bytes) -> bool:
    if mime_type == "application/pdf":
        return data.startswith(b"%PDF-")
    if mime_type == "image/jpeg":
        return data.startswith(b"\xff\xd8\xff")
    if mime_type == "image/png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    if mime_type == "image/webp":
        return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    return False


class OcrAdapter(ABC):
    provider_name: str

    @abstractmethod
    async def extract(
        self,
        file_bytes: bytes,
        file_name: str,
        mime_type: str,
        *,
        company_state_code: str = "09",
    ) -> tuple[ExtractedGstBillSchema, Decimal]:
        """Return validated structured GST bill JSON and confidence score (0..1)."""


class MockOcrAdapter(OcrAdapter):
    provider_name = OcrProviderType.MOCK.value

    async def extract(
        self,
        file_bytes: bytes,
        file_name: str,
        mime_type: str,
        *,
        company_state_code: str = "09",
    ) -> tuple[ExtractedGstBillSchema, Decimal]:
        digest = hashlib.sha256(file_bytes + file_name.encode("utf-8")).hexdigest()
        seed_num = int(digest[:8], 16)

        suppliers = [
            ("Western Industrial Fasteners Pvt. Ltd.", "AAACW", "27"),
            ("Deccan Precision Tooling LLP", "AAACD", "27"),
            ("Yamuna Polymer & Packaging", "AAACY", "09"),
            ("Kaveri Electro-Switchgear Co.", "AAACK", "29"),
        ]
        sup_name, pan_prefix, sup_state = suppliers[seed_num % len(suppliers)]
        digits = f"{1000 + (seed_num % 8999):04d}"
        pan_suffix = "F"
        gstin_prefix14 = f"{sup_state}{pan_prefix}{digits}{pan_suffix}1Z"
        sup_gstin = gstin_prefix14 + compute_gstin_check_char(gstin_prefix14)

        qty = Decimal(str(2 + (seed_num % 8)))
        unit_price = Decimal(str(1250 + ((seed_num >> 4) % 15) * 250))
        taxable = quantize_money(qty * unit_price)
        gst_rate = Decimal("18.0000")
        is_inter = sup_state != company_state_code
        total_tax = quantize_money(taxable * Decimal("0.18"))
        if is_inter:
            cgst = ZERO
            sgst = ZERO
            igst = total_tax
        else:
            cgst = quantize_money(total_tax / Decimal("2"))
            sgst = quantize_money(total_tax - cgst)
            igst = ZERO

        grand_total = quantize_money(taxable + cgst + sgst + igst)
        inv_seq = f"{100 + (seed_num % 899):03d}"
        inv_date = date(2026, 11, 1) + timedelta(days=(seed_num % 25))

        extracted = ExtractedGstBillSchema(
            supplier_name=sup_name,
            supplier_gstin=sup_gstin,
            invoice_number=f"BILL/26-27/{inv_seq}",
            invoice_date=inv_date,
            place_of_supply=company_state_code,
            is_inter_state=is_inter,
            taxable_value=taxable,
            cgst_amount=cgst,
            sgst_amount=sgst,
            igst_amount=igst,
            grand_total=grand_total,
            lines=[
                ExtractedGstBillLine(
                    description=f"Industrial Supplies ({Path(file_name).stem[:40]})",
                    hsn_sac_code="7318",
                    uqc_code="NOS",
                    quantity=quantize_money(qty),
                    unit_price=quantize_money(unit_price),
                    taxable_value=taxable,
                    gst_rate=gst_rate,
                )
            ],
        )
        return extracted, Decimal("0.9400")


class ExternalVisionOcrAdapter(OcrAdapter):
    provider_name = OcrProviderType.EXTERNAL_VISION.value

    async def extract(
        self,
        file_bytes: bytes,
        file_name: str,
        mime_type: str,
        *,
        company_state_code: str = "09",
    ) -> tuple[ExtractedGstBillSchema, Decimal]:
        settings = get_settings()
        if not settings.ocr_api_key or not settings.ocr_api_url:
            raise OcrConfigurationError(
                "EXTERNAL_VISION OCR provider requires OCR_API_KEY and OCR_API_URL in .env."
            )
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                settings.ocr_api_url,
                headers={"Authorization": f"Bearer {settings.ocr_api_key}"},
                files={"file": (file_name, file_bytes, mime_type)},
                data={"company_state_code": company_state_code},
            )
            resp.raise_for_status()
            payload = resp.json()
        extracted = ExtractedGstBillSchema.model_validate(payload.get("extracted", payload))
        confidence = quantize_money(Decimal(str(payload.get("confidence_score", "0.9000"))))
        return extracted, confidence


def get_active_ocr_adapter() -> OcrAdapter:
    settings = get_settings()
    if settings.ocr_api_key and settings.ocr_api_key.strip() and settings.ocr_api_url:
        return ExternalVisionOcrAdapter()
    return MockOcrAdapter()


def _serialize_ocr_doc(doc: OcrDocument) -> OcrDocumentRead:
    extracted_obj: ExtractedGstBillSchema | None = None
    if doc.extracted_json:
        extracted_obj = ExtractedGstBillSchema.model_validate_json(doc.extracted_json)
    return OcrDocumentRead(
        id=doc.id,
        company_id=doc.company_id,
        file_name=doc.file_name,
        mime_type=doc.mime_type,
        file_size_bytes=doc.file_size_bytes,
        file_sha256=doc.file_sha256,
        status=OcrDocumentStatus(doc.status),
        ocr_provider=OcrProviderType(doc.ocr_provider),
        confidence_score=quantize_money(doc.confidence_score)
        if doc.confidence_score is not None
        else None,
        error_message=doc.error_message,
        linked_voucher_id=doc.linked_voucher_id,
        linked_invoice_id=doc.linked_invoice_id,
        preview_url=f"/api/v1/automation/ocr/documents/{doc.id}/file",
        extracted=extracted_obj,
        created_at=doc.created_at,
    )


async def upload_and_extract_document(
    db: AsyncSession,
    company_id: int,
    file: UploadFile,
    *,
    max_bytes: int = MAX_OCR_BYTES,
    is_demo_user: bool = False,
) -> OcrDocumentRead:
    raw_mime = (file.content_type or "").split(";")[0].strip().lower()
    if raw_mime not in ALLOWED_MIME_TYPES:
        raise AccountingError(
            f"Unsupported media type '{raw_mime or 'unknown'}'. Allowed: PDF, JPEG, PNG, WebP.",
            status_code=415,
            error_code="UNSUPPORTED_MEDIA_TYPE",
        )

    chunks: list[bytes] = []
    total_size = 0
    while True:
        chunk = await file.read(64 * 1024)
        if not chunk:
            break
        total_size += len(chunk)
        if total_size > max_bytes:
            raise AccountingError(
                "Demo sandbox uploads are capped at 2 MB."
                if is_demo_user
                else "Uploaded bill exceeds the 10 MB maximum file size.",
                status_code=413,
                error_code="DEMO_UPLOAD_LIMIT_EXCEEDED"
                if is_demo_user
                else "PAYLOAD_TOO_LARGE",
            )
        chunks.append(chunk)

    raw_bytes = b"".join(chunks)
    if total_size == 0 or not _validate_magic_bytes(raw_mime, raw_bytes):
        raise AccountingError(
            "Uploaded file magic bytes do not match an allowed PDF/JPEG/PNG/WebP document.",
            status_code=415,
            error_code="INVALID_FILE_SIGNATURE",
        )

    file_sha = hashlib.sha256(raw_bytes).hexdigest()

    await begin_write_transaction(db)
    await ledger_service._acquire_company_write_lock(db, company_id)

    company = await db.get(Company, company_id)
    if company is None:
        raise ResourceNotFoundError(f"Company id={company_id} not found.")

    dup = (
        await db.execute(
            select(OcrDocument).where(
                OcrDocument.company_id == company_id,
                OcrDocument.file_sha256 == file_sha,
            )
        )
    ).scalar_one_or_none()
    if dup is not None:
        raise DuplicateResourceError(
            f"Duplicate OCR document: identical file already uploaded as '{dup.file_name}' (#{dup.id})."
        )

    raw_filename = (file.filename or "bill.pdf").replace("\\", "/")
    leaf_name = Path(raw_filename).name.lstrip(".")
    safe_name = _SAFE_NAME_RE.sub("_", leaf_name)[:120].strip("._") or "bill.bin"
    uploads_root = Path(get_settings().uploads_dir).resolve()
    company_dir = (uploads_root / f"company_{company_id}").resolve()
    if not company_dir.is_relative_to(uploads_root):
        raise InvalidVoucherError("Invalid upload path resolution.")
    company_dir.mkdir(parents=True, exist_ok=True)

    target_path = (company_dir / f"{uuid4().hex}_{safe_name}").resolve()
    if not target_path.is_relative_to(company_dir):
        raise InvalidVoucherError("Path traversal detected in filename.")

    adapter = get_active_ocr_adapter()
    extracted, confidence = await adapter.extract(
        raw_bytes,
        safe_name,
        raw_mime,
        company_state_code=company.state_code,
    )

    target_path.write_bytes(raw_bytes)
    doc = OcrDocument(
        company_id=company_id,
        file_name=safe_name,
        mime_type=raw_mime,
        file_size_bytes=total_size,
        file_sha256=file_sha,
        storage_path=str(target_path),
        status=OcrDocumentStatus.NEEDS_REVIEW.value,
        ocr_provider=adapter.provider_name,
        extracted_json=extracted.model_dump_json(),
        confidence_score=confidence,
        error_message=None,
    )
    try:
        db.add(doc)
        await db.flush()
        await record_audit_event(
            db,
            company_id=company_id,
            entity_type=AuditEntityType.OCR_DOCUMENT.value,
            entity_id=doc.id,
            entity_ref=doc.file_name,
            action_type=AuditActionType.CREATE.value,
            before_snapshot=None,
            after_snapshot={
                "id": doc.id,
                "file_name": doc.file_name,
                "file_sha256": doc.file_sha256,
                "status": doc.status,
                "ocr_provider": doc.ocr_provider,
                "invoice_number": extracted.invoice_number,
                "grand_total": str(extracted.grand_total),
            },
            effective_date=extracted.invoice_date,
        )
        await db.commit()
    except Exception:
        if target_path.exists():
            target_path.unlink(missing_ok=True)
        await db.rollback()
        raise

    await db.refresh(doc)
    return _serialize_ocr_doc(doc)


async def list_documents(
    db: AsyncSession,
    company_id: int,
    *,
    status: OcrDocumentStatus | None = None,
) -> list[OcrDocumentRead]:
    stmt = (
        select(OcrDocument)
        .where(OcrDocument.company_id == company_id)
        .order_by(OcrDocument.created_at.desc(), OcrDocument.id.desc())
    )
    if status is not None:
        stmt = stmt.where(OcrDocument.status == status.value)
    rows = list((await db.execute(stmt)).scalars().all())
    return [_serialize_ocr_doc(r) for r in rows]


async def get_document(
    db: AsyncSession, company_id: int, doc_id: int
) -> OcrDocument:
    doc = (
        await db.execute(
            select(OcrDocument).where(
                OcrDocument.id == doc_id,
                OcrDocument.company_id == company_id,
            )
        )
    ).scalar_one_or_none()
    if doc is None:
        raise ResourceNotFoundError(f"OcrDocument id={doc_id} not found for company.")
    return doc


async def get_document_file_info(
    db: AsyncSession, company_id: int, doc_id: int
) -> tuple[Path, str, str]:
    doc = await get_document(db, company_id, doc_id)
    file_path = Path(doc.storage_path).resolve()
    uploads_root = Path(get_settings().uploads_dir).resolve()
    if not file_path.is_relative_to(uploads_root) or not file_path.exists():
        raise ResourceNotFoundError("Stored OCR bill file is unavailable on disk.")
    return file_path, doc.mime_type, doc.file_name


async def update_document(
    db: AsyncSession,
    company_id: int,
    doc_id: int,
    payload: OcrDocumentUpdateRequest,
) -> OcrDocumentRead:
    await begin_write_transaction(db)
    await ledger_service._acquire_company_write_lock(db, company_id)

    doc = await get_document(db, company_id, doc_id)
    before_snap = {"status": doc.status, "extracted_json": doc.extracted_json}

    if payload.extracted is not None:
        doc.extracted_json = payload.extracted.model_dump_json()
    if payload.status is not None:
        doc.status = payload.status.value

    await db.flush()
    await record_audit_event(
        db,
        company_id=company_id,
        entity_type=AuditEntityType.OCR_DOCUMENT.value,
        entity_id=doc.id,
        entity_ref=doc.file_name,
        action_type=AuditActionType.UPDATE.value,
        before_snapshot=before_snap,
        after_snapshot={"status": doc.status, "extracted_json": doc.extracted_json},
    )
    await db.commit()
    await db.refresh(doc)
    return _serialize_ocr_doc(doc)


async def _find_company_tax_ledger(
    db: AsyncSession, company_id: int, codes: tuple[str, ...], names: tuple[str, ...]
) -> Ledger | None:
    row = (
        await db.execute(
            select(Ledger)
            .where(
                Ledger.company_id == company_id,
                Ledger.is_active.is_(True),
                Ledger.code.in_(codes) | Ledger.name.in_(names),
            )
            .order_by(Ledger.id.asc())
            .limit(1)
        )
    ).scalar_one_or_none()
    return row


async def convert_document_to_draft_voucher(
    db: AsyncSession,
    company_id: int,
    doc_id: int,
    payload: OcrCreateDraftRequest,
) -> OcrCreateDraftResponse:
    await begin_write_transaction(db)
    await ledger_service._acquire_company_write_lock(db, company_id)

    doc = await get_document(db, company_id, doc_id)
    if doc.status == OcrDocumentStatus.CONVERTED.value and doc.linked_voucher_id is not None:
        raise DuplicateResourceError(
            f"OCR document #{doc.id} was already converted into voucher #{doc.linked_voucher_id}."
        )
    if not doc.extracted_json:
        raise InvalidVoucherError("OCR document has no extracted bill data to convert.")

    extracted = ExtractedGstBillSchema.model_validate_json(doc.extracted_json)

    vendor = (
        await db.execute(
            select(Ledger).where(
                Ledger.id == payload.vendor_ledger_id,
                Ledger.company_id == company_id,
                Ledger.is_active.is_(True),
            )
        )
    ).scalar_one_or_none()
    if vendor is None:
        raise ResourceNotFoundError(
            f"Vendor ledger id={payload.vendor_ledger_id} not found for company."
        )

    expense = (
        await db.execute(
            select(Ledger).where(
                Ledger.id == payload.expense_ledger_id,
                Ledger.company_id == company_id,
                Ledger.is_active.is_(True),
            )
        )
    ).scalar_one_or_none()
    if expense is None:
        raise ResourceNotFoundError(
            f"Expense ledger id={payload.expense_ledger_id} not found for company."
        )

    taxable = quantize_money(extracted.taxable_value)
    cgst = quantize_money(extracted.cgst_amount)
    sgst = quantize_money(extracted.sgst_amount)
    igst = quantize_money(extracted.igst_amount)
    grand_total = quantize_money(extracted.grand_total)
    computed_total = quantize_money(taxable + cgst + sgst + igst)

    lines: list[VoucherLineCreate] = [
        VoucherLineCreate(
            ledger_id=expense.id,
            debit_amount=taxable,
            credit_amount=ZERO,
            line_narration=f"{extracted.supplier_name} · Inv {extracted.invoice_number}"[:255],
        )
    ]

    if cgst > ZERO:
        cgst_ledger = await _find_company_tax_ledger(
            db, company_id, ("2121", "2111"), ("Input CGST", "Input CGST 9%")
        )
        lines.append(
            VoucherLineCreate(
                ledger_id=cgst_ledger.id if cgst_ledger else expense.id,
                debit_amount=cgst,
                credit_amount=ZERO,
                line_narration="Input CGST (OCR)",
            )
        )
    if sgst > ZERO:
        sgst_ledger = await _find_company_tax_ledger(
            db, company_id, ("2122", "2112"), ("Input SGST", "Input SGST 9%")
        )
        lines.append(
            VoucherLineCreate(
                ledger_id=sgst_ledger.id if sgst_ledger else expense.id,
                debit_amount=sgst,
                credit_amount=ZERO,
                line_narration="Input SGST (OCR)",
            )
        )
    if igst > ZERO:
        igst_ledger = await _find_company_tax_ledger(
            db, company_id, ("2123", "2113"), ("Input IGST", "Input IGST 18%")
        )
        lines.append(
            VoucherLineCreate(
                ledger_id=igst_ledger.id if igst_ledger else expense.id,
                debit_amount=igst,
                credit_amount=ZERO,
                line_narration="Input IGST (OCR)",
            )
        )

    round_diff = quantize_money(grand_total - computed_total)
    if abs(round_diff) > Decimal("1.0000"):
        raise InvalidVoucherError(
            f"OCR grand_total ({grand_total}) deviates by ₹{abs(round_diff)} from taxable + tax ({computed_total})."
        )
    if round_diff != ZERO:
        ro_ledger = await _find_company_tax_ledger(
            db, company_id, ("5301", "5900"), ("Round Off",)
        )
        target_ro = ro_ledger.id if ro_ledger else expense.id
        if round_diff > ZERO:
            lines.append(
                VoucherLineCreate(
                    ledger_id=target_ro,
                    debit_amount=round_diff,
                    credit_amount=ZERO,
                    line_narration="Round Off (OCR)",
                )
            )
        else:
            lines.append(
                VoucherLineCreate(
                    ledger_id=target_ro,
                    debit_amount=ZERO,
                    credit_amount=abs(round_diff),
                    line_narration="Round Off (OCR)",
                )
            )

    lines.append(
        VoucherLineCreate(
            ledger_id=vendor.id,
            debit_amount=ZERO,
            credit_amount=grand_total,
            line_narration=f"Payable to {vendor.name}"[:255],
        )
    )

    eff_date = payload.voucher_date or extracted.invoice_date
    eff_narration = (
        payload.narration.strip()
        if payload.narration and payload.narration.strip()
        else f"OCR Purchase Bill {extracted.invoice_number} from {extracted.supplier_name}"
    )[:500]

    v_payload = VoucherCreate(
        voucher_type=VoucherType.PURCHASE,
        voucher_date=eff_date,
        reference_no=extracted.invoice_number[:64],
        narration=eff_narration,
        status=VoucherStatus.DRAFT,
        lines=lines,
    )
    created_voucher = await ledger_service.create_voucher(
        db,
        v_payload,
        company_id=company_id,
        commit=False,
        source_ocr_doc_id=doc.id,
        audit_reason=f"Created DRAFT Purchase voucher from OCR document #{doc.id} ({doc.file_name})",
    )

    before_snap = {"status": doc.status, "linked_voucher_id": doc.linked_voucher_id}
    doc.linked_voucher_id = created_voucher.id
    doc.status = OcrDocumentStatus.CONVERTED.value
    await db.flush()
    await record_audit_event(
        db,
        company_id=company_id,
        entity_type=AuditEntityType.OCR_DOCUMENT.value,
        entity_id=doc.id,
        entity_ref=doc.file_name,
        action_type=AuditActionType.UPDATE.value,
        before_snapshot=before_snap,
        after_snapshot={"status": doc.status, "linked_voucher_id": doc.linked_voucher_id},
        effective_date=eff_date,
        edit_reason=f"Converted to draft voucher {created_voucher.voucher_number}",
    )
    await db.commit()
    await db.refresh(doc)

    return OcrCreateDraftResponse(
        document=_serialize_ocr_doc(doc),
        voucher=created_voucher,
    )
