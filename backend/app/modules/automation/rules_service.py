from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import begin_write_transaction
from app.core.money import ZERO, quantize_money
from app.models.audit import AuditActionType, AuditEntityType
from app.models.automation import (
    CategorizationRule,
    RuleDirection,
    RuleMatchField,
    RuleMatchOperator,
)
from app.models.banking import BankStatementLine, StatementLineStatus
from app.models.ledger import Ledger
from app.modules.audit.service import record_audit_event
from app.modules.automation.schemas import (
    CategorizationRuleCreate,
    CategorizationRuleRead,
    CategorizationRuleUpdate,
    RuleApplyBatchRequest,
    RuleApplyBatchResponse,
    RuleDryRunPreviewItem,
    RuleDryRunRequest,
    RuleDryRunResponse,
)
from app.modules.banking import service as banking_service
from app.modules.banking.exceptions import InvalidReconciliationError
from app.modules.banking.schemas import QuickAddOffsetLine, QuickAddVoucherRequest
from app.modules.ledger import service as ledger_service
from app.modules.ledger.exceptions import InvalidVoucherError, ResourceNotFoundError


@dataclass(frozen=True, slots=True)
class MatchedRuleHit:
    rule_id: int | None
    rule_name: str
    priority: int
    target_ledger_id: int
    target_ledger_name: str
    explanation: str
    default_gst_rate: Decimal | None
    narration_template: str | None


def _validate_regex_pattern(operator: RuleMatchOperator, pattern: str) -> None:
    if operator == RuleMatchOperator.REGEX:
        if len(pattern) > 120:
            raise InvalidVoucherError(
                "REGEX match_pattern must not exceed 120 characters."
            )
        try:
            re.compile(pattern, re.IGNORECASE)
        except re.error as exc:
            raise InvalidVoucherError(
                f"Invalid regular expression in rule pattern: {exc}"
            ) from exc


def _rule_audit_snapshot(rule: CategorizationRule) -> dict:
    return {
        "id": rule.id,
        "name": rule.name,
        "priority": rule.priority,
        "direction": rule.direction,
        "match_field": rule.match_field,
        "match_operator": rule.match_operator,
        "match_pattern": rule.match_pattern,
        "min_amount": str(rule.min_amount) if rule.min_amount is not None else None,
        "max_amount": str(rule.max_amount) if rule.max_amount is not None else None,
        "target_ledger_id": rule.target_ledger_id,
        "default_gst_rate": str(rule.default_gst_rate) if rule.default_gst_rate is not None else None,
        "is_reverse_charge": rule.is_reverse_charge,
        "narration_template": rule.narration_template,
        "hit_count": rule.hit_count,
        "is_active": rule.is_active,
    }


def _serialize_rule(rule: CategorizationRule) -> CategorizationRuleRead:
    return CategorizationRuleRead(
        id=rule.id,
        company_id=rule.company_id,
        name=rule.name,
        priority=rule.priority,
        direction=RuleDirection(rule.direction),
        match_field=RuleMatchField(rule.match_field),
        match_operator=RuleMatchOperator(rule.match_operator),
        match_pattern=rule.match_pattern,
        min_amount=quantize_money(rule.min_amount) if rule.min_amount is not None else None,
        max_amount=quantize_money(rule.max_amount) if rule.max_amount is not None else None,
        target_ledger_id=rule.target_ledger_id,
        target_ledger_name=rule.target_ledger.name,
        target_ledger_code=rule.target_ledger.code,
        default_gst_rate=(
            quantize_money(rule.default_gst_rate)
            if rule.default_gst_rate is not None
            else None
        ),
        is_reverse_charge=rule.is_reverse_charge,
        narration_template=rule.narration_template,
        hit_count=rule.hit_count,
        is_active=rule.is_active,
        created_at=rule.created_at,
    )


def _evaluate_rule_against_line(
    *,
    rule_id: int | None,
    rule_name: str,
    priority: int,
    direction: str,
    match_field: str,
    match_operator: str,
    match_pattern: str,
    min_amount: Decimal | None,
    max_amount: Decimal | None,
    target_ledger_id: int,
    target_ledger_name: str,
    default_gst_rate: Decimal | None,
    narration_template: str | None,
    line: BankStatementLine,
) -> MatchedRuleHit | None:
    if direction == RuleDirection.DEBIT.value and quantize_money(line.withdrawal) <= ZERO:
        return None
    if direction == RuleDirection.CREDIT.value and quantize_money(line.deposit) <= ZERO:
        return None

    amt = quantize_money(line.withdrawal + line.deposit)
    if min_amount is not None and amt < quantize_money(min_amount):
        return None
    if max_amount is not None and amt > quantize_money(max_amount):
        return None

    if match_field == RuleMatchField.NARRATION.value:
        haystacks = [line.narration or ""]
    elif match_field == RuleMatchField.REFERENCE.value:
        haystacks = [line.raw_ref_no or "", line.extracted_ref or ""]
    else:
        haystacks = [line.narration or "", line.raw_ref_no or "", line.extracted_ref or ""]

    pat = match_pattern or ""
    matched = False
    for text_val in haystacks:
        if not text_val:
            continue
        if match_operator == RuleMatchOperator.CONTAINS.value:
            if pat.lower() in text_val.lower():
                matched = True
                break
        elif match_operator == RuleMatchOperator.STARTS_WITH.value:
            if text_val.lower().startswith(pat.lower()):
                matched = True
                break
        elif match_operator == RuleMatchOperator.EXACT.value:
            if text_val.strip().lower() == pat.strip().lower():
                matched = True
                break
        elif match_operator == RuleMatchOperator.REGEX.value:
            if re.search(pat, text_val, re.IGNORECASE):
                matched = True
                break

    if not matched:
        return None

    explanation = (
        f"Rule #{priority}: {match_field.title()} "
        f"{match_operator.lower().replace('_', ' ')} '{match_pattern}' -> {target_ledger_name}"
    )
    return MatchedRuleHit(
        rule_id=rule_id,
        rule_name=rule_name,
        priority=priority,
        target_ledger_id=target_ledger_id,
        target_ledger_name=target_ledger_name,
        explanation=explanation,
        default_gst_rate=default_gst_rate,
        narration_template=narration_template,
    )


async def match_top_rule_for_line(
    db: AsyncSession,
    company_id: int,
    line: BankStatementLine,
    *,
    rules: list[CategorizationRule] | None = None,
) -> MatchedRuleHit | None:
    if rules is None:
        rules = list(
            (
                await db.execute(
                    select(CategorizationRule)
                    .options(selectinload(CategorizationRule.target_ledger))
                    .where(
                        CategorizationRule.company_id == company_id,
                        CategorizationRule.is_active.is_(True),
                    )
                    .order_by(CategorizationRule.priority.asc(), CategorizationRule.id.asc())
                )
            )
            .scalars()
            .all()
        )
    for rule in rules:
        hit = _evaluate_rule_against_line(
            rule_id=rule.id,
            rule_name=rule.name,
            priority=rule.priority,
            direction=rule.direction,
            match_field=rule.match_field,
            match_operator=rule.match_operator,
            match_pattern=rule.match_pattern,
            min_amount=rule.min_amount,
            max_amount=rule.max_amount,
            target_ledger_id=rule.target_ledger_id,
            target_ledger_name=rule.target_ledger.name,
            default_gst_rate=rule.default_gst_rate,
            narration_template=rule.narration_template,
            line=line,
        )
        if hit is not None:
            return hit
    return None


async def list_rules(db: AsyncSession, company_id: int) -> list[CategorizationRuleRead]:
    rows = list(
        (
            await db.execute(
                select(CategorizationRule)
                .options(selectinload(CategorizationRule.target_ledger))
                .where(CategorizationRule.company_id == company_id)
                .order_by(CategorizationRule.priority.asc(), CategorizationRule.id.asc())
            )
        )
        .scalars()
        .all()
    )
    return [_serialize_rule(r) for r in rows]


async def create_rule(
    db: AsyncSession, company_id: int, payload: CategorizationRuleCreate
) -> CategorizationRuleRead:
    _validate_regex_pattern(payload.match_operator, payload.match_pattern)

    await begin_write_transaction(db)
    await ledger_service._acquire_company_write_lock(db, company_id)

    target_ledger = (
        await db.execute(
            select(Ledger).where(
                Ledger.id == payload.target_ledger_id,
                Ledger.company_id == company_id,
                Ledger.is_active.is_(True),
            )
        )
    ).scalar_one_or_none()
    if target_ledger is None:
        raise ResourceNotFoundError(
            f"Target Ledger id={payload.target_ledger_id} not found for company."
        )

    rule = CategorizationRule(
        company_id=company_id,
        name=payload.name.strip(),
        priority=payload.priority,
        direction=payload.direction.value,
        match_field=payload.match_field.value,
        match_operator=payload.match_operator.value,
        match_pattern=payload.match_pattern,
        min_amount=quantize_money(payload.min_amount) if payload.min_amount is not None else None,
        max_amount=quantize_money(payload.max_amount) if payload.max_amount is not None else None,
        target_ledger_id=target_ledger.id,
        target_ledger=target_ledger,
        default_gst_rate=(
            quantize_money(payload.default_gst_rate)
            if payload.default_gst_rate is not None
            else None
        ),
        is_reverse_charge=payload.is_reverse_charge,
        narration_template=payload.narration_template.strip()
        if payload.narration_template and payload.narration_template.strip()
        else None,
        hit_count=0,
        is_active=payload.is_active,
    )
    db.add(rule)
    await db.flush()
    await record_audit_event(
        db,
        company_id=company_id,
        entity_type=AuditEntityType.BANK_RULE.value,
        entity_id=rule.id,
        entity_ref=rule.name,
        action_type=AuditActionType.CREATE.value,
        before_snapshot=None,
        after_snapshot=_rule_audit_snapshot(rule),
    )
    await db.commit()
    await db.refresh(rule, attribute_names=["target_ledger"])
    return _serialize_rule(rule)


async def update_rule(
    db: AsyncSession, company_id: int, rule_id: int, payload: CategorizationRuleUpdate
) -> CategorizationRuleRead:
    await begin_write_transaction(db)
    await ledger_service._acquire_company_write_lock(db, company_id)

    rule = (
        await db.execute(
            select(CategorizationRule)
            .options(selectinload(CategorizationRule.target_ledger))
            .where(
                CategorizationRule.id == rule_id,
                CategorizationRule.company_id == company_id,
            )
        )
    ).scalar_one_or_none()
    if rule is None:
        raise ResourceNotFoundError(f"CategorizationRule id={rule_id} not found.")

    before_snap = _rule_audit_snapshot(rule)
    upd = payload.model_dump(exclude_unset=True)

    next_op = RuleMatchOperator(upd.get("match_operator", rule.match_operator))
    next_pat = upd.get("match_pattern", rule.match_pattern)
    _validate_regex_pattern(next_op, next_pat)

    next_min = upd.get("min_amount", rule.min_amount)
    next_max = upd.get("max_amount", rule.max_amount)
    if next_min is not None and next_max is not None and quantize_money(next_min) > quantize_money(next_max):
        raise InvalidVoucherError("min_amount cannot exceed max_amount.")

    if "target_ledger_id" in upd and upd["target_ledger_id"] is not None:
        ledger = (
            await db.execute(
                select(Ledger).where(
                    Ledger.id == upd["target_ledger_id"],
                    Ledger.company_id == company_id,
                    Ledger.is_active.is_(True),
                )
            )
        ).scalar_one_or_none()
        if ledger is None:
            raise ResourceNotFoundError(
                f"Target Ledger id={upd['target_ledger_id']} not found for company."
            )
        rule.target_ledger_id = ledger.id
        rule.target_ledger = ledger

    for field in (
        "name",
        "priority",
        "is_reverse_charge",
        "narration_template",
        "is_active",
        "match_pattern",
    ):
        if field in upd and upd[field] is not None:
            setattr(
                rule,
                field,
                upd[field].strip() if isinstance(upd[field], str) and field != "match_pattern" else upd[field],
            )
    if "direction" in upd and upd["direction"] is not None:
        rule.direction = RuleDirection(upd["direction"]).value
    if "match_field" in upd and upd["match_field"] is not None:
        rule.match_field = RuleMatchField(upd["match_field"]).value
    if "match_operator" in upd and upd["match_operator"] is not None:
        rule.match_operator = RuleMatchOperator(upd["match_operator"]).value
    if "min_amount" in upd:
        rule.min_amount = quantize_money(upd["min_amount"]) if upd["min_amount"] is not None else None
    if "max_amount" in upd:
        rule.max_amount = quantize_money(upd["max_amount"]) if upd["max_amount"] is not None else None
    if "default_gst_rate" in upd:
        rule.default_gst_rate = (
            quantize_money(upd["default_gst_rate"]) if upd["default_gst_rate"] is not None else None
        )

    await db.flush()
    await record_audit_event(
        db,
        company_id=company_id,
        entity_type=AuditEntityType.BANK_RULE.value,
        entity_id=rule.id,
        entity_ref=rule.name,
        action_type=AuditActionType.UPDATE.value,
        before_snapshot=before_snap,
        after_snapshot=_rule_audit_snapshot(rule),
    )
    await db.commit()
    await db.refresh(rule, attribute_names=["target_ledger"])
    return _serialize_rule(rule)


async def delete_rule(db: AsyncSession, company_id: int, rule_id: int) -> dict[str, int | bool]:
    await begin_write_transaction(db)
    await ledger_service._acquire_company_write_lock(db, company_id)

    rule = (
        await db.execute(
            select(CategorizationRule).where(
                CategorizationRule.id == rule_id,
                CategorizationRule.company_id == company_id,
            )
        )
    ).scalar_one_or_none()
    if rule is None:
        raise ResourceNotFoundError(f"CategorizationRule id={rule_id} not found.")

    before_snap = _rule_audit_snapshot(rule)
    rule.is_active = False
    await db.flush()
    await record_audit_event(
        db,
        company_id=company_id,
        entity_type=AuditEntityType.BANK_RULE.value,
        entity_id=rule.id,
        entity_ref=rule.name,
        action_type=AuditActionType.CANCEL.value,
        before_snapshot=before_snap,
        after_snapshot=_rule_audit_snapshot(rule),
        edit_reason="Rule deactivated",
    )
    await db.commit()
    return {"id": rule.id, "is_active": False}


async def dry_run_rules(
    db: AsyncSession, company_id: int, payload: RuleDryRunRequest
) -> RuleDryRunResponse:
    stmt = (
        select(BankStatementLine)
        .where(
            BankStatementLine.company_id == company_id,
            BankStatementLine.status == StatementLineStatus.UNRECONCILED.value,
        )
        .order_by(BankStatementLine.txn_date.asc(), BankStatementLine.id.asc())
    )
    if payload.bank_account_id is not None:
        stmt = stmt.where(BankStatementLine.bank_account_id == payload.bank_account_id)
    lines = list((await db.execute(stmt)).scalars().all())

    previews: list[RuleDryRunPreviewItem] = []

    if payload.draft_rule is not None:
        _validate_regex_pattern(payload.draft_rule.match_operator, payload.draft_rule.match_pattern)
        target_ledger = (
            await db.execute(
                select(Ledger).where(
                    Ledger.id == payload.draft_rule.target_ledger_id,
                    Ledger.company_id == company_id,
                )
            )
        ).scalar_one_or_none()
        if target_ledger is None:
            raise ResourceNotFoundError(
                f"Target Ledger id={payload.draft_rule.target_ledger_id} not found for company."
            )
        for ln in lines:
            hit = _evaluate_rule_against_line(
                rule_id=None,
                rule_name=payload.draft_rule.name,
                priority=payload.draft_rule.priority,
                direction=payload.draft_rule.direction.value,
                match_field=payload.draft_rule.match_field.value,
                match_operator=payload.draft_rule.match_operator.value,
                match_pattern=payload.draft_rule.match_pattern,
                min_amount=payload.draft_rule.min_amount,
                max_amount=payload.draft_rule.max_amount,
                target_ledger_id=target_ledger.id,
                target_ledger_name=target_ledger.name,
                default_gst_rate=payload.draft_rule.default_gst_rate,
                narration_template=payload.draft_rule.narration_template,
                line=ln,
            )
            if hit is not None:
                previews.append(
                    RuleDryRunPreviewItem(
                        statement_line_id=ln.id,
                        bank_account_id=ln.bank_account_id,
                        txn_date=ln.txn_date,
                        narration=ln.narration,
                        amount=quantize_money(ln.withdrawal + ln.deposit),
                        direction="CREDIT" if ln.is_deposit else "DEBIT",
                        rule_id=None,
                        rule_name=hit.rule_name,
                        target_ledger_id=hit.target_ledger_id,
                        target_ledger_name=hit.target_ledger_name,
                        explanation=hit.explanation,
                    )
                )
    elif payload.rule_id is not None:
        rule = (
            await db.execute(
                select(CategorizationRule)
                .options(selectinload(CategorizationRule.target_ledger))
                .where(
                    CategorizationRule.id == payload.rule_id,
                    CategorizationRule.company_id == company_id,
                )
            )
        ).scalar_one_or_none()
        if rule is None:
            raise ResourceNotFoundError(f"CategorizationRule id={payload.rule_id} not found.")
        for ln in lines:
            hit = await match_top_rule_for_line(db, company_id, ln, rules=[rule])
            if hit is not None:
                previews.append(
                    RuleDryRunPreviewItem(
                        statement_line_id=ln.id,
                        bank_account_id=ln.bank_account_id,
                        txn_date=ln.txn_date,
                        narration=ln.narration,
                        amount=quantize_money(ln.withdrawal + ln.deposit),
                        direction="CREDIT" if ln.is_deposit else "DEBIT",
                        rule_id=hit.rule_id,
                        rule_name=hit.rule_name,
                        target_ledger_id=hit.target_ledger_id,
                        target_ledger_name=hit.target_ledger_name,
                        explanation=hit.explanation,
                    )
                )
    else:
        rules = list(
            (
                await db.execute(
                    select(CategorizationRule)
                    .options(selectinload(CategorizationRule.target_ledger))
                    .where(
                        CategorizationRule.company_id == company_id,
                        CategorizationRule.is_active.is_(True),
                    )
                    .order_by(CategorizationRule.priority.asc(), CategorizationRule.id.asc())
                )
            )
            .scalars()
            .all()
        )
        for ln in lines:
            hit = await match_top_rule_for_line(db, company_id, ln, rules=rules)
            if hit is not None:
                previews.append(
                    RuleDryRunPreviewItem(
                        statement_line_id=ln.id,
                        bank_account_id=ln.bank_account_id,
                        txn_date=ln.txn_date,
                        narration=ln.narration,
                        amount=quantize_money(ln.withdrawal + ln.deposit),
                        direction="CREDIT" if ln.is_deposit else "DEBIT",
                        rule_id=hit.rule_id,
                        rule_name=hit.rule_name,
                        target_ledger_id=hit.target_ledger_id,
                        target_ledger_name=hit.target_ledger_name,
                        explanation=hit.explanation,
                    )
                )

    return RuleDryRunResponse(matched_count=len(previews), previews=previews)


async def apply_rule_batch(
    db: AsyncSession, company_id: int, payload: RuleApplyBatchRequest
) -> RuleApplyBatchResponse:
    await begin_write_transaction(db)
    await ledger_service._acquire_company_write_lock(db, company_id)

    # Pre-fetch Input CGST / Input SGST ledgers for optional GST extraction on expense withdrawals
    input_cgst = (
        await db.execute(
            select(Ledger).where(
                Ledger.company_id == company_id,
                Ledger.code.in_(["2121", "2111"]),
                Ledger.is_active.is_(True),
            ).limit(1)
        )
    ).scalar_one_or_none()
    input_sgst = (
        await db.execute(
            select(Ledger).where(
                Ledger.company_id == company_id,
                Ledger.code.in_(["2122", "2112"]),
                Ledger.is_active.is_(True),
            ).limit(1)
        )
    ).scalar_one_or_none()

    voucher_ids: list[int] = []
    statement_line_ids: list[int] = []
    seen_lines: set[int] = set()

    for item in payload.items:
        if item.statement_line_id in seen_lines:
            raise InvalidReconciliationError(
                f"Duplicate statement_line_id={item.statement_line_id} in batch."
            )
        seen_lines.add(item.statement_line_id)

        line = (
            await db.execute(
                select(BankStatementLine).where(
                    BankStatementLine.id == item.statement_line_id,
                    BankStatementLine.company_id == company_id,
                )
            )
        ).scalar_one_or_none()
        if line is None:
            raise ResourceNotFoundError(
                f"BankStatementLine id={item.statement_line_id} not found for company."
            )
        if line.status != StatementLineStatus.UNRECONCILED.value:
            raise InvalidReconciliationError(
                f"Statement line #{line.id} must be UNRECONCILED before rule batch apply."
            )

        rule = (
            await db.execute(
                select(CategorizationRule)
                .options(selectinload(CategorizationRule.target_ledger))
                .where(
                    CategorizationRule.id == item.rule_id,
                    CategorizationRule.company_id == company_id,
                    CategorizationRule.is_active.is_(True),
                )
            )
        ).scalar_one_or_none()
        if rule is None:
            raise ResourceNotFoundError(
                f"Active CategorizationRule id={item.rule_id} not found for company."
            )
        if rule.target_ledger.company_id != company_id:
            raise ResourceNotFoundError("Rule target ledger does not belong to active company.")

        amt = quantize_money(line.withdrawal + line.deposit)
        offset_lines: list[QuickAddOffsetLine] = []
        if line.is_deposit:
            offset_lines.append(
                QuickAddOffsetLine(
                    ledger_id=rule.target_ledger_id,
                    debit_amount=ZERO,
                    credit_amount=amt,
                    line_narration=(rule.narration_template or line.narration)[:255],
                )
            )
            vtype = "RECEIPT"
        else:
            vtype = "PAYMENT"
            gst_rate = quantize_money(rule.default_gst_rate or ZERO)
            if gst_rate > ZERO and input_cgst is not None and input_sgst is not None:
                taxable = quantize_money(
                    (amt * Decimal("100")) / (Decimal("100") + gst_rate)
                )
                gst_total = quantize_money(amt - taxable)
                cgst_amt = quantize_money(gst_total / Decimal("2"))
                sgst_amt = quantize_money(gst_total - cgst_amt)
                offset_lines.append(
                    QuickAddOffsetLine(
                        ledger_id=rule.target_ledger_id,
                        debit_amount=taxable,
                        credit_amount=ZERO,
                        line_narration=(rule.narration_template or line.narration)[:255],
                    )
                )
                if cgst_amt > ZERO:
                    offset_lines.append(
                        QuickAddOffsetLine(
                            ledger_id=input_cgst.id,
                            debit_amount=cgst_amt,
                            credit_amount=ZERO,
                            line_narration=f"Input CGST @ {gst_rate / Decimal('2')}%",
                        )
                    )
                if sgst_amt > ZERO:
                    offset_lines.append(
                        QuickAddOffsetLine(
                            ledger_id=input_sgst.id,
                            debit_amount=sgst_amt,
                            credit_amount=ZERO,
                            line_narration=f"Input SGST @ {gst_rate / Decimal('2')}%",
                        )
                    )
            else:
                offset_lines.append(
                    QuickAddOffsetLine(
                        ledger_id=rule.target_ledger_id,
                        debit_amount=amt,
                        credit_amount=ZERO,
                        line_narration=(rule.narration_template or line.narration)[:255],
                    )
                )

        qa_req = QuickAddVoucherRequest(
            voucher_type=vtype,
            voucher_date=line.txn_date,
            reference_no=line.extracted_ref or (line.raw_ref_no or None),
            narration=(rule.narration_template or line.narration)[:500],
            offset_lines=offset_lines,
        )
        res = await banking_service.quick_add_and_reconcile(
            db, line.id, qa_req, company_id=company_id, commit=False
        )

        before_snap = _rule_audit_snapshot(rule)
        rule.hit_count = int(rule.hit_count) + 1
        await db.flush()
        await record_audit_event(
            db,
            company_id=company_id,
            entity_type=AuditEntityType.BANK_RULE.value,
            entity_id=rule.id,
            entity_ref=rule.name,
            action_type=AuditActionType.UPDATE.value,
            before_snapshot=before_snap,
            after_snapshot=_rule_audit_snapshot(rule),
            effective_date=line.txn_date,
            edit_reason=f"Rule applied to statement line #{line.id} -> voucher {res.voucher.voucher_number}",
        )
        voucher_ids.append(res.voucher.id)
        statement_line_ids.append(line.id)

    await db.commit()
    return RuleApplyBatchResponse(
        applied_count=len(voucher_ids),
        voucher_ids=voucher_ids,
        statement_line_ids=statement_line_ids,
    )
