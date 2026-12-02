from __future__ import annotations

from collections import defaultdict
import csv
from datetime import date
from decimal import Decimal
import io
import re

from sqlalchemy import func, literal, or_, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import begin_write_transaction
from app.core.money import ZERO, MoneyNumeric18_4, format_money_str, quantize_money
from app.models.banking import (
    BankAccount,
    BankStatementLine,
    CsvPreset,
    MatchMethod,
    PaymentMode,
    ReconciliationMatch,
    StatementLineStatus,
    StatementSourceType,
    compute_statement_row_hash,
)
from app.models.ledger import (
    AccountGroup,
    DrCr,
    Ledger,
    Voucher,
    VoucherLine,
    VoucherStatus,
    VoucherType,
)
from app.modules.banking.exceptions import (
    BankingOverAllocationError,
    InvalidReconciliationError,
    PolarityMismatchError,
)
from app.modules.banking.parser import IndianBankCsvParser, sanitize_csv_cell
from app.modules.banking.schemas import (
    AllocateMatchesRequest,
    AutoReconcileResponse,
    BankAccountCreate,
    BankAccountRead,
    BankStatementLineRead,
    BrsBookItemRead,
    BrsReportRead,
    BrsStatementItemRead,
    ImportStatementResponse,
    LineSuggestionsRead,
    MatchAllocationRead,
    MatchCandidateRead,
    QuickAddVoucherRequest,
    QuickAddVoucherResponse,
    StatementLinesPageRead,
)
from app.modules.ledger import service as ledger_service
from app.modules.ledger.exceptions import (
    ConcurrencyConflictError,
    DuplicateResourceError,
    ResourceNotFoundError,
)
from app.modules.ledger.schemas import VoucherCreate, VoucherLineCreate

_MONEY_ZERO = literal(ZERO, MoneyNumeric18_4())
_ALLOWED_BANK_GROUP_NAMES = frozenset({"Bank Accounts", "Bank OD A/c"})
_RAW_DIGITS_9_RE = re.compile(r"\d{9,}")
_SQLITE_IN_CHUNK_SIZE = 400


async def _fetch_live_statement_line_allocated(
    db: AsyncSession, company_id: int, statement_line_id: int
) -> Decimal:
    """Queries live SUM(matched_amount) across POSTED vouchers only."""
    total = (
        await db.execute(
            select(
                func.coalesce(
                    func.sum(ReconciliationMatch.matched_amount),
                    _MONEY_ZERO,
                    type_=MoneyNumeric18_4(),
                )
            )
            .join(VoucherLine, ReconciliationMatch.voucher_line_id == VoucherLine.id)
            .join(Voucher, VoucherLine.voucher_id == Voucher.id)
            .where(
                ReconciliationMatch.company_id == company_id,
                ReconciliationMatch.statement_line_id == statement_line_id,
                Voucher.status == VoucherStatus.POSTED.value,
            )
        )
    ).scalar_one()
    return quantize_money(total)


async def _sync_statement_line_allocation(
    db: AsyncSession, stmt_line: BankStatementLine, company_id: int
) -> None:
    """
    Recomputes BankStatementLine.allocated_amount and .status from a live SQL
    SUM over reconciliation_matches inside the active write transaction.
    """
    allocated = await _fetch_live_statement_line_allocated(
        db, company_id, stmt_line.id
    )
    stmt_line.allocated_amount = allocated
    line_total = stmt_line.line_amount
    if stmt_line.status != StatementLineStatus.IGNORED.value:
        if allocated <= ZERO:
            stmt_line.status = StatementLineStatus.UNRECONCILED.value
        elif allocated < line_total:
            stmt_line.status = StatementLineStatus.PARTIAL.value
        else:
            stmt_line.status = StatementLineStatus.RECONCILED.value
    await db.flush()


async def _get_bank_account_orm(
    db: AsyncSession, company_id: int, bank_account_id: int
) -> BankAccount:
    stmt = (
        select(BankAccount)
        .options(selectinload(BankAccount.ledger).selectinload(Ledger.group))
        .where(
            BankAccount.id == bank_account_id,
            BankAccount.company_id == company_id,
            BankAccount.is_active.is_(True),
        )
    )
    account = (await db.execute(stmt)).scalar_one_or_none()
    if account is None:
        raise ResourceNotFoundError(f"BankAccount id={bank_account_id} not found.")
    return account


async def _commit_or_handle_lock(db: AsyncSession, conflict_msg: str) -> None:
    try:
        await db.commit()
    except OperationalError as exc:
        await db.rollback()
        if ledger_service._is_sqlite_busy(exc):
            raise ConcurrencyConflictError(conflict_msg) from exc
        raise


def _counterparty_name(
    voucher: Voucher, bank_ledger_id: int, bank_dr: Decimal, bank_cr: Decimal
) -> str:
    counterparts = [
        sib.ledger.name
        for sib in voucher.lines
        if sib.ledger_id != bank_ledger_id
        and (
            (bank_dr > ZERO and quantize_money(sib.credit_amount) > ZERO)
            or (bank_cr > ZERO and quantize_money(sib.debit_amount) > ZERO)
        )
    ]
    if len(counterparts) == 1:
        return counterparts[0]
    if len(counterparts) > 1:
        return f"{counterparts[0]} (+{len(counterparts) - 1} others)"
    return voucher.narration or voucher.voucher_type


async def _fetch_allocated_by_voucher_line(
    db: AsyncSession, company_id: int, voucher_line_ids: list[int] | None = None
) -> dict[int, Decimal]:
    if voucher_line_ids is not None and len(voucher_line_ids) == 0:
        return {}
    result: dict[int, Decimal] = {}
    if voucher_line_ids is None:
        stmt = (
            select(
                ReconciliationMatch.voucher_line_id,
                func.coalesce(
                    func.sum(ReconciliationMatch.matched_amount),
                    _MONEY_ZERO,
                    type_=MoneyNumeric18_4(),
                ),
            )
            .join(VoucherLine, ReconciliationMatch.voucher_line_id == VoucherLine.id)
            .join(Voucher, VoucherLine.voucher_id == Voucher.id)
            .where(
                ReconciliationMatch.company_id == company_id,
                Voucher.status == VoucherStatus.POSTED.value,
            )
            .group_by(ReconciliationMatch.voucher_line_id)
        )
        for vline_id, total in (await db.execute(stmt)).all():
            result[int(vline_id)] = quantize_money(total)
        return result

    for start in range(0, len(voucher_line_ids), _SQLITE_IN_CHUNK_SIZE):
        chunk = voucher_line_ids[start : start + _SQLITE_IN_CHUNK_SIZE]
        stmt = (
            select(
                ReconciliationMatch.voucher_line_id,
                func.coalesce(
                    func.sum(ReconciliationMatch.matched_amount),
                    _MONEY_ZERO,
                    type_=MoneyNumeric18_4(),
                ),
            )
            .join(VoucherLine, ReconciliationMatch.voucher_line_id == VoucherLine.id)
            .join(Voucher, VoucherLine.voucher_id == Voucher.id)
            .where(
                ReconciliationMatch.company_id == company_id,
                ReconciliationMatch.voucher_line_id.in_(chunk),
                Voucher.status == VoucherStatus.POSTED.value,
            )
            .group_by(ReconciliationMatch.voucher_line_id)
        )
        for vline_id, total in (await db.execute(stmt)).all():
            result[int(vline_id)] = quantize_money(total)
    return result


async def _fetch_open_book_lines(
    db: AsyncSession, company_id: int, ledger_id: int
) -> list[tuple[VoucherLine, Decimal, Decimal]]:
    """
    Returns (VoucherLine, already_allocated, remaining_amount) for every POSTED
    VoucherLine on `ledger_id` that still has remaining_amount > 0.
    """
    stmt = (
        select(VoucherLine)
        .join(Voucher, VoucherLine.voucher_id == Voucher.id)
        .options(
            selectinload(VoucherLine.voucher)
            .selectinload(Voucher.lines)
            .selectinload(VoucherLine.ledger)
        )
        .where(
            Voucher.company_id == company_id,
            Voucher.status == VoucherStatus.POSTED.value,
            VoucherLine.ledger_id == ledger_id,
        )
        .order_by(Voucher.voucher_date.asc(), Voucher.id.asc(), VoucherLine.id.asc())
    )
    vlines = list((await db.execute(stmt)).scalars().all())
    if not vlines:
        return []

    allocated_map = await _fetch_allocated_by_voucher_line(
        db, company_id, [vl.id for vl in vlines]
    )
    open_items: list[tuple[VoucherLine, Decimal, Decimal]] = []
    for vl in vlines:
        line_total = quantize_money(vl.debit_amount) + quantize_money(vl.credit_amount)
        already = allocated_map.get(vl.id, ZERO)
        rem = line_total - already
        if rem > ZERO:
            open_items.append((vl, already, rem))
    return open_items


def _ref_matches_bounded(ext_ref: str, text: str) -> bool:
    if not text:
        return False
    pattern = rf"(?<![A-Z0-9])0*{re.escape(ext_ref)}(?![A-Z0-9])"
    return re.search(pattern, text.upper()) is not None


def _score_candidate(
    stmt_line: BankStatementLine,
    vline: VoucherLine,
    book_remaining: Decimal,
    *,
    date_window_days: int,
) -> tuple[int, int, list[str]]:
    voucher = vline.voucher
    stmt_rem = stmt_line.remaining_amount
    amount_score = 60 if book_remaining == stmt_rem and stmt_rem > ZERO else 0

    day_diff = abs((voucher.voucher_date - stmt_line.txn_date).days)
    date_score = 25 if day_diff <= date_window_days else 0

    ref_score = 0
    ext_ref = (stmt_line.extracted_ref or "").strip().upper()
    if ext_ref:
        # Short pure-digit refs (e.g. 4-digit cheque '2026') only match explicit reference_no
        # or cheque-prefixed narrations to avoid false hits on calendar years in narrations.
        if ext_ref.isdigit() and len(ext_ref) <= 6:
            if _ref_matches_bounded(ext_ref, voucher.reference_no or ""):
                ref_score = 15
            else:
                chq_re = rf"\b(?:CHQ|CHEQUE|CLG)[ .:/#-]*0*{re.escape(ext_ref)}(?!\d)"
                if re.search(
                    chq_re,
                    f"{voucher.narration or ''} {vline.line_narration or ''}".upper(),
                ):
                    ref_score = 15
        else:
            haystacks = (
                voucher.reference_no or "",
                voucher.voucher_number or "",
                voucher.narration or "",
                vline.line_narration or "",
            )
            if any(_ref_matches_bounded(ext_ref, h) for h in haystacks):
                ref_score = 15

    reasons: list[str] = []
    if amount_score > 0:
        reasons.append("Exact Amount")
    if date_score > 0:
        reasons.append("Same Day" if day_diff == 0 else f"Date ±{day_diff}d")
    if ref_score > 0:
        reasons.append("Ref Match")

    return amount_score + date_score + ref_score, day_diff, reasons


def _build_candidates_for_statement_line(
    stmt_line: BankStatementLine,
    open_book_lines: list[tuple[VoucherLine, Decimal, Decimal]],
    bank_ledger_id: int,
    *,
    date_window_days: int,
) -> tuple[list[MatchCandidateRead], list[MatchCandidateRead]]:
    already_matched_vlines = {m.voucher_line_id for m in stmt_line.matches}
    need_debit = stmt_line.is_deposit

    scored_rows: list[tuple[int, int, date, int, MatchCandidateRead]] = []
    for vl, already, rem in open_book_lines:
        if vl.id in already_matched_vlines:
            continue
        dr = quantize_money(vl.debit_amount)
        cr = quantize_money(vl.credit_amount)
        if need_debit and dr <= ZERO:
            continue
        if (not need_debit) and cr <= ZERO:
            continue

        score, day_diff, reasons = _score_candidate(
            stmt_line, vl, rem, date_window_days=date_window_days
        )
        line_total = dr + cr
        candidate = MatchCandidateRead(
            voucher_line_id=vl.id,
            voucher_id=vl.voucher.id,
            voucher_number=vl.voucher.voucher_number,
            voucher_type=VoucherType(vl.voucher.voucher_type),
            voucher_date=vl.voucher.voucher_date,
            reference_no=vl.voucher.reference_no,
            narration=vl.line_narration or vl.voucher.narration,
            counterparty_name=_counterparty_name(vl.voucher, bank_ledger_id, dr, cr),
            line_amount=line_total,
            already_allocated=already,
            remaining_amount=rem,
            score=score,
            match_reasons=reasons,
        )
        scored_rows.append((score, day_diff, vl.voucher.voucher_date, vl.id, candidate))

    scored_rows.sort(key=lambda item: (-item[0], item[1], item[2], item[3]))
    suggestions = [row[4] for row in scored_rows if row[0] > 0]
    open_candidates = [row[4] for row in scored_rows]
    return suggestions, open_candidates


async def _serialize_statement_lines(
    db: AsyncSession,
    lines: list[BankStatementLine],
    *,
    open_book_lines: list[tuple[VoucherLine, Decimal, Decimal]] | None = None,
    bank_ledger_id: int | None = None,
    date_window_days: int = 3,
) -> list[BankStatementLineRead]:
    if not lines:
        return []

    vline_ids = {
        m.voucher_line_id for ln in lines for m in ln.matches
    }
    vlines_by_id: dict[int, VoucherLine] = {}
    if vline_ids:
        vl_stmt = (
            select(VoucherLine)
            .options(selectinload(VoucherLine.voucher))
            .where(VoucherLine.id.in_(list(vline_ids)))
        )
        for vl in (await db.execute(vl_stmt)).scalars().all():
            vlines_by_id[vl.id] = vl

    serialized: list[BankStatementLineRead] = []
    for ln in lines:
        matches_out: list[MatchAllocationRead] = []
        for m in ln.matches:
            vl = vlines_by_id.get(m.voucher_line_id) or m.voucher_line
            v = vl.voucher
            matches_out.append(
                MatchAllocationRead(
                    id=m.id,
                    statement_line_id=m.statement_line_id,
                    voucher_line_id=m.voucher_line_id,
                    voucher_id=v.id,
                    voucher_number=v.voucher_number,
                    voucher_type=VoucherType(v.voucher_type),
                    voucher_date=v.voucher_date,
                    voucher_narration=vl.line_narration or v.narration,
                    matched_amount=quantize_money(m.matched_amount),
                    match_method=MatchMethod(m.match_method),
                    confidence_score=m.confidence_score,
                    matched_at=m.matched_at,
                )
            )

        best_score: int | None = None
        if (
            open_book_lines is not None
            and bank_ledger_id is not None
            and ln.status in (StatementLineStatus.UNRECONCILED.value, StatementLineStatus.PARTIAL.value)
            and ln.remaining_amount > ZERO
        ):
            suggestions, _ = _build_candidates_for_statement_line(
                ln, open_book_lines, bank_ledger_id, date_window_days=date_window_days
            )
            if suggestions:
                best_score = suggestions[0].score

        serialized.append(
            BankStatementLineRead(
                id=ln.id,
                company_id=ln.company_id,
                bank_account_id=ln.bank_account_id,
                txn_date=ln.txn_date,
                value_date=ln.value_date,
                narration=ln.narration,
                raw_ref_no=ln.raw_ref_no,
                extracted_ref=ln.extracted_ref,
                payment_mode=PaymentMode(ln.payment_mode) if ln.payment_mode else None,
                withdrawal=quantize_money(ln.withdrawal),
                deposit=quantize_money(ln.deposit),
                closing_balance=quantize_money(ln.closing_balance)
                if ln.closing_balance is not None
                else None,
                allocated_amount=quantize_money(ln.allocated_amount),
                status=StatementLineStatus(ln.status),
                source_type=StatementSourceType(ln.source_type),
                row_hash=ln.row_hash,
                imported_at=ln.imported_at,
                line_amount=ln.line_amount,
                remaining_amount=ln.remaining_amount,
                best_suggestion_score=best_score,
                matches=matches_out,
            )
        )
    return serialized


async def _load_and_serialize_statement_line(
    db: AsyncSession, company_id: int, statement_line_id: int
) -> BankStatementLineRead:
    stmt = (
        select(BankStatementLine)
        .options(
            selectinload(BankStatementLine.matches),
            selectinload(BankStatementLine.bank_account),
        )
        .where(
            BankStatementLine.id == statement_line_id,
            BankStatementLine.company_id == company_id,
        )
    )
    stmt_line = (await db.execute(stmt)).scalar_one_or_none()
    if stmt_line is None:
        raise ResourceNotFoundError(
            f"BankStatementLine id={statement_line_id} not found."
        )
    open_book = await _fetch_open_book_lines(
        db, company_id, stmt_line.bank_account.ledger_id
    )
    items = await _serialize_statement_lines(
        db,
        [stmt_line],
        open_book_lines=open_book,
        bank_ledger_id=stmt_line.bank_account.ledger_id,
    )
    return items[0]


# ---------------------------------------------------------------------------
# Public Banking & Reconciliation Service Functions
# ---------------------------------------------------------------------------


async def create_bank_account(
    db: AsyncSession, payload: BankAccountCreate, company_id: int | None = None
) -> BankAccountRead:
    if _RAW_DIGITS_9_RE.search(payload.account_number_masked.strip()):
        raise InvalidReconciliationError(
            "account_number_masked must be masked (cannot contain 9 or more consecutive digits)."
        )

    await begin_write_transaction(db)
    company = await ledger_service._get_company(db, company_id)
    await ledger_service._acquire_company_write_lock(db, company.id)

    ledger = (
        await db.execute(
            select(Ledger)
            .options(selectinload(Ledger.group))
            .where(
                Ledger.id == payload.ledger_id,
                Ledger.company_id == company.id,
                Ledger.is_active.is_(True),
            )
        )
    ).scalar_one_or_none()
    if ledger is None:
        raise ResourceNotFoundError(
            f"Active ledger id={payload.ledger_id} not found for company."
        )

    groups = list(
        (
            await db.execute(
                select(AccountGroup).where(AccountGroup.company_id == company.id)
            )
        )
        .scalars()
        .all()
    )
    groups_by_id = {g.id: g for g in groups}
    ancestors = ledger_service._group_ancestor_names(ledger.group_id, groups_by_id)
    if not any(name in _ALLOWED_BANK_GROUP_NAMES for name in ancestors):
        raise InvalidReconciliationError(
            f"Ledger '{ledger.name}' ({ledger.group.name}) must belong to 'Bank Accounts' or 'Bank OD A/c'."
        )

    account = BankAccount(
        company_id=company.id,
        ledger_id=ledger.id,
        bank_name=payload.bank_name.strip(),
        account_holder_name=payload.account_holder_name.strip(),
        account_number_masked=payload.account_number_masked.strip(),
        ifsc_or_routing_code=payload.ifsc_or_routing_code.strip().upper()
        if payload.ifsc_or_routing_code
        else None,
        currency_code=payload.currency_code.strip().upper(),
        default_csv_preset=payload.default_csv_preset.value,
        is_active=True,
    )
    db.add(account)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise DuplicateResourceError(
            f"A bank account is already linked to ledger '{ledger.code} · {ledger.name}'."
        ) from exc
    except OperationalError as exc:
        await db.rollback()
        if ledger_service._is_sqlite_busy(exc):
            raise ConcurrencyConflictError(
                "Bank accounts table is busy; please retry."
            ) from exc
        raise

    accounts = await list_bank_accounts(db, company_id=company.id)
    created = next(a for a in accounts if a.id == account.id)
    return created


async def list_bank_accounts(
    db: AsyncSession, company_id: int | None = None
) -> list[BankAccountRead]:
    company = await ledger_service._get_company(db, company_id)
    stmt = (
        select(BankAccount)
        .options(selectinload(BankAccount.ledger).selectinload(Ledger.group))
        .where(BankAccount.company_id == company.id, BankAccount.is_active.is_(True))
        .order_by(BankAccount.id.asc())
    )
    accounts = list((await db.execute(stmt)).scalars().all())
    if not accounts:
        return []

    unreconciled_counts = {
        int(acct_id): int(cnt)
        for acct_id, cnt in (
            await db.execute(
                select(BankStatementLine.bank_account_id, func.count(BankStatementLine.id))
                .where(
                    BankStatementLine.company_id == company.id,
                    BankStatementLine.status.in_(
                        [
                            StatementLineStatus.UNRECONCILED.value,
                            StatementLineStatus.PARTIAL.value,
                        ]
                    ),
                )
                .group_by(BankStatementLine.bank_account_id)
            )
        ).all()
    }

    today = date.today()
    output: list[BankAccountRead] = []
    for acct in accounts:
        brs = await compute_brs(
            db, acct.id, as_of_date=today, company_id=company.id
        )
        output.append(
            BankAccountRead(
                id=acct.id,
                company_id=acct.company_id,
                ledger_id=acct.ledger_id,
                ledger_code=acct.ledger.code,
                ledger_name=acct.ledger.name,
                bank_name=acct.bank_name,
                account_holder_name=acct.account_holder_name,
                account_number_masked=acct.account_number_masked,
                ifsc_or_routing_code=acct.ifsc_or_routing_code,
                currency_code=acct.currency_code,
                default_csv_preset=CsvPreset(acct.default_csv_preset),
                is_active=acct.is_active,
                created_at=acct.created_at,
                book_balance=brs.books_balance,
                book_dr_cr=brs.books_balance_dr_cr,
                latest_statement_balance=brs.statement_closing_balance,
                unreconciled_count=unreconciled_counts.get(acct.id, 0),
                reconciliation_variance=brs.reconciliation_variance,
            )
        )
    return output


async def _auto_reconcile_in_tx(
    db: AsyncSession,
    company_id: int,
    bank_account: BankAccount,
    *,
    date_window_days: int,
) -> AutoReconcileResponse:
    stmt_lines = list(
        (
            await db.execute(
                select(BankStatementLine)
                .options(selectinload(BankStatementLine.matches))
                .where(
                    BankStatementLine.company_id == company_id,
                    BankStatementLine.bank_account_id == bank_account.id,
                    BankStatementLine.status == StatementLineStatus.UNRECONCILED.value,
                )
                .order_by(BankStatementLine.txn_date.asc(), BankStatementLine.id.asc())
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    open_book = await _fetch_open_book_lines(
        db, company_id, bank_account.ledger_id
    )
    # Only completely unallocated book lines participate in automatic matching
    unallocated_book = [
        (vl, already, rem) for vl, already, rem in open_book if already == ZERO
    ]

    if not stmt_lines or not unallocated_book:
        return AutoReconcileResponse(
            bank_account_id=bank_account.id,
            matched_count=0,
            skipped_ambiguous=0,
            matched_ids=[],
        )

    stmt_candidates: dict[int, list[VoucherLine]] = defaultdict(list)
    book_degree: dict[int, int] = defaultdict(int)
    stmt_by_id = {sl.id: sl for sl in stmt_lines}

    for sl in stmt_lines:
        live_alloc = await _fetch_live_statement_line_allocated(db, company_id, sl.id)
        if live_alloc > ZERO:
            continue
        need_debit = sl.is_deposit
        for vl, _already, rem in unallocated_book:
            dr = quantize_money(vl.debit_amount)
            cr = quantize_money(vl.credit_amount)
            if need_debit and dr <= ZERO:
                continue
            if (not need_debit) and cr <= ZERO:
                continue
            score, _day_diff, _reasons = _score_candidate(
                sl, vl, rem, date_window_days=date_window_days
            )
            if score == 100:
                stmt_candidates[sl.id].append(vl)
                book_degree[vl.id] += 1

    matched_ids: list[int] = []
    skipped_ambiguous = 0

    for sl in stmt_lines:
        cands = stmt_candidates.get(sl.id, [])
        if not cands:
            continue
        if len(cands) == 1 and book_degree[cands[0].id] == 1:
            target_vl = cands[0]
            match = ReconciliationMatch(
                company_id=company_id,
                statement_line=sl,
                voucher_line_id=target_vl.id,
                matched_amount=sl.line_amount,
                match_method=MatchMethod.AUTO_REF.value,
                confidence_score=100,
            )
            db.add(match)
            matched_ids.append(sl.id)
        else:
            skipped_ambiguous += 1

    if matched_ids:
        await db.flush()
        for sl_id in matched_ids:
            await _sync_statement_line_allocation(db, stmt_by_id[sl_id], company_id)

    return AutoReconcileResponse(
        bank_account_id=bank_account.id,
        matched_count=len(matched_ids),
        skipped_ambiguous=skipped_ambiguous,
        matched_ids=matched_ids,
    )


async def import_bank_statement(
    db: AsyncSession,
    bank_account_id: int,
    raw_bytes: bytes,
    *,
    preset: CsvPreset = CsvPreset.AUTO,
    auto_reconcile: bool = False,
    date_window_days: int = 3,
    company_id: int | None = None,
) -> ImportStatementResponse:
    parsed_rows = IndianBankCsvParser().parse(raw_bytes, preset=preset)

    await begin_write_transaction(db)
    company = await ledger_service._get_company(db, company_id)
    await ledger_service._acquire_company_write_lock(db, company.id)
    bank_account = await _get_bank_account_orm(db, company.id, bank_account_id)

    hashed_rows = [
        (
            row,
            compute_statement_row_hash(
                bank_account_id=bank_account.id,
                txn_date=row.txn_date,
                withdrawal=row.withdrawal,
                deposit=row.deposit,
                narration=row.narration,
                raw_ref_no=row.raw_ref_no,
                closing_balance=row.closing_balance,
                occurrence_seq=row.occurrence_seq,
            ),
        )
        for row in parsed_rows
    ]

    all_hashes = [h for _row, h in hashed_rows]
    existing_hashes: set[str] = set()
    for start in range(0, len(all_hashes), _SQLITE_IN_CHUNK_SIZE):
        chunk = all_hashes[start : start + _SQLITE_IN_CHUNK_SIZE]
        rows_found = (
            await db.execute(
                select(BankStatementLine.row_hash).where(
                    BankStatementLine.company_id == company.id,
                    BankStatementLine.row_hash.in_(chunk),
                )
            )
        ).scalars().all()
        existing_hashes.update(rows_found)

    inserted_rows = 0
    skipped_duplicates = 0
    seen_in_batch: set[str] = set()

    for row, row_hash in hashed_rows:
        if row_hash in existing_hashes or row_hash in seen_in_batch:
            skipped_duplicates += 1
            continue
        seen_in_batch.add(row_hash)
        stmt_line = BankStatementLine(
            company_id=company.id,
            bank_account_id=bank_account.id,
            txn_date=row.txn_date,
            value_date=row.value_date,
            narration=row.narration,
            raw_ref_no=row.raw_ref_no,
            extracted_ref=row.extracted_ref,
            payment_mode=row.payment_mode.value if row.payment_mode else None,
            withdrawal=row.withdrawal,
            deposit=row.deposit,
            closing_balance=row.closing_balance,
            allocated_amount=ZERO,
            status=StatementLineStatus.UNRECONCILED.value,
            source_type=StatementSourceType.CSV.value,
            row_hash=row_hash,
        )
        db.add(stmt_line)
        inserted_rows += 1

    await db.flush()

    auto_recon_count = 0
    if auto_reconcile:
        recon_res = await _auto_reconcile_in_tx(
            db, company.id, bank_account, date_window_days=date_window_days
        )
        auto_recon_count = recon_res.matched_count

    await _commit_or_handle_lock(
        db, "Banking statement table is busy; please retry."
    )

    return ImportStatementResponse(
        bank_account_id=bank_account.id,
        total_parsed=len(parsed_rows),
        inserted_rows=inserted_rows,
        skipped_duplicates=skipped_duplicates,
        auto_reconciled=auto_recon_count,
    )


async def list_statement_lines(
    db: AsyncSession,
    bank_account_id: int,
    *,
    status: StatementLineStatus | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    search: str | None = None,
    company_id: int | None = None,
) -> StatementLinesPageRead:
    company = await ledger_service._get_company(db, company_id)
    bank_account = await _get_bank_account_orm(db, company.id, bank_account_id)

    count_stmt = (
        select(BankStatementLine.status, func.count(BankStatementLine.id))
        .where(
            BankStatementLine.company_id == company.id,
            BankStatementLine.bank_account_id == bank_account.id,
        )
        .group_by(BankStatementLine.status)
    )
    status_counts = {
        str(st): int(cnt) for st, cnt in (await db.execute(count_stmt)).all()
    }
    unreconciled_count = status_counts.get(StatementLineStatus.UNRECONCILED.value, 0)
    partial_count = status_counts.get(StatementLineStatus.PARTIAL.value, 0)
    reconciled_count = status_counts.get(StatementLineStatus.RECONCILED.value, 0)
    ignored_count = status_counts.get(StatementLineStatus.IGNORED.value, 0)
    total_count = (
        unreconciled_count + partial_count + reconciled_count + ignored_count
    )

    stmt = (
        select(BankStatementLine)
        .options(selectinload(BankStatementLine.matches))
        .where(
            BankStatementLine.company_id == company.id,
            BankStatementLine.bank_account_id == bank_account.id,
        )
        .order_by(BankStatementLine.txn_date.asc(), BankStatementLine.id.asc())
    )
    if status is not None:
        stmt = stmt.where(BankStatementLine.status == status.value)
    if from_date is not None:
        stmt = stmt.where(BankStatementLine.txn_date >= from_date)
    if to_date is not None:
        stmt = stmt.where(BankStatementLine.txn_date <= to_date)
    if search and search.strip():
        q = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                BankStatementLine.narration.ilike(q),
                BankStatementLine.raw_ref_no.ilike(q),
                BankStatementLine.extracted_ref.ilike(q),
            )
        )

    lines = list((await db.execute(stmt)).scalars().all())
    open_book = await _fetch_open_book_lines(
        db, company.id, bank_account.ledger_id
    )
    serialized = await _serialize_statement_lines(
        db, lines, open_book_lines=open_book, bank_ledger_id=bank_account.ledger_id
    )
    return StatementLinesPageRead(
        total_count=total_count,
        unreconciled_count=unreconciled_count,
        partial_count=partial_count,
        reconciled_count=reconciled_count,
        ignored_count=ignored_count,
        items=serialized,
    )


async def get_match_suggestions(
    db: AsyncSession,
    bank_account_id: int,
    *,
    statement_line_id: int | None = None,
    date_window_days: int = 3,
    company_id: int | None = None,
) -> list[LineSuggestionsRead]:
    company = await ledger_service._get_company(db, company_id)
    bank_account = await _get_bank_account_orm(db, company.id, bank_account_id)

    stmt = (
        select(BankStatementLine)
        .options(selectinload(BankStatementLine.matches))
        .where(
            BankStatementLine.company_id == company.id,
            BankStatementLine.bank_account_id == bank_account.id,
        )
        .order_by(BankStatementLine.txn_date.asc(), BankStatementLine.id.asc())
    )
    if statement_line_id is not None:
        stmt = stmt.where(BankStatementLine.id == statement_line_id)
    else:
        stmt = stmt.where(
            BankStatementLine.status.in_(
                [
                    StatementLineStatus.UNRECONCILED.value,
                    StatementLineStatus.PARTIAL.value,
                ]
            )
        )

    lines = list((await db.execute(stmt)).scalars().all())
    if statement_line_id is not None and not lines:
        raise ResourceNotFoundError(
            f"BankStatementLine id={statement_line_id} not found for bank account id={bank_account_id}."
        )

    open_book = await _fetch_open_book_lines(
        db, company.id, bank_account.ledger_id
    )
    from app.modules.automation.rules_service import match_top_rule_for_line
    from app.modules.banking.schemas import SuggestedRuleRead

    output: list[LineSuggestionsRead] = []
    for ln in lines:
        if (
            ln.status == StatementLineStatus.IGNORED.value
            or ln.remaining_amount <= ZERO
        ):
            output.append(
                LineSuggestionsRead(
                    statement_line_id=ln.id,
                    suggestions=[],
                    open_book_lines=[],
                    suggested_rule=None,
                )
            )
            continue
        suggestions, open_candidates = _build_candidates_for_statement_line(
            ln,
            open_book,
            bank_account.ledger_id,
            date_window_days=date_window_days,
        )
        matched_rule = None
        if ln.status == StatementLineStatus.UNRECONCILED.value:
            rule_hit = await match_top_rule_for_line(db, company.id, ln)
            if rule_hit is not None:
                matched_rule = SuggestedRuleRead(
                    rule_id=rule_hit.rule_id,
                    rule_name=rule_hit.rule_name,
                    priority=rule_hit.priority,
                    target_ledger_id=rule_hit.target_ledger_id,
                    target_ledger_name=rule_hit.target_ledger_name,
                    explanation=rule_hit.explanation,
                    default_gst_rate=rule_hit.default_gst_rate,
                )
        output.append(
            LineSuggestionsRead(
                statement_line_id=ln.id,
                suggestions=suggestions,
                open_book_lines=open_candidates,
                suggested_rule=matched_rule,
            )
        )
    return output


async def auto_reconcile_statement(
    db: AsyncSession,
    bank_account_id: int,
    *,
    date_window_days: int = 3,
    company_id: int | None = None,
) -> AutoReconcileResponse:
    await begin_write_transaction(db)
    company = await ledger_service._get_company(db, company_id)
    await ledger_service._acquire_company_write_lock(db, company.id)
    bank_account = await _get_bank_account_orm(db, company.id, bank_account_id)

    res = await _auto_reconcile_in_tx(
        db, company.id, bank_account, date_window_days=date_window_days
    )
    await _commit_or_handle_lock(
        db, "Reconciliation is busy with another write; please retry."
    )
    return res


async def allocate_matches(
    db: AsyncSession,
    payload: AllocateMatchesRequest,
    company_id: int | None = None,
) -> BankStatementLineRead:
    seen_vlines: set[int] = set()
    for item in payload.allocations:
        if item.voucher_line_id in seen_vlines:
            raise InvalidReconciliationError(
                f"Duplicate voucher_line_id={item.voucher_line_id} in allocations payload."
            )
        seen_vlines.add(item.voucher_line_id)

    await begin_write_transaction(db)
    company = await ledger_service._get_company(db, company_id)
    await ledger_service._acquire_company_write_lock(db, company.id)

    stmt_line = (
        await db.execute(
            select(BankStatementLine)
            .options(
                selectinload(BankStatementLine.matches),
                selectinload(BankStatementLine.bank_account),
            )
            .where(
                BankStatementLine.id == payload.statement_line_id,
                BankStatementLine.company_id == company.id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if stmt_line is None:
        raise ResourceNotFoundError(
            f"BankStatementLine id={payload.statement_line_id} not found."
        )
    if stmt_line.status == StatementLineStatus.IGNORED.value:
        raise InvalidReconciliationError(
            "Cannot match allocations onto an IGNORED statement line; restore it first."
        )

    existing_match_vlines = {m.voucher_line_id for m in stmt_line.matches}
    for vline_id in seen_vlines:
        if vline_id in existing_match_vlines:
            raise InvalidReconciliationError(
                f"Statement line #{stmt_line.id} is already matched with voucher line #{vline_id}."
            )

    requested_total = sum(
        (quantize_money(a.matched_amount) for a in payload.allocations), ZERO
    )
    live_allocated = await _fetch_live_statement_line_allocated(
        db, company.id, stmt_line.id
    )
    live_remaining = quantize_money(stmt_line.line_amount - live_allocated)
    if requested_total > live_remaining:
        raise BankingOverAllocationError(
            f"Allocation total ₹{format_money_str(requested_total)} exceeds statement line "
            f"remaining amount ₹{format_money_str(live_remaining)}."
        )

    vlines = list(
        (
            await db.execute(
                select(VoucherLine)
                .options(
                    selectinload(VoucherLine.voucher)
                    .selectinload(Voucher.lines)
                    .selectinload(VoucherLine.ledger)
                )
                .where(VoucherLine.id.in_(list(seen_vlines)))
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    vlines_by_id = {vl.id: vl for vl in vlines}
    allocated_map = await _fetch_allocated_by_voucher_line(
        db, company.id, list(seen_vlines)
    )

    bank_ledger_id = stmt_line.bank_account.ledger_id
    stmt_is_deposit = stmt_line.is_deposit
    prior_stmt_alloc = live_allocated

    for item in payload.allocations:
        vl = vlines_by_id.get(item.voucher_line_id)
        if vl is None or vl.voucher.company_id != company.id:
            raise ResourceNotFoundError(
                f"VoucherLine id={item.voucher_line_id} not found."
            )
        if vl.voucher.status != VoucherStatus.POSTED.value:
            raise InvalidReconciliationError(
                f"Voucher {vl.voucher.voucher_number} is {vl.voucher.status}; only POSTED vouchers can be reconciled."
            )
        if vl.ledger_id != bank_ledger_id:
            raise InvalidReconciliationError(
                f"VoucherLine id={vl.id} belongs to ledger id={vl.ledger_id}, expected bank ledger id={bank_ledger_id}."
            )

        dr = quantize_money(vl.debit_amount)
        cr = quantize_money(vl.credit_amount)
        if stmt_is_deposit and dr <= ZERO:
            raise PolarityMismatchError(
                f"Mirror polarity mismatch: Bank deposit line #{stmt_line.id} requires a Debit leg "
                f"on the bank ledger, but {vl.voucher.voucher_number} line #{vl.id} is a Credit."
            )
        if (not stmt_is_deposit) and cr <= ZERO:
            raise PolarityMismatchError(
                f"Mirror polarity mismatch: Bank withdrawal line #{stmt_line.id} requires a Credit leg "
                f"on the bank ledger, but {vl.voucher.voucher_number} line #{vl.id} is a Debit."
            )

        book_total = dr + cr
        book_allocated = allocated_map.get(vl.id, ZERO)
        book_remaining = book_total - book_allocated
        req_amt = quantize_money(item.matched_amount)
        if req_amt > book_remaining:
            raise BankingOverAllocationError(
                f"Allocation ₹{format_money_str(req_amt)} exceeds remaining open balance "
                f"₹{format_money_str(book_remaining)} on {vl.voucher.voucher_number}."
            )

        is_split = (
            len(payload.allocations) > 1
            or prior_stmt_alloc > ZERO
            or book_allocated > ZERO
            or req_amt < stmt_line.line_amount
            or req_amt < book_total
        )
        score, _day_diff, _reasons = _score_candidate(
            stmt_line, vl, book_remaining, date_window_days=3
        )
        match = ReconciliationMatch(
            company_id=company.id,
            statement_line=stmt_line,
            voucher_line_id=vl.id,
            matched_amount=req_amt,
            match_method=(
                MatchMethod.SPLIT.value if is_split else MatchMethod.MANUAL.value
            ),
            confidence_score=score,
        )
        db.add(match)

    try:
        await db.flush()
        await _sync_statement_line_allocation(db, stmt_line, company.id)
        await _commit_or_handle_lock(
            db, "Reconciliation allocation conflict; please retry."
        )
    except IntegrityError as exc:
        await db.rollback()
        raise InvalidReconciliationError(
            "One or more statement-to-voucher allocations already exist."
        ) from exc
    return await _load_and_serialize_statement_line(db, company.id, stmt_line.id)


async def unmatch_allocation(
    db: AsyncSession, match_id: int, company_id: int | None = None
) -> BankStatementLineRead:
    await begin_write_transaction(db)
    company = await ledger_service._get_company(db, company_id)
    await ledger_service._acquire_company_write_lock(db, company.id)

    match = (
        await db.execute(
            select(ReconciliationMatch)
            .options(
                selectinload(ReconciliationMatch.statement_line).selectinload(
                    BankStatementLine.matches
                )
            )
            .where(
                ReconciliationMatch.id == match_id,
                ReconciliationMatch.company_id == company.id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if match is None:
        raise ResourceNotFoundError(f"ReconciliationMatch id={match_id} not found.")

    stmt_line = match.statement_line
    stmt_line_id = stmt_line.id
    if match in stmt_line.matches:
        stmt_line.matches.remove(match)
    await db.delete(match)
    await db.flush()
    await _sync_statement_line_allocation(db, stmt_line, company.id)
    await _commit_or_handle_lock(db, "Failed to unmatch allocation; please retry.")
    return await _load_and_serialize_statement_line(db, company.id, stmt_line_id)


async def set_statement_line_ignored(
    db: AsyncSession,
    statement_line_id: int,
    is_ignored: bool,
    company_id: int | None = None,
) -> BankStatementLineRead:
    await begin_write_transaction(db)
    company = await ledger_service._get_company(db, company_id)
    await ledger_service._acquire_company_write_lock(db, company.id)

    stmt_line = (
        await db.execute(
            select(BankStatementLine)
            .options(selectinload(BankStatementLine.matches))
            .where(
                BankStatementLine.id == statement_line_id,
                BankStatementLine.company_id == company.id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if stmt_line is None:
        raise ResourceNotFoundError(
            f"BankStatementLine id={statement_line_id} not found."
        )

    if is_ignored:
        live_alloc = await _fetch_live_statement_line_allocated(
            db, company.id, stmt_line.id
        )
        if live_alloc > ZERO or len(stmt_line.matches) > 0:
            raise InvalidReconciliationError(
                "Unmatch existing allocations before marking a statement line as IGNORED."
            )
        stmt_line.status = StatementLineStatus.IGNORED.value
    else:
        if stmt_line.status == StatementLineStatus.IGNORED.value:
            stmt_line.status = StatementLineStatus.UNRECONCILED.value

    await db.flush()
    await _commit_or_handle_lock(
        db, "Failed to update statement line status; please retry."
    )
    return await _load_and_serialize_statement_line(db, company.id, stmt_line.id)


async def quick_add_and_reconcile(
    db: AsyncSession,
    statement_line_id: int,
    payload: QuickAddVoucherRequest,
    company_id: int | None = None,
    *,
    commit: bool = True,
) -> QuickAddVoucherResponse:
    if commit:
        await begin_write_transaction(db)
    company = await ledger_service._get_company(db, company_id)
    await ledger_service._acquire_company_write_lock(db, company.id)

    stmt_line = (
        await db.execute(
            select(BankStatementLine)
            .options(
                selectinload(BankStatementLine.matches),
                selectinload(BankStatementLine.bank_account),
            )
            .where(
                BankStatementLine.id == statement_line_id,
                BankStatementLine.company_id == company.id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if stmt_line is None:
        raise ResourceNotFoundError(
            f"BankStatementLine id={statement_line_id} not found."
        )
    if stmt_line.status == StatementLineStatus.IGNORED.value:
        raise InvalidReconciliationError(
            "Cannot quick-add a voucher for an IGNORED statement line."
        )
    live_alloc = await _fetch_live_statement_line_allocated(
        db, company.id, stmt_line.id
    )
    bank_amount = quantize_money(stmt_line.line_amount - live_alloc)
    if bank_amount <= ZERO:
        raise InvalidReconciliationError(
            f"Statement line #{stmt_line.id} is already fully reconciled."
        )

    bank_account = stmt_line.bank_account
    for offset in payload.offset_lines:
        if offset.ledger_id == bank_account.ledger_id:
            raise InvalidReconciliationError(
                "Offset lines cannot reference the same bank ledger being reconciled."
            )

    if stmt_line.is_deposit:
        bank_line = VoucherLineCreate(
            ledger_id=bank_account.ledger_id,
            debit_amount=bank_amount,
            credit_amount=ZERO,
            line_narration=stmt_line.narration[:255],
        )
    else:
        bank_line = VoucherLineCreate(
            ledger_id=bank_account.ledger_id,
            debit_amount=ZERO,
            credit_amount=bank_amount,
            line_narration=stmt_line.narration[:255],
        )

    offset_vlines = [
        VoucherLineCreate(
            ledger_id=off.ledger_id,
            debit_amount=off.debit_amount,
            credit_amount=off.credit_amount,
            line_narration=off.line_narration,
        )
        for off in payload.offset_lines
    ]

    v_lines = (
        [bank_line, *offset_vlines]
        if stmt_line.is_deposit
        else [*offset_vlines, bank_line]
    )
    eff_date = payload.voucher_date or stmt_line.txn_date
    eff_ref = (
        payload.reference_no.strip()
        if payload.reference_no and payload.reference_no.strip()
        else (stmt_line.extracted_ref or (stmt_line.raw_ref_no or None))
    )
    eff_narration = (
        payload.narration.strip()
        if payload.narration and payload.narration.strip()
        else stmt_line.narration
    )[:500]

    voucher_payload = VoucherCreate(
        voucher_type=VoucherType(payload.voucher_type),
        voucher_date=eff_date,
        reference_no=eff_ref[:64] if eff_ref else None,
        narration=eff_narration,
        status=VoucherStatus.POSTED,
        lines=v_lines,
    )

    try:
        voucher_read = await ledger_service.create_voucher(
            db, voucher_payload, company_id=company.id, commit=False
        )
        bank_vline = next(
            (
                ln
                for ln in voucher_read.lines
                if ln.ledger_id == bank_account.ledger_id
                and (
                    (stmt_line.is_deposit and quantize_money(ln.debit_amount) == bank_amount)
                    or (
                        (not stmt_line.is_deposit)
                        and quantize_money(ln.credit_amount) == bank_amount
                    )
                )
            ),
            None,
        )
        if bank_vline is None:
            raise InvalidReconciliationError(
                "Failed to resolve posted bank voucher line for reconciliation."
            )

        match = ReconciliationMatch(
            company_id=company.id,
            statement_line=stmt_line,
            voucher_line_id=bank_vline.id,
            matched_amount=bank_amount,
            match_method=(
                MatchMethod.SPLIT.value if live_alloc > ZERO else MatchMethod.MANUAL.value
            ),
            confidence_score=100,
        )
        db.add(match)
        await db.flush()
        await _sync_statement_line_allocation(db, stmt_line, company.id)
        if commit:
            await db.commit()
    except Exception:
        if commit and db.in_transaction():
            await db.rollback()
        raise

    stmt_read = await _load_and_serialize_statement_line(db, company.id, stmt_line.id)
    return QuickAddVoucherResponse(voucher=voucher_read, statement_line=stmt_read)


async def compute_brs(
    db: AsyncSession,
    bank_account_id: int,
    *,
    as_of_date: date | None = None,
    company_id: int | None = None,
) -> BrsReportRead:
    company = await ledger_service._get_company(db, company_id)
    bank_account = await _get_bank_account_orm(db, company.id, bank_account_id)
    eff_as_of = as_of_date or date.today()

    bank_ledger = bank_account.ledger
    opening_signed = ledger_service._opening_signed(bank_ledger)

    # Step A: Books balance as of `eff_as_of`
    sums_stmt = (
        select(
            func.coalesce(
                func.sum(VoucherLine.debit_amount), _MONEY_ZERO, type_=MoneyNumeric18_4()
            ),
            func.coalesce(
                func.sum(VoucherLine.credit_amount), _MONEY_ZERO, type_=MoneyNumeric18_4()
            ),
        )
        .join(Voucher, VoucherLine.voucher_id == Voucher.id)
        .where(
            Voucher.company_id == company.id,
            Voucher.status == VoucherStatus.POSTED.value,
            Voucher.voucher_date <= eff_as_of,
            VoucherLine.ledger_id == bank_ledger.id,
        )
    )
    raw_dr, raw_cr = (await db.execute(sums_stmt)).one()
    books_balance_signed = quantize_money(
        opening_signed + quantize_money(raw_dr) - quantize_money(raw_cr)
    )
    books_abs, books_dr_cr = ledger_service._split_signed_balance(
        books_balance_signed, normal_nature=bank_ledger.group.nature
    )

    # Step B: Point-in-time effective matched allocations (both sides <= eff_as_of)
    matches_stmt = (
        select(
            ReconciliationMatch.voucher_line_id,
            ReconciliationMatch.statement_line_id,
            ReconciliationMatch.matched_amount,
        )
        .join(
            BankStatementLine,
            ReconciliationMatch.statement_line_id == BankStatementLine.id,
        )
        .join(VoucherLine, ReconciliationMatch.voucher_line_id == VoucherLine.id)
        .join(Voucher, VoucherLine.voucher_id == Voucher.id)
        .where(
            ReconciliationMatch.company_id == company.id,
            BankStatementLine.bank_account_id == bank_account.id,
            BankStatementLine.status != StatementLineStatus.IGNORED.value,
            BankStatementLine.txn_date <= eff_as_of,
            Voucher.status == VoucherStatus.POSTED.value,
            Voucher.voucher_date <= eff_as_of,
        )
    )
    matched_by_vline: dict[int, Decimal] = defaultdict(lambda: ZERO)
    matched_by_stmt: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for vline_id, stmt_id, amt in (await db.execute(matches_stmt)).all():
        q_amt = quantize_money(amt)
        matched_by_vline[int(vline_id)] += q_amt
        matched_by_stmt[int(stmt_id)] += q_amt

    # Step C1 & C2: Book-side timing items (<= eff_as_of)
    book_lines = list(
        (
            await db.execute(
                select(VoucherLine)
                .join(Voucher, VoucherLine.voucher_id == Voucher.id)
                .options(
                    selectinload(VoucherLine.voucher)
                    .selectinload(Voucher.lines)
                    .selectinload(VoucherLine.ledger)
                )
                .where(
                    Voucher.company_id == company.id,
                    Voucher.status == VoucherStatus.POSTED.value,
                    Voucher.voucher_date <= eff_as_of,
                    VoucherLine.ledger_id == bank_ledger.id,
                )
                .order_by(
                    Voucher.voucher_date.asc(), Voucher.id.asc(), VoucherLine.id.asc()
                )
            )
        )
        .scalars()
        .all()
    )

    uncleared_payments: list[BrsBookItemRead] = []
    uncleared_deposits: list[BrsBookItemRead] = []
    total_uncleared_payments = ZERO
    total_uncleared_deposits = ZERO

    for vl in book_lines:
        dr = quantize_money(vl.debit_amount)
        cr = quantize_money(vl.credit_amount)
        matched = matched_by_vline.get(vl.id, ZERO)
        if cr > ZERO:
            unmatched = cr - matched
            if unmatched > ZERO:
                uncleared_payments.append(
                    BrsBookItemRead(
                        voucher_line_id=vl.id,
                        voucher_id=vl.voucher.id,
                        voucher_date=vl.voucher.voucher_date,
                        voucher_number=vl.voucher.voucher_number,
                        voucher_type=VoucherType(vl.voucher.voucher_type),
                        particulars=_counterparty_name(
                            vl.voucher, bank_ledger.id, dr, cr
                        ),
                        reference_no=vl.voucher.reference_no,
                        narration=vl.line_narration or vl.voucher.narration,
                        amount=unmatched,
                    )
                )
                total_uncleared_payments += unmatched
        elif dr > ZERO:
            unmatched = dr - matched
            if unmatched > ZERO:
                uncleared_deposits.append(
                    BrsBookItemRead(
                        voucher_line_id=vl.id,
                        voucher_id=vl.voucher.id,
                        voucher_date=vl.voucher.voucher_date,
                        voucher_number=vl.voucher.voucher_number,
                        voucher_type=VoucherType(vl.voucher.voucher_type),
                        particulars=_counterparty_name(
                            vl.voucher, bank_ledger.id, dr, cr
                        ),
                        reference_no=vl.voucher.reference_no,
                        narration=vl.line_narration or vl.voucher.narration,
                        amount=unmatched,
                    )
                )
                total_uncleared_deposits += unmatched

    # Step C3 & C4: Statement-side timing items (<= eff_as_of)
    stmt_lines = list(
        (
            await db.execute(
                select(BankStatementLine)
                .where(
                    BankStatementLine.company_id == company.id,
                    BankStatementLine.bank_account_id == bank_account.id,
                    BankStatementLine.txn_date <= eff_as_of,
                )
                .order_by(BankStatementLine.txn_date.asc(), BankStatementLine.id.asc())
            )
        )
        .scalars()
        .all()
    )

    direct_bank_credits: list[BrsStatementItemRead] = []
    direct_bank_debits: list[BrsStatementItemRead] = []
    total_direct_bank_credits = ZERO
    total_direct_bank_debits = ZERO
    ignored_lines_count = 0

    for sl in stmt_lines:
        if sl.status == StatementLineStatus.IGNORED.value:
            ignored_lines_count += 1
            continue
        matched = matched_by_stmt.get(sl.id, ZERO)
        dep = quantize_money(sl.deposit)
        wd = quantize_money(sl.withdrawal)
        if dep > ZERO:
            unmatched = dep - matched
            if unmatched > ZERO:
                direct_bank_credits.append(
                    BrsStatementItemRead(
                        statement_line_id=sl.id,
                        txn_date=sl.txn_date,
                        narration=sl.narration,
                        extracted_ref=sl.extracted_ref,
                        payment_mode=PaymentMode(sl.payment_mode)
                        if sl.payment_mode
                        else None,
                        amount=unmatched,
                    )
                )
                total_direct_bank_credits += unmatched
        elif wd > ZERO:
            unmatched = wd - matched
            if unmatched > ZERO:
                direct_bank_debits.append(
                    BrsStatementItemRead(
                        statement_line_id=sl.id,
                        txn_date=sl.txn_date,
                        narration=sl.narration,
                        extracted_ref=sl.extracted_ref,
                        payment_mode=PaymentMode(sl.payment_mode)
                        if sl.payment_mode
                        else None,
                        amount=unmatched,
                    )
                )
                total_direct_bank_debits += unmatched

    # Step D: Formal BRS Equation
    computed_bank_balance = quantize_money(
        books_balance_signed
        + total_uncleared_payments
        - total_uncleared_deposits
        + total_direct_bank_credits
        - total_direct_bank_debits
    )

    # Step E: Latest imported non-ignored statement closing balance <= eff_as_of
    latest_stmt = (
        await db.execute(
            select(BankStatementLine)
            .where(
                BankStatementLine.company_id == company.id,
                BankStatementLine.bank_account_id == bank_account.id,
                BankStatementLine.status != StatementLineStatus.IGNORED.value,
                BankStatementLine.txn_date <= eff_as_of,
                BankStatementLine.closing_balance.is_not(None),
            )
            .order_by(BankStatementLine.txn_date.desc(), BankStatementLine.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    statement_closing_balance = (
        quantize_money(latest_stmt.closing_balance)
        if latest_stmt is not None and latest_stmt.closing_balance is not None
        else None
    )
    latest_statement_date = latest_stmt.txn_date if latest_stmt is not None else None

    if statement_closing_balance is not None:
        reconciliation_variance = quantize_money(
            computed_bank_balance - statement_closing_balance
        )
        is_reconciled = reconciliation_variance == ZERO
    else:
        reconciliation_variance = None
        is_reconciled = False

    return BrsReportRead(
        bank_account_id=bank_account.id,
        bank_name=bank_account.bank_name,
        account_number_masked=bank_account.account_number_masked,
        ifsc_or_routing_code=bank_account.ifsc_or_routing_code,
        ledger_code=bank_ledger.code,
        ledger_name=bank_ledger.name,
        as_of_date=eff_as_of,
        books_balance=books_abs,
        books_balance_dr_cr=books_dr_cr,
        books_balance_signed=books_balance_signed,
        uncleared_payments=uncleared_payments,
        total_uncleared_payments=total_uncleared_payments,
        uncleared_deposits=uncleared_deposits,
        total_uncleared_deposits=total_uncleared_deposits,
        direct_bank_credits=direct_bank_credits,
        total_direct_bank_credits=total_direct_bank_credits,
        direct_bank_debits=direct_bank_debits,
        total_direct_bank_debits=total_direct_bank_debits,
        computed_bank_balance=computed_bank_balance,
        statement_closing_balance=statement_closing_balance,
        latest_statement_date=latest_statement_date,
        reconciliation_variance=reconciliation_variance,
        is_reconciled=is_reconciled,
        ignored_lines_count=ignored_lines_count,
    )


async def export_brs_csv(
    db: AsyncSession,
    bank_account_id: int,
    *,
    as_of_date: date | None = None,
    company_id: int | None = None,
) -> tuple[str, str]:
    brs = await compute_brs(
        db, bank_account_id, as_of_date=as_of_date, company_id=company_id
    )
    buf = io.StringIO()
    writer = csv.writer(buf)

    def _row(*cells: object, numeric_indices: set[int] | None = None) -> None:
        num_set = numeric_indices or set()
        writer.writerow(
            [
                sanitize_csv_cell(c, is_numeric=(idx in num_set))
                for idx, c in enumerate(cells)
            ]
        )

    _row("Bank Reconciliation Statement", "")
    _row("Bank Name", brs.bank_name)
    _row("Account Number", brs.account_number_masked)
    _row("IFSC / Routing", brs.ifsc_or_routing_code or "")
    _row("Ledger", f"{brs.ledger_code} - {brs.ledger_name}")
    _row("As of Date", brs.as_of_date.isoformat())
    writer.writerow([])

    _row("Section", "Date", "Voucher / Mode", "Reference", "Particulars / Narration", "Amount (INR)")
    _row(
        f"Balance as per Books ({brs.books_balance_dr_cr.value})",
        brs.as_of_date.isoformat(),
        "",
        "",
        brs.ledger_name,
        format_money_str(brs.books_balance_signed),
        numeric_indices={5},
    )

    for item in brs.uncleared_payments:
        _row(
            "Add: Uncleared Payment",
            item.voucher_date.isoformat(),
            item.voucher_number,
            item.reference_no or "",
            f"{item.particulars} - {item.narration}",
            format_money_str(item.amount),
            numeric_indices={5},
        )
    _row(
        "Subtotal: Add Uncleared Payments",
        "",
        "",
        "",
        "",
        format_money_str(brs.total_uncleared_payments),
        numeric_indices={5},
    )

    for item in brs.uncleared_deposits:
        _row(
            "Less: Uncleared Deposit",
            item.voucher_date.isoformat(),
            item.voucher_number,
            item.reference_no or "",
            f"{item.particulars} - {item.narration}",
            format_money_str(item.amount),
            numeric_indices={5},
        )
    _row(
        "Subtotal: Less Uncleared Deposits",
        "",
        "",
        "",
        "",
        format_money_str(brs.total_uncleared_deposits),
        numeric_indices={5},
    )

    for item in brs.direct_bank_credits:
        _row(
            "Add: Direct Bank Credit",
            item.txn_date.isoformat(),
            item.payment_mode.value if item.payment_mode else "",
            item.extracted_ref or "",
            item.narration,
            format_money_str(item.amount),
            numeric_indices={5},
        )
    _row(
        "Subtotal: Add Direct Bank Credits",
        "",
        "",
        "",
        "",
        format_money_str(brs.total_direct_bank_credits),
        numeric_indices={5},
    )

    for item in brs.direct_bank_debits:
        _row(
            "Less: Direct Bank Debit",
            item.txn_date.isoformat(),
            item.payment_mode.value if item.payment_mode else "",
            item.extracted_ref or "",
            item.narration,
            format_money_str(item.amount),
            numeric_indices={5},
        )
    _row(
        "Subtotal: Less Direct Bank Debits",
        "",
        "",
        "",
        "",
        format_money_str(brs.total_direct_bank_debits),
        numeric_indices={5},
    )

    _row(
        "Computed Balance as per Bank Statement",
        brs.as_of_date.isoformat(),
        "",
        "",
        "",
        format_money_str(brs.computed_bank_balance),
        numeric_indices={5},
    )
    _row(
        "Statement Closing Balance",
        brs.latest_statement_date.isoformat() if brs.latest_statement_date else "",
        "",
        "",
        "",
        format_money_str(brs.statement_closing_balance)
        if brs.statement_closing_balance is not None
        else "",
        numeric_indices={5} if brs.statement_closing_balance is not None else set(),
    )
    _row(
        "Reconciliation Variance",
        brs.as_of_date.isoformat(),
        "",
        "",
        "Reconciled" if brs.is_reconciled else "Variance",
        format_money_str(brs.reconciliation_variance)
        if brs.reconciliation_variance is not None
        else "",
        numeric_indices={5} if brs.reconciliation_variance is not None else set(),
    )

    filename = f"brs_{brs.ledger_code}_{brs.as_of_date.isoformat()}.csv"
    return buf.getvalue(), filename
