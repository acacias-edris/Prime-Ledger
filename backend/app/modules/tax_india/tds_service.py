from __future__ import annotations

import csv
import io
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import begin_write_transaction
from app.core.money import ZERO, quantize_money
from app.models.company import FiscalYear
from app.models.invoicing import Invoice, InvoiceStatus, InvoiceType
from app.models.ledger import Ledger
from app.models.tax_compliance import TdsDeduction, TdsSection, TdsThresholdBasis
from app.modules.banking.parser import sanitize_csv_cell
from app.modules.ledger.exceptions import AccountingError, ResourceNotFoundError
from app.modules.ledger.service import (
    _acquire_company_write_lock,
    _fy_for_date,
    _get_company,
)
from app.modules.tax_india.schemas import (
    Challan281SectionRow,
    Challan281SummaryResponse,
    Form26qDeductionRow,
    Form26qScheduleResponse,
    RecordTdsChallanRequest,
    TdsPreviewRequest,
    TdsPreviewResponse,
    TdsSectionCreate,
    TdsSectionRead,
)
from app.modules.tax_india.validators import (
    get_indian_fy_quarter,
    parse_indian_fy_quarter_dates,
    parse_return_period,
    tds_challan_due_date,
    validate_pan,
)


def _serialize_section(sec: TdsSection) -> TdsSectionRead:
    return TdsSectionRead(
        id=sec.id,
        company_id=sec.company_id,
        section_code=sec.section_code,
        description=sec.description,
        rate_individual_huf=quantize_money(sec.rate_individual_huf),
        rate_company_other=quantize_money(sec.rate_company_other),
        rate_no_pan=quantize_money(sec.rate_no_pan),
        single_txn_threshold=quantize_money(sec.single_txn_threshold),
        annual_agg_threshold=quantize_money(sec.annual_agg_threshold),
        threshold_basis=TdsThresholdBasis(sec.threshold_basis),
        tds_payable_ledger_id=sec.tds_payable_ledger_id,
        tds_payable_ledger_name=sec.tds_payable_ledger.name if sec.tds_payable_ledger else None,
        effective_from=sec.effective_from,
        effective_to=sec.effective_to,
        is_active=sec.is_active,
    )


async def list_tds_sections(
    db: AsyncSession, company_id: int | None, *, active_only: bool = True
) -> list[TdsSectionRead]:
    company = await _get_company(db, company_id)
    stmt = (
        select(TdsSection)
        .options(selectinload(TdsSection.tds_payable_ledger))
        .where(TdsSection.company_id == company.id)
        .order_by(TdsSection.section_code.asc(), TdsSection.effective_from.desc())
    )
    if active_only:
        stmt = stmt.where(TdsSection.is_active.is_(True))
    rows = list((await db.execute(stmt)).scalars().all())
    return [_serialize_section(r) for r in rows]


async def create_tds_section(
    db: AsyncSession, payload: TdsSectionCreate, company_id: int | None
) -> TdsSectionRead:
    await begin_write_transaction(db)
    try:
        company = await _get_company(db, company_id)
        await _acquire_company_write_lock(db, company.id)

        ldg = (
            await db.execute(
                select(Ledger).where(
                    Ledger.id == payload.tds_payable_ledger_id,
                    Ledger.company_id == company.id,
                )
            )
        ).scalar_one_or_none()
        if ldg is None:
            raise ResourceNotFoundError(
                f"TDS payable ledger id={payload.tds_payable_ledger_id} not found."
            )

        sec = TdsSection(
            company_id=company.id,
            section_code=payload.section_code.strip().upper()
            if payload.section_code.strip().lower().startswith("194") is False
            else payload.section_code.strip(),
            description=payload.description.strip(),
            rate_individual_huf=quantize_money(payload.rate_individual_huf),
            rate_company_other=quantize_money(payload.rate_company_other),
            rate_no_pan=quantize_money(payload.rate_no_pan),
            single_txn_threshold=quantize_money(payload.single_txn_threshold),
            annual_agg_threshold=quantize_money(payload.annual_agg_threshold),
            threshold_basis=payload.threshold_basis.value,
            tds_payable_ledger_id=ldg.id,
            effective_from=payload.effective_from,
            effective_to=payload.effective_to,
            is_active=True,
        )
        db.add(sec)
        await db.flush()
        sec_id = sec.id
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    loaded = (
        await db.execute(
            select(TdsSection)
            .options(selectinload(TdsSection.tds_payable_ledger))
            .where(TdsSection.id == sec_id)
        )
    ).scalar_one()
    return _serialize_section(loaded)


async def compute_tds_in_tx(
    db: AsyncSession,
    *,
    company_id: int,
    fiscal_year_id: int,
    vendor_ledger: Ledger,
    section: TdsSection,
    gross_amount: Decimal,
    deduction_date: date,
    exclude_invoice_id: int | None = None,
) -> TdsPreviewResponse:
    if not section.is_active:
        raise AccountingError(
            f"TDS Section {section.section_code} is inactive.",
            status_code=422,
            error_code="TDS_SECTION_INACTIVE",
        )
    if deduction_date < section.effective_from or (
        section.effective_to is not None and deduction_date > section.effective_to
    ):
        raise AccountingError(
            f"TDS Section {section.section_code} is not effective on {deduction_date.isoformat()}.",
            status_code=422,
            error_code="TDS_SECTION_OUT_OF_DATE",
        )

    gross_q = quantize_money(gross_amount)
    pan_valid = validate_pan(vendor_ledger.party_pan)
    if not pan_valid:
        rate = quantize_money(section.rate_no_pan)
        sec_206aa = True
    else:
        rate = quantize_money(
            section.rate_individual_huf
            if vendor_ledger.deductee_type == "INDIVIDUAL_HUF"
            else section.rate_company_other
        )
        sec_206aa = False

    # Prior FY gross taxable spend on POSTED PURCHASE invoices under this vendor & section
    inv_stmt = select(Invoice.taxable_total).where(
        Invoice.company_id == company_id,
        Invoice.fiscal_year_id == fiscal_year_id,
        Invoice.party_ledger_id == vendor_ledger.id,
        Invoice.tds_section_id == section.id,
        Invoice.invoice_type == InvoiceType.PURCHASE.value,
        Invoice.status == InvoiceStatus.POSTED.value,
    )
    if exclude_invoice_id is not None:
        inv_stmt = inv_stmt.where(Invoice.id != exclude_invoice_id)

    prior_inv_totals = list((await db.execute(inv_stmt)).scalars().all())
    prior_gross = quantize_money(sum((quantize_money(v) for v in prior_inv_totals), ZERO))

    # Prior FY taxed base from active TdsDeduction rows whose linked invoice is still POSTED (or standalone)
    ded_stmt = (
        select(TdsDeduction.gross_amount)
        .outerjoin(Invoice, TdsDeduction.invoice_id == Invoice.id)
        .where(
            TdsDeduction.company_id == company_id,
            TdsDeduction.fiscal_year_id == fiscal_year_id,
            TdsDeduction.vendor_ledger_id == vendor_ledger.id,
            TdsDeduction.tds_section_id == section.id,
            TdsDeduction.is_cancelled.is_(False),
            (Invoice.id.is_(None)) | (Invoice.status == InvoiceStatus.POSTED.value),
        )
    )
    prior_ded_totals = list((await db.execute(ded_stmt)).scalars().all())
    prior_taxed_base = quantize_money(sum((quantize_money(v) for v in prior_ded_totals), ZERO))

    prior_untaxed_gross = max(ZERO, quantize_money(prior_gross - prior_taxed_base))
    cumulative_gross = quantize_money(prior_gross + gross_q)

    single_thresh = quantize_money(section.single_txn_threshold)
    annual_thresh = quantize_money(section.annual_agg_threshold)

    single_triggered = (single_thresh > ZERO) and (gross_q > single_thresh)
    annual_triggered = (annual_thresh > ZERO) and (cumulative_gross > annual_thresh)
    no_threshold = (single_thresh == ZERO) and (annual_thresh == ZERO)
    is_triggered = single_triggered or annual_triggered or no_threshold

    if not is_triggered:
        tds_base = ZERO
        tds_amount = ZERO
        trigger_reason = "BELOW_THRESHOLD"
    elif section.threshold_basis == TdsThresholdBasis.EXCESS_ONLY.value:
        total_excess = max(ZERO, quantize_money(cumulative_gross - annual_thresh))
        tds_base = max(ZERO, quantize_money(total_excess - prior_taxed_base))
        trigger_reason = "ANNUAL_EXCESS_194Q"
    else:
        if annual_triggered:
            tds_base = quantize_money(prior_untaxed_gross + gross_q)
            trigger_reason = (
                "ANNUAL_AGGREGATE_CATCHUP"
                if prior_untaxed_gross > ZERO
                else "ANNUAL_AGGREGATE"
            )
        else:
            tds_base = gross_q
            trigger_reason = (
                "SINGLE_TXN_THRESHOLD" if single_triggered else "NO_THRESHOLD"
            )

    tds_amount = quantize_money(tds_base * rate / Decimal("100"))

    return TdsPreviewResponse(
        vendor_ledger_id=vendor_ledger.id,
        tds_section_id=section.id,
        section_code=section.section_code,
        deductee_type=vendor_ledger.deductee_type,
        pan_valid=pan_valid,
        sec_206aa_applied=sec_206aa,
        rate=rate,
        prior_gross=prior_gross,
        prior_taxed_base=prior_taxed_base,
        prior_untaxed_gross=prior_untaxed_gross,
        cumulative_gross=cumulative_gross,
        single_txn_threshold=single_thresh,
        annual_agg_threshold=annual_thresh,
        threshold_basis=TdsThresholdBasis(section.threshold_basis),
        is_triggered=is_triggered,
        trigger_reason=trigger_reason,
        tds_base=tds_base,
        tds_amount=tds_amount,
    )


async def preview_tds_deduction(
    db: AsyncSession, payload: TdsPreviewRequest, company_id: int | None
) -> TdsPreviewResponse:
    company = await _get_company(db, company_id)
    vendor = (
        await db.execute(
            select(Ledger).where(
                Ledger.id == payload.vendor_ledger_id,
                Ledger.company_id == company.id,
            )
        )
    ).scalar_one_or_none()
    if vendor is None:
        raise ResourceNotFoundError(
            f"Vendor ledger id={payload.vendor_ledger_id} not found."
        )

    section = (
        await db.execute(
            select(TdsSection).where(
                TdsSection.id == payload.tds_section_id,
                TdsSection.company_id == company.id,
            )
        )
    ).scalar_one_or_none()
    if section is None:
        raise ResourceNotFoundError(
            f"TDS section id={payload.tds_section_id} not found."
        )

    if payload.fiscal_year_id is not None:
        fy = await db.get(FiscalYear, payload.fiscal_year_id)
        if fy is None or fy.company_id != company.id:
            raise ResourceNotFoundError(f"FiscalYear id={payload.fiscal_year_id} not found.")
    else:
        fy = await _fy_for_date(db, company.id, payload.deduction_date)
        if fy is None:
            raise AccountingError(
                f"Date {payload.deduction_date.isoformat()} does not fall in any configured fiscal year.",
                status_code=422,
                error_code="FISCAL_YEAR_NOT_FOUND",
            )

    return await compute_tds_in_tx(
        db,
        company_id=company.id,
        fiscal_year_id=fy.id,
        vendor_ledger=vendor,
        section=section,
        gross_amount=quantize_money(payload.gross_amount),
        deduction_date=payload.deduction_date,
    )


async def cancel_tds_deduction_for_invoice(
    db: AsyncSession,
    *,
    company_id: int,
    invoice_id: int,
) -> list[TdsDeduction]:
    """
    Voids every active TdsDeduction linked to a Purchase Invoice being cancelled
    inside the caller's atomic write transaction. Blocks cancellation if the TDS
    deduction was already deposited against an ITNS 281 challan.
    """
    rows = list(
        (
            await db.execute(
                select(TdsDeduction).where(
                    TdsDeduction.company_id == company_id,
                    TdsDeduction.invoice_id == invoice_id,
                    TdsDeduction.is_cancelled.is_(False),
                )
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        return []

    for ded in rows:
        if ded.challan_no and ded.challan_no.strip():
            raise AccountingError(
                f"Cannot cancel invoice id={invoice_id}: TDS deduction id={ded.id} "
                f"was already deposited via challan {ded.challan_no}/{ded.bsr_code}. "
                "Clear or revise challan statement before cancelling this invoice.",
                status_code=422,
                error_code="TDS_DEDUCTION_ALREADY_DEPOSITED",
            )
        ded.is_cancelled = True

    await db.flush()
    return rows


async def get_challan_281_summary(
    db: AsyncSession, company_id: int | None, period: str
) -> Challan281SummaryResponse:
    period_start, period_end = parse_return_period(period)
    due_dt = tds_challan_due_date(period_end)
    company = await _get_company(db, company_id)

    rows = list(
        (
            await db.execute(
                select(TdsDeduction)
                .options(selectinload(TdsDeduction.tds_section))
                .where(
                    TdsDeduction.company_id == company.id,
                    TdsDeduction.is_cancelled.is_(False),
                    TdsDeduction.deduction_date >= period_start,
                    TdsDeduction.deduction_date <= period_end,
                )
                .order_by(TdsDeduction.tds_section_id.asc(), TdsDeduction.deduction_date.asc())
            )
        )
        .scalars()
        .all()
    )

    grouped: dict[int, dict[str, object]] = {}
    for ded in rows:
        sec = ded.tds_section
        entry = grouped.get(sec.id)
        if entry is None:
            entry = {
                "tds_section_id": sec.id,
                "section_code": sec.section_code,
                "description": sec.description,
                "deduction_count": 0,
                "total_gross": ZERO,
                "total_tds": ZERO,
                "deposited_tds": ZERO,
            }
            grouped[sec.id] = entry
        entry["deduction_count"] = int(entry["deduction_count"]) + 1
        entry["total_gross"] = quantize_money(Decimal(entry["total_gross"]) + quantize_money(ded.gross_amount))  # type: ignore[arg-type]
        amt = quantize_money(ded.tds_amount)
        entry["total_tds"] = quantize_money(Decimal(entry["total_tds"]) + amt)  # type: ignore[arg-type]
        if ded.challan_no and ded.challan_no.strip():
            entry["deposited_tds"] = quantize_money(Decimal(entry["deposited_tds"]) + amt)  # type: ignore[arg-type]

    summary_rows: list[Challan281SectionRow] = []
    tot_tds = ZERO
    dep_tds = ZERO
    for _sid, ent in sorted(grouped.items(), key=lambda x: str(x[1]["section_code"])):
        t_tds = quantize_money(Decimal(ent["total_tds"]))  # type: ignore[arg-type]
        d_tds = quantize_money(Decimal(ent["deposited_tds"]))  # type: ignore[arg-type]
        p_tds = max(ZERO, quantize_money(t_tds - d_tds))
        tot_tds = quantize_money(tot_tds + t_tds)
        dep_tds = quantize_money(dep_tds + d_tds)
        summary_rows.append(
            Challan281SectionRow(
                tds_section_id=int(ent["tds_section_id"]),  # type: ignore[arg-type]
                section_code=str(ent["section_code"]),
                description=str(ent["description"]),
                deduction_count=int(ent["deduction_count"]),  # type: ignore[arg-type]
                total_gross=quantize_money(Decimal(ent["total_gross"])),  # type: ignore[arg-type]
                total_tds=t_tds,
                deposited_tds=d_tds,
                pending_tds=p_tds,
                due_date=due_dt,
            )
        )

    return Challan281SummaryResponse(
        company_id=company.id,
        return_period=period.strip(),
        due_date=due_dt,
        rows=summary_rows,
        total_tds=tot_tds,
        deposited_tds=dep_tds,
        pending_tds=max(ZERO, quantize_money(tot_tds - dep_tds)),
    )


def _serialize_26q_row(ded: TdsDeduction) -> Form26qDeductionRow:
    pan_valid = bool(ded.pan_available and ded.vendor_ledger and validate_pan(ded.vendor_ledger.party_pan))
    pan_disp = (
        ded.vendor_ledger.party_pan.strip().upper()
        if (pan_valid and ded.vendor_ledger and ded.vendor_ledger.party_pan)
        else "PANNOTAVBL"
    )
    return Form26qDeductionRow(
        id=ded.id,
        voucher_id=ded.voucher_id,
        voucher_number=ded.voucher.voucher_number if ded.voucher else None,
        invoice_id=ded.invoice_id,
        invoice_number=ded.invoice.invoice_number if ded.invoice else None,
        vendor_ledger_id=ded.vendor_ledger_id,
        vendor_name=ded.vendor_ledger.name if ded.vendor_ledger else "",
        party_pan=ded.vendor_ledger.party_pan if ded.vendor_ledger else None,
        pan_display=pan_disp,
        deductee_type=ded.vendor_ledger.deductee_type if ded.vendor_ledger else "COMPANY_OTHER",
        tds_section_id=ded.tds_section_id,
        section_code=ded.tds_section.section_code if ded.tds_section else "",
        deduction_date=ded.deduction_date,
        quarter=ded.quarter,
        gross_amount=quantize_money(ded.gross_amount),
        tds_rate_applied=quantize_money(ded.tds_rate_applied),
        tds_amount=quantize_money(ded.tds_amount),
        pan_available=ded.pan_available,
        sec_206aa_flag=not ded.pan_available,
        challan_no=ded.challan_no,
        bsr_code=ded.bsr_code,
        challan_date=ded.challan_date,
        is_cancelled=ded.is_cancelled,
    )


async def record_tds_challan(
    db: AsyncSession,
    deduction_id: int,
    payload: RecordTdsChallanRequest,
    company_id: int | None,
) -> Form26qDeductionRow:
    await begin_write_transaction(db)
    try:
        company = await _get_company(db, company_id)
        await _acquire_company_write_lock(db, company.id)

        ded = (
            await db.execute(
                select(TdsDeduction)
                .options(
                    selectinload(TdsDeduction.vendor_ledger),
                    selectinload(TdsDeduction.tds_section),
                    selectinload(TdsDeduction.voucher),
                    selectinload(TdsDeduction.invoice),
                )
                .where(
                    TdsDeduction.id == deduction_id,
                    TdsDeduction.company_id == company.id,
                )
            )
        ).scalar_one_or_none()
        if ded is None:
            raise ResourceNotFoundError(f"TdsDeduction id={deduction_id} not found.")
        if ded.is_cancelled:
            raise AccountingError(
                "Cannot record challan against a cancelled TDS deduction.",
                status_code=422,
                error_code="TDS_DEDUCTION_CANCELLED",
            )

        ded.challan_no = payload.challan_no.strip()
        ded.challan_date = payload.challan_date
        ded.bsr_code = payload.bsr_code.strip()
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    return _serialize_26q_row(ded)


async def get_form_26q_schedule(
    db: AsyncSession,
    company_id: int | None,
    *,
    fiscal_year_id: int | None = None,
    quarter: str,
) -> Form26qScheduleResponse:
    q_norm = (quarter or "").strip().upper()
    if q_norm not in ("Q1", "Q2", "Q3", "Q4"):
        raise AccountingError(
            f"Invalid quarter '{quarter}'. Expected Q1, Q2, Q3, or Q4.",
            status_code=422,
            error_code="INVALID_QUARTER",
        )

    company = await _get_company(db, company_id)
    if fiscal_year_id is not None:
        fy = await db.get(FiscalYear, fiscal_year_id)
    else:
        fy = (
            await db.execute(
                select(FiscalYear)
                .where(FiscalYear.company_id == company.id)
                .order_by(FiscalYear.is_current.desc(), FiscalYear.start_date.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
    if fy is None or fy.company_id != company.id:
        raise ResourceNotFoundError("Configured fiscal year not found.")

    _q_start, _q_end = parse_indian_fy_quarter_dates(fy.start_date, q_norm)

    rows = list(
        (
            await db.execute(
                select(TdsDeduction)
                .options(
                    selectinload(TdsDeduction.vendor_ledger),
                    selectinload(TdsDeduction.tds_section),
                    selectinload(TdsDeduction.voucher),
                    selectinload(TdsDeduction.invoice),
                )
                .where(
                    TdsDeduction.company_id == company.id,
                    TdsDeduction.fiscal_year_id == fy.id,
                    TdsDeduction.quarter == q_norm,
                    TdsDeduction.is_cancelled.is_(False),
                )
                .order_by(TdsDeduction.deduction_date.asc(), TdsDeduction.id.asc())
            )
        )
        .scalars()
        .all()
    )

    serialized = [_serialize_26q_row(r) for r in rows]
    tot_gross = quantize_money(sum((r.gross_amount for r in serialized), ZERO))
    tot_tds = quantize_money(sum((r.tds_amount for r in serialized), ZERO))
    sec_206aa_cnt = sum(1 for r in serialized if r.sec_206aa_flag)

    return Form26qScheduleResponse(
        company_id=company.id,
        fiscal_year_id=fy.id,
        fiscal_year_label=fy.label,
        quarter=q_norm,
        rows=serialized,
        total_gross=tot_gross,
        total_tds=tot_tds,
        sec_206aa_count=sec_206aa_cnt,
    )


async def export_form_26q_csv(
    db: AsyncSession,
    company_id: int | None,
    *,
    fiscal_year_id: int | None = None,
    quarter: str,
) -> str:
    schedule = await get_form_26q_schedule(
        db, company_id, fiscal_year_id=fiscal_year_id, quarter=quarter
    )
    buf = io.StringIO()
    writer = csv.writer(buf)
    headers = [
        "Quarter",
        "Deduction Date",
        "Section",
        "Vendor Name",
        "PAN",
        "Deductee Type",
        "Sec 206AA Applied",
        "Voucher Number",
        "Invoice Number",
        "Gross Taxable Base",
        "Rate (%)",
        "TDS Amount",
        "Challan No",
        "BSR Code",
        "Challan Date",
    ]
    writer.writerow([sanitize_csv_cell(h) for h in headers])
    for r in schedule.rows:
        writer.writerow(
            [
                sanitize_csv_cell(r.quarter),
                sanitize_csv_cell(r.deduction_date.isoformat()),
                sanitize_csv_cell(r.section_code),
                sanitize_csv_cell(r.vendor_name),
                sanitize_csv_cell(r.pan_display),
                sanitize_csv_cell(r.deductee_type),
                sanitize_csv_cell("YES (20%)" if r.sec_206aa_flag else "NO"),
                sanitize_csv_cell(r.voucher_number or ""),
                sanitize_csv_cell(r.invoice_number or ""),
                sanitize_csv_cell(str(r.gross_amount), is_numeric=True),
                sanitize_csv_cell(str(r.tds_rate_applied), is_numeric=True),
                sanitize_csv_cell(str(r.tds_amount), is_numeric=True),
                sanitize_csv_cell(r.challan_no or ""),
                sanitize_csv_cell(r.bsr_code or ""),
                sanitize_csv_cell(r.challan_date.isoformat() if r.challan_date else ""),
            ]
        )
    return buf.getvalue()
