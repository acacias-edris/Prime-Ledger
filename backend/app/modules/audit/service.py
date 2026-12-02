from __future__ import annotations

import csv
from datetime import date, datetime, timezone
from decimal import Decimal
import hashlib
import io
import json
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import format_money_str, quantize_money
from app.models.audit import AuditActionType, AuditEntityType, AuditLog
from app.models.company import Company
from app.models.invoicing import Invoice
from app.modules.audit.schemas import (
    AuditChainVerifyRead,
    AuditFieldDiffRead,
    AuditLogPageRead,
    AuditLogRead,
)
from app.modules.banking.parser import sanitize_csv_cell
from app.modules.ledger.exceptions import ResourceNotFoundError

GENESIS_HASH = "0" * 64

_HEADER_LABELS: dict[str, str] = {
    "voucher_date": "Voucher Date",
    "invoice_date": "Invoice Date",
    "due_date": "Due Date",
    "reference_no": "Reference No.",
    "supplier_invoice_no": "Supplier Invoice No.",
    "supplier_invoice_date": "Supplier Invoice Date",
    "narration": "Narration",
    "status": "Status",
    "party_name": "Party",
    "party_gstin": "Party GSTIN",
    "place_of_supply": "Place of Supply",
    "supply_type": "Supply Type",
    "is_rcm": "Reverse Charge (RCM)",
    "is_itc_eligible": "ITC Eligible",
    "tds_section_code": "TDS Section",
    "tds_amount": "TDS Amount",
    "total_debit": "Total Debit",
    "total_credit": "Total Credit",
    "subtotal": "Subtotal",
    "total_discount": "Total Discount",
    "taxable_total": "Taxable Value",
    "cgst_total": "CGST Total",
    "sgst_total": "SGST Total",
    "igst_total": "IGST Total",
    "cess_total": "Cess Total",
    "tax_total": "Tax Total",
    "round_off": "Round Off",
    "grand_total": "Grand Total",
    "total_cogs": "Total COGS",
    "cancellation_reason": "Cancellation Reason",
    "code": "Ledger Code",
    "name": "Ledger Name",
    "group_name": "Account Group",
    "opening_balance": "Opening Balance",
    "opening_dr_cr": "Opening Side",
    "party_pan": "Party PAN",
    "party_state_code": "Party State",
    "deductee_type": "Deductee Type",
    "credit_days": "Credit Days",
    "is_active": "Active",
}

_SKIP_DIFF_KEYS = frozenset(
    {
        "lines",
        "version_seq",
        "updated_at",
        "created_at",
        "party_ledger_id",
        "tds_section_id",
        "group_id",
    }
)

_INVOICE_LINE_LABELS: dict[str, str] = {
    "description": "Description",
    "godown_code": "Godown",
    "hsn_sac_code": "HSN/SAC",
    "uqc_code": "UQC",
    "quantity": "Quantity",
    "unit_price": "Rate",
    "discount_pct": "Discount %",
    "discount_amount": "Discount Amt",
    "taxable_amount": "Taxable Value",
    "cgst_amount": "CGST",
    "sgst_amount": "SGST",
    "igst_amount": "IGST",
    "cess_amount": "Cess",
    "line_total": "Line Total",
    "is_itc_eligible": "ITC Eligible",
}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _normalize_utc_dt(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.replace(microsecond=0)


def _utc_iso(dt: datetime) -> str:
    return _normalize_utc_dt(dt).isoformat()


def _normalize_value(val: Any) -> Any:
    if isinstance(val, Decimal):
        return format_money_str(quantize_money(val))
    if isinstance(val, datetime):
        return _utc_iso(val)
    if isinstance(val, date):
        return val.isoformat()
    if isinstance(val, dict):
        return {str(k): _normalize_value(v) for k, v in val.items()}
    if isinstance(val, (list, tuple)):
        return [_normalize_value(v) for v in val]
    return val


def canonical_json(payload: dict[str, Any]) -> str:
    normalized = _normalize_value(payload)
    return json.dumps(normalized, sort_keys=True, separators=(",", ":"), default=str)


def _format_voucher_line_summary(ln: dict[str, Any]) -> str:
    code = ln.get("ledger_code", "")
    name = ln.get("ledger_name", "")
    dr = ln.get("debit_amount", "0.0000")
    cr = ln.get("credit_amount", "0.0000")
    side = f"Dr {dr}" if Decimal(str(dr)) > Decimal("0") else f"Cr {cr}"
    return f"{code} · {name} ({side})"


def _format_invoice_line_summary(ln: dict[str, Any]) -> str:
    desc = ln.get("description", "")
    qty = ln.get("quantity", "0")
    uqc = ln.get("uqc_code", "")
    total = ln.get("line_total", "0.0000")
    return f"{desc} · {qty} {uqc} · ₹{total}"


def compute_field_diffs(
    before: dict[str, Any] | None,
    after: dict[str, Any],
) -> list[dict[str, Any]]:
    if before is None:
        return []

    norm_before = _normalize_value(before)
    norm_after = _normalize_value(after)
    diffs: list[dict[str, Any]] = []

    all_keys = sorted((set(norm_before.keys()) | set(norm_after.keys())) - _SKIP_DIFF_KEYS)
    for key in all_keys:
        old_val = norm_before.get(key)
        new_val = norm_after.get(key)
        if old_val != new_val:
            diffs.append(
                {
                    "field": key,
                    "label": _HEADER_LABELS.get(key, key.replace("_", " ").title()),
                    "old": old_val,
                    "new": new_val,
                }
            )

    old_lines: list[dict[str, Any]] = list(norm_before.get("lines") or [])
    new_lines: list[dict[str, Any]] = list(norm_after.get("lines") or [])
    max_len = max(len(old_lines), len(new_lines))

    for idx in range(max_len):
        line_num = idx + 1
        if idx >= len(old_lines):
            new_ln = new_lines[idx]
            summary = (
                _format_voucher_line_summary(new_ln)
                if "debit_amount" in new_ln
                else _format_invoice_line_summary(new_ln)
            )
            diffs.append(
                {
                    "field": f"lines.{line_num}",
                    "label": f"Line #{line_num} (Added)",
                    "old": None,
                    "new": summary,
                }
            )
            continue

        if idx >= len(new_lines):
            old_ln = old_lines[idx]
            summary = (
                _format_voucher_line_summary(old_ln)
                if "debit_amount" in old_ln
                else _format_invoice_line_summary(old_ln)
            )
            diffs.append(
                {
                    "field": f"lines.{line_num}",
                    "label": f"Line #{line_num} (Removed)",
                    "old": summary,
                    "new": None,
                }
            )
            continue

        old_ln = old_lines[idx]
        new_ln = new_lines[idx]
        if old_ln == new_ln:
            continue

        if "debit_amount" in old_ln or "debit_amount" in new_ln:
            old_ledger = f"{old_ln.get('ledger_code', '')} · {old_ln.get('ledger_name', '')}"
            new_ledger = f"{new_ln.get('ledger_code', '')} · {new_ln.get('ledger_name', '')}"
            if old_ledger != new_ledger:
                diffs.append(
                    {
                        "field": f"lines.{line_num}.ledger",
                        "label": f"Line #{line_num} Ledger",
                        "old": old_ledger,
                        "new": new_ledger,
                    }
                )
            ledger_tag = new_ln.get("ledger_name") or new_ln.get("ledger_code") or f"#{line_num}"
            if old_ln.get("debit_amount") != new_ln.get("debit_amount"):
                diffs.append(
                    {
                        "field": f"lines.{line_num}.debit_amount",
                        "label": f"Line #{line_num} ({ledger_tag}) Debit",
                        "old": old_ln.get("debit_amount"),
                        "new": new_ln.get("debit_amount"),
                    }
                )
            if old_ln.get("credit_amount") != new_ln.get("credit_amount"):
                diffs.append(
                    {
                        "field": f"lines.{line_num}.credit_amount",
                        "label": f"Line #{line_num} ({ledger_tag}) Credit",
                        "old": old_ln.get("credit_amount"),
                        "new": new_ln.get("credit_amount"),
                    }
                )
            if old_ln.get("line_narration") != new_ln.get("line_narration"):
                diffs.append(
                    {
                        "field": f"lines.{line_num}.line_narration",
                        "label": f"Line #{line_num} Note",
                        "old": old_ln.get("line_narration"),
                        "new": new_ln.get("line_narration"),
                    }
                )
        else:
            desc_tag = str(new_ln.get("description") or old_ln.get("description") or f"Item #{line_num}")[:28]
            for sub_key, sub_label in _INVOICE_LINE_LABELS.items():
                if old_ln.get(sub_key) != new_ln.get(sub_key):
                    diffs.append(
                        {
                            "field": f"lines.{line_num}.{sub_key}",
                            "label": f"Line #{line_num} ({desc_tag}) · {sub_label}",
                            "old": old_ln.get(sub_key),
                            "new": new_ln.get(sub_key),
                        }
                    )

    return diffs


def compute_record_hash(
    *,
    prev_hash: str,
    company_id: int,
    entity_type: str,
    entity_id: int,
    version_seq: int,
    action_type: str,
    logged_at_iso: str,
    after_json: str,
) -> str:
    payload = (
        f"{prev_hash}|{company_id}|{entity_type}|{entity_id}|"
        f"{version_seq}|{action_type}|{logged_at_iso}|{after_json}"
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


async def record_audit_event(
    db: AsyncSession,
    *,
    company_id: int,
    entity_type: str,
    entity_id: int,
    entity_ref: str,
    action_type: str,
    before_snapshot: dict[str, Any] | None,
    after_snapshot: dict[str, Any],
    effective_date: date | None = None,
    edit_reason: str | None = None,
    actor_name: str = "Local Accountant",
    version_seq: int | None = None,
) -> AuditLog:
    """
    Appends one tamper-evident hash-chained AuditLog entry inside the caller's active transaction.
    """
    norm_entity_type = (
        entity_type.value if hasattr(entity_type, "value") else str(entity_type)
    ).upper()
    norm_action_type = (
        action_type.value if hasattr(action_type, "value") else str(action_type)
    ).upper()

    max_existing = (
        await db.execute(
            select(func.max(AuditLog.version_seq)).where(
                AuditLog.company_id == company_id,
                AuditLog.entity_type == norm_entity_type,
                AuditLog.entity_id == entity_id,
            )
        )
    ).scalar_one_or_none()

    resolved_ver = (
        max(int(version_seq), (int(max_existing) + 1) if max_existing is not None else 1)
        if version_seq is not None
        else ((int(max_existing) + 1) if max_existing is not None else 1)
    )

    prev_hash = (
        await db.execute(
            select(AuditLog.record_hash)
            .where(AuditLog.company_id == company_id)
            .order_by(AuditLog.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none() or GENESIS_HASH

    before_json_str = canonical_json(before_snapshot) if before_snapshot is not None else None
    after_json_str = canonical_json(after_snapshot)
    diffs = compute_field_diffs(before_snapshot, after_snapshot)
    diffs_json_str = json.dumps(diffs, sort_keys=True, separators=(",", ":"), default=str)

    logged_at = _utc_now()
    logged_at_iso = _utc_iso(logged_at)
    rec_hash = compute_record_hash(
        prev_hash=prev_hash,
        company_id=company_id,
        entity_type=norm_entity_type,
        entity_id=entity_id,
        version_seq=resolved_ver,
        action_type=norm_action_type,
        logged_at_iso=logged_at_iso,
        after_json=after_json_str,
    )

    entry = AuditLog(
        company_id=company_id,
        entity_type=norm_entity_type,
        entity_id=entity_id,
        entity_ref=entity_ref[:64],
        version_seq=resolved_ver,
        action_type=norm_action_type,
        actor_name=(actor_name or "Local Accountant").strip()[:120],
        edit_reason=edit_reason.strip()[:255] if edit_reason and edit_reason.strip() else None,
        effective_date=effective_date,
        logged_at_utc=logged_at,
        before_json=before_json_str,
        after_json=after_json_str,
        field_diffs_json=diffs_json_str,
        prev_record_hash=prev_hash,
        record_hash=rec_hash,
    )
    db.add(entry)
    await db.flush()
    return entry


def _serialize_audit_log(row: AuditLog) -> AuditLogRead:
    before_obj = json.loads(row.before_json) if row.before_json else None
    after_obj = json.loads(row.after_json)
    raw_diffs = json.loads(row.field_diffs_json or "[]")
    return AuditLogRead(
        id=row.id,
        audit_uuid=row.audit_uuid,
        company_id=row.company_id,
        entity_type=AuditEntityType(row.entity_type),
        entity_id=row.entity_id,
        entity_ref=row.entity_ref,
        version_seq=row.version_seq,
        action_type=AuditActionType(row.action_type),
        actor_name=row.actor_name,
        edit_reason=row.edit_reason,
        effective_date=row.effective_date,
        logged_at_utc=_normalize_utc_dt(row.logged_at_utc),
        before_snapshot=before_obj,
        after_snapshot=after_obj,
        field_diffs=[AuditFieldDiffRead(**d) for d in raw_diffs],
        prev_record_hash=row.prev_record_hash,
        record_hash=row.record_hash,
    )


async def _resolve_company(db: AsyncSession, company_id: int | None) -> Company:
    if company_id is not None:
        company = await db.get(Company, company_id)
    else:
        company = (
            await db.execute(
                select(Company)
                .where(Company.is_active.is_(True))
                .order_by(Company.id.asc())
                .limit(1)
            )
        ).scalar_one_or_none()
    if company is None:
        raise ResourceNotFoundError("No active company found.")
    return company


def _build_audit_filters(
    company_id: int,
    *,
    entity_type: AuditEntityType | None = None,
    action_type: AuditActionType | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    search: str | None = None,
):
    conditions = [AuditLog.company_id == company_id]
    if entity_type is not None:
        conditions.append(AuditLog.entity_type == entity_type.value)
    if action_type is not None:
        conditions.append(AuditLog.action_type == action_type.value)
    if from_date is not None:
        conditions.append(
            or_(
                AuditLog.effective_date >= from_date,
                AuditLog.effective_date.is_(None),
            )
        )
    if to_date is not None:
        conditions.append(
            or_(
                AuditLog.effective_date <= to_date,
                AuditLog.effective_date.is_(None),
            )
        )
    if search and search.strip():
        pat = f"%{search.strip()}%"
        conditions.append(
            or_(
                AuditLog.entity_ref.ilike(pat),
                AuditLog.actor_name.ilike(pat),
                AuditLog.edit_reason.ilike(pat),
                AuditLog.audit_uuid.ilike(pat),
            )
        )
    return conditions


async def list_audit_logs(
    db: AsyncSession,
    *,
    company_id: int | None = None,
    entity_type: AuditEntityType | None = None,
    action_type: AuditActionType | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    search: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> AuditLogPageRead:
    company = await _resolve_company(db, company_id)
    conditions = _build_audit_filters(
        company.id,
        entity_type=entity_type,
        action_type=action_type,
        from_date=from_date,
        to_date=to_date,
        search=search,
    )
    total = int(
        (await db.execute(select(func.count(AuditLog.id)).where(*conditions))).scalar_one()
    )
    stmt = (
        select(AuditLog)
        .where(*conditions)
        .order_by(AuditLog.logged_at_utc.desc(), AuditLog.id.desc())
        .limit(limit)
        .offset(offset)
    )
    rows = list((await db.execute(stmt)).scalars().all())
    return AuditLogPageRead(
        total=total,
        limit=limit,
        offset=offset,
        items=[_serialize_audit_log(r) for r in rows],
    )


async def get_entity_audit_log(
    db: AsyncSession,
    entity_type: AuditEntityType,
    entity_id: int,
    *,
    company_id: int | None = None,
) -> list[AuditLogRead]:
    company = await _resolve_company(db, company_id)
    if entity_type == AuditEntityType.VOUCHER:
        linked_invoice_id = (
            await db.execute(
                select(Invoice.id).where(
                    Invoice.company_id == company.id,
                    Invoice.voucher_id == entity_id,
                )
            )
        ).scalar_one_or_none()
        if linked_invoice_id is not None:
            stmt = (
                select(AuditLog)
                .where(
                    AuditLog.company_id == company.id,
                    or_(
                        (AuditLog.entity_type == AuditEntityType.VOUCHER.value)
                        & (AuditLog.entity_id == entity_id),
                        (AuditLog.entity_type == AuditEntityType.INVOICE.value)
                        & (AuditLog.entity_id == linked_invoice_id),
                    ),
                )
                .order_by(AuditLog.version_seq.desc(), AuditLog.id.desc())
            )
        else:
            stmt = (
                select(AuditLog)
                .where(
                    AuditLog.company_id == company.id,
                    AuditLog.entity_type == AuditEntityType.VOUCHER.value,
                    AuditLog.entity_id == entity_id,
                )
                .order_by(AuditLog.version_seq.desc(), AuditLog.id.desc())
            )
    else:
        stmt = (
            select(AuditLog)
            .where(
                AuditLog.company_id == company.id,
                AuditLog.entity_type == entity_type.value,
                AuditLog.entity_id == entity_id,
            )
            .order_by(AuditLog.version_seq.desc(), AuditLog.id.desc())
        )
    rows = list((await db.execute(stmt)).scalars().all())
    return [_serialize_audit_log(r) for r in rows]


async def verify_audit_chain(
    db: AsyncSession,
    company_id: int | None = None,
) -> AuditChainVerifyRead:
    company = await _resolve_company(db, company_id)
    stmt = (
        select(AuditLog)
        .where(AuditLog.company_id == company.id)
        .order_by(AuditLog.id.asc())
    )
    rows = list((await db.execute(stmt)).scalars().all())

    expected_prev = GENESIS_HASH
    first_broken: int | None = None
    for row in rows:
        if row.prev_record_hash != expected_prev:
            first_broken = row.id
            break
        expected_hash = compute_record_hash(
            prev_hash=expected_prev,
            company_id=row.company_id,
            entity_type=row.entity_type,
            entity_id=row.entity_id,
            version_seq=row.version_seq,
            action_type=row.action_type,
            logged_at_iso=_utc_iso(row.logged_at_utc),
            after_json=row.after_json,
        )
        if row.record_hash != expected_hash:
            first_broken = row.id
            break
        expected_prev = row.record_hash

    return AuditChainVerifyRead(
        valid=first_broken is None,
        total_entries=len(rows),
        first_broken_id=first_broken,
        verified_at_utc=_utc_now(),
    )


async def export_audit_logs_csv(
    db: AsyncSession,
    *,
    company_id: int | None = None,
    entity_type: AuditEntityType | None = None,
    action_type: AuditActionType | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    search: str | None = None,
) -> str:
    company = await _resolve_company(db, company_id)
    conditions = _build_audit_filters(
        company.id,
        entity_type=entity_type,
        action_type=action_type,
        from_date=from_date,
        to_date=to_date,
        search=search,
    )
    stmt = (
        select(AuditLog)
        .where(*conditions)
        .order_by(AuditLog.id.asc())
    )
    rows = list((await db.execute(stmt)).scalars().all())

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "ID",
            "Audit UUID",
            "Logged At (UTC)",
            "Effective Date",
            "Entity Type",
            "Entity ID",
            "Reference",
            "Version",
            "Action",
            "Actor",
            "Edit Reason",
            "Changed Fields Summary",
            "Prev Hash",
            "Record Hash",
        ]
    )
    for r in rows:
        diffs = json.loads(r.field_diffs_json or "[]")
        diff_summary = "; ".join(
            f"{d.get('label', d.get('field'))}: {d.get('old')} -> {d.get('new')}"
            for d in diffs
        )
        writer.writerow(
            [
                r.id,
                sanitize_csv_cell(r.audit_uuid),
                sanitize_csv_cell(_utc_iso(r.logged_at_utc)),
                sanitize_csv_cell(r.effective_date.isoformat() if r.effective_date else ""),
                sanitize_csv_cell(r.entity_type),
                r.entity_id,
                sanitize_csv_cell(r.entity_ref),
                f"v{r.version_seq}",
                sanitize_csv_cell(r.action_type),
                sanitize_csv_cell(r.actor_name),
                sanitize_csv_cell(r.edit_reason or ""),
                sanitize_csv_cell(diff_summary or "Initial version"),
                sanitize_csv_cell(r.prev_record_hash),
                sanitize_csv_cell(r.record_hash),
            ]
        )
    return buf.getvalue()
