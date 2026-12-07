from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
import json

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import begin_write_transaction
from app.core.money import ZERO, quantize_money
from app.core.tenancy import bind_postgres_rls_company
from app.models.audit import AuditActionType, AuditEntityType
from app.models.auth import CompanyMembership, CompanyRole, User
from app.models.company import Company, FiscalYear
from app.models.gst import GstTaxSlab
from app.models.inventory import Godown, UnitOfMeasure
from app.models.ledger import (
    AccountGroup,
    AccountNature,
    DrCr,
    Ledger,
    Voucher,
    VoucherStatus,
    VoucherType,
)
from app.modules.audit.service import record_audit_event
from app.modules.core.schemas import (
    CompanyCreateRequest,
    CompanyListItemRead,
    FiscalYearCarryForwardRequest,
    FiscalYearCarryForwardResponse,
    FiscalYearCreateRequest,
    FiscalYearLockRequest,
    InvoiceTemplateConfig,
    InvoiceTemplateRead,
)
from app.modules.ledger import service as ledger_service
from app.modules.ledger.exceptions import (
    AccountingError,
    DuplicateResourceError,
    InvalidVoucherError,
    ResourceNotFoundError,
)
from app.modules.ledger.schemas import (
    FiscalYearRead,
    VoucherCreate,
    VoucherLineCreate,
)

# 28 Standard Tally Prime Account Groups (15 Primary + 13 Sub-Groups)
BOOTSTRAP_TALLY_28_GROUPS: list[
    tuple[str, str, str | None, AccountNature, bool, bool, int]
] = [
    ("GRP-CAP", "Capital Account", None, AccountNature.EQUITY, True, False, 10),
    ("GRP-LOAN", "Loans (Liability)", None, AccountNature.LIABILITY, True, False, 20),
    ("GRP-CLIA", "Current Liabilities", None, AccountNature.LIABILITY, True, False, 30),
    ("GRP-FA", "Fixed Assets", None, AccountNature.ASSET, True, False, 40),
    ("GRP-INV", "Investments", None, AccountNature.ASSET, True, False, 50),
    ("GRP-CASS", "Current Assets", None, AccountNature.ASSET, True, False, 60),
    ("GRP-BRCH", "Branch / Divisions", None, AccountNature.ASSET, True, False, 70),
    ("GRP-MISC", "Misc. Expenses (ASSET)", None, AccountNature.ASSET, True, False, 80),
    ("GRP-SUSP", "Suspense A/c", None, AccountNature.LIABILITY, True, False, 90),
    ("GRP-SALE", "Sales Accounts", None, AccountNature.INCOME, True, True, 100),
    ("GRP-PURC", "Purchase Accounts", None, AccountNature.EXPENSE, True, True, 110),
    ("GRP-DINC", "Direct Incomes", None, AccountNature.INCOME, True, True, 120),
    ("GRP-DEXP", "Direct Expenses", None, AccountNature.EXPENSE, True, True, 130),
    ("GRP-IINC", "Indirect Incomes", None, AccountNature.INCOME, True, False, 140),
    ("GRP-IEXP", "Indirect Expenses", None, AccountNature.EXPENSE, True, False, 150),
    ("GRP-RES", "Reserves & Surplus", "GRP-CAP", AccountNature.EQUITY, False, False, 15),
    ("GRP-BOD", "Bank OD A/c", "GRP-LOAN", AccountNature.LIABILITY, False, False, 22),
    ("GRP-SLON", "Secured Loans", "GRP-LOAN", AccountNature.LIABILITY, False, False, 24),
    ("GRP-ULON", "Unsecured Loans", "GRP-LOAN", AccountNature.LIABILITY, False, False, 26),
    ("GRP-DUTY", "Duties & Taxes", "GRP-CLIA", AccountNature.LIABILITY, False, False, 32),
    ("GRP-PROV", "Provisions", "GRP-CLIA", AccountNature.LIABILITY, False, False, 34),
    ("GRP-CRED", "Sundry Creditors", "GRP-CLIA", AccountNature.LIABILITY, False, False, 36),
    ("GRP-STCK", "Stock-in-Hand", "GRP-CASS", AccountNature.ASSET, False, False, 62),
    ("GRP-DEP", "Deposits (Asset)", "GRP-CASS", AccountNature.ASSET, False, False, 63),
    ("GRP-LADV", "Loans & Advances (Asset)", "GRP-CASS", AccountNature.ASSET, False, False, 64),
    ("GRP-DEBT", "Sundry Debtors", "GRP-CASS", AccountNature.ASSET, False, False, 65),
    ("GRP-CASH", "Cash-in-Hand", "GRP-CASS", AccountNature.ASSET, False, False, 66),
    ("GRP-BANK", "Bank Accounts", "GRP-CASS", AccountNature.ASSET, False, False, 67),
]

BOOTSTRAP_SYSTEM_LEDGERS: list[tuple[str, str, str, DrCr]] = [
    ("1001", "Cash-in-Hand", "GRP-CASH", DrCr.DR),
    ("1210", "Stock-in-Hand", "GRP-CASS", DrCr.DR),
    ("3001", "Share Capital — Equity", "GRP-CAP", DrCr.CR),
    ("3100", "Retained Earnings / Reserves & Surplus", "GRP-RES", DrCr.CR),
    ("4010", "Sales Account", "GRP-SALE", DrCr.CR),
    ("4020", "Sales Returns", "GRP-SALE", DrCr.DR),
    ("5010", "Purchase Account", "GRP-PURC", DrCr.DR),
    ("5110", "Cost of Goods Sold", "GRP-DEXP", DrCr.DR),
    ("2121", "Input CGST", "GRP-CASS", DrCr.DR),
    ("2122", "Input SGST", "GRP-CASS", DrCr.DR),
    ("2123", "Input IGST", "GRP-CASS", DrCr.DR),
    ("2131", "Output CGST", "GRP-DUTY", DrCr.CR),
    ("2132", "Output SGST", "GRP-DUTY", DrCr.CR),
    ("2133", "Output IGST", "GRP-DUTY", DrCr.CR),
    ("2120", "GST Electronic Cash Ledger Payable", "GRP-DUTY", DrCr.CR),
    ("5301", "Round Off", "GRP-IEXP", DrCr.DR),
]

BOOTSTRAP_GST_SLABS: list[tuple[str, str, str, str, str, str]] = [
    ("GST-0", "GST 0% (Exempt/Nil)", "0.0000", "0.0000", "0.0000", "0.0000"),
    ("GST-5", "GST 5%", "2.5000", "2.5000", "5.0000", "0.0000"),
    ("GST-12", "GST 12%", "6.0000", "6.0000", "12.0000", "0.0000"),
    ("GST-18", "GST 18%", "9.0000", "9.0000", "18.0000", "0.0000"),
    ("GST-28", "GST 28%", "14.0000", "14.0000", "28.0000", "0.0000"),
]

BOOTSTRAP_UQC_UNITS: list[tuple[str, str, str, int]] = [
    ("Nos", "Numbers", "NOS", 0),
    ("kg", "Kilograms", "KGS", 3),
    ("m", "Meters", "MTR", 2),
    ("Box", "Box", "BOX", 0),
    ("Pcs", "Pieces", "PCS", 0),
    ("NA", "Not Applicable (Services)", "NA", 0),
]


def _fy_label(start_year: int) -> str:
    return f"FY {start_year}-{str(start_year + 1)[-2:]}"


def _pick_active_fy(fys: list[FiscalYear]) -> FiscalYear:
    today = date.today()
    for fy in fys:
        if fy.start_date <= today <= fy.end_date:
            return fy
    return sorted(fys, key=lambda item: item.start_date, reverse=True)[0]


async def list_companies(
    db: AsyncSession, *, user_id: int | None = None
) -> list[CompanyListItemRead]:
    stmt = (
        select(Company)
        .options(selectinload(Company.fiscal_years))
        .where(Company.is_active.is_(True))
        .order_by(Company.id.asc())
    )
    if user_id is not None:
        stmt = stmt.join(
            CompanyMembership,
            CompanyMembership.company_id == Company.id,
        ).where(
            CompanyMembership.user_id == user_id,
            CompanyMembership.is_active.is_(True),
        )
    companies = list((await db.execute(stmt)).scalars().all())
    items: list[CompanyListItemRead] = []
    for comp in companies:
        if not comp.fiscal_years:
            continue
        active_fy = _pick_active_fy(list(comp.fiscal_years))
        items.append(
            CompanyListItemRead(
                id=comp.id,
                name=comp.name,
                legal_name=comp.legal_name,
                gstin=comp.gstin,
                state_code=comp.state_code,
                address=comp.address,
                base_currency=comp.base_currency,
                number_format=comp.number_format,
                active_fiscal_year=FiscalYearRead.model_validate(active_fy),
            )
        )
    return items


async def bootstrap_indian_company(
    db: AsyncSession,
    payload: CompanyCreateRequest,
    *,
    current_user: User | None = None,
    commit: bool = True,
) -> CompanyListItemRead:
    if commit:
        await begin_write_transaction(db)

    existing = (
        await db.execute(
            select(Company).where(
                Company.legal_name == payload.legal_name.strip(),
                Company.is_active.is_(True),
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise DuplicateResourceError(
            f"Company with legal_name '{payload.legal_name}' already exists."
        )

    company = Company(
        name=payload.name.strip(),
        legal_name=payload.legal_name.strip(),
        country_code="IN",
        state_code=payload.state_code,
        gstin=payload.gstin,
        address=payload.address.strip() if payload.address and payload.address.strip() else None,
        base_currency="INR",
        number_format="INDIAN_LAKH",
        fy_start_month=4,
        is_active=True,
    )
    db.add(company)
    await db.flush()

    if current_user is not None:
        db.add(
            CompanyMembership(
                user_id=current_user.id,
                company_id=company.id,
                role=CompanyRole.OWNER.value,
                is_active=True,
            )
        )
        await db.flush()

    await bind_postgres_rls_company(db, company.id)

    fy_start = date(payload.fy_start_year, 4, 1)
    fy_end = date(payload.fy_start_year + 1, 3, 31)
    fy = FiscalYear(
        company_id=company.id,
        label=_fy_label(payload.fy_start_year),
        start_date=fy_start,
        end_date=fy_end,
        is_locked=False,
        lock_date=None,
        is_closed=False,
    )
    db.add(fy)
    await db.flush()

    groups_by_code: dict[str, AccountGroup] = {}
    for code, name, parent_code, nature, is_primary, affects_gp, order in BOOTSTRAP_TALLY_28_GROUPS:
        parent_id = groups_by_code[parent_code].id if parent_code else None
        grp = AccountGroup(
            company_id=company.id,
            code=code,
            name=name,
            parent_id=parent_id,
            nature=nature.value,
            is_primary=is_primary,
            affects_gross_profit=affects_gp,
            display_order=order,
        )
        db.add(grp)
        await db.flush()
        groups_by_code[code] = grp

    for code, name, grp_code, dr_cr in BOOTSTRAP_SYSTEM_LEDGERS:
        db.add(
            Ledger(
                company_id=company.id,
                group_id=groups_by_code[grp_code].id,
                code=code,
                name=name,
                opening_balance=ZERO,
                opening_dr_cr=dr_cr.value,
                credit_days=0,
                is_system_ledger=True,
                is_active=True,
            )
        )

    for code, name, cgst, sgst, igst, cess in BOOTSTRAP_GST_SLABS:
        db.add(
            GstTaxSlab(
                company_id=company.id,
                code=code,
                name=name,
                cgst_rate=quantize_money(cgst),
                sgst_rate=quantize_money(sgst),
                igst_rate=quantize_money(igst),
                cess_rate=quantize_money(cess),
                is_active=True,
            )
        )

    for symbol, formal, uqc, dp in BOOTSTRAP_UQC_UNITS:
        db.add(
            UnitOfMeasure(
                company_id=company.id,
                symbol=symbol,
                formal_name=formal,
                uqc_code=uqc,
                decimal_places=dp,
                is_active=True,
            )
        )

    db.add(
        Godown(
            company_id=company.id,
            code="MAIN-WH",
            name=f"{company.name} Main Godown",
            state_code=company.state_code,
            is_default=True,
            is_active=True,
        )
    )

    try:
        await db.flush()
        if commit:
            await db.commit()
    except IntegrityError as exc:
        if commit:
            await db.rollback()
        raise DuplicateResourceError("Company bootstrap collided with existing master data.") from exc

    return CompanyListItemRead(
        id=company.id,
        name=company.name,
        legal_name=company.legal_name,
        gstin=company.gstin,
        state_code=company.state_code,
        address=company.address,
        base_currency=company.base_currency,
        number_format=company.number_format,
        active_fiscal_year=FiscalYearRead.model_validate(fy),
    )


async def list_fiscal_years(db: AsyncSession, company_id: int) -> list[FiscalYearRead]:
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
    return [FiscalYearRead.model_validate(fy) for fy in fys]


async def create_fiscal_year(
    db: AsyncSession, company_id: int, payload: FiscalYearCreateRequest
) -> FiscalYearRead:
    await begin_write_transaction(db)
    await ledger_service._acquire_company_write_lock(db, company_id)

    new_start = date(payload.fy_start_year, 4, 1)
    new_end = date(payload.fy_start_year + 1, 3, 31)
    overlap = (
        await db.execute(
            select(FiscalYear).where(
                FiscalYear.company_id == company_id,
                FiscalYear.start_date <= new_end,
                FiscalYear.end_date >= new_start,
            )
        )
    ).scalar_one_or_none()
    if overlap is not None:
        raise AccountingError(
            f"Fiscal year {new_start.isoformat()}..{new_end.isoformat()} overlaps with '{overlap.label}'.",
            status_code=422,
            error_code="OVERLAPPING_FISCAL_YEAR",
        )

    fy = FiscalYear(
        company_id=company_id,
        label=_fy_label(payload.fy_start_year),
        start_date=new_start,
        end_date=new_end,
        is_locked=False,
        lock_date=None,
        is_closed=False,
    )
    db.add(fy)
    await db.flush()
    await record_audit_event(
        db,
        company_id=company_id,
        entity_type=AuditEntityType.FISCAL_YEAR.value,
        entity_id=fy.id,
        entity_ref=fy.label,
        action_type=AuditActionType.CREATE.value,
        before_snapshot=None,
        after_snapshot={
            "id": fy.id,
            "label": fy.label,
            "start_date": fy.start_date.isoformat(),
            "end_date": fy.end_date.isoformat(),
            "lock_date": None,
            "is_closed": False,
        },
        effective_date=fy.start_date,
    )
    await db.commit()
    await db.refresh(fy)
    return FiscalYearRead.model_validate(fy)


async def lock_fiscal_year(
    db: AsyncSession,
    company_id: int,
    fy_id: int,
    payload: FiscalYearLockRequest,
) -> FiscalYearRead:
    await begin_write_transaction(db)
    await ledger_service._acquire_company_write_lock(db, company_id)

    fy = (
        await db.execute(
            select(FiscalYear).where(
                FiscalYear.id == fy_id,
                FiscalYear.company_id == company_id,
            )
        )
    ).scalar_one_or_none()
    if fy is None:
        raise ResourceNotFoundError(f"FiscalYear id={fy_id} not found for company.")

    before_snap = {
        "id": fy.id,
        "label": fy.label,
        "lock_date": fy.lock_date.isoformat() if fy.lock_date else None,
        "is_closed": fy.is_closed,
        "is_locked": fy.is_locked,
    }

    fields_set = payload.model_fields_set
    if "lock_date" in fields_set:
        if payload.lock_date is not None and not (fy.start_date <= payload.lock_date <= fy.end_date):
            raise InvalidVoucherError(
                f"lock_date must lie within {fy.label} ({fy.start_date.isoformat()} to {fy.end_date.isoformat()})."
            )
        fy.lock_date = payload.lock_date

    if payload.is_closed is not None:
        fy.is_closed = bool(payload.is_closed)
        fy.is_locked = bool(payload.is_closed)

    await db.flush()
    after_snap = {
        "id": fy.id,
        "label": fy.label,
        "lock_date": fy.lock_date.isoformat() if fy.lock_date else None,
        "is_closed": fy.is_closed,
        "is_locked": fy.is_locked,
    }
    await record_audit_event(
        db,
        company_id=company_id,
        entity_type=AuditEntityType.FISCAL_YEAR.value,
        entity_id=fy.id,
        entity_ref=fy.label,
        action_type=AuditActionType.LOCK.value,
        before_snapshot=before_snap,
        after_snapshot=after_snap,
        effective_date=fy.lock_date or fy.end_date,
        edit_reason=payload.reason.strip() if payload.reason and payload.reason.strip() else "Period lock configuration updated",
    )
    await db.commit()
    await db.refresh(fy)
    return FiscalYearRead.model_validate(fy)


async def _ensure_retained_earnings_ledger(db: AsyncSession, company_id: int) -> Ledger:
    stmt = (
        select(Ledger)
        .join(AccountGroup, Ledger.group_id == AccountGroup.id)
        .options(selectinload(Ledger.group))
        .where(
            Ledger.company_id == company_id,
            AccountGroup.nature == AccountNature.EQUITY.value,
            (Ledger.code == "3100") | (Ledger.name.ilike("%Retained Earnings%")),
        )
        .order_by(Ledger.id.asc())
        .limit(1)
    )
    existing = (await db.execute(stmt)).scalar_one_or_none()
    if existing is not None:
        return existing

    reserves_grp = (
        await db.execute(
            select(AccountGroup).where(
                AccountGroup.company_id == company_id,
                AccountGroup.name == "Reserves & Surplus",
            )
        )
    ).scalar_one_or_none()
    if reserves_grp is None:
        reserves_grp = (
            await db.execute(
                select(AccountGroup)
                .where(
                    AccountGroup.company_id == company_id,
                    AccountGroup.nature == AccountNature.EQUITY.value,
                )
                .limit(1)
            )
        ).scalar_one()

    ledger = Ledger(
        company_id=company_id,
        group_id=reserves_grp.id,
        code="3100",
        name="Retained Earnings / Reserves & Surplus",
        opening_balance=ZERO,
        opening_dr_cr=DrCr.CR.value,
        credit_days=0,
        is_system_ledger=True,
        is_active=True,
    )
    ledger.group = reserves_grp
    db.add(ledger)
    await db.flush()
    return ledger


async def carry_forward_fiscal_year(
    db: AsyncSession,
    company_id: int,
    source_fy_id: int,
    payload: FiscalYearCarryForwardRequest | None = None,
) -> FiscalYearCarryForwardResponse:
    await begin_write_transaction(db)
    await ledger_service._acquire_company_write_lock(db, company_id)

    source_fy = (
        await db.execute(
            select(FiscalYear).where(
                FiscalYear.id == source_fy_id,
                FiscalYear.company_id == company_id,
            )
        )
    ).scalar_one_or_none()
    if source_fy is None:
        raise ResourceNotFoundError(f"Source FiscalYear id={source_fy_id} not found for company.")

    req = payload or FiscalYearCarryForwardRequest()
    next_start = source_fy.end_date + timedelta(days=1)
    if req.target_fiscal_year_id is not None:
        target_fy = (
            await db.execute(
                select(FiscalYear).where(
                    FiscalYear.id == req.target_fiscal_year_id,
                    FiscalYear.company_id == company_id,
                )
            )
        ).scalar_one_or_none()
        if target_fy is None:
            raise ResourceNotFoundError(
                f"Target FiscalYear id={req.target_fiscal_year_id} not found for company."
            )
        if target_fy.start_date <= source_fy.end_date:
            raise InvalidVoucherError(
                f"Target FY '{target_fy.label}' must start after source FY '{source_fy.label}'."
            )
    else:
        target_fy = (
            await db.execute(
                select(FiscalYear).where(
                    FiscalYear.company_id == company_id,
                    FiscalYear.start_date == next_start,
                )
            )
        ).scalar_one_or_none()
        if target_fy is None:
            next_end = date(next_start.year + 1, 3, 31)
            target_fy = FiscalYear(
                company_id=company_id,
                label=_fy_label(next_start.year),
                start_date=next_start,
                end_date=next_end,
                is_locked=False,
                lock_date=None,
                is_closed=False,
            )
            db.add(target_fy)
            await db.flush()

    ledger_service._assert_period_open(target_fy, target_fy.start_date)

    cf_ref = f"OPENING-CF:{source_fy.id}"
    cf_idem = f"opening-cf:{source_fy.id}:{target_fy.id}"

    # Compute real account closing balances and P&L Net Profit as of source_fy.end_date
    ledgers = list(
        (
            await db.execute(
                select(Ledger)
                .join(AccountGroup, Ledger.group_id == AccountGroup.id)
                .options(selectinload(Ledger.group))
                .where(Ledger.company_id == company_id)
                .order_by(AccountGroup.display_order.asc(), Ledger.code.asc())
            )
        )
        .scalars()
        .all()
    )
    retained_ledger = await _ensure_retained_earnings_ledger(db, company_id)
    if all(l.id != retained_ledger.id for l in ledgers):
        ledgers.append(retained_ledger)

    to_end_sums = await ledger_service._fetch_posted_sums_by_ledger(
        db, company_id, to_date=source_fy.end_date
    )
    fy_sums = await ledger_service._fetch_posted_sums_by_ledger(
        db, company_id, from_date=source_fy.start_date, to_date=source_fy.end_date
    )
    books_start = await ledger_service._books_beginning_date(
        db, await ledger_service._get_company(db, company_id)
    )

    # Net Profit of source_fy & cumulative nominal signed sum up to source_fy.end_date
    fy_net_profit = ZERO
    cum_nominal_signed = ZERO
    real_balances: dict[int, Decimal] = {}

    for l in ledgers:
        if ledger_service._is_nominal(l):
            fy_open = ledger_service._nominal_opening_in_fy(l, books_start, source_fy)
            fy_signed = fy_open + ledger_service._net(fy_sums, l.id)
            fy_net_profit += -fy_signed  # Income CR (-signed) increases profit; Expense DR (+signed) reduces
            cum_nominal_signed += ledger_service._opening_signed(l) + ledger_service._net(
                to_end_sums, l.id
            )
        else:
            real_balances[l.id] = ledger_service._opening_signed(l) + ledger_service._net(
                to_end_sums, l.id
            )

    # Fold cumulative nominal P&L into Retained Earnings line so opening entry balances identically
    real_balances[retained_ledger.id] = (
        real_balances.get(retained_ledger.id, ZERO) + cum_nominal_signed
    )

    opening_lines: list[VoucherLineCreate] = []
    total_dr = ZERO
    total_cr = ZERO
    for l in ledgers:
        if ledger_service._is_nominal(l):
            continue
        bal = quantize_money(real_balances.get(l.id, ZERO))
        if bal == ZERO:
            continue
        if bal > ZERO:
            total_dr += bal
            opening_lines.append(
                VoucherLineCreate(
                    ledger_id=l.id,
                    debit_amount=bal,
                    credit_amount=ZERO,
                    line_narration=f"Opening balance b/f from {source_fy.label}",
                )
            )
        else:
            cr_val = abs(bal)
            total_cr += cr_val
            opening_lines.append(
                VoucherLineCreate(
                    ledger_id=l.id,
                    debit_amount=ZERO,
                    credit_amount=cr_val,
                    line_narration=f"Opening balance b/f from {source_fy.label}",
                )
            )

    total_dr = quantize_money(total_dr)
    total_cr = quantize_money(total_cr)
    diff = abs(total_dr - total_cr)
    if diff != ZERO or len(opening_lines) < 2:
        raise InvalidVoucherError(
            f"Carry-forward opening entry is not balanced or empty (Dr={total_dr}, Cr={total_cr})."
        )

    other_cf = (
        await db.execute(
            select(Voucher)
            .where(
                Voucher.company_id == company_id,
                Voucher.status == VoucherStatus.POSTED.value,
                Voucher.reference_no == cf_ref,
                Voucher.fiscal_year_id != target_fy.id,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if other_cf is not None:
        raise InvalidVoucherError(
            f"Fiscal year {source_fy.label} was already carried forward into another target fiscal year."
        )

    existing_cf = (
        await db.execute(
            select(Voucher)
            .options(selectinload(Voucher.lines))
            .where(
                Voucher.company_id == company_id,
                Voucher.status == VoucherStatus.POSTED.value,
                Voucher.idempotency_key == cf_idem,
            )
            .limit(1)
        )
    ).scalar_one_or_none()

    if existing_cf is not None:
        return FiscalYearCarryForwardResponse(
            source_fy_id=source_fy.id,
            target_fy_id=target_fy.id,
            opening_voucher_id=existing_cf.id,
            opening_voucher_number=existing_cf.voucher_number,
            net_profit_transferred=quantize_money(fy_net_profit),
            total_opening_dr=total_dr,
            total_opening_cr=total_cr,
            difference=diff,
        )

    v_payload = VoucherCreate(
        voucher_type=VoucherType.JOURNAL,
        voucher_date=target_fy.start_date,
        reference_no=cf_ref,
        narration=f"Year-end closing balances & P&L carried forward from {source_fy.label}",
        status=VoucherStatus.POSTED,
        lines=opening_lines,
    )
    created_v = await ledger_service.create_voucher(
        db,
        v_payload,
        company_id=company_id,
        commit=False,
        idempotency_key=cf_idem,
        audit_reason=f"Idempotent year-end carry-forward from {source_fy.label} into {target_fy.label}",
    )

    fy_lock_before = {
        "id": source_fy.id,
        "label": source_fy.label,
        "lock_date": source_fy.lock_date.isoformat() if source_fy.lock_date else None,
        "is_closed": source_fy.is_closed,
        "is_locked": source_fy.is_locked,
    }
    if source_fy.lock_date is None or source_fy.lock_date < source_fy.end_date:
        source_fy.lock_date = source_fy.end_date
    source_fy.is_locked = True
    await db.flush()

    await record_audit_event(
        db,
        company_id=company_id,
        entity_type=AuditEntityType.FISCAL_YEAR.value,
        entity_id=source_fy.id,
        entity_ref=source_fy.label,
        action_type=AuditActionType.LOCK.value,
        before_snapshot=fy_lock_before,
        after_snapshot={
            "id": source_fy.id,
            "label": source_fy.label,
            "lock_date": source_fy.lock_date.isoformat() if source_fy.lock_date else None,
            "is_closed": source_fy.is_closed,
            "is_locked": source_fy.is_locked,
        },
        effective_date=source_fy.end_date,
        edit_reason=f"Locked automatically on carry-forward into {target_fy.label}",
    )

    await record_audit_event(
        db,
        company_id=company_id,
        entity_type=AuditEntityType.FISCAL_YEAR.value,
        entity_id=target_fy.id,
        entity_ref=target_fy.label,
        action_type=AuditActionType.CREATE.value,
        before_snapshot=None,
        after_snapshot={
            "source_fy_id": source_fy.id,
            "target_fy_id": target_fy.id,
            "opening_voucher_id": created_v.id,
            "opening_voucher_number": created_v.voucher_number,
            "net_profit_transferred": str(quantize_money(fy_net_profit)),
            "total_opening_dr": str(total_dr),
            "total_opening_cr": str(total_cr),
        },
        effective_date=target_fy.start_date,
        edit_reason=f"Carried forward {source_fy.label} closing balances",
    )
    await db.commit()

    return FiscalYearCarryForwardResponse(
        source_fy_id=source_fy.id,
        target_fy_id=target_fy.id,
        opening_voucher_id=created_v.id,
        opening_voucher_number=created_v.voucher_number,
        net_profit_transferred=quantize_money(fy_net_profit),
        total_opening_dr=total_dr,
        total_opening_cr=total_cr,
        difference=diff,
    )


async def get_company_invoice_template(
    db: AsyncSession, company_id: int
) -> InvoiceTemplateRead:
    company = await ledger_service._get_company(db, company_id)
    if company.invoice_template_json:
        cfg = InvoiceTemplateConfig.model_validate_json(company.invoice_template_json)
    else:
        cfg = InvoiceTemplateConfig()
    return InvoiceTemplateRead(
        company_id=company.id,
        company_legal_name=company.legal_name,
        **cfg.model_dump(),
    )


async def update_company_invoice_template(
    db: AsyncSession, company_id: int, payload: InvoiceTemplateConfig
) -> InvoiceTemplateRead:
    await begin_write_transaction(db)
    try:
        company = await ledger_service._get_company(db, company_id)
        await ledger_service._acquire_company_write_lock(db, company.id)

        before_cfg = (
            json.loads(company.invoice_template_json)
            if company.invoice_template_json
            else InvoiceTemplateConfig().model_dump()
        )
        after_json_str = payload.model_dump_json()
        company.invoice_template_json = after_json_str
        await db.flush()

        await record_audit_event(
            db,
            company_id=company.id,
            entity_type=AuditEntityType.COMPANY.value,
            entity_id=company.id,
            entity_ref=company.name[:64],
            action_type=AuditActionType.UPDATE.value,
            before_snapshot=before_cfg,
            after_snapshot=payload.model_dump(),
            edit_reason="Updated visual GST invoice template",
        )
        await db.commit()
        return InvoiceTemplateRead(
            company_id=company.id,
            company_legal_name=company.legal_name,
            **payload.model_dump(),
        )
    except Exception:
        await db.rollback()
        raise
