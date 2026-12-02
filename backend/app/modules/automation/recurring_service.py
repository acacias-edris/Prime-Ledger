from __future__ import annotations

import calendar
from datetime import date, timedelta
import json

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import begin_write_transaction
from app.core.money import ZERO, quantize_money
from app.models.audit import AuditActionType, AuditEntityType
from app.models.automation import RecurringFrequency, RecurringTemplate
from app.models.ledger import Ledger, Voucher, VoucherStatus, VoucherType
from app.modules.audit.service import record_audit_event
from app.modules.automation.schemas import (
    RecurringTemplateCreate,
    RecurringTemplateRead,
    RecurringTemplateUpdate,
    RunDueResponse,
)
from app.modules.ledger import service as ledger_service
from app.modules.ledger.exceptions import InvalidVoucherError, ResourceNotFoundError
from app.modules.ledger.schemas import VoucherCreate, VoucherLineCreate


def advance_next_run_date(
    current_run: date,
    frequency: str | RecurringFrequency,
    interval_count: int,
    day_of_month: int | None,
) -> date:
    """Advance recurring date deterministically with calendar month-end clamping."""
    freq = frequency.value if isinstance(frequency, RecurringFrequency) else str(frequency)
    if freq == RecurringFrequency.DAILY.value:
        return current_run + timedelta(days=interval_count)
    if freq == RecurringFrequency.WEEKLY.value:
        return current_run + timedelta(weeks=interval_count)

    if freq == RecurringFrequency.MONTHLY.value:
        months_to_add = interval_count
    elif freq == RecurringFrequency.QUARTERLY.value:
        months_to_add = interval_count * 3
    elif freq == RecurringFrequency.ANNUAL.value:
        months_to_add = interval_count * 12
    else:
        raise InvalidVoucherError(f"Unsupported recurring frequency '{freq}'.")

    total_months = (current_run.month - 1) + months_to_add
    target_year = current_run.year + (total_months // 12)
    target_month = (total_months % 12) + 1
    anchor_day = day_of_month if day_of_month is not None else current_run.day
    max_day = calendar.monthrange(target_year, target_month)[1]
    return date(target_year, target_month, min(anchor_day, max_day))


def _serialize_template(tpl: RecurringTemplate) -> RecurringTemplateRead:
    payload = json.loads(tpl.template_payload_json or "{}")
    raw_lines = list(payload.get("lines") or [])
    total = sum(
        (quantize_money(str(ln.get("debit_amount", "0"))) for ln in raw_lines),
        ZERO,
    )
    return RecurringTemplateRead(
        id=tpl.id,
        company_id=tpl.company_id,
        name=tpl.name,
        voucher_type=VoucherType(tpl.voucher_type),
        frequency=RecurringFrequency(tpl.frequency),
        interval_count=tpl.interval_count,
        day_of_month=tpl.day_of_month,
        start_date=tpl.start_date,
        end_date=tpl.end_date,
        next_run_date=tpl.next_run_date,
        last_run_date=tpl.last_run_date,
        auto_post=tpl.auto_post,
        narration=str(payload.get("narration") or ""),
        reference_no=payload.get("reference_no"),
        lines=raw_lines,
        total_amount=quantize_money(total),
        is_active=tpl.is_active,
        created_at=tpl.created_at,
    )


async def list_templates(
    db: AsyncSession, company_id: int
) -> list[RecurringTemplateRead]:
    rows = list(
        (
            await db.execute(
                select(RecurringTemplate)
                .where(RecurringTemplate.company_id == company_id)
                .order_by(RecurringTemplate.next_run_date.asc(), RecurringTemplate.id.asc())
            )
        )
        .scalars()
        .all()
    )
    return [_serialize_template(r) for r in rows]


async def create_template(
    db: AsyncSession, company_id: int, payload: RecurringTemplateCreate
) -> RecurringTemplateRead:
    await begin_write_transaction(db)
    await ledger_service._acquire_company_write_lock(db, company_id)

    req_ids = {ln.ledger_id for ln in payload.lines if ln.ledger_id is not None}
    if len(req_ids) != len({ln.ledger_id for ln in payload.lines}) or None in {
        ln.ledger_id for ln in payload.lines
    }:
        # Resolve account codes if any lines omitted ledger_id
        for ln in payload.lines:
            if ln.ledger_id is None:
                raise InvalidVoucherError(
                    "Each recurring template line must reference a valid ledger_id."
                )

    ledgers = {
        l.id: l
        for l in (
            await db.execute(
                select(Ledger).where(
                    Ledger.company_id == company_id,
                    Ledger.is_active.is_(True),
                    Ledger.id.in_(req_ids),
                )
            )
        )
        .scalars()
        .all()
    }
    if len(ledgers) != len(req_ids):
        raise ResourceNotFoundError(
            "One or more ledger_ids in recurring template do not belong to active company."
        )

    payload_dict = {
        "narration": payload.narration.strip(),
        "reference_no": payload.reference_no.strip() if payload.reference_no else None,
        "lines": [
            {
                "ledger_id": ln.ledger_id,
                "ledger_code": ledgers[ln.ledger_id].code,
                "ledger_name": ledgers[ln.ledger_id].name,
                "debit_amount": str(quantize_money(ln.debit_amount)),
                "credit_amount": str(quantize_money(ln.credit_amount)),
                "line_narration": ln.line_narration,
            }
            for ln in payload.lines
        ],
    }

    tpl = RecurringTemplate(
        company_id=company_id,
        name=payload.name.strip(),
        voucher_type=payload.voucher_type.value,
        frequency=payload.frequency.value,
        interval_count=payload.interval_count,
        day_of_month=payload.day_of_month,
        start_date=payload.start_date,
        end_date=payload.end_date,
        next_run_date=payload.start_date,
        last_run_date=None,
        auto_post=payload.auto_post,
        template_payload_json=json.dumps(payload_dict, sort_keys=True),
        is_active=True,
    )
    db.add(tpl)
    await db.flush()
    await record_audit_event(
        db,
        company_id=company_id,
        entity_type=AuditEntityType.RECURRING_TEMPLATE.value,
        entity_id=tpl.id,
        entity_ref=tpl.name,
        action_type=AuditActionType.CREATE.value,
        before_snapshot=None,
        after_snapshot={
            "id": tpl.id,
            "name": tpl.name,
            "voucher_type": tpl.voucher_type,
            "frequency": tpl.frequency,
            "next_run_date": tpl.next_run_date.isoformat(),
            "auto_post": tpl.auto_post,
        },
        effective_date=tpl.start_date,
    )
    await db.commit()
    await db.refresh(tpl)
    return _serialize_template(tpl)


async def update_template(
    db: AsyncSession,
    company_id: int,
    template_id: int,
    payload: RecurringTemplateUpdate,
) -> RecurringTemplateRead:
    await begin_write_transaction(db)
    await ledger_service._acquire_company_write_lock(db, company_id)

    tpl = (
        await db.execute(
            select(RecurringTemplate).where(
                RecurringTemplate.id == template_id,
                RecurringTemplate.company_id == company_id,
            )
        )
    ).scalar_one_or_none()
    if tpl is None:
        raise ResourceNotFoundError(f"RecurringTemplate id={template_id} not found.")

    before_snap = {
        "name": tpl.name,
        "interval_count": tpl.interval_count,
        "day_of_month": tpl.day_of_month,
        "auto_post": tpl.auto_post,
        "is_active": tpl.is_active,
    }
    upd = payload.model_dump(exclude_unset=True)
    for k, v in upd.items():
        if v is not None or k in ("day_of_month", "end_date"):
            setattr(tpl, k, v.strip() if isinstance(v, str) else v)

    await db.flush()
    await record_audit_event(
        db,
        company_id=company_id,
        entity_type=AuditEntityType.RECURRING_TEMPLATE.value,
        entity_id=tpl.id,
        entity_ref=tpl.name,
        action_type=AuditActionType.UPDATE.value,
        before_snapshot=before_snap,
        after_snapshot={
            "name": tpl.name,
            "interval_count": tpl.interval_count,
            "day_of_month": tpl.day_of_month,
            "auto_post": tpl.auto_post,
            "is_active": tpl.is_active,
        },
    )
    await db.commit()
    await db.refresh(tpl)
    return _serialize_template(tpl)


async def delete_template(
    db: AsyncSession, company_id: int, template_id: int
) -> dict[str, int | bool]:
    await begin_write_transaction(db)
    await ledger_service._acquire_company_write_lock(db, company_id)

    tpl = (
        await db.execute(
            select(RecurringTemplate).where(
                RecurringTemplate.id == template_id,
                RecurringTemplate.company_id == company_id,
            )
        )
    ).scalar_one_or_none()
    if tpl is None:
        raise ResourceNotFoundError(f"RecurringTemplate id={template_id} not found.")

    before_snap = {"is_active": tpl.is_active, "name": tpl.name}
    tpl.is_active = False
    await db.flush()
    await record_audit_event(
        db,
        company_id=company_id,
        entity_type=AuditEntityType.RECURRING_TEMPLATE.value,
        entity_id=tpl.id,
        entity_ref=tpl.name,
        action_type=AuditActionType.CANCEL.value,
        before_snapshot=before_snap,
        after_snapshot={"is_active": False, "name": tpl.name},
        edit_reason="Recurring template deactivated",
    )
    await db.commit()
    return {"id": tpl.id, "is_active": False}


async def run_due_templates(
    db: AsyncSession,
    company_id: int,
    *,
    as_of_date: date | None = None,
) -> RunDueResponse:
    eff_date = as_of_date or date.today()
    await begin_write_transaction(db)
    await ledger_service._acquire_company_write_lock(db, company_id)

    due_templates = list(
        (
            await db.execute(
                select(RecurringTemplate)
                .where(
                    RecurringTemplate.company_id == company_id,
                    RecurringTemplate.is_active.is_(True),
                    RecurringTemplate.next_run_date <= eff_date,
                )
                .order_by(RecurringTemplate.next_run_date.asc(), RecurringTemplate.id.asc())
            )
        )
        .scalars()
        .all()
    )

    processed = 0
    created_count = 0
    skipped_count = 0
    voucher_ids: list[int] = []

    for tpl in due_templates:
        if tpl.end_date is not None and tpl.next_run_date > tpl.end_date:
            tpl.is_active = False
            continue

        processed += 1
        run_date = tpl.next_run_date
        idem_key = f"recurring:{tpl.id}:{run_date.isoformat()}"

        existing_v = (
            await db.execute(
                select(Voucher).where(
                    Voucher.company_id == company_id,
                    Voucher.idempotency_key == idem_key,
                )
            )
        ).scalar_one_or_none()

        next_date = advance_next_run_date(
            run_date, tpl.frequency, tpl.interval_count, tpl.day_of_month
        )

        if existing_v is not None:
            skipped_count += 1
            tpl.last_run_date = run_date
            tpl.next_run_date = next_date
            if tpl.end_date is not None and next_date > tpl.end_date:
                tpl.is_active = False
            continue

        payload_dict = json.loads(tpl.template_payload_json or "{}")
        raw_lines = list(payload_dict.get("lines") or [])
        lines = [
            VoucherLineCreate(
                ledger_id=int(ln["ledger_id"]),
                debit_amount=quantize_money(str(ln["debit_amount"])),
                credit_amount=quantize_money(str(ln["credit_amount"])),
                line_narration=ln.get("line_narration"),
            )
            for ln in raw_lines
        ]
        target_status = (
            VoucherStatus.POSTED if tpl.auto_post else VoucherStatus.DRAFT
        )
        v_create = VoucherCreate(
            voucher_type=VoucherType(tpl.voucher_type),
            voucher_date=run_date,
            reference_no=payload_dict.get("reference_no") or f"REC-{tpl.id}",
            narration=(str(payload_dict.get("narration") or tpl.name))[:500],
            status=target_status,
            lines=lines,
        )
        created_v = await ledger_service.create_voucher(
            db,
            v_create,
            company_id=company_id,
            commit=False,
            source_recurring_id=tpl.id,
            idempotency_key=idem_key,
            audit_reason=f"Generated by recurring template '{tpl.name}' for {run_date.isoformat()}",
        )
        tpl.last_run_date = run_date
        tpl.next_run_date = next_date
        if tpl.end_date is not None and next_date > tpl.end_date:
            tpl.is_active = False

        created_count += 1
        voucher_ids.append(created_v.id)

    await db.commit()
    return RunDueResponse(
        as_of_date=eff_date,
        processed_templates=processed,
        created_vouchers=created_count,
        skipped_existing=skipped_count,
        voucher_ids=voucher_ids,
    )
