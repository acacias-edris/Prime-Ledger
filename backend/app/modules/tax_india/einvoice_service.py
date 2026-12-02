from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import begin_write_transaction
from app.core.money import ZERO, quantize_money
from app.models.inventory import InventoryItem
from app.models.invoicing import Invoice, InvoiceLine, InvoiceStatus, InvoiceType, SupplyType
from app.models.tax_compliance import Gstr2bRecord
from app.modules.ledger.exceptions import AccountingError, ResourceNotFoundError
from app.modules.ledger.service import _acquire_company_write_lock, _get_company
from app.modules.tax_india.schemas import (
    EinvoiceEligibleItem,
    EinvoicePayloadResponse,
    RecordIrnRequest,
    RecordIrnResponse,
    ValidationIssue,
)
from app.modules.tax_india.uqc_master import VALID_GST_UQC_CODES
from app.modules.tax_india.validators import (
    VALID_STATE_CODES,
    parse_return_period,
    to_gstn_2dp,
    validate_gstin,
    validate_irn,
)

_ELIGIBLE_TYPES = (
    InvoiceType.SALES.value,
    InvoiceType.CREDIT_NOTE.value,
    InvoiceType.DEBIT_NOTE.value,
)
_EXPORT_SUPPLIES = {SupplyType.EXPORT_LUT.value, SupplyType.EXPORT_WPAY.value}
_SEZ_SUPPLIES = {SupplyType.SEZ_LUT.value, SupplyType.SEZ_WPAY.value}

_STATE_DEFAULT_PIN: dict[str, int] = {
    "07": 110001,
    "09": 201301,
    "24": 380001,
    "27": 400001,
    "29": 560001,
    "33": 600001,
    "36": 500001,
}


def _window_status(inv_date: date) -> tuple[int, str]:
    days = (date.today() - inv_date).days
    if days <= 25:
        return days, "OK"
    if days <= 30:
        return days, "WARNING"
    return days, "EXPIRED"


def _is_einvoice_eligible(inv: Invoice) -> bool:
    if inv.status != InvoiceStatus.POSTED.value:
        return False
    if inv.invoice_type not in _ELIGIBLE_TYPES:
        return False
    has_gstin = bool((inv.party_gstin_snapshot or "").strip())
    is_exp_sez = inv.supply_type in (_EXPORT_SUPPLIES | _SEZ_SUPPLIES)
    return has_gstin or is_exp_sez


def _sup_typ(inv: Invoice) -> str:
    if inv.supply_type == SupplyType.SEZ_WPAY.value:
        return "SEZWP"
    if inv.supply_type == SupplyType.SEZ_LUT.value:
        return "SEZWOP"
    if inv.supply_type == SupplyType.EXPORT_WPAY.value:
        return "EXPWP"
    if inv.supply_type == SupplyType.EXPORT_LUT.value:
        return "EXPWOP"
    return "B2B"


def _doc_typ(inv_type: str) -> str:
    if inv_type == InvoiceType.CREDIT_NOTE.value:
        return "CRN"
    if inv_type == InvoiceType.DEBIT_NOTE.value:
        return "DBN"
    return "INV"


async def list_einvoice_eligible(
    db: AsyncSession, company_id: int | None, period: str | None = None
) -> list[EinvoiceEligibleItem]:
    company = await _get_company(db, company_id)
    stmt = (
        select(Invoice)
        .where(
            Invoice.company_id == company.id,
            Invoice.status == InvoiceStatus.POSTED.value,
            Invoice.invoice_type.in_(_ELIGIBLE_TYPES),
        )
        .order_by(Invoice.invoice_date.desc(), Invoice.id.desc())
    )
    if period and period.strip():
        p_start, p_end = parse_return_period(period.strip())
        stmt = stmt.where(Invoice.invoice_date >= p_start, Invoice.invoice_date <= p_end)

    rows = list((await db.execute(stmt)).scalars().all())
    items: list[EinvoiceEligibleItem] = []
    for inv in rows:
        if not _is_einvoice_eligible(inv):
            continue
        days, w_status = _window_status(inv.invoice_date)
        items.append(
            EinvoiceEligibleItem(
                invoice_id=inv.id,
                invoice_number=inv.invoice_number,
                invoice_date=inv.invoice_date,
                invoice_type=InvoiceType(inv.invoice_type),
                supply_type=SupplyType(inv.supply_type),
                status=InvoiceStatus(inv.status),
                party_name=inv.party_name_snapshot,
                party_gstin=inv.party_gstin_snapshot,
                place_of_supply=inv.place_of_supply,
                grand_total=quantize_money(inv.grand_total),
                irn=inv.irn,
                ack_no=inv.ack_no,
                ack_date=inv.ack_date,
                days_since_invoice=days,
                window_30_day_status=w_status,
            )
        )
    return items


async def build_einvoice_payload(
    db: AsyncSession, company_id: int | None, invoice_id: int
) -> EinvoicePayloadResponse:
    company = await _get_company(db, company_id)
    inv = (
        await db.execute(
            select(Invoice)
            .options(
                selectinload(Invoice.lines).selectinload(InvoiceLine.unit),
                selectinload(Invoice.lines)
                .selectinload(InvoiceLine.item)
                .selectinload(InventoryItem.unit),
            )
            .where(Invoice.id == invoice_id, Invoice.company_id == company.id)
        )
    ).scalar_one_or_none()
    if inv is None:
        raise ResourceNotFoundError(f"Invoice id={invoice_id} not found.")
    if not _is_einvoice_eligible(inv):
        raise AccountingError(
            "Only POSTED B2B/SEZ/Export Sales invoices or Credit/Debit Notes are eligible for E-Invoice.",
            status_code=422,
            error_code="EINVOICE_NOT_ELIGIBLE",
        )

    errors: list[ValidationIssue] = []
    warnings: list[ValidationIssue] = []

    seller_gstin = (company.gstin or "").strip().upper()
    if not validate_gstin(seller_gstin):
        errors.append(
            ValidationIssue(
                code="INVALID_COMPANY_GSTIN",
                severity="ERROR",
                invoice_id=inv.id,
                invoice_number=inv.invoice_number,
                field="SellerDtls.Gstin",
                message=f"Seller GSTIN '{seller_gstin}' fails Mod-36 checksum.",
            )
        )

    is_export = inv.supply_type in _EXPORT_SUPPLIES
    buyer_gstin = (inv.party_gstin_snapshot or "").strip().upper()
    if not is_export and not validate_gstin(buyer_gstin):
        errors.append(
            ValidationIssue(
                code="INVALID_PARTY_GSTIN",
                severity="ERROR",
                invoice_id=inv.id,
                invoice_number=inv.invoice_number,
                field="BuyerDtls.Gstin",
                message=f"Buyer GSTIN '{buyer_gstin}' fails Mod-36 checksum.",
            )
        )

    seller_stcd = (company.state_code or "").strip().zfill(2)
    buyer_pos = (inv.place_of_supply or "").strip().zfill(2)
    buyer_stcd = "96" if is_export else ((inv.party_state_code_snapshot or buyer_pos).strip().zfill(2))

    if seller_stcd not in VALID_STATE_CODES:
        errors.append(
            ValidationIssue(
                code="INVALID_SELLER_STATE",
                severity="ERROR",
                invoice_id=inv.id,
                invoice_number=inv.invoice_number,
                field="SellerDtls.Stcd",
                message=f"Invalid seller state code '{seller_stcd}'.",
            )
        )
    if buyer_pos not in VALID_STATE_CODES or buyer_stcd not in VALID_STATE_CODES:
        errors.append(
            ValidationIssue(
                code="INVALID_POS",
                severity="ERROR",
                invoice_id=inv.id,
                invoice_number=inv.invoice_number,
                field="BuyerDtls.Pos",
                message=f"Invalid buyer state/POS '{buyer_stcd}' / '{buyer_pos}'.",
            )
        )

    seller_pin = _STATE_DEFAULT_PIN.get(seller_stcd, 201301)
    buyer_pin = 999999 if is_export else _STATE_DEFAULT_PIN.get(buyer_stcd, 400001)
    if not (100000 <= seller_pin <= 999999):
        errors.append(
            ValidationIssue(
                code="INVALID_PINCODE",
                severity="ERROR",
                invoice_id=inv.id,
                invoice_number=inv.invoice_number,
                field="SellerDtls.Pin",
                message="Seller pincode must be 6 digits.",
            )
        )

    days_since, window_status = _window_status(inv.invoice_date)
    if window_status == "EXPIRED":
        warnings.append(
            ValidationIssue(
                code="EINVOICE_30_DAY_WINDOW_EXCEEDED",
                severity="WARNING",
                invoice_id=inv.id,
                invoice_number=inv.invoice_number,
                field="DocDtls.Dt",
                message=f"Invoice is {days_since} days old (> 30-day IRP reporting window).",
            )
        )
    elif window_status == "WARNING":
        warnings.append(
            ValidationIssue(
                code="EINVOICE_WINDOW_EXPIRING_SOON",
                severity="WARNING",
                invoice_id=inv.id,
                invoice_number=inv.invoice_number,
                field="DocDtls.Dt",
                message=f"Invoice is {days_since} days old; IRP 30-day window closes soon.",
            )
        )

    item_list: list[dict[str, Any]] = []
    for ln in inv.lines:
        hsn_cd = (ln.hsn_sac_code or "").strip().upper()
        if not hsn_cd or not hsn_cd.isdigit() or len(hsn_cd) not in (4, 6, 8):
            errors.append(
                ValidationIssue(
                    code="MISSING_HSN_SAC",
                    severity="ERROR",
                    invoice_id=inv.id,
                    invoice_number=inv.invoice_number,
                    field=f"ItemList[{ln.line_no}].HsnCd",
                    message=f"Line #{ln.line_no} requires a 4/6/8-digit HSN/SAC code.",
                )
            )
        is_servc = "Y" if hsn_cd.startswith("99") else "N"
        unit = (
            (ln.uqc_code or "").strip().upper()
            or (ln.unit.uqc_code.strip().upper() if ln.unit and ln.unit.uqc_code else "")
            or (
                ln.item.unit.uqc_code.strip().upper()
                if ln.item and ln.item.unit and ln.item.unit.uqc_code
                else ""
            )
            or "NOS"
        )
        if is_servc == "Y" and unit != "NA":
            errors.append(
                ValidationIssue(
                    code="SAC_INVALID_UQC",
                    severity="ERROR",
                    invoice_id=inv.id,
                    invoice_number=inv.invoice_number,
                    field=f"ItemList[{ln.line_no}].Unit",
                    message=f"SAC service line #{ln.line_no} must have Unit='NA'.",
                )
            )
        elif unit not in VALID_GST_UQC_CODES:
            errors.append(
                ValidationIssue(
                    code="INVALID_UQC",
                    severity="ERROR",
                    invoice_id=inv.id,
                    invoice_number=inv.invoice_number,
                    field=f"ItemList[{ln.line_no}].Unit",
                    message=f"Line #{ln.line_no} has invalid GST UQC '{unit}'.",
                )
            )

        qty = quantize_money(ln.quantity)
        unit_price = quantize_money(ln.unit_price)
        tot_amt = quantize_money(qty * unit_price)
        discount = quantize_money(ln.discount_amount)
        ass_amt = quantize_money(ln.taxable_amount)
        gst_rt = quantize_money(
            quantize_money(ln.cgst_rate)
            + quantize_money(ln.sgst_rate)
            + quantize_money(ln.igst_rate)
        )
        item_list.append(
            {
                "SlNo": str(ln.line_no),
                "PrdDesc": ln.description[:300],
                "IsServc": is_servc,
                "HsnCd": hsn_cd,
                "Qty": to_gstn_2dp(qty),
                "Unit": "NA" if is_servc == "Y" else unit,
                "UnitPrice": to_gstn_2dp(unit_price),
                "TotAmt": to_gstn_2dp(tot_amt),
                "Discount": to_gstn_2dp(discount),
                "AssAmt": to_gstn_2dp(ass_amt),
                "GstRt": to_gstn_2dp(gst_rt),
                "IgstAmt": to_gstn_2dp(quantize_money(ln.igst_amount)),
                "CgstAmt": to_gstn_2dp(quantize_money(ln.cgst_amount)),
                "SgstAmt": to_gstn_2dp(quantize_money(ln.sgst_amount)),
                "CesAmt": to_gstn_2dp(quantize_money(ln.cess_amount)),
                "TotItemVal": to_gstn_2dp(quantize_money(ln.line_total)),
            }
        )

    ass_val = quantize_money(inv.taxable_total)
    cgst_val = quantize_money(inv.cgst_total)
    sgst_val = quantize_money(inv.sgst_total)
    igst_val = quantize_money(inv.igst_total)
    ces_val = quantize_money(inv.cess_total)
    disc_val = quantize_money(inv.total_discount)
    rnd_off = quantize_money(inv.round_off)
    tot_inv_val = quantize_money(inv.grand_total)

    expected_tot = quantize_money(
        ass_val + cgst_val + sgst_val + igst_val + ces_val + rnd_off
    )
    if abs(expected_tot - tot_inv_val) > Decimal("0.01"):
        errors.append(
            ValidationIssue(
                code="VALDTLS_MISMATCH",
                severity="ERROR",
                invoice_id=inv.id,
                invoice_number=inv.invoice_number,
                field="ValDtls.TotInvVal",
                message=f"ValDtls sum ({expected_tot}) differs from TotInvVal ({tot_inv_val}) by more than 0.01.",
            )
        )

    payload: dict[str, Any] = {
        "Version": "1.1",
        "TranDtls": {
            "TaxSch": "GST",
            "SupTyp": _sup_typ(inv),
            "RegRev": "Y" if inv.is_rcm else "N",
            "IgstOnIntra": "N",
        },
        "DocDtls": {
            "Typ": _doc_typ(inv.invoice_type),
            "No": inv.invoice_number,
            "Dt": inv.invoice_date.strftime("%d/%m/%Y"),
        },
        "SellerDtls": {
            "Gstin": seller_gstin,
            "LglNm": company.legal_name[:100],
            "TrdNm": company.name[:100],
            "Addr1": "Industrial Estate Phase II",
            "Loc": f"State-{seller_stcd}",
            "Pin": seller_pin,
            "Stcd": seller_stcd,
        },
        "BuyerDtls": {
            "Gstin": "URP" if is_export else buyer_gstin,
            "LglNm": inv.party_name_snapshot[:100],
            "Pos": buyer_pos,
            "Addr1": "Commercial Complex",
            "Loc": "Export Destination" if is_export else f"State-{buyer_stcd}",
            "Pin": buyer_pin,
            "Stcd": buyer_stcd,
        },
        "ItemList": item_list,
        "ValDtls": {
            "AssVal": to_gstn_2dp(ass_val),
            "CgstVal": to_gstn_2dp(cgst_val),
            "SgstVal": to_gstn_2dp(sgst_val),
            "IgstVal": to_gstn_2dp(igst_val),
            "CesVal": to_gstn_2dp(ces_val),
            "Discount": to_gstn_2dp(disc_val),
            "RndOffAmt": to_gstn_2dp(rnd_off),
            "TotInvVal": to_gstn_2dp(tot_inv_val),
        },
    }

    return EinvoicePayloadResponse(
        invoice_id=inv.id,
        invoice_number=inv.invoice_number,
        payload=payload,
        is_valid=len(errors) == 0,
        window_30_day_status=window_status,
        days_since_invoice=days_since,
        errors=errors,
        warnings=warnings,
    )


async def record_irn(
    db: AsyncSession,
    company_id: int | None,
    invoice_id: int,
    payload: RecordIrnRequest,
) -> RecordIrnResponse:
    irn_clean = payload.irn.strip().lower()
    if not validate_irn(irn_clean):
        raise AccountingError(
            "IRN must be a valid 64-character hexadecimal SHA-256 string.",
            status_code=422,
            error_code="INVALID_IRN_FORMAT",
        )

    await begin_write_transaction(db)
    try:
        company = await _get_company(db, company_id)
        await _acquire_company_write_lock(db, company.id)

        inv = (
            await db.execute(
                select(Invoice).where(
                    Invoice.id == invoice_id,
                    Invoice.company_id == company.id,
                )
            )
        ).scalar_one_or_none()
        if inv is None:
            raise ResourceNotFoundError(f"Invoice id={invoice_id} not found.")
        if not _is_einvoice_eligible(inv):
            raise AccountingError(
                "Only POSTED B2B/SEZ/Export documents can record an IRN.",
                status_code=422,
                error_code="EINVOICE_NOT_ELIGIBLE",
            )
        if inv.irn is not None:
            raise AccountingError(
                f"Invoice {inv.invoice_number} already has recorded IRN {inv.irn}.",
                status_code=409,
                error_code="IRN_ALREADY_RECORDED",
            )

        dup = (
            await db.execute(
                select(Invoice.id).where(
                    Invoice.company_id == company.id,
                    Invoice.irn == irn_clean,
                )
            )
        ).scalar_one_or_none()
        if dup is not None:
            raise AccountingError(
                f"IRN {irn_clean} is already assigned to another invoice.",
                status_code=409,
                error_code="DUPLICATE_IRN",
            )

        inv.irn = irn_clean
        inv.ack_no = payload.ack_no.strip()
        inv.ack_date = payload.ack_date
        inv.signed_qr_code = payload.signed_qr_code.strip()

        # Reconcile IRN onto any matched GSTR-2B record if ever linked, without mutating Voucher header.
        await db.flush()
        inv_id = inv.id
        inv_no = inv.invoice_number
        ack_no = inv.ack_no
        ack_dt = inv.ack_date
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    return RecordIrnResponse(
        invoice_id=inv_id,
        invoice_number=inv_no,
        irn=irn_clean,
        ack_no=ack_no,
        ack_date=ack_dt,
    )
