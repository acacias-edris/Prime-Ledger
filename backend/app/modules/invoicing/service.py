from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import inspect as sa_inspect, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import begin_write_transaction
from app.core.indian_words import amount_to_indian_words
from app.core.money import MONEY_QUANT, ZERO, quantize_money
from app.models.audit import AuditActionType, AuditEntityType
from app.models.banking import ReconciliationMatch
from app.models.company import Company, FiscalYear
from app.models.gst import GstTaxSlab
from app.models.inventory import (
    FifoLotAllocation,
    Godown,
    InventoryItem,
    InventoryLot,
    ItemType,
    MovementReason,
    StockDirection,
    StockMovement,
    UnitOfMeasure,
    ValuationMethod,
)
from app.models.invoicing import (
    Invoice,
    InvoiceLine,
    InvoiceStatus,
    InvoiceType,
    SupplyType,
)
from app.models.ledger import (
    AccountGroup,
    Ledger,
    Voucher,
    VoucherLine,
    VoucherSequence,
    VoucherStatus,
    VoucherType,
)
from app.models.tax_compliance import TdsDeduction, TdsSection
from app.modules.audit.service import record_audit_event
from app.modules.inventory import service as inventory_service
from app.modules.invoicing.schemas import (
    InvoiceCancelRequest,
    InvoiceCreate,
    InvoiceDetailRead,
    InvoiceEditRequest,
    InvoiceLineRead,
    InvoiceListItem,
    InvoiceUpdate,
    PartySnapshotRead,
    SellerSnapshotRead,
)
from app.modules.ledger.exceptions import (
    AccountingError,
    ConcurrencyConflictError,
    InvalidVoucherError,
    ResourceNotFoundError,
)
from app.modules.ledger.service import (
    _acquire_company_write_lock,
    _assert_period_open,
    _dialect_name,
    _format_fy_code,
    _fy_for_date,
    _get_company,
    _is_sqlite_busy,
    _map_integrity_error,
)
from app.modules.tax_india.gst_calculator import (
    GstLineComputed,
    GstLineInput,
    VALID_POS_CODES,
    build_hsn_summary,
    calculate_gst_invoice,
)
from app.modules.tax_india.schemas import HsnSummaryRowRead
from app.modules.tax_india.tds_service import (
    cancel_tds_deduction_for_invoice,
    compute_tds_in_tx,
)
from app.modules.tax_india.uqc_master import validate_uqc_code
from app.modules.tax_india.validators import get_indian_fy_quarter

SYSTEM_LEDGER_NAMES: tuple[str, ...] = (
    "Sales Account",
    "Sales Returns",
    "Purchase Account",
    "Cost of Goods Sold",
    "Stock-in-Hand",
    "Output CGST",
    "Output SGST",
    "Output IGST",
    "Input CGST",
    "Input SGST",
    "Input IGST",
    "Round Off",
)

RCM_CASH_LEDGER_SPECS: dict[str, tuple[str, str]] = {
    "CGST": ("2136", "Output CGST (RCM Cash)"),
    "SGST": ("2137", "Output SGST (RCM Cash)"),
    "IGST": ("2138", "Output IGST (RCM Cash)"),
    "CESS": ("2139", "Output Cess (RCM Cash)"),
}

INVOICE_SEQUENCE_CONFIG: dict[InvoiceType, tuple[str, str]] = {
    InvoiceType.SALES: ("INVOICE_SALES", "INV"),
    InvoiceType.PURCHASE: ("INVOICE_PURCHASE", "PINV"),
    InvoiceType.CREDIT_NOTE: ("CREDIT_NOTE", "CN"),
    InvoiceType.DEBIT_NOTE: ("DEBIT_NOTE", "DN"),
}


class InvoiceAlreadyCancelledError(AccountingError):
    status_code = 409
    error_code = "INVOICE_ALREADY_CANCELLED"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


async def _next_invoice_number(
    db: AsyncSession,
    company_id: int,
    fy: FiscalYear,
    invoice_type: InvoiceType,
) -> str:
    seq_key, prefix = INVOICE_SEQUENCE_CONFIG[invoice_type]
    insert_fn = pg_insert if _dialect_name(db) == "postgresql" else sqlite_insert
    stmt = (
        insert_fn(VoucherSequence)
        .values(
            company_id=company_id,
            fiscal_year_id=fy.id,
            voucher_type=seq_key,
            last_value=1,
        )
        .on_conflict_do_update(
            index_elements=["company_id", "fiscal_year_id", "voucher_type"],
            set_={"last_value": VoucherSequence.last_value + 1},
        )
        .returning(VoucherSequence.last_value)
    )
    seq = int((await db.execute(stmt)).scalar_one())
    return f"{prefix}/{_format_fy_code(fy)}/{seq:04d}"


async def _resolve_system_ledgers(
    db: AsyncSession, company_id: int
) -> dict[str, Ledger]:
    stmt = select(Ledger).where(
        Ledger.company_id == company_id,
        Ledger.name.in_(SYSTEM_LEDGER_NAMES),
    )
    rows = list((await db.execute(stmt)).scalars().all())
    by_name = {l.name: l for l in rows}
    missing = [name for name in SYSTEM_LEDGER_NAMES if name not in by_name]
    if missing:
        raise ResourceNotFoundError(
            f"Required system ledgers missing for company id={company_id}: {', '.join(missing)}. "
            "Run `python -m app.seed.dummy_company` first."
        )
    return by_name


async def _allocate_system_ledger_code(
    db: AsyncSession, company_id: int, preferred_code: str
) -> str:
    """Returns preferred_code if unused by another ledger in company, else generates unique code."""
    existing_codes = set(
        (
            await db.execute(
                select(Ledger.code).where(Ledger.company_id == company_id)
            )
        )
        .scalars()
        .all()
    )
    if preferred_code not in existing_codes:
        return preferred_code
    for suffix in range(1, 100):
        candidate = f"SYS-{preferred_code}-{suffix}"
        if candidate not in existing_codes:
            return candidate
    raise InvalidVoucherError(
        f"Unable to allocate unique system ledger code near '{preferred_code}'."
    )


async def _resolve_or_create_cess_ledger(
    db: AsyncSession, company_id: int, *, is_input: bool
) -> Ledger:
    target_name = "Input Cess" if is_input else "Output Cess"
    existing = (
        await db.execute(
            select(Ledger).where(
                Ledger.company_id == company_id, Ledger.name == target_name
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    group_name = "Current Assets" if is_input else "Duties & Taxes"
    grp = (
        await db.execute(
            select(AccountGroup).where(
                AccountGroup.company_id == company_id, AccountGroup.name == group_name
            )
        )
    ).scalar_one_or_none()
    if grp is None:
        raise ResourceNotFoundError(f"Account group '{group_name}' not found.")

    alloc_code = await _allocate_system_ledger_code(
        db, company_id, "2124" if is_input else "2135"
    )
    ledger = Ledger(
        company_id=company_id,
        group_id=grp.id,
        code=alloc_code,
        name=target_name,
        opening_balance=ZERO,
        opening_dr_cr="DR" if is_input else "CR",
        is_system_ledger=True,
        is_active=True,
    )
    db.add(ledger)
    await db.flush()
    return ledger


async def _resolve_or_create_rcm_ledger(
    db: AsyncSession, company_id: int, *, head: str
) -> Ledger:
    code, target_name = RCM_CASH_LEDGER_SPECS[head]
    existing = (
        await db.execute(
            select(Ledger).where(
                Ledger.company_id == company_id, Ledger.name == target_name
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    grp = (
        await db.execute(
            select(AccountGroup).where(
                AccountGroup.company_id == company_id,
                AccountGroup.name == "Duties & Taxes",
            )
        )
    ).scalar_one_or_none()
    if grp is None:
        raise ResourceNotFoundError("Account group 'Duties & Taxes' not found.")

    alloc_code = await _allocate_system_ledger_code(db, company_id, code)
    ledger = Ledger(
        company_id=company_id,
        group_id=grp.id,
        code=alloc_code,
        name=target_name,
        opening_balance=ZERO,
        opening_dr_cr="CR",
        is_system_ledger=True,
        is_active=True,
    )
    db.add(ledger)
    await db.flush()
    return ledger


async def _load_invoice_detail(
    db: AsyncSession, company_id: int, invoice_id: int
) -> tuple[Invoice, Company, Ledger]:
    company = await _get_company(db, company_id)
    stmt = (
        select(Invoice)
        .options(
            selectinload(Invoice.voucher).selectinload(Voucher.lines),
            selectinload(Invoice.tds_section),
            selectinload(Invoice.lines).selectinload(InvoiceLine.item),
            selectinload(Invoice.lines).selectinload(InvoiceLine.godown),
            selectinload(Invoice.lines).selectinload(InvoiceLine.unit),
            selectinload(Invoice.lines).selectinload(InvoiceLine.tax_slab),
        )
        .where(Invoice.id == invoice_id, Invoice.company_id == company.id)
        .execution_options(populate_existing=True)
    )
    invoice = (await db.execute(stmt)).scalar_one_or_none()
    if invoice is None:
        raise ResourceNotFoundError(f"Invoice id={invoice_id} not found.")
    party = await db.get(Ledger, invoice.party_ledger_id)
    if party is None:
        raise ResourceNotFoundError(f"Party ledger id={invoice.party_ledger_id} not found.")
    return invoice, company, party


def _voucher_audit_snapshot(
    voucher: Voucher,
    ledgers_by_id: dict[int, Ledger] | None = None,
) -> dict:
    lines_sorted = sorted(
        list(voucher.lines or []),
        key=lambda ln: (
            int(ln.ledger_id),
            quantize_money(ln.debit_amount),
            quantize_money(ln.credit_amount),
            ln.line_narration or "",
        ),
    )
    total_dr = ZERO
    total_cr = ZERO
    lines_snap: list[dict] = []
    for ln in lines_sorted:
        dr = quantize_money(ln.debit_amount)
        cr = quantize_money(ln.credit_amount)
        total_dr = quantize_money(total_dr + dr)
        total_cr = quantize_money(total_cr + cr)
        ldg = ledgers_by_id.get(int(ln.ledger_id)) if ledgers_by_id is not None else None
        if ldg is None and "ledger" not in sa_inspect(ln).unloaded:
            ldg = ln.ledger
        lines_snap.append(
            {
                "ledger_id": int(ln.ledger_id),
                "ledger_code": ldg.code if ldg else "",
                "ledger_name": ldg.name if ldg else "",
                "debit_amount": f"{dr:.4f}",
                "credit_amount": f"{cr:.4f}",
                "line_narration": ln.line_narration,
            }
        )
    return {
        "voucher_number": voucher.voucher_number,
        "voucher_type": voucher.voucher_type,
        "voucher_date": voucher.voucher_date,
        "reference_no": voucher.reference_no,
        "narration": voucher.narration,
        "status": voucher.status,
        "reversed_voucher_id": voucher.reversed_voucher_id,
        "version_seq": int(getattr(voucher, "version_seq", 1) or 1),
        "total_debit": f"{quantize_money(total_dr):.4f}",
        "total_credit": f"{quantize_money(total_cr):.4f}",
        "lines": lines_snap,
    }


async def _capture_voucher_snapshot(db: AsyncSession, voucher: Voucher) -> dict:
    target = voucher
    if "lines" in sa_inspect(target).unloaded:
        loaded = (
            await db.execute(
                select(Voucher)
                .options(selectinload(Voucher.lines))
                .where(Voucher.id == target.id)
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if loaded is not None:
            target = loaded
    ledger_ids = {int(ln.ledger_id) for ln in (target.lines or [])}
    ledgers_by_id: dict[int, Ledger] = {}
    if ledger_ids:
        rows = (
            await db.execute(select(Ledger).where(Ledger.id.in_(ledger_ids)))
        ).scalars().all()
        ledgers_by_id = {int(row.id): row for row in rows}
    return _voucher_audit_snapshot(target, ledgers_by_id)


def _invoice_audit_snapshot(invoice: Invoice) -> dict:
    return {
        "invoice_number": invoice.invoice_number,
        "invoice_type": invoice.invoice_type,
        "supply_type": invoice.supply_type,
        "invoice_date": invoice.invoice_date,
        "due_date": invoice.due_date,
        "party_ledger_id": invoice.party_ledger_id,
        "party_name": invoice.party_name_snapshot,
        "party_gstin": invoice.party_gstin_snapshot,
        "origin_state_code": invoice.origin_state_code,
        "place_of_supply": invoice.place_of_supply,
        "is_inter_state": bool(invoice.is_inter_state),
        "is_rcm": bool(invoice.is_rcm),
        "is_itc_eligible": bool(invoice.is_itc_eligible),
        "tds_section_id": invoice.tds_section_id,
        "tds_section_code": invoice.tds_section.section_code if invoice.tds_section else None,
        "tds_amount": quantize_money(invoice.tds_amount),
        "original_invoice_id": invoice.original_invoice_id,
        "supplier_invoice_no": invoice.supplier_invoice_no,
        "supplier_invoice_date": invoice.supplier_invoice_date,
        "subtotal": quantize_money(invoice.subtotal),
        "total_discount": quantize_money(invoice.total_discount),
        "taxable_total": quantize_money(invoice.taxable_total),
        "cgst_total": quantize_money(invoice.cgst_total),
        "sgst_total": quantize_money(invoice.sgst_total),
        "igst_total": quantize_money(invoice.igst_total),
        "cess_total": quantize_money(invoice.cess_total),
        "tax_total": quantize_money(invoice.tax_total),
        "round_off": quantize_money(invoice.round_off),
        "grand_total": quantize_money(invoice.grand_total),
        "total_cogs": quantize_money(invoice.total_cogs),
        "status": invoice.status,
        "narration": invoice.narration,
        "cancellation_reason": invoice.cancellation_reason,
        "voucher_number": invoice.voucher.voucher_number if invoice.voucher else None,
        "version_seq": int(getattr(invoice, "version_seq", 1) or 1),
        "lines": [
            {
                "line_no": ln.line_no,
                "item_sku": ln.item.sku if ln.item else None,
                "description": ln.description,
                "godown_code": ln.godown.code if ln.godown else None,
                "hsn_sac_code": ln.hsn_sac_code,
                "uqc_code": ln.uqc_code,
                "quantity": quantize_money(ln.quantity),
                "unit_price": quantize_money(ln.unit_price),
                "discount_pct": quantize_money(ln.discount_pct),
                "discount_amount": quantize_money(ln.discount_amount),
                "taxable_amount": quantize_money(ln.taxable_amount),
                "cgst_amount": quantize_money(ln.cgst_amount),
                "sgst_amount": quantize_money(ln.sgst_amount),
                "igst_amount": quantize_money(ln.igst_amount),
                "cess_amount": quantize_money(ln.cess_amount),
                "line_total": quantize_money(ln.line_total),
                "line_cogs": quantize_money(ln.line_cogs),
                "is_itc_eligible": bool(ln.is_itc_eligible),
            }
            for ln in sorted(invoice.lines, key=lambda r: r.line_no)
        ],
    }


def _serialize_invoice_detail(
    invoice: Invoice, company: Company, party: Ledger
) -> InvoiceDetailRead:
    line_reads: list[InvoiceLineRead] = []
    calc_lines_for_hsn: list[GstLineComputed] = []

    for ln in invoice.lines:
        cgst_r = quantize_money(ln.cgst_rate)
        sgst_r = quantize_money(ln.sgst_rate)
        igst_r = quantize_money(ln.igst_rate)
        cess_r = quantize_money(ln.cess_rate)
        cgst_a = quantize_money(ln.cgst_amount)
        sgst_a = quantize_money(ln.sgst_amount)
        igst_a = quantize_money(ln.igst_amount)
        cess_a = quantize_money(ln.cess_amount)
        taxable_a = quantize_money(ln.taxable_amount)
        tax_a = quantize_money(cgst_a + sgst_a + igst_a + cess_a)

        calc_lines_for_hsn.append(
            GstLineComputed(
                hsn_sac_code=ln.hsn_sac_code,
                uqc_code=ln.uqc_code,
                quantity=quantize_money(ln.quantity),
                unit_price=quantize_money(ln.unit_price),
                gross_amount=quantize_money(taxable_a + quantize_money(ln.discount_amount)),
                discount_pct=quantize_money(ln.discount_pct),
                discount_amount=quantize_money(ln.discount_amount),
                taxable_amount=taxable_a,
                is_inter_state=invoice.is_inter_state,
                cgst_rate=cgst_r,
                sgst_rate=sgst_r,
                igst_rate=igst_r,
                cess_rate=cess_r,
                cgst_amount=cgst_a,
                sgst_amount=sgst_a,
                igst_amount=igst_a,
                cess_amount=cess_a,
                tax_amount=tax_a,
                line_total=quantize_money(ln.line_total),
            )
        )

        line_reads.append(
            InvoiceLineRead(
                id=ln.id,
                line_no=ln.line_no,
                item_id=ln.item_id,
                item_sku=ln.item.sku if ln.item else None,
                item_type=ItemType(ln.item.item_type) if ln.item else None,
                godown_id=ln.godown_id,
                godown_code=ln.godown.code if ln.godown else None,
                godown_name=ln.godown.name if ln.godown else None,
                account_ledger_id=ln.account_ledger_id,
                description=ln.description,
                hsn_sac_code=ln.hsn_sac_code,
                unit_id=ln.unit_id,
                unit_symbol=ln.unit.symbol if ln.unit else None,
                uqc_code=ln.uqc_code,
                quantity=quantize_money(ln.quantity),
                unit_price=quantize_money(ln.unit_price),
                discount_pct=quantize_money(ln.discount_pct),
                discount_amount=quantize_money(ln.discount_amount),
                taxable_amount=taxable_a,
                tax_slab_id=ln.tax_slab_id,
                tax_slab_code=ln.tax_slab.code if ln.tax_slab else None,
                tax_slab_name=ln.tax_slab.name if ln.tax_slab else None,
                cgst_rate=cgst_r,
                sgst_rate=sgst_r,
                igst_rate=igst_r,
                cess_rate=cess_r,
                cgst_amount=cgst_a,
                sgst_amount=sgst_a,
                igst_amount=igst_a,
                cess_amount=cess_a,
                line_total=quantize_money(ln.line_total),
                line_cogs=quantize_money(ln.line_cogs),
                is_itc_eligible=bool(ln.is_itc_eligible),
                batch_ref=ln.batch_ref,
                expiry_date=ln.expiry_date,
            )
        )

    hsn_rows = [
        HsnSummaryRowRead(
            hsn_sac_code=h.hsn_sac_code,
            uqc_code=h.uqc_code,
            taxable_amount=h.taxable_amount,
            cgst_rate=h.cgst_rate,
            cgst_amount=h.cgst_amount,
            sgst_rate=h.sgst_rate,
            sgst_amount=h.sgst_amount,
            igst_rate=h.igst_rate,
            igst_amount=h.igst_amount,
            cess_rate=h.cess_rate,
            cess_amount=h.cess_amount,
            total_tax=h.total_tax,
        )
        for h in build_hsn_summary(calc_lines_for_hsn)
    ]

    return InvoiceDetailRead(
        id=invoice.id,
        company_id=invoice.company_id,
        fiscal_year_id=invoice.fiscal_year_id,
        voucher_id=invoice.voucher_id,
        voucher_number=invoice.voucher.voucher_number if invoice.voucher else None,
        invoice_number=invoice.invoice_number,
        invoice_type=InvoiceType(invoice.invoice_type),
        supply_type=SupplyType(invoice.supply_type),
        invoice_date=invoice.invoice_date,
        due_date=invoice.due_date,
        party_ledger_id=invoice.party_ledger_id,
        party_name_snapshot=invoice.party_name_snapshot,
        party_gstin_snapshot=invoice.party_gstin_snapshot,
        party_state_code_snapshot=invoice.party_state_code_snapshot,
        origin_state_code=invoice.origin_state_code,
        place_of_supply=invoice.place_of_supply,
        is_inter_state=invoice.is_inter_state,
        is_rcm=invoice.is_rcm,
        is_itc_eligible=bool(invoice.is_itc_eligible),
        irn=invoice.irn,
        ack_no=invoice.ack_no,
        ack_date=invoice.ack_date,
        signed_qr_code=invoice.signed_qr_code,
        tds_section_id=invoice.tds_section_id,
        tds_section_code=invoice.tds_section.section_code if invoice.tds_section else None,
        tds_amount=quantize_money(invoice.tds_amount),
        net_payable_amount=max(
            ZERO,
            quantize_money(quantize_money(invoice.grand_total) - quantize_money(invoice.tds_amount)),
        ),
        original_invoice_id=invoice.original_invoice_id,
        supplier_invoice_no=invoice.supplier_invoice_no,
        supplier_invoice_date=invoice.supplier_invoice_date,
        subtotal=quantize_money(invoice.subtotal),
        total_discount=quantize_money(invoice.total_discount),
        taxable_total=quantize_money(invoice.taxable_total),
        cgst_total=quantize_money(invoice.cgst_total),
        sgst_total=quantize_money(invoice.sgst_total),
        igst_total=quantize_money(invoice.igst_total),
        cess_total=quantize_money(invoice.cess_total),
        tax_total=quantize_money(invoice.tax_total),
        round_off=quantize_money(invoice.round_off),
        grand_total=quantize_money(invoice.grand_total),
        total_cogs=quantize_money(invoice.total_cogs),
        status=InvoiceStatus(invoice.status),
        version_seq=int(getattr(invoice, "version_seq", 1) or 1),
        narration=invoice.narration,
        cancelled_at=invoice.cancelled_at,
        cancellation_reason=invoice.cancellation_reason,
        created_at=invoice.created_at,
        updated_at=invoice.updated_at,
        lines=line_reads,
        hsn_summary=hsn_rows,
        amount_in_words=amount_to_indian_words(quantize_money(invoice.grand_total)),
        seller_snapshot=SellerSnapshotRead(
            legal_name=company.legal_name,
            name=company.name,
            gstin=company.gstin,
            state_code=company.state_code,
            country_code=company.country_code,
            base_currency=company.base_currency,
        ),
        party_snapshot=PartySnapshotRead(
            ledger_id=party.id,
            ledger_code=party.code,
            name=invoice.party_name_snapshot,
            gstin=invoice.party_gstin_snapshot,
            state_code=invoice.party_state_code_snapshot,
        ),
    )


async def _resolve_return_layers(
    db: AsyncSession,
    *,
    company_id: int,
    original_invoice_id: int,
    item_id: int,
    return_qty: Decimal,
    exclude_invoice_id: int,
    already_in_this_note: Decimal = ZERO,
) -> list[tuple[Decimal, Decimal, Decimal]]:
    """
    Returns (qty, unit_cost, exact_total_cost) layers to restore, newest-consumed first,
    telescoped strictly against FifoLotAllocation.total_cost so partial or 100% returns
    reverse COGS with zero 0.0001 drift across any split partition.
    """
    rows = (
        await db.execute(
            select(
                FifoLotAllocation.qty_allocated,
                FifoLotAllocation.unit_cost,
                FifoLotAllocation.total_cost,
            )
            .join(StockMovement, FifoLotAllocation.stock_movement_id == StockMovement.id)
            .where(
                StockMovement.company_id == company_id,
                StockMovement.invoice_id == original_invoice_id,
                StockMovement.item_id == item_id,
                StockMovement.direction == StockDirection.OUT.value,
                FifoLotAllocation.is_reversed.is_(False),
            )
            .order_by(StockMovement.id.asc(), FifoLotAllocation.id.asc())
        )
    ).all()
    layers = [
        (quantize_money(qa), quantize_money(uc), quantize_money(tc))
        for qa, uc, tc in rows
    ]
    sold = quantize_money(sum((lq for lq, _, _ in layers), ZERO))

    prior_rows = (
        await db.execute(
            select(
                InvoiceLine.quantity,
                InvoiceLine.unit_id,
                UnitOfMeasure.base_unit_id,
                UnitOfMeasure.conversion_factor,
            )
            .join(Invoice, InvoiceLine.invoice_id == Invoice.id)
            .outerjoin(UnitOfMeasure, InvoiceLine.unit_id == UnitOfMeasure.id)
            .where(
                Invoice.company_id == company_id,
                Invoice.original_invoice_id == original_invoice_id,
                Invoice.invoice_type == InvoiceType.CREDIT_NOTE.value,
                Invoice.status == InvoiceStatus.POSTED.value,
                Invoice.id != exclude_invoice_id,
                InvoiceLine.item_id == item_id,
            )
        )
    ).all()
    item_obj = await db.get(InventoryItem, item_id)
    base_unit_id = item_obj.unit_id if item_obj is not None else None
    prior_stock_qtys = [
        quantize_money(
            quantize_money(qty_v)
            * (
                quantize_money(conv_v)
                if (uid is not None and base_unit_id is not None and buid == base_unit_id and conv_v is not None)
                else Decimal("1.0000")
            )
        )
        for qty_v, uid, buid, conv_v in prior_rows
    ]
    already = quantize_money(sum(prior_stock_qtys, ZERO) + already_in_this_note)
    if quantize_money(already + return_qty) > sold:
        raise InvalidVoucherError(
            f"Return qty {return_qty} exceeds sold {sold} minus already returned {already}."
        )

    skip = already
    need = quantize_money(return_qty)
    out: list[tuple[Decimal, Decimal, Decimal]] = []
    for lq, lc, l_total in reversed(layers):
        if skip >= lq:
            skip = quantize_money(skip - lq)
            continue
        avail = quantize_money(lq - skip)
        take = min(avail, need)
        end_qty = quantize_money(skip + take)
        cost_before = (
            quantize_money(l_total * skip / lq) if skip > ZERO and lq > ZERO else ZERO
        )
        cost_after = (
            l_total if end_qty == lq else quantize_money(l_total * end_qty / lq)
        )
        take_cost = quantize_money(cost_after - cost_before)
        skip = ZERO
        eff_uc = quantize_money(take_cost / take) if take > ZERO else lc
        out.append((take, eff_uc, take_cost))
        need = quantize_money(need - take)
        if need <= ZERO:
            break
    return out


async def _assert_note_value_cap(
    db: AsyncSession,
    *,
    company_id: int,
    original_invoice: Invoice,
    note: Invoice,
) -> None:
    """CGST Sec 34: Credit/Debit Note cannot pre-date or exceed original taxable value."""
    if note.invoice_date < original_invoice.invoice_date:
        raise InvalidVoucherError(
            f"{note.invoice_type} date ({note.invoice_date.isoformat()}) cannot precede "
            f"original invoice date ({original_invoice.invoice_date.isoformat()})."
        )
    prior_taxables = (
        await db.execute(
            select(Invoice.taxable_total).where(
                Invoice.company_id == company_id,
                Invoice.original_invoice_id == original_invoice.id,
                Invoice.invoice_type == note.invoice_type,
                Invoice.status == InvoiceStatus.POSTED.value,
                Invoice.id != note.id,
            )
        )
    ).scalars().all()
    already_val = quantize_money(sum((quantize_money(v) for v in prior_taxables), ZERO))
    orig_val = quantize_money(original_invoice.taxable_total)
    if quantize_money(already_val + quantize_money(note.taxable_total)) > orig_val:
        raise InvalidVoucherError(
            f"Cumulative {note.invoice_type} taxable value exceeds original invoice "
            f"taxable_total ({orig_val})."
        )


async def _assert_item_return_qty_cap(
    db: AsyncSession,
    *,
    company_id: int,
    original_invoice_id: int,
    note_type: InvoiceType,
    item_id: int,
    return_qty: Decimal,
    exclude_invoice_id: int,
    already_in_this_note: Decimal = ZERO,
) -> None:
    """Caps cumulative Credit Note / Debit Note item quantity against original invoice."""
    item_obj = await db.get(InventoryItem, item_id)
    base_unit_id = item_obj.unit_id if item_obj is not None else None

    def _sum_stock_qtys(rows: list[tuple[Decimal, int | None, int | None, Decimal | None]]) -> Decimal:
        total = ZERO
        for qty_v, uid, buid, conv_v in rows:
            factor = (
                quantize_money(conv_v)
                if (uid is not None and base_unit_id is not None and buid == base_unit_id and conv_v is not None)
                else Decimal("1.0000")
            )
            total = quantize_money(total + quantize_money(quantize_money(qty_v) * factor))
        return total

    orig_rows = (
        await db.execute(
            select(
                InvoiceLine.quantity,
                InvoiceLine.unit_id,
                UnitOfMeasure.base_unit_id,
                UnitOfMeasure.conversion_factor,
            )
            .outerjoin(UnitOfMeasure, InvoiceLine.unit_id == UnitOfMeasure.id)
            .where(
                InvoiceLine.invoice_id == original_invoice_id,
                InvoiceLine.item_id == item_id,
            )
        )
    ).all()
    orig_qty = _sum_stock_qtys(orig_rows)

    prior_rows = (
        await db.execute(
            select(
                InvoiceLine.quantity,
                InvoiceLine.unit_id,
                UnitOfMeasure.base_unit_id,
                UnitOfMeasure.conversion_factor,
            )
            .join(Invoice, InvoiceLine.invoice_id == Invoice.id)
            .outerjoin(UnitOfMeasure, InvoiceLine.unit_id == UnitOfMeasure.id)
            .where(
                Invoice.company_id == company_id,
                Invoice.original_invoice_id == original_invoice_id,
                Invoice.invoice_type == note_type.value,
                Invoice.status == InvoiceStatus.POSTED.value,
                Invoice.id != exclude_invoice_id,
                InvoiceLine.item_id == item_id,
            )
        )
    ).all()
    already = quantize_money(_sum_stock_qtys(prior_rows) + already_in_this_note)
    if quantize_money(already + return_qty) > orig_qty:
        raise InvalidVoucherError(
            f"Return qty {return_qty} exceeds original invoice qty {orig_qty} minus already returned {already}."
        )


async def _post_invoice_internal(
    db: AsyncSession,
    *,
    company: Company,
    fy: FiscalYear,
    invoice: Invoice,
    existing_voucher: Voucher | None = None,
    edit_reason: str | None = None,
) -> None:
    """
    Executes stock receipts/issues and creates + posts the 1-to-1 balanced Double-Entry
    Voucher inside the caller's active write transaction.
    """
    _assert_period_open(fy, invoice.invoice_date)
    if quantize_money(invoice.grand_total) <= ZERO:
        raise InvalidVoucherError(
            "Posted invoice grand_total must be greater than 0.0000."
        )

    sys_ledgers = await _resolve_system_ledgers(db, company.id)

    # Pre-load referenced items and units for all lines
    item_ids = {ln.item_id for ln in invoice.lines if ln.item_id is not None}
    items_by_id: dict[int, InventoryItem] = {}
    if item_ids:
        item_rows = (
            await db.execute(
                select(InventoryItem)
                .options(selectinload(InventoryItem.unit))
                .where(
                    InventoryItem.company_id == company.id,
                    InventoryItem.id.in_(item_ids),
                )
            )
        ).scalars().all()
        items_by_id = {i.id: i for i in item_rows}

    line_unit_ids = {ln.unit_id for ln in invoice.lines if ln.unit_id is not None}
    units_by_id: dict[int, UnitOfMeasure] = {}
    if line_unit_ids:
        unit_rows = (
            await db.execute(
                select(UnitOfMeasure).where(
                    UnitOfMeasure.company_id == company.id,
                    UnitOfMeasure.id.in_(line_unit_ids),
                )
            )
        ).scalars().all()
        units_by_id = {u.id: u for u in unit_rows}

    def _stock_qty_for_line(ln: InvoiceLine, item: InventoryItem) -> Decimal:
        raw_qty = quantize_money(ln.quantity)
        if ln.unit_id is None or ln.unit_id == item.unit_id:
            return raw_qty
        chosen = units_by_id.get(ln.unit_id)
        if chosen is not None and chosen.base_unit_id == item.unit_id:
            return quantize_money(raw_qty * quantize_money(chosen.conversion_factor))
        return raw_qty

    # Aggregate double-entry legs by (ledger_id, side) -> (Decimal, list[str])
    gl_legs: dict[tuple[int, str], tuple[Decimal, list[str]]] = {}

    def _add_leg(ledger_id: int, side: str, amount: Decimal, note: str) -> None:
        q = quantize_money(amount)
        if q <= ZERO:
            return
        key = (ledger_id, side)
        prev_amt, notes = gl_legs.get(key, (ZERO, []))
        if note and note not in notes:
            notes.append(note)
        gl_legs[key] = (quantize_money(prev_amt + q), notes)

    inv_type = InvoiceType(invoice.invoice_type)
    total_cogs = ZERO
    pending_tds_calc = None
    tds_section_obj: TdsSection | None = None

    if inv_type == InvoiceType.SALES:
        _add_leg(
            invoice.party_ledger_id,
            "DR",
            quantize_money(invoice.grand_total),
            f"Receivable against {invoice.invoice_number}",
        )
        for ln in invoice.lines:
            item = items_by_id.get(ln.item_id) if ln.item_id is not None else None
            sales_lid = (
                ln.account_ledger_id
                or (item.sales_ledger_id if item else None)
                or sys_ledgers["Sales Account"].id
            )
            _add_leg(
                sales_lid,
                "CR",
                quantize_money(ln.taxable_amount),
                f"Sales ({ln.description[:40]})",
            )
            if item is not None and item.item_type == ItemType.GOODS.value:
                if ln.godown_id is None:
                    raise InvalidVoucherError(
                        f"Line #{ln.line_no} ({item.sku}): godown_id is required for GOODS."
                    )
                stock_qty = _stock_qty_for_line(ln, item)
                _mov, cogs = await inventory_service.issue_stock(
                    db,
                    company_id=company.id,
                    item=item,
                    godown_id=ln.godown_id,
                    qty=stock_qty,
                    movement_date=invoice.invoice_date,
                    reason=MovementReason.SALE,
                    invoice_id=invoice.id,
                    invoice_line_id=ln.id,
                )
                ln.line_cogs = cogs
                total_cogs = quantize_money(total_cogs + cogs)
                if cogs > ZERO:
                    cogs_lid = item.cogs_ledger_id or sys_ledgers["Cost of Goods Sold"].id
                    inv_lid = item.inventory_ledger_id or sys_ledgers["Stock-in-Hand"].id
                    _add_leg(cogs_lid, "DR", cogs, f"COGS ({item.sku})")
                    _add_leg(inv_lid, "CR", cogs, f"Stock outward ({item.sku})")

        # D1: under RCM the recipient self-assesses; supplier posts NO output tax legs.
        if not invoice.is_rcm:
            _add_leg(
                sys_ledgers["Output CGST"].id,
                "CR",
                quantize_money(invoice.cgst_total),
                "Output CGST",
            )
            _add_leg(
                sys_ledgers["Output SGST"].id,
                "CR",
                quantize_money(invoice.sgst_total),
                "Output SGST",
            )
            _add_leg(
                sys_ledgers["Output IGST"].id,
                "CR",
                quantize_money(invoice.igst_total),
                "Output IGST",
            )
            if quantize_money(invoice.cess_total) > ZERO:
                cess_ledger = await _resolve_or_create_cess_ledger(
                    db, company.id, is_input=False
                )
                _add_leg(
                    cess_ledger.id,
                    "CR",
                    quantize_money(invoice.cess_total),
                    "Output Cess",
                )

        ro = quantize_money(invoice.round_off)
        if ro > ZERO:
            _add_leg(sys_ledgers["Round Off"].id, "CR", ro, "Invoice round-off (+)")
        elif ro < ZERO:
            _add_leg(sys_ledgers["Round Off"].id, "DR", abs(ro), "Invoice round-off (-)")

    elif inv_type == InvoiceType.PURCHASE:
        elig_cgst = ZERO
        elig_sgst = ZERO
        elig_igst = ZERO
        elig_cess = ZERO

        for ln in invoice.lines:
            item = items_by_id.get(ln.item_id) if ln.item_id is not None else None
            taxable = quantize_money(ln.taxable_amount)
            qty = quantize_money(ln.quantity)
            line_tax = quantize_money(
                quantize_money(ln.cgst_amount)
                + quantize_money(ln.sgst_amount)
                + quantize_money(ln.igst_amount)
                + quantize_money(ln.cess_amount)
            )
            if bool(invoice.is_itc_eligible) and bool(ln.is_itc_eligible):
                elig_cgst = quantize_money(elig_cgst + quantize_money(ln.cgst_amount))
                elig_sgst = quantize_money(elig_sgst + quantize_money(ln.sgst_amount))
                elig_igst = quantize_money(elig_igst + quantize_money(ln.igst_amount))
                elig_cess = quantize_money(elig_cess + quantize_money(ln.cess_amount))
                cost_basis = taxable
            else:
                # G1 (Sec 17(5) blocked ITC): tax becomes part of asset/expense cost.
                cost_basis = quantize_money(taxable + line_tax)

            if item is not None and item.item_type == ItemType.GOODS.value:
                if ln.godown_id is None:
                    raise InvalidVoucherError(
                        f"Line #{ln.line_no} ({item.sku}): godown_id is required for GOODS."
                    )
                inv_lid = item.inventory_ledger_id or sys_ledgers["Stock-in-Hand"].id
                # D10: Prevent diverting GOODS stock asset out of perpetual inventory ledger.
                if ln.account_ledger_id is not None and ln.account_ledger_id != inv_lid:
                    raise InvalidVoucherError(
                        f"Line #{ln.line_no} ({item.sku}): GOODS lines post to the item's inventory "
                        "ledger; account_ledger_id override is not allowed in perpetual inventory."
                    )
                stock_qty = _stock_qty_for_line(ln, item)
                landed_unit_cost = (cost_basis / stock_qty).quantize(
                    MONEY_QUANT, rounding=ROUND_HALF_UP
                )
                _lot, mov = await inventory_service.receive_stock(
                    db,
                    company_id=company.id,
                    item=item,
                    godown_id=ln.godown_id,
                    qty=stock_qty,
                    unit_cost=landed_unit_cost,
                    received_date=invoice.invoice_date,
                    reason=MovementReason.PURCHASE,
                    source_invoice_id=invoice.id,
                    source_invoice_line_id=ln.id,
                    batch_ref=ln.batch_ref,
                    expiry_date=ln.expiry_date,
                    line_no=ln.line_no,
                )
                in_cost = quantize_money(mov.total_cost) if mov else cost_basis
                _add_leg(inv_lid, "DR", in_cost, f"Stock inward ({item.sku})")
                cost_diff = quantize_money(cost_basis - in_cost)
                pur_lid = item.purchase_ledger_id or sys_ledgers["Purchase Account"].id
                if cost_diff > ZERO:
                    _add_leg(pur_lid, "DR", cost_diff, "Purchase rounding variance")
                elif cost_diff < ZERO:
                    _add_leg(pur_lid, "CR", abs(cost_diff), "Purchase rounding variance")
            else:
                pur_lid = (
                    ln.account_ledger_id
                    or (item.purchase_ledger_id if item else None)
                    or sys_ledgers["Purchase Account"].id
                )
                _add_leg(
                    pur_lid,
                    "DR",
                    cost_basis,
                    f"Purchase ({ln.description[:40]})"
                    + (
                        " [Sec 17(5) Blocked ITC]"
                        if not (bool(invoice.is_itc_eligible) and bool(ln.is_itc_eligible))
                        else ""
                    ),
                )

        _add_leg(sys_ledgers["Input CGST"].id, "DR", elig_cgst, "Input CGST")
        _add_leg(sys_ledgers["Input SGST"].id, "DR", elig_sgst, "Input SGST")
        _add_leg(sys_ledgers["Input IGST"].id, "DR", elig_igst, "Input IGST")
        if elig_cess > ZERO:
            cess_in = await _resolve_or_create_cess_ledger(
                db, company.id, is_input=True
            )
            _add_leg(cess_in.id, "DR", elig_cess, "Input Cess")

        ro = quantize_money(invoice.round_off)
        if ro > ZERO:
            _add_leg(sys_ledgers["Round Off"].id, "DR", ro, "Invoice round-off (+)")
        elif ro < ZERO:
            _add_leg(sys_ledgers["Round Off"].id, "CR", abs(ro), "Invoice round-off (-)")

        gross_vendor_payable = quantize_money(invoice.grand_total)
        tds_amt = ZERO
        if invoice.tds_section_id is not None:
            tds_section_obj = (
                await db.execute(
                    select(TdsSection).where(
                        TdsSection.id == invoice.tds_section_id,
                        TdsSection.company_id == company.id,
                    )
                )
            ).scalar_one_or_none()
            if tds_section_obj is None:
                raise ResourceNotFoundError(
                    f"TDS Section id={invoice.tds_section_id} not found."
                )
            vendor_ledger = await db.get(Ledger, invoice.party_ledger_id)
            if vendor_ledger is None:
                raise ResourceNotFoundError(
                    f"Vendor ledger id={invoice.party_ledger_id} not found."
                )
            pending_tds_calc = await compute_tds_in_tx(
                db,
                company_id=company.id,
                fiscal_year_id=fy.id,
                vendor_ledger=vendor_ledger,
                section=tds_section_obj,
                gross_amount=quantize_money(invoice.taxable_total),
                deduction_date=invoice.invoice_date,
                exclude_invoice_id=invoice.id,
            )
            tds_amt = quantize_money(pending_tds_calc.tds_amount)
            if tds_amt > gross_vendor_payable:
                raise InvalidVoucherError(
                    f"Computed TDS ({tds_amt}) exceeds invoice payable ({gross_vendor_payable})."
                )
            invoice.tds_amount = tds_amt

        net_vendor_payable = quantize_money(gross_vendor_payable - tds_amt)
        _add_leg(
            invoice.party_ledger_id,
            "CR",
            net_vendor_payable,
            (
                f"Payable against {invoice.invoice_number} (Net of TDS)"
                if tds_amt > ZERO
                else f"Payable against {invoice.invoice_number}"
            ),
        )
        if tds_amt > ZERO and tds_section_obj is not None:
            _add_leg(
                tds_section_obj.tds_payable_ledger_id,
                "CR",
                tds_amt,
                f"TDS u/s {tds_section_obj.section_code} @ {pending_tds_calc.rate}%",
            )
        if invoice.is_rcm:
            # Head-wise RCM Cash liabilities (GSTR-3B 3.1(d) + electronic cash ledger).
            for head, amt, label in (
                ("CGST", quantize_money(invoice.cgst_total), "Self-assessed RCM CGST payable"),
                ("SGST", quantize_money(invoice.sgst_total), "Self-assessed RCM SGST payable"),
                ("IGST", quantize_money(invoice.igst_total), "Self-assessed RCM IGST payable"),
                ("CESS", quantize_money(invoice.cess_total), "Self-assessed RCM Cess payable"),
            ):
                if amt > ZERO:
                    rcm_lid = await _resolve_or_create_rcm_ledger(db, company.id, head=head)
                    _add_leg(rcm_lid.id, "CR", amt, label)

    elif inv_type == InvoiceType.CREDIT_NOTE:
        if invoice.original_invoice_id is None:
            raise InvalidVoucherError(
                "Credit Note must reference original_invoice_id (CGST Sec 34, Rule 53(1A))."
            )
        orig_for_cn = await db.get(Invoice, invoice.original_invoice_id)
        if orig_for_cn is None:
            raise ResourceNotFoundError(
                f"Original invoice id={invoice.original_invoice_id} not found."
            )
        await _assert_note_value_cap(
            db,
            company_id=company.id,
            original_invoice=orig_for_cn,
            note=invoice,
        )
        returned_here: dict[int, Decimal] = {}
        returned_svc_here: dict[int, Decimal] = {}

        for ln in invoice.lines:
            item = items_by_id.get(ln.item_id) if ln.item_id is not None else None
            ret_lid = ln.account_ledger_id or sys_ledgers["Sales Returns"].id
            _add_leg(
                ret_lid,
                "DR",
                quantize_money(ln.taxable_amount),
                f"Sales Return ({ln.description[:40]})",
            )
            qty_ret = (
                _stock_qty_for_line(ln, item)
                if item is not None
                else quantize_money(ln.quantity)
            )
            if item is not None and item.item_type == ItemType.GOODS.value:
                if ln.godown_id is None:
                    raise InvalidVoucherError(
                        f"Line #{ln.line_no} ({item.sku}): godown_id is required for GOODS."
                    )
                layers = await _resolve_return_layers(
                    db,
                    company_id=company.id,
                    original_invoice_id=invoice.original_invoice_id,
                    item_id=item.id,
                    return_qty=qty_ret,
                    exclude_invoice_id=invoice.id,
                    already_in_this_note=returned_here.get(item.id, ZERO),
                )
                returned_here[item.id] = quantize_money(
                    returned_here.get(item.id, ZERO) + qty_ret
                )
                ret_cost = ZERO
                for n, (lq, lc, lt) in enumerate(layers, start=1):
                    _lot, mov = await inventory_service.receive_stock(
                        db,
                        company_id=company.id,
                        item=item,
                        godown_id=ln.godown_id,
                        qty=lq,
                        unit_cost=lc,
                        received_date=invoice.invoice_date,
                        reason=MovementReason.SALES_RETURN,
                        source_invoice_id=invoice.id,
                        source_invoice_line_id=ln.id,
                        batch_ref=f"RET-{invoice.invoice_number}-{ln.line_no}-{n}",
                        expiry_date=ln.expiry_date,
                        line_no=ln.line_no,
                        exact_total_cost=lt,
                    )
                    ret_cost = quantize_money(
                        ret_cost + (quantize_money(mov.total_cost) if mov else ZERO)
                    )
                ln.line_cogs = ret_cost
                total_cogs = quantize_money(total_cogs + ret_cost)
                if ret_cost > ZERO:
                    inv_lid = item.inventory_ledger_id or sys_ledgers["Stock-in-Hand"].id
                    cogs_lid = item.cogs_ledger_id or sys_ledgers["Cost of Goods Sold"].id
                    _add_leg(inv_lid, "DR", ret_cost, f"Sales return stock ({item.sku})")
                    _add_leg(cogs_lid, "CR", ret_cost, f"COGS reversal ({item.sku})")
            elif item is not None:
                await _assert_item_return_qty_cap(
                    db,
                    company_id=company.id,
                    original_invoice_id=invoice.original_invoice_id,
                    note_type=InvoiceType.CREDIT_NOTE,
                    item_id=item.id,
                    return_qty=qty_ret,
                    exclude_invoice_id=invoice.id,
                    already_in_this_note=returned_svc_here.get(item.id, ZERO),
                )
                returned_svc_here[item.id] = quantize_money(
                    returned_svc_here.get(item.id, ZERO) + qty_ret
                )

        if not invoice.is_rcm:
            _add_leg(
                sys_ledgers["Output CGST"].id,
                "DR",
                quantize_money(invoice.cgst_total),
                "Output CGST reversal",
            )
            _add_leg(
                sys_ledgers["Output SGST"].id,
                "DR",
                quantize_money(invoice.sgst_total),
                "Output SGST reversal",
            )
            _add_leg(
                sys_ledgers["Output IGST"].id,
                "DR",
                quantize_money(invoice.igst_total),
                "Output IGST reversal",
            )
            if quantize_money(invoice.cess_total) > ZERO:
                cess_out = await _resolve_or_create_cess_ledger(
                    db, company.id, is_input=False
                )
                _add_leg(
                    cess_out.id,
                    "DR",
                    quantize_money(invoice.cess_total),
                    "Output Cess reversal",
                )

        ro = quantize_money(invoice.round_off)
        if ro > ZERO:
            _add_leg(sys_ledgers["Round Off"].id, "DR", ro, "Credit note round-off (+)")
        elif ro < ZERO:
            _add_leg(sys_ledgers["Round Off"].id, "CR", abs(ro), "Credit note round-off (-)")

        _add_leg(
            invoice.party_ledger_id,
            "CR",
            quantize_money(invoice.grand_total),
            f"Customer credit {invoice.invoice_number}",
        )

    elif inv_type == InvoiceType.DEBIT_NOTE:
        if invoice.original_invoice_id is None:
            raise InvalidVoucherError(
                "Debit Note must reference original_invoice_id (CGST Sec 34, Rule 53(1A))."
            )
        orig_for_dn = await db.get(Invoice, invoice.original_invoice_id)
        if orig_for_dn is None:
            raise ResourceNotFoundError(
                f"Original invoice id={invoice.original_invoice_id} not found."
            )
        await _assert_note_value_cap(
            db,
            company_id=company.id,
            original_invoice=orig_for_dn,
            note=invoice,
        )
        debited_here: dict[int, Decimal] = {}
        elig_cgst = ZERO
        elig_sgst = ZERO
        elig_igst = ZERO
        elig_cess = ZERO

        _add_leg(
            invoice.party_ledger_id,
            "DR",
            quantize_money(invoice.grand_total),
            f"Vendor debit {invoice.invoice_number}",
        )
        for ln in invoice.lines:
            item = items_by_id.get(ln.item_id) if ln.item_id is not None else None
            taxable = quantize_money(ln.taxable_amount)
            qty_ret = (
                _stock_qty_for_line(ln, item)
                if item is not None
                else quantize_money(ln.quantity)
            )
            line_tax = quantize_money(
                quantize_money(ln.cgst_amount)
                + quantize_money(ln.sgst_amount)
                + quantize_money(ln.igst_amount)
                + quantize_money(ln.cess_amount)
            )
            if ln.is_itc_eligible:
                elig_cgst = quantize_money(elig_cgst + quantize_money(ln.cgst_amount))
                elig_sgst = quantize_money(elig_sgst + quantize_money(ln.sgst_amount))
                elig_igst = quantize_money(elig_igst + quantize_money(ln.igst_amount))
                elig_cess = quantize_money(elig_cess + quantize_money(ln.cess_amount))
                credit_basis = taxable
            else:
                credit_basis = quantize_money(taxable + line_tax)

            if item is not None:
                await _assert_item_return_qty_cap(
                    db,
                    company_id=company.id,
                    original_invoice_id=invoice.original_invoice_id,
                    note_type=InvoiceType.DEBIT_NOTE,
                    item_id=item.id,
                    return_qty=qty_ret,
                    exclude_invoice_id=invoice.id,
                    already_in_this_note=debited_here.get(item.id, ZERO),
                )
                debited_here[item.id] = quantize_money(
                    debited_here.get(item.id, ZERO) + qty_ret
                )

            if item is not None and item.item_type == ItemType.GOODS.value:
                if ln.godown_id is None:
                    raise InvalidVoucherError(
                        f"Line #{ln.line_no} ({item.sku}): godown_id is required for GOODS."
                    )
                _mov, depleted_cost = await inventory_service.issue_stock(
                    db,
                    company_id=company.id,
                    item=item,
                    godown_id=ln.godown_id,
                    qty=qty_ret,
                    movement_date=invoice.invoice_date,
                    reason=MovementReason.PURCHASE_RETURN,
                    invoice_id=invoice.id,
                    invoice_line_id=ln.id,
                    preferred_source_invoice_id=invoice.original_invoice_id,
                    restrict_to_source_invoice=(
                        item.valuation_method == ValuationMethod.FIFO.value
                    ),
                )
                ln.line_cogs = depleted_cost
                total_cogs = quantize_money(total_cogs + depleted_cost)
                inv_lid = item.inventory_ledger_id or sys_ledgers["Stock-in-Hand"].id
                _add_leg(inv_lid, "CR", depleted_cost, f"Purchase return stock ({item.sku})")
                diff = quantize_money(credit_basis - depleted_cost)
                pur_lid = (
                    ln.account_ledger_id
                    or item.purchase_ledger_id
                    or sys_ledgers["Purchase Account"].id
                )
                if diff > ZERO:
                    _add_leg(pur_lid, "CR", diff, "Purchase return price variance")
                elif diff < ZERO:
                    _add_leg(pur_lid, "DR", abs(diff), "Purchase return price variance")
            else:
                pur_lid = (
                    ln.account_ledger_id
                    or (item.purchase_ledger_id if item else None)
                    or sys_ledgers["Purchase Account"].id
                )
                _add_leg(
                    pur_lid,
                    "CR",
                    credit_basis,
                    f"Purchase Return ({ln.description[:40]})",
                )

        if invoice.is_rcm:
            for head, amt, label in (
                ("CGST", quantize_money(invoice.cgst_total), "RCM CGST liability reversal"),
                ("SGST", quantize_money(invoice.sgst_total), "RCM SGST liability reversal"),
                ("IGST", quantize_money(invoice.igst_total), "RCM IGST liability reversal"),
                ("CESS", quantize_money(invoice.cess_total), "RCM Cess liability reversal"),
            ):
                if amt > ZERO:
                    rcm_lid = await _resolve_or_create_rcm_ledger(db, company.id, head=head)
                    _add_leg(rcm_lid.id, "DR", amt, label)

        _add_leg(sys_ledgers["Input CGST"].id, "CR", elig_cgst, "Input CGST reversal")
        _add_leg(sys_ledgers["Input SGST"].id, "CR", elig_sgst, "Input SGST reversal")
        _add_leg(sys_ledgers["Input IGST"].id, "CR", elig_igst, "Input IGST reversal")
        if elig_cess > ZERO:
            cess_in = await _resolve_or_create_cess_ledger(
                db, company.id, is_input=True
            )
            _add_leg(cess_in.id, "CR", elig_cess, "Input Cess reversal")

        ro = quantize_money(invoice.round_off)
        if ro > ZERO:
            _add_leg(sys_ledgers["Round Off"].id, "CR", ro, "Debit note round-off (+)")
        elif ro < ZERO:
            _add_leg(sys_ledgers["Round Off"].id, "DR", abs(ro), "Debit note round-off (-)")

    # D2: Explicit service-level balance gate before touching Voucher/VoucherLine.
    total_dr = quantize_money(
        sum((amt for (_l, s), (amt, _n) in gl_legs.items() if s == "DR"), ZERO)
    )
    total_cr = quantize_money(
        sum((amt for (_l, s), (amt, _n) in gl_legs.items() if s == "CR"), ZERO)
    )
    if total_dr != total_cr or total_dr == ZERO:
        raise InvalidVoucherError(
            f"Unbalanced auto-voucher for {invoice.invoice_number}: "
            f"Dr {total_dr} != Cr {total_cr} (diff {quantize_money(total_dr - total_cr)})."
        )

    voucher_lines: list[VoucherLine] = []
    for (ledger_id, side), (amt, notes) in gl_legs.items():
        if amt <= ZERO:
            continue
        voucher_lines.append(
            VoucherLine(
                ledger_id=ledger_id,
                debit_amount=amt if side == "DR" else ZERO,
                credit_amount=amt if side == "CR" else ZERO,
                line_narration="; ".join(notes)[:255] if notes else None,
            )
        )

    edit_reason_clean = (
        edit_reason.strip()[:255]
        if edit_reason and edit_reason.strip()
        else None
    )

    if existing_voucher is not None:
        voucher_before_snap = await _capture_voucher_snapshot(db, existing_voucher)
        existing_voucher.version_seq = int(existing_voucher.version_seq) + 1
        existing_voucher.status = VoucherStatus.DRAFT.value
        await db.flush()
        existing_voucher.lines.clear()
        await db.flush()
        existing_voucher.voucher_date = invoice.invoice_date
        existing_voucher.reference_no = invoice.supplier_invoice_no or invoice.invoice_number
        existing_voucher.narration = (
            invoice.narration.strip()
            or f"{invoice.invoice_type} {invoice.invoice_number} · {invoice.party_name_snapshot}"
        )[:500]
        existing_voucher.lines = voucher_lines
        await db.flush()
        existing_voucher.status = VoucherStatus.POSTED.value
        await db.flush()
        voucher = existing_voucher
        voucher_after_snap = await _capture_voucher_snapshot(db, voucher)
        await record_audit_event(
            db,
            company_id=company.id,
            entity_type=AuditEntityType.VOUCHER.value,
            entity_id=voucher.id,
            entity_ref=voucher.voucher_number,
            action_type=AuditActionType.UPDATE.value,
            before_snapshot=voucher_before_snap,
            after_snapshot=voucher_after_snap,
            effective_date=voucher.voucher_date,
            edit_reason=edit_reason_clean,
            version_seq=int(voucher.version_seq),
        )
    else:
        voucher = Voucher(
            company_id=company.id,
            fiscal_year_id=fy.id,
            voucher_number=invoice.invoice_number,
            voucher_type=VoucherType(invoice.invoice_type).value,
            voucher_date=invoice.invoice_date,
            reference_no=invoice.supplier_invoice_no or invoice.invoice_number,
            narration=(
                invoice.narration.strip()
                or f"{invoice.invoice_type} {invoice.invoice_number} · {invoice.party_name_snapshot}"
            )[:500],
            status=VoucherStatus.DRAFT.value,
            version_seq=1,
            lines=voucher_lines,
        )
        db.add(voucher)
        await db.flush()

        voucher.status = VoucherStatus.POSTED.value
        await db.flush()
        voucher_after_snap = await _capture_voucher_snapshot(db, voucher)
        await record_audit_event(
            db,
            company_id=company.id,
            entity_type=AuditEntityType.VOUCHER.value,
            entity_id=voucher.id,
            entity_ref=voucher.voucher_number,
            action_type=AuditActionType.CREATE.value,
            before_snapshot=None,
            after_snapshot=voucher_after_snap,
            effective_date=voucher.voucher_date,
            edit_reason=edit_reason_clean,
            version_seq=int(voucher.version_seq),
        )

    await db.execute(
        update(StockMovement)
        .where(
            StockMovement.company_id == company.id,
            StockMovement.invoice_id == invoice.id,
        )
        .values(voucher_id=voucher.id)
    )

    invoice.voucher = voucher
    invoice.total_cogs = quantize_money(total_cogs)
    invoice.status = InvoiceStatus.POSTED.value
    await db.flush()

    if (
        pending_tds_calc is not None
        and tds_section_obj is not None
        and pending_tds_calc.tds_amount > ZERO
    ):
        db.add(
            TdsDeduction(
                company_id=company.id,
                fiscal_year_id=fy.id,
                voucher_id=voucher.id,
                invoice_id=invoice.id,
                vendor_ledger_id=invoice.party_ledger_id,
                tds_section_id=tds_section_obj.id,
                deduction_date=invoice.invoice_date,
                gross_amount=pending_tds_calc.tds_base,
                tds_rate_applied=pending_tds_calc.rate,
                tds_amount=pending_tds_calc.tds_amount,
                pan_available=pending_tds_calc.pan_valid,
                quarter=get_indian_fy_quarter(invoice.invoice_date),
                is_cancelled=False,
            )
        )
        await db.flush()


async def _prepare_invoice_payload(
    db: AsyncSession,
    *,
    company: Company,
    payload: InvoiceCreate,
) -> tuple[Ledger, str, str, date | None, object, list[InvoiceLine]]:
    party = await db.get(Ledger, payload.party_ledger_id)
    if party is None or party.company_id != company.id or not party.is_active:
        raise ResourceNotFoundError(
            f"Party ledger id={payload.party_ledger_id} not found or inactive."
        )

    orig: Invoice | None = None
    if (
        payload.invoice_type in (InvoiceType.CREDIT_NOTE, InvoiceType.DEBIT_NOTE)
        and payload.original_invoice_id is None
    ):
        raise InvalidVoucherError(
            "Credit/Debit Note must reference original_invoice_id (CGST Sec 34, Rule 53(1A))."
        )
    if payload.original_invoice_id is not None:
        orig = await db.get(Invoice, payload.original_invoice_id)
        if orig is None or orig.company_id != company.id:
            raise ResourceNotFoundError(
                f"Original invoice id={payload.original_invoice_id} not found."
            )
        if orig.status != InvoiceStatus.POSTED.value:
            raise InvalidVoucherError(
                "Original invoice referenced by Credit/Debit Note must be POSTED."
            )
        if (
            payload.invoice_type == InvoiceType.CREDIT_NOTE
            and orig.invoice_type != InvoiceType.SALES.value
        ):
            raise InvalidVoucherError(
                "Credit Note original_invoice_id must reference a POSTED SALES invoice."
            )
        if (
            payload.invoice_type == InvoiceType.DEBIT_NOTE
            and orig.invoice_type != InvoiceType.PURCHASE.value
        ):
            raise InvalidVoucherError(
                "Debit Note original_invoice_id must reference a POSTED PURCHASE invoice."
            )
        if orig.party_ledger_id != party.id:
            raise InvalidVoucherError(
                "Credit/Debit Note party must match the original invoice party."
            )

    is_inward = payload.invoice_type in (
        InvoiceType.PURCHASE,
        InvoiceType.DEBIT_NOTE,
    )
    if is_inward and payload.supply_type in (
        SupplyType.EXPORT_LUT,
        SupplyType.EXPORT_WPAY,
    ):
        raise InvalidVoucherError(
            f"{payload.supply_type.value} is only valid for outward supplies (SALES / CREDIT_NOTE)."
        )
    orig_lines: list[InvoiceLine] = []
    if orig is not None:
        if payload.invoice_date < orig.invoice_date:
            raise InvalidVoucherError(
                f"{payload.invoice_type.value} date ({payload.invoice_date.isoformat()}) "
                f"cannot precede original invoice date ({orig.invoice_date.isoformat()})."
            )
        orig_lines = list(
            (
                await db.execute(
                    select(InvoiceLine).where(InvoiceLine.invoice_id == orig.id)
                )
            )
            .scalars()
            .all()
        )
    party_state = party.party_state_code or (
        party.party_gstin[:2] if party.party_gstin else None
    )
    explicit_pos = (
        payload.place_of_supply.strip()
        if payload.place_of_supply and payload.place_of_supply.strip()
        else None
    )

    if orig is not None:
        if (
            payload.supply_type.value != orig.supply_type
            or bool(payload.is_rcm) != bool(orig.is_rcm)
        ):
            raise InvalidVoucherError(
                "Credit/Debit Note must keep the original invoice supply_type and is_rcm."
            )
        if explicit_pos is not None and explicit_pos != orig.place_of_supply:
            raise InvalidVoucherError(
                "Credit/Debit Note place_of_supply must match the original invoice."
            )
        origin_state, pos = orig.origin_state_code, orig.place_of_supply
    elif is_inward:
        origin_state = party_state or company.state_code
        pos = explicit_pos or company.state_code
    else:
        origin_state = company.state_code
        pos = explicit_pos or (
            "96"
            if payload.supply_type in (SupplyType.EXPORT_LUT, SupplyType.EXPORT_WPAY)
            else (party_state or company.state_code)
        )
    if pos not in VALID_POS_CODES:
        raise InvalidVoucherError(f"Invalid place_of_supply '{pos}'.")

    due_date = payload.due_date
    if due_date is None and party.credit_days > 0:
        due_date = payload.invoice_date + timedelta(days=party.credit_days)

    default_godown = (
        await db.execute(
            select(Godown)
            .where(Godown.company_id == company.id, Godown.is_active.is_(True))
            .order_by(Godown.is_default.desc(), Godown.id.asc())
            .limit(1)
        )
    ).scalar_one_or_none()

    item_ids = {ln.item_id for ln in payload.lines if ln.item_id is not None}
    items_by_id: dict[int, InventoryItem] = {}
    if item_ids:
        item_rows = (
            await db.execute(
                select(InventoryItem)
                .options(
                    selectinload(InventoryItem.unit),
                    selectinload(InventoryItem.hsn_sac),
                    selectinload(InventoryItem.default_tax_slab),
                )
                .where(
                    InventoryItem.company_id == company.id,
                    InventoryItem.is_active.is_(True),
                    InventoryItem.id.in_(item_ids),
                )
            )
        ).scalars().all()
        items_by_id = {i.id: i for i in item_rows}

    godown_ids = {ln.godown_id for ln in payload.lines if ln.godown_id is not None}
    godowns_by_id: dict[int, Godown] = {}
    if godown_ids:
        g_rows = (
            await db.execute(
                select(Godown).where(
                    Godown.company_id == company.id,
                    Godown.is_active.is_(True),
                    Godown.id.in_(godown_ids),
                )
            )
        ).scalars().all()
        godowns_by_id = {g.id: g for g in g_rows}

    slab_ids = {
        ln.tax_slab_id for ln in payload.lines if ln.tax_slab_id is not None
    }
    slabs_by_id: dict[int, GstTaxSlab] = {}
    if slab_ids:
        s_rows = (
            await db.execute(
                select(GstTaxSlab).where(
                    GstTaxSlab.company_id == company.id,
                    GstTaxSlab.id.in_(slab_ids),
                )
            )
        ).scalars().all()
        slabs_by_id = {s.id: s for s in s_rows}

    acct_ledger_ids = {
        ln.account_ledger_id
        for ln in payload.lines
        if ln.account_ledger_id is not None
    }
    if acct_ledger_ids:
        found_lids = set(
            (
                await db.execute(
                    select(Ledger.id).where(
                        Ledger.company_id == company.id,
                        Ledger.is_active.is_(True),
                        Ledger.id.in_(acct_ledger_ids),
                    )
                )
            )
            .scalars()
            .all()
        )
        missing_lids = acct_ledger_ids - found_lids
        if missing_lids:
            raise ResourceNotFoundError(
                f"Account ledger(s) not found or inactive: {sorted(missing_lids)}"
            )

    unit_ids = {ln.unit_id for ln in payload.lines if ln.unit_id is not None}
    units_by_id: dict[int, UnitOfMeasure] = {}
    if unit_ids:
        u_rows = (
            await db.execute(
                select(UnitOfMeasure).where(
                    UnitOfMeasure.company_id == company.id,
                    UnitOfMeasure.id.in_(unit_ids),
                )
            )
        ).scalars().all()
        units_by_id = {u.id: u for u in u_rows}

    calc_inputs: list[GstLineInput] = []
    resolved_meta: list[dict] = []

    for idx, ln_in in enumerate(payload.lines, start=1):
        item: InventoryItem | None = None
        if ln_in.item_id is not None:
            item = items_by_id.get(ln_in.item_id)
            if item is None:
                raise ResourceNotFoundError(
                    f"Line #{idx}: InventoryItem id={ln_in.item_id} not found or inactive."
                )

        eff_godown_id: int | None = None
        if item is not None and item.item_type == ItemType.GOODS.value:
            if ln_in.godown_id is not None:
                gd = godowns_by_id.get(ln_in.godown_id)
                if gd is None:
                    raise ResourceNotFoundError(
                        f"Line #{idx}: Godown id={ln_in.godown_id} not found or inactive."
                    )
            elif payload.invoice_type == InvoiceType.DEBIT_NOTE and orig is not None:
                matched_gids = {
                    ol.godown_id
                    for ol in orig_lines
                    if ol.item_id == item.id and ol.godown_id is not None
                }
                if len(matched_gids) > 1:
                    raise InvalidVoucherError(
                        f"Line #{idx} ({item.sku}): original Purchase has multiple godowns; "
                        "specify godown_id on Debit Note line."
                    )
                if len(matched_gids) == 1:
                    only_gid = next(iter(matched_gids))
                    gd = godowns_by_id.get(only_gid) or await db.get(
                        Godown, only_gid
                    )
                    if gd is None or gd.company_id != company.id or not gd.is_active:
                        raise ResourceNotFoundError(
                            f"Line #{idx}: Original purchase Godown id={only_gid} not found or inactive."
                        )
                elif default_godown is not None:
                    gd = default_godown
                else:
                    raise InvalidVoucherError(
                        f"Line #{idx}: godown_id is required for GOODS item '{item.sku}'."
                    )
            elif default_godown is not None:
                gd = default_godown
            else:
                raise InvalidVoucherError(
                    f"Line #{idx}: godown_id is required for GOODS item '{item.sku}'."
                )
            if gd.state_code and gd.state_code.strip() != company.state_code:
                raise InvalidVoucherError(
                    f"Line #{idx}: Godown '{gd.code}' state '{gd.state_code}' differs from company "
                    f"state '{company.state_code}'; multi-GSTIN branches require separate registrations."
                )
            eff_godown_id = gd.id

        slab: GstTaxSlab | None = None
        if ln_in.tax_slab_id is not None:
            slab = slabs_by_id.get(ln_in.tax_slab_id)
            if slab is None:
                raise ResourceNotFoundError(
                    f"Line #{idx}: GstTaxSlab id={ln_in.tax_slab_id} not found."
                )
        elif item is not None and item.default_tax_slab is not None:
            slab = item.default_tax_slab

        desc = (
            ln_in.description.strip()
            if ln_in.description and ln_in.description.strip()
            else (item.name if item else "")
        )
        if not desc:
            raise InvalidVoucherError(f"Line #{idx}: description is required.")

        hsn_code = (
            ln_in.hsn_sac_code.strip().upper()
            if ln_in.hsn_sac_code and ln_in.hsn_sac_code.strip()
            else (item.hsn_sac.code if item and item.hsn_sac else None)
        )
        is_sac_line = bool(hsn_code and hsn_code.startswith("99"))

        line_unit: UnitOfMeasure | None = None
        if ln_in.unit_id is not None:
            line_unit = units_by_id.get(ln_in.unit_id)
            if line_unit is None:
                raise ResourceNotFoundError(
                    f"Line #{idx}: UnitOfMeasure id={ln_in.unit_id} not found."
                )

        eff_unit_id: int | None = None
        if item is not None and item.item_type == ItemType.SERVICE.value:
            if line_unit is not None and line_unit.uqc_code != "NA":
                raise AccountingError(
                    f"Line #{idx}: SERVICE item '{item.sku}' requires NA unit.",
                    status_code=422,
                    error_code="INCOMPATIBLE_UNIT",
                )
            eff_unit_id = line_unit.id if line_unit is not None else item.unit_id
            if ln_in.uqc_code and ln_in.uqc_code.strip():
                uqc = validate_uqc_code(ln_in.uqc_code, is_service=True)
            else:
                uqc = "NA"
        elif item is not None:
            if line_unit is not None:
                if (
                    line_unit.id != item.unit_id
                    and line_unit.base_unit_id != item.unit_id
                ):
                    raise AccountingError(
                        f"Line #{idx}: Unit '{line_unit.symbol}' ({line_unit.uqc_code}) is not "
                        f"compatible with item '{item.sku}' base unit '{item.unit.symbol}'.",
                        status_code=422,
                        error_code="INCOMPATIBLE_UNIT",
                    )
                eff_unit_id = line_unit.id
                raw_uqc = (
                    ln_in.uqc_code.strip()
                    if ln_in.uqc_code and ln_in.uqc_code.strip()
                    else line_unit.uqc_code
                )
            else:
                eff_unit_id = item.unit_id
                raw_uqc = (
                    ln_in.uqc_code.strip()
                    if ln_in.uqc_code and ln_in.uqc_code.strip()
                    else item.unit.uqc_code
                )
            uqc = validate_uqc_code(raw_uqc, is_service=is_sac_line)
        else:
            if line_unit is not None and is_sac_line and line_unit.uqc_code != "NA":
                raise AccountingError(
                    f"Line #{idx}: Services / SAC codes must use UQC 'NA', got '{line_unit.uqc_code}'.",
                    status_code=422,
                    error_code="INVALID_UQC_FOR_SERVICE",
                )
            eff_unit_id = line_unit.id if line_unit is not None else None
            raw_uqc = (
                ln_in.uqc_code.strip()
                if ln_in.uqc_code and ln_in.uqc_code.strip()
                else (
                    line_unit.uqc_code
                    if line_unit is not None
                    else ("NA" if is_sac_line else "NOS")
                )
            )
            uqc = validate_uqc_code(raw_uqc, is_service=is_sac_line)

        calc_inputs.append(
            GstLineInput(
                quantity=ln_in.quantity,
                unit_price=ln_in.unit_price,
                discount_pct=ln_in.discount_pct,
                discount_amount=ln_in.discount_amount,
                slab_cgst_rate=slab.cgst_rate if slab else ZERO,
                slab_sgst_rate=slab.sgst_rate if slab else ZERO,
                slab_igst_rate=slab.igst_rate if slab else ZERO,
                slab_cess_rate=slab.cess_rate if slab else ZERO,
                hsn_sac_code=hsn_code,
                uqc_code=uqc,
            )
        )
        resolved_meta.append(
            {
                "line_no": idx,
                "item_id": item.id if item else None,
                "godown_id": eff_godown_id,
                "account_ledger_id": ln_in.account_ledger_id,
                "description": desc,
                "hsn_sac_code": hsn_code,
                "unit_id": eff_unit_id,
                "uqc_code": uqc,
                "tax_slab_id": slab.id if slab else None,
                "is_itc_eligible": (
                    bool(payload.is_itc_eligible and ln_in.is_itc_eligible)
                    if payload.invoice_type
                    in (InvoiceType.PURCHASE, InvoiceType.DEBIT_NOTE)
                    else True
                ),
                "batch_ref": ln_in.batch_ref.strip() if ln_in.batch_ref else None,
                "expiry_date": ln_in.expiry_date,
            }
        )

    if payload.tds_section_id is not None:
        if payload.invoice_type != InvoiceType.PURCHASE:
            raise InvalidVoucherError(
                "tds_section_id is only allowed on PURCHASE invoices."
            )
        tds_sec = (
            await db.execute(
                select(TdsSection).where(
                    TdsSection.id == payload.tds_section_id,
                    TdsSection.company_id == company.id,
                )
            )
        ).scalar_one_or_none()
        if tds_sec is None:
            raise ResourceNotFoundError(
                f"TDS section id={payload.tds_section_id} not found."
            )

    gst_res = calculate_gst_invoice(
        lines=calc_inputs,
        origin_state_code=origin_state,
        place_of_supply=pos,
        supply_type=payload.supply_type.value,
        is_rcm=payload.is_rcm,
        enable_round_off=payload.enable_round_off,
    )

    orm_lines = [
        InvoiceLine(
            line_no=meta["line_no"],
            item_id=meta["item_id"],
            godown_id=meta["godown_id"],
            account_ledger_id=meta["account_ledger_id"],
            description=meta["description"],
            hsn_sac_code=meta["hsn_sac_code"],
            unit_id=meta["unit_id"],
            uqc_code=meta["uqc_code"],
            quantity=calc.quantity,
            unit_price=calc.unit_price,
            discount_pct=calc.discount_pct,
            discount_amount=calc.discount_amount,
            taxable_amount=calc.taxable_amount,
            tax_slab_id=meta["tax_slab_id"],
            cgst_rate=calc.cgst_rate,
            sgst_rate=calc.sgst_rate,
            igst_rate=calc.igst_rate,
            cess_rate=calc.cess_rate,
            cgst_amount=calc.cgst_amount,
            sgst_amount=calc.sgst_amount,
            igst_amount=calc.igst_amount,
            cess_amount=calc.cess_amount,
            line_total=calc.line_total,
            line_cogs=ZERO,
            is_itc_eligible=meta["is_itc_eligible"],
            batch_ref=meta["batch_ref"],
            expiry_date=meta["expiry_date"],
        )
        for meta, calc in zip(resolved_meta, gst_res.lines, strict=True)
    ]

    return party, origin_state, pos, due_date, gst_res, orm_lines


async def create_invoice(
    db: AsyncSession,
    payload: InvoiceCreate,
    *,
    company_id: int | None = None,
) -> InvoiceDetailRead:
    await begin_write_transaction(db)
    fy: FiscalYear | None = None
    invoice_number = ""
    try:
        company = await _get_company(db, company_id)
        await _acquire_company_write_lock(db, company.id)

        fy = await _fy_for_date(db, company.id, payload.invoice_date)
        if fy is None:
            raise InvalidVoucherError(
                f"Invoice date {payload.invoice_date.isoformat()} does not fall within any configured Fiscal Year."
            )
        _assert_period_open(fy, payload.invoice_date)

        party, origin_state, pos, due_date, gst_res, orm_lines = (
            await _prepare_invoice_payload(db, company=company, payload=payload)
        )

        invoice_number = await _next_invoice_number(
            db, company.id, fy, payload.invoice_type
        )
        if len(invoice_number) > 16:
            raise InvalidVoucherError(
                f"Invoice number '{invoice_number}' exceeds 16 chars (CGST Rule 46(b))."
            )

        invoice = Invoice(
            company_id=company.id,
            fiscal_year_id=fy.id,
            voucher_id=None,
            invoice_number=invoice_number,
            invoice_type=payload.invoice_type.value,
            supply_type=payload.supply_type.value,
            invoice_date=payload.invoice_date,
            due_date=due_date,
            party_ledger_id=party.id,
            party_name_snapshot=party.name,
            party_gstin_snapshot=party.party_gstin,
            party_state_code_snapshot=party.party_state_code,
            origin_state_code=origin_state,
            place_of_supply=pos,
            is_inter_state=gst_res.is_inter_state,
            is_rcm=payload.is_rcm,
            is_itc_eligible=(
                bool(payload.is_itc_eligible)
                if payload.invoice_type in (InvoiceType.PURCHASE, InvoiceType.DEBIT_NOTE)
                else True
            ),
            tds_section_id=payload.tds_section_id,
            tds_amount=ZERO,
            original_invoice_id=payload.original_invoice_id,
            supplier_invoice_no=(
                payload.supplier_invoice_no.strip()
                if payload.supplier_invoice_no and payload.supplier_invoice_no.strip()
                else None
            ),
            supplier_invoice_date=payload.supplier_invoice_date,
            subtotal=gst_res.subtotal,
            total_discount=gst_res.total_discount,
            taxable_total=gst_res.taxable_total,
            cgst_total=gst_res.cgst_total,
            sgst_total=gst_res.sgst_total,
            igst_total=gst_res.igst_total,
            cess_total=gst_res.cess_total,
            tax_total=gst_res.tax_total,
            round_off=gst_res.round_off,
            grand_total=gst_res.grand_total,
            total_cogs=ZERO,
            status=InvoiceStatus.DRAFT.value,
            version_seq=1,
            narration=payload.narration.strip(),
            lines=orm_lines,
        )
        db.add(invoice)
        await db.flush()
        if payload.status == InvoiceStatus.POSTED:
            await _post_invoice_internal(db, company=company, fy=fy, invoice=invoice)
        invoice_pk = invoice.id
        company_pk = company.id

        loaded_for_audit, _comp_a, _prt_a = await _load_invoice_detail(
            db, company_pk, invoice_pk
        )
        await record_audit_event(
            db,
            company_id=company_pk,
            entity_type=AuditEntityType.INVOICE.value,
            entity_id=invoice_pk,
            entity_ref=loaded_for_audit.invoice_number,
            action_type=AuditActionType.CREATE.value,
            before_snapshot=None,
            after_snapshot=_invoice_audit_snapshot(loaded_for_audit),
            effective_date=loaded_for_audit.invoice_date,
            version_seq=1,
        )
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if fy is not None:
            raise _map_integrity_error(exc, invoice_number, fy) from exc
        raise
    except OperationalError as exc:
        await db.rollback()
        if _is_sqlite_busy(exc):
            raise ConcurrencyConflictError(
                "Ledger is busy with another posting; please retry."
            ) from exc
        raise
    except Exception:
        await db.rollback()
        raise

    loaded, comp, prt = await _load_invoice_detail(db, company_pk, invoice_pk)
    return _serialize_invoice_detail(loaded, comp, prt)


async def list_invoices(
    db: AsyncSession,
    *,
    company_id: int | None = None,
    invoice_type: InvoiceType | None = None,
    status: InvoiceStatus | None = None,
    party_ledger_id: int | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    q: str | None = None,
) -> list[InvoiceListItem]:
    company = await _get_company(db, company_id)
    stmt = (
        select(Invoice)
        .options(selectinload(Invoice.voucher))
        .where(Invoice.company_id == company.id)
        .order_by(Invoice.invoice_date.desc(), Invoice.id.desc())
    )
    if invoice_type is not None:
        stmt = stmt.where(Invoice.invoice_type == invoice_type.value)
    if status is not None:
        stmt = stmt.where(Invoice.status == status.value)
    if party_ledger_id is not None:
        stmt = stmt.where(Invoice.party_ledger_id == party_ledger_id)
    if from_date is not None:
        stmt = stmt.where(Invoice.invoice_date >= from_date)
    if to_date is not None:
        stmt = stmt.where(Invoice.invoice_date <= to_date)
    if q and q.strip():
        pat = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                Invoice.invoice_number.ilike(pat),
                Invoice.party_name_snapshot.ilike(pat),
                Invoice.party_gstin_snapshot.ilike(pat),
                Invoice.supplier_invoice_no.ilike(pat),
                Invoice.narration.ilike(pat),
            )
        )
    rows = list((await db.execute(stmt)).scalars().all())
    return [
        InvoiceListItem(
            id=inv.id,
            company_id=inv.company_id,
            fiscal_year_id=inv.fiscal_year_id,
            voucher_id=inv.voucher_id,
            voucher_number=inv.voucher.voucher_number if inv.voucher else None,
            invoice_number=inv.invoice_number,
            invoice_type=InvoiceType(inv.invoice_type),
            supply_type=SupplyType(inv.supply_type),
            invoice_date=inv.invoice_date,
            due_date=inv.due_date,
            party_ledger_id=inv.party_ledger_id,
            party_name_snapshot=inv.party_name_snapshot,
            party_gstin_snapshot=inv.party_gstin_snapshot,
            origin_state_code=inv.origin_state_code,
            place_of_supply=inv.place_of_supply,
            is_inter_state=inv.is_inter_state,
            is_rcm=inv.is_rcm,
            is_itc_eligible=bool(inv.is_itc_eligible),
            irn=inv.irn,
            tds_section_id=inv.tds_section_id,
            tds_amount=quantize_money(inv.tds_amount),
            taxable_total=quantize_money(inv.taxable_total),
            tax_total=quantize_money(inv.tax_total),
            round_off=quantize_money(inv.round_off),
            grand_total=quantize_money(inv.grand_total),
            total_cogs=quantize_money(inv.total_cogs),
            status=InvoiceStatus(inv.status),
            version_seq=int(getattr(inv, "version_seq", 1) or 1),
            created_at=inv.created_at,
        )
        for inv in rows
    ]


async def get_invoice_detail(
    db: AsyncSession, invoice_id: int, *, company_id: int | None = None
) -> InvoiceDetailRead:
    company = await _get_company(db, company_id)
    invoice, comp, party = await _load_invoice_detail(db, company.id, invoice_id)
    return _serialize_invoice_detail(invoice, comp, party)


async def update_invoice(
    db: AsyncSession,
    invoice_id: int,
    payload: InvoiceUpdate,
    *,
    company_id: int | None = None,
) -> InvoiceDetailRead:
    await begin_write_transaction(db)
    try:
        company = await _get_company(db, company_id)
        await _acquire_company_write_lock(db, company.id)

        invoice, _comp, _party = await _load_invoice_detail(db, company.id, invoice_id)
        if invoice.irn is not None:
            raise AccountingError(
                "Invoice is locked by an E-Invoice IRN. Direct edits are prohibited; "
                "issue a linked Credit/Debit Note instead.",
                status_code=422,
                error_code="IRN_LOCKED_INVOICE",
            )
        if invoice.status == InvoiceStatus.CANCELLED.value:
            raise InvalidVoucherError(
                f"Invoice {invoice.invoice_number} is CANCELLED and cannot be edited."
            )

        before_snap = _invoice_audit_snapshot(invoice)
        if payload.due_date is not None:
            invoice.due_date = payload.due_date
        if payload.narration is not None:
            invoice.narration = payload.narration.strip()
        if payload.supplier_invoice_no is not None:
            invoice.supplier_invoice_no = payload.supplier_invoice_no.strip() or None
        if payload.supplier_invoice_date is not None:
            invoice.supplier_invoice_date = payload.supplier_invoice_date

        if invoice.status == InvoiceStatus.DRAFT.value:
            if payload.is_itc_eligible is not None:
                invoice.is_itc_eligible = bool(payload.is_itc_eligible)
            if payload.tds_section_id is not None:
                if invoice.invoice_type != InvoiceType.PURCHASE.value:
                    raise InvalidVoucherError(
                        "tds_section_id is only allowed on PURCHASE invoices."
                    )
                invoice.tds_section_id = payload.tds_section_id
        elif payload.is_itc_eligible is not None or payload.tds_section_id is not None:
            raise InvalidVoucherError(
                "Financial/tax flags on a POSTED invoice cannot be edited directly; cancel and re-post."
            )

        invoice.version_seq = int(invoice.version_seq) + 1
        invoice_pk = invoice.id
        company_pk = company.id
        await db.flush()
        loaded_a, _ca, _pa = await _load_invoice_detail(db, company_pk, invoice_pk)
        await record_audit_event(
            db,
            company_id=company_pk,
            entity_type=AuditEntityType.INVOICE.value,
            entity_id=invoice_pk,
            entity_ref=loaded_a.invoice_number,
            action_type=AuditActionType.UPDATE.value,
            before_snapshot=before_snap,
            after_snapshot=_invoice_audit_snapshot(loaded_a),
            effective_date=loaded_a.invoice_date,
            version_seq=int(loaded_a.version_seq),
        )
        await db.commit()
    except OperationalError as exc:
        await db.rollback()
        if _is_sqlite_busy(exc):
            raise ConcurrencyConflictError(
                "Ledger is busy with another posting; please retry."
            ) from exc
        raise
    except Exception:
        await db.rollback()
        raise

    loaded, comp, prt = await _load_invoice_detail(db, company_pk, invoice_pk)
    return _serialize_invoice_detail(loaded, comp, prt)


async def edit_invoice(
    db: AsyncSession,
    invoice_id: int,
    payload: InvoiceEditRequest,
    *,
    company_id: int | None = None,
) -> InvoiceDetailRead:
    await begin_write_transaction(db)
    fy: FiscalYear | None = None
    inv_number = ""
    try:
        company = await _get_company(db, company_id)
        await _acquire_company_write_lock(db, company.id)

        invoice, comp, _party = await _load_invoice_detail(db, company.id, invoice_id)
        inv_number = invoice.invoice_number

        # 1. Optimistic lock guard
        if int(invoice.version_seq) != int(payload.expected_version_seq):
            raise AccountingError(
                "Invoice was modified elsewhere; reload and retry.",
                status_code=409,
                error_code="OPTIMISTIC_LOCK_CONFLICT",
                details={
                    "expected_version_seq": payload.expected_version_seq,
                    "current_version_seq": int(invoice.version_seq),
                },
            )

        # 2. Cancelled invoice guard
        if invoice.status == InvoiceStatus.CANCELLED.value:
            raise InvalidVoucherError(
                f"Invoice {invoice.invoice_number} is CANCELLED and cannot be edited."
            )

        if payload.invoice_type.value != invoice.invoice_type:
            raise InvalidVoucherError(
                f"Cannot change document type from {invoice.invoice_type} to {payload.invoice_type.value}."
            )

        if (
            invoice.status == InvoiceStatus.POSTED.value
            and payload.status == InvoiceStatus.DRAFT
        ):
            raise InvalidVoucherError("A POSTED invoice cannot be reverted to DRAFT.")

        if invoice.status == InvoiceStatus.POSTED.value and (
            not payload.edit_reason or len(payload.edit_reason.strip()) < 3
        ):
            raise InvalidVoucherError(
                "edit_reason (minimum 3 characters) is required when editing a posted invoice."
            )

        # 3. E-Invoice IRN lock guard
        if invoice.irn is not None:
            raise AccountingError(
                "IRN-registered invoices cannot be edited directly; issue a Credit/Debit Note.",
                status_code=422,
                error_code="IRN_LOCKED_INVOICE",
            )

        # Dependent Credit/Debit Notes lock
        dependents = (
            await db.execute(
                select(Invoice.invoice_number).where(
                    Invoice.company_id == company.id,
                    Invoice.original_invoice_id == invoice.id,
                    Invoice.status == InvoiceStatus.POSTED.value,
                )
            )
        ).scalars().all()
        if dependents:
            raise InvalidVoucherError(
                f"Edit blocked while dependent Credit/Debit Notes exist: {', '.join(dependents)}."
            )

        # 4. Fiscal Year lock guard
        fy = await db.get(FiscalYear, invoice.fiscal_year_id)
        if fy is None:
            raise ResourceNotFoundError(f"FiscalYear id={invoice.fiscal_year_id} not found.")
        _assert_period_open(fy, invoice.invoice_date)

        target_fy = await _fy_for_date(db, company.id, payload.invoice_date)
        if target_fy is None:
            raise InvalidVoucherError(
                f"Invoice date {payload.invoice_date.isoformat()} does not fall within any configured Fiscal Year."
            )
        _assert_period_open(target_fy, payload.invoice_date)
        if target_fy.id != fy.id:
            raise InvalidVoucherError(
                f"Invoice date must remain inside fiscal year {fy.label}."
            )

        # 5. Bank Recon lock guard
        if invoice.voucher is not None and invoice.voucher.lines:
            vline_ids = [ln.id for ln in invoice.voucher.lines]
            recon_match_id = (
                await db.execute(
                    select(ReconciliationMatch.id)
                    .where(
                        ReconciliationMatch.company_id == company.id,
                        ReconciliationMatch.voucher_line_id.in_(vline_ids),
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            if recon_match_id is not None:
                raise AccountingError(
                    f"Invoice {invoice.invoice_number} is reconciled in Banking BRS; "
                    "unmatch its bank reconciliation allocations before editing.",
                    status_code=409,
                    error_code="VOUCHER_RECONCILED",
                )

        # Capture before snapshot before any reversal/mutation
        before_snap = _invoice_audit_snapshot(invoice)
        was_posted = invoice.status == InvoiceStatus.POSTED.value

        # Validate & prepare updated invoice lines/totals BEFORE reversing prior stock
        party, origin_state, pos, due_date, gst_res, new_orm_lines = (
            await _prepare_invoice_payload(db, company=comp, payload=payload)
        )

        # 6. Reverse prior stock & TDS effects (also enforces FIFO Consumed-Lot Lock -> 409)
        if was_posted:
            if invoice.invoice_type == InvoiceType.PURCHASE.value:
                await cancel_tds_deduction_for_invoice(
                    db, company_id=company.id, invoice_id=invoice.id
                )

            if invoice.invoice_type in (
                InvoiceType.PURCHASE.value,
                InvoiceType.CREDIT_NOTE.value,
            ):
                await inventory_service.reverse_inward_invoice_lots(
                    db,
                    company_id=company.id,
                    invoice_id=invoice.id,
                    reversal_date=invoice.invoice_date,
                    voucher_id=invoice.voucher_id,
                )
            else:
                await inventory_service.reverse_outward_invoice_movements(
                    db,
                    company_id=company.id,
                    invoice_id=invoice.id,
                    reversal_date=invoice.invoice_date,
                    voucher_id=invoice.voucher_id,
                )

        # Detach nullable line-level FKs on historical stock rows before replacing invoice lines
        await db.execute(
            update(StockMovement)
            .where(
                StockMovement.company_id == company.id,
                StockMovement.invoice_id == invoice.id,
                StockMovement.invoice_line_id.is_not(None),
            )
            .values(invoice_line_id=None)
        )
        await db.execute(
            update(InventoryLot)
            .where(
                InventoryLot.company_id == company.id,
                InventoryLot.source_invoice_id == invoice.id,
                InventoryLot.source_invoice_line_id.is_not(None),
            )
            .values(source_invoice_line_id=None)
        )
        await db.flush()

        # Replace invoice lines atomically (unique constraint uq_invoice_lines_order)
        invoice.lines.clear()
        await db.flush()

        invoice.invoice_date = payload.invoice_date
        invoice.due_date = due_date
        invoice.party_ledger_id = party.id
        invoice.party_name_snapshot = party.name
        invoice.party_gstin_snapshot = party.party_gstin
        invoice.party_state_code_snapshot = party.party_state_code
        invoice.origin_state_code = origin_state
        invoice.place_of_supply = pos
        invoice.supply_type = payload.supply_type.value
        invoice.is_inter_state = gst_res.is_inter_state
        invoice.is_rcm = payload.is_rcm
        invoice.is_itc_eligible = (
            bool(payload.is_itc_eligible)
            if payload.invoice_type in (InvoiceType.PURCHASE, InvoiceType.DEBIT_NOTE)
            else True
        )
        invoice.tds_section_id = payload.tds_section_id
        invoice.tds_amount = ZERO
        invoice.original_invoice_id = payload.original_invoice_id
        invoice.supplier_invoice_no = (
            payload.supplier_invoice_no.strip()
            if payload.supplier_invoice_no and payload.supplier_invoice_no.strip()
            else None
        )
        invoice.supplier_invoice_date = payload.supplier_invoice_date
        invoice.subtotal = gst_res.subtotal
        invoice.total_discount = gst_res.total_discount
        invoice.taxable_total = gst_res.taxable_total
        invoice.cgst_total = gst_res.cgst_total
        invoice.sgst_total = gst_res.sgst_total
        invoice.igst_total = gst_res.igst_total
        invoice.cess_total = gst_res.cess_total
        invoice.tax_total = gst_res.tax_total
        invoice.round_off = gst_res.round_off
        invoice.grand_total = gst_res.grand_total
        invoice.total_cogs = ZERO
        invoice.narration = payload.narration.strip()
        invoice.version_seq = int(invoice.version_seq) + 1
        invoice.lines = new_orm_lines
        await db.flush()

        if payload.status == InvoiceStatus.POSTED or was_posted:
            await _post_invoice_internal(
                db,
                company=comp,
                fy=fy,
                invoice=invoice,
                existing_voucher=invoice.voucher,
                edit_reason=payload.edit_reason,
            )

        invoice_pk = invoice.id
        company_pk = company.id
        loaded_a, _ca, _pa = await _load_invoice_detail(db, company_pk, invoice_pk)
        await record_audit_event(
            db,
            company_id=company_pk,
            entity_type=AuditEntityType.INVOICE.value,
            entity_id=invoice_pk,
            entity_ref=loaded_a.invoice_number,
            action_type=AuditActionType.UPDATE.value,
            before_snapshot=before_snap,
            after_snapshot=_invoice_audit_snapshot(loaded_a),
            effective_date=loaded_a.invoice_date,
            edit_reason=payload.edit_reason.strip() if payload.edit_reason else None,
            version_seq=int(loaded_a.version_seq),
        )
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if fy is not None:
            raise _map_integrity_error(exc, inv_number, fy) from exc
        raise
    except OperationalError as exc:
        await db.rollback()
        if _is_sqlite_busy(exc):
            raise ConcurrencyConflictError(
                "Ledger is busy with another posting; please retry."
            ) from exc
        raise
    except Exception:
        await db.rollback()
        raise

    loaded, comp, prt = await _load_invoice_detail(db, company_pk, invoice_pk)
    return _serialize_invoice_detail(loaded, comp, prt)


async def post_draft_invoice(
    db: AsyncSession, invoice_id: int, *, company_id: int | None = None
) -> InvoiceDetailRead:
    await begin_write_transaction(db)
    fy: FiscalYear | None = None
    inv_number = ""
    try:
        company = await _get_company(db, company_id)
        await _acquire_company_write_lock(db, company.id)

        invoice, comp, _party = await _load_invoice_detail(db, company.id, invoice_id)
        inv_number = invoice.invoice_number
        if invoice.status == InvoiceStatus.POSTED.value:
            raise InvalidVoucherError(f"Invoice {invoice.invoice_number} is already POSTED.")
        if invoice.status == InvoiceStatus.CANCELLED.value:
            raise InvoiceAlreadyCancelledError(
                f"Invoice {invoice.invoice_number} is CANCELLED and cannot be posted."
            )

        fy = await db.get(FiscalYear, invoice.fiscal_year_id)
        if fy is None:
            raise ResourceNotFoundError(f"FiscalYear id={invoice.fiscal_year_id} not found.")
        if invoice.original_invoice_id is not None:
            orig = await db.get(Invoice, invoice.original_invoice_id)
            if orig is None or orig.status != InvoiceStatus.POSTED.value:
                raise InvalidVoucherError(
                    "Original invoice referenced by Credit/Debit Note must be POSTED."
                )

        before_snap = _invoice_audit_snapshot(invoice)
        await _post_invoice_internal(
            db,
            company=comp,
            fy=fy,
            invoice=invoice,
            edit_reason="Posted draft invoice",
        )
        invoice.version_seq = int(invoice.version_seq) + 1
        invoice_pk = invoice.id
        company_pk = company.id
        await db.flush()
        loaded_a, _ca, _pa = await _load_invoice_detail(db, company_pk, invoice_pk)
        await record_audit_event(
            db,
            company_id=company_pk,
            entity_type=AuditEntityType.INVOICE.value,
            entity_id=invoice_pk,
            entity_ref=loaded_a.invoice_number,
            action_type=AuditActionType.UPDATE.value,
            before_snapshot=before_snap,
            after_snapshot=_invoice_audit_snapshot(loaded_a),
            effective_date=loaded_a.invoice_date,
            edit_reason="Posted draft invoice",
            version_seq=int(loaded_a.version_seq),
        )
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if fy is not None:
            raise _map_integrity_error(exc, inv_number, fy) from exc
        raise
    except OperationalError as exc:
        await db.rollback()
        if _is_sqlite_busy(exc):
            raise ConcurrencyConflictError(
                "Ledger is busy with another posting; please retry."
            ) from exc
        raise
    except Exception:
        await db.rollback()
        raise

    loaded, comp, prt = await _load_invoice_detail(db, company_pk, invoice_pk)
    return _serialize_invoice_detail(loaded, comp, prt)


async def cancel_invoice(
    db: AsyncSession,
    invoice_id: int,
    payload: InvoiceCancelRequest,
    *,
    company_id: int | None = None,
) -> InvoiceDetailRead:
    await begin_write_transaction(db)
    try:
        company = await _get_company(db, company_id)
        await _acquire_company_write_lock(db, company.id)

        invoice, _comp, _party = await _load_invoice_detail(db, company.id, invoice_id)
        if invoice.status == InvoiceStatus.CANCELLED.value:
            raise InvoiceAlreadyCancelledError(
                f"Invoice {invoice.invoice_number} is already CANCELLED."
            )

        if invoice.irn is not None:
            if not payload.force_irn_cancel:
                raise AccountingError(
                    "IRN-locked invoice cancellation requires force_irn_cancel=True within 24 hours of IRN generation.",
                    status_code=422,
                    error_code="IRN_CANCEL_CONFIRMATION_REQUIRED",
                )
            ack_dt = invoice.ack_date or invoice.updated_at or _utc_now()
            if ack_dt.tzinfo is None:
                ack_dt = ack_dt.replace(tzinfo=timezone.utc)
            if (_utc_now() - ack_dt) > timedelta(hours=24):
                raise AccountingError(
                    "IRN cancellation window (24h) expired; issue a Credit Note instead.",
                    status_code=422,
                    error_code="IRN_CANCEL_WINDOW_EXPIRED",
                )

        # D11: Block cancelling an invoice while POSTED Credit/Debit Notes reference it.
        dependents = (
            await db.execute(
                select(Invoice.invoice_number).where(
                    Invoice.company_id == company.id,
                    Invoice.original_invoice_id == invoice.id,
                    Invoice.status == InvoiceStatus.POSTED.value,
                )
            )
        ).scalars().all()
        if dependents:
            raise InvalidVoucherError(
                f"Cancel dependent Credit/Debit Notes first: {', '.join(dependents)}."
            )

        fy = await db.get(FiscalYear, invoice.fiscal_year_id)
        if fy is None:
            raise ResourceNotFoundError(f"FiscalYear id={invoice.fiscal_year_id} not found.")
        _assert_period_open(fy, invoice.invoice_date)

        invoice_pk = invoice.id
        company_pk = company.id
        reason_clean = payload.reason.strip()
        before_snap = _invoice_audit_snapshot(invoice)
        cancelled_voucher_before: dict | None = None
        if invoice.status == InvoiceStatus.DRAFT.value:
            invoice.status = InvoiceStatus.CANCELLED.value
            invoice.cancelled_at = _utc_now()
            invoice.cancellation_reason = reason_clean
            invoice.version_seq = int(invoice.version_seq) + 1
        else:
            if invoice.invoice_type == InvoiceType.PURCHASE.value:
                await cancel_tds_deduction_for_invoice(
                    db, company_id=company.id, invoice_id=invoice.id
                )

            if invoice.invoice_type in (
                InvoiceType.PURCHASE.value,
                InvoiceType.CREDIT_NOTE.value,
            ):
                await inventory_service.reverse_inward_invoice_lots(
                    db,
                    company_id=company.id,
                    invoice_id=invoice.id,
                    reversal_date=invoice.invoice_date,
                    voucher_id=invoice.voucher_id,
                )
            else:
                await inventory_service.reverse_outward_invoice_movements(
                    db,
                    company_id=company.id,
                    invoice_id=invoice.id,
                    reversal_date=invoice.invoice_date,
                    voucher_id=invoice.voucher_id,
                )

            if invoice.voucher is not None:
                cancelled_voucher_before = await _capture_voucher_snapshot(db, invoice.voucher)
                invoice.voucher.status = VoucherStatus.CANCELLED.value
                invoice.voucher.version_seq = int(invoice.voucher.version_seq) + 1

            invoice.status = InvoiceStatus.CANCELLED.value
            invoice.cancelled_at = _utc_now()
            invoice.cancellation_reason = reason_clean
            invoice.version_seq = int(invoice.version_seq) + 1

        await db.flush()
        if cancelled_voucher_before is not None and invoice.voucher is not None:
            cancelled_voucher_after = await _capture_voucher_snapshot(db, invoice.voucher)
            await record_audit_event(
                db,
                company_id=company_pk,
                entity_type=AuditEntityType.VOUCHER.value,
                entity_id=invoice.voucher.id,
                entity_ref=invoice.voucher.voucher_number,
                action_type=AuditActionType.CANCEL.value,
                before_snapshot=cancelled_voucher_before,
                after_snapshot=cancelled_voucher_after,
                effective_date=invoice.voucher.voucher_date,
                edit_reason=reason_clean,
                version_seq=int(invoice.voucher.version_seq),
            )
        loaded_a, _ca, _pa = await _load_invoice_detail(db, company_pk, invoice_pk)
        await record_audit_event(
            db,
            company_id=company_pk,
            entity_type=AuditEntityType.INVOICE.value,
            entity_id=invoice_pk,
            entity_ref=loaded_a.invoice_number,
            action_type=AuditActionType.CANCEL.value,
            before_snapshot=before_snap,
            after_snapshot=_invoice_audit_snapshot(loaded_a),
            effective_date=loaded_a.invoice_date,
            edit_reason=reason_clean,
            version_seq=int(loaded_a.version_seq),
        )
        await db.commit()
    except OperationalError as exc:
        await db.rollback()
        if _is_sqlite_busy(exc):
            raise ConcurrencyConflictError(
                "Ledger is busy with another posting; please retry."
            ) from exc
        raise
    except Exception:
        await db.rollback()
        raise

    loaded, comp, prt = await _load_invoice_detail(db, company_pk, invoice_pk)
    return _serialize_invoice_detail(loaded, comp, prt)
