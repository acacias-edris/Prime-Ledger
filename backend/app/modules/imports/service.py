from __future__ import annotations

from collections import OrderedDict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import json
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import begin_write_transaction
from app.core.money import ZERO, quantize_money
from app.models.audit import AuditActionType, AuditEntityType
from app.models.company import FiscalYear
from app.models.gst import GstTaxSlab, HsnSacCode, HsnSacType
from app.models.imports import ImportMappingPreset, ImportTarget
from app.models.inventory import InventoryItem, ItemType, UnitOfMeasure, ValuationMethod
from app.models.ledger import (
    AccountGroup,
    AccountNature,
    DrCr,
    Ledger,
    VoucherStatus,
    VoucherType,
)
from app.modules.audit.service import record_audit_event
from app.modules.imports.parser import (
    parse_tabular_import_bytes,
    suggest_column_map,
)
from app.modules.imports.schemas import (
    BulkImportCommitResponse,
    BulkImportDryRunResponse,
    BulkImportRowPreview,
    CellValidationIssue,
    ImportPresetCreate,
    ImportPresetRead,
    MissingMasterPreview,
)
from app.modules.ledger import service as ledger_service
from app.modules.ledger.exceptions import (
    AccountingError,
    DuplicateResourceError,
    ResourceNotFoundError,
)
from app.modules.ledger.schemas import LedgerCreate, VoucherCreate, VoucherLineCreate
from app.modules.ledger.service import _acquire_company_write_lock, _get_company
from app.modules.tax_india.uqc_master import GST_UQC_BY_CODE, VALID_GST_UQC_CODES
from app.modules.tax_india.validators import validate_gstin

_VALID_GST_RATES: frozenset[Decimal] = frozenset(
    {
        Decimal("0"),
        Decimal("0.1"),
        Decimal("0.25"),
        Decimal("1"),
        Decimal("1.5"),
        Decimal("3"),
        Decimal("5"),
        Decimal("12"),
        Decimal("18"),
        Decimal("28"),
    }
)
_UDYAM_RE = re.compile(r"^UDYAM-[A-Z]{2}-\d{2}-\d{7}$")
_MONEY_CLEAN_RE = re.compile(r"[,\s₹]+")


def _serialize_preset(row: ImportMappingPreset) -> ImportPresetRead:
    return ImportPresetRead(
        id=row.id,
        company_id=row.company_id,
        name=row.name,
        import_target=ImportTarget(row.import_target),
        column_map=json.loads(row.column_map_json),
        created_at=row.created_at,
    )


async def list_presets(
    db: AsyncSession,
    company_id: int,
    *,
    import_target: ImportTarget | None = None,
) -> list[ImportPresetRead]:
    company = await _get_company(db, company_id)
    stmt = (
        select(ImportMappingPreset)
        .where(ImportMappingPreset.company_id == company.id)
        .order_by(ImportMappingPreset.name.asc())
    )
    if import_target is not None:
        stmt = stmt.where(ImportMappingPreset.import_target == import_target.value)
    rows = list((await db.execute(stmt)).scalars().all())
    return [_serialize_preset(r) for r in rows]


async def create_preset(
    db: AsyncSession,
    company_id: int,
    payload: ImportPresetCreate,
) -> ImportPresetRead:
    await begin_write_transaction(db)
    try:
        company = await _get_company(db, company_id)
        await _acquire_company_write_lock(db, company.id)
        clean_name = payload.name.strip()
        preset = ImportMappingPreset(
            company_id=company.id,
            name=clean_name,
            import_target=payload.import_target.value,
            column_map_json=json.dumps(payload.column_map, sort_keys=True),
        )
        db.add(preset)
        await db.flush()
        preset_id = preset.id
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise DuplicateResourceError(
            f"Import preset '{payload.name.strip()}' already exists for {payload.import_target.value}."
        ) from exc
    except Exception:
        await db.rollback()
        raise
    reloaded = await db.get(ImportMappingPreset, preset_id)
    assert reloaded is not None
    return _serialize_preset(reloaded)


async def delete_preset(
    db: AsyncSession,
    company_id: int,
    preset_id: int,
) -> None:
    await begin_write_transaction(db)
    try:
        company = await _get_company(db, company_id)
        await _acquire_company_write_lock(db, company.id)
        preset = await db.get(ImportMappingPreset, preset_id)
        if preset is None or preset.company_id != company.id:
            raise ResourceNotFoundError(f"Import preset id={preset_id} not found.")
        await db.delete(preset)
        await db.commit()
    except Exception:
        await db.rollback()
        raise


def _parse_date_cell(raw: str) -> date | None:
    text = (raw or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d-%b-%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _parse_decimal_cell(raw: str) -> Decimal | None:
    text = _MONEY_CLEAN_RE.sub("", (raw or "").strip())
    if not text:
        return ZERO
    try:
        return quantize_money(Decimal(text))
    except (InvalidOperation, ValueError):
        return None


def _parse_rate_cell(raw: str) -> Decimal | None:
    text = (raw or "").strip().rstrip("%").strip()
    if not text:
        return None
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return None


def _parse_bool_cell(raw: str) -> bool:
    return (raw or "").strip().lower() in ("1", "true", "yes", "y")


def _get_cell(raw_row: dict[str, str], col_map: dict[str, str], canonical: str) -> str:
    header = col_map.get(canonical)
    if not header:
        return ""
    return raw_row.get(header, "").strip()


def _infer_default_group_name(voucher_type: str, side: str) -> str:
    vt = voucher_type.upper()
    if vt == VoucherType.SALES.value:
        return "Sundry Debtors" if side == "DR" else "Sales Accounts"
    if vt == VoucherType.PURCHASE.value:
        return "Purchase Accounts" if side == "DR" else "Sundry Creditors"
    if vt == VoucherType.PAYMENT.value:
        return "Indirect Expenses" if side == "DR" else "Cash-in-Hand"
    if vt == VoucherType.RECEIPT.value:
        return "Cash-in-Hand" if side == "DR" else "Indirect Incomes"
    if vt == VoucherType.CONTRA.value:
        return "Bank Accounts"
    return "Indirect Expenses" if side == "DR" else "Indirect Incomes"


def _fy_for_date_in_list(fys: list[FiscalYear], on_date: date) -> FiscalYear | None:
    for fy in fys:
        if fy.start_date <= on_date <= fy.end_date:
            return fy
    return None


def _is_fy_locked_for_date(fy: FiscalYear, on_date: date) -> bool:
    if fy.is_locked or getattr(fy, "is_closed", False):
        return True
    if fy.lock_date is not None and on_date <= fy.lock_date:
        return True
    return False


def _assert_same_company(
    entity: Any, company_id: int, entity_label: str
) -> None:
    if entity is None:
        return
    if int(getattr(entity, "company_id", -1)) != int(company_id):
        raise AccountingError(
            f"Cross-tenant {entity_label} reference is forbidden.",
            status_code=403,
            error_code="CROSS_TENANT_REFERENCE",
        )


async def _resolve_group_by_id_checked(
    db: AsyncSession, company_id: int, raw_group_id: str
) -> AccountGroup | None:
    try:
        gid = int(raw_group_id)
    except ValueError:
        return None
    grp = await db.get(AccountGroup, gid)
    if grp is not None:
        _assert_same_company(grp, company_id, "account group")
    return grp


async def _resolve_ledger_by_id_checked(
    db: AsyncSession, company_id: int, raw_ledger_id: str
) -> Ledger | None:
    try:
        lid = int(raw_ledger_id)
    except ValueError:
        return None
    ldg = await db.get(Ledger, lid)
    if ldg is not None:
        _assert_same_company(ldg, company_id, "ledger")
    return ldg


async def _evaluate_import_plan(
    db: AsyncSession,
    company_id: int,
    *,
    filename: str | None,
    raw_bytes: bytes,
    import_target: ImportTarget,
    column_map: dict[str, str] | None,
    auto_create_masters: bool,
) -> dict[str, Any]:
    company = await _get_company(db, company_id)
    headers, data_rows = parse_tabular_import_bytes(filename, raw_bytes)
    suggested = suggest_column_map(headers, import_target)
    effective_map = {**suggested, **(column_map or {})}

    groups = list(
        (
            await db.execute(
                select(AccountGroup).where(AccountGroup.company_id == company.id)
            )
        )
        .scalars()
        .all()
    )
    groups_by_key: dict[str, AccountGroup] = {}
    for g in groups:
        groups_by_key[g.name.strip().lower()] = g
        groups_by_key[g.code.strip().lower()] = g

    ledgers = list(
        (
            await db.execute(
                select(Ledger)
                .options(selectinload(Ledger.group))
                .where(Ledger.company_id == company.id)
            )
        )
        .scalars()
        .all()
    )
    ledgers_by_name = {l.name.strip().lower(): l for l in ledgers}
    ledgers_by_code = {l.code.strip().lower(): l for l in ledgers}
    used_ledger_codes = {l.code.strip().upper() for l in ledgers}

    preview_rows: list[BulkImportRowPreview] = []
    missing_ledgers_map: OrderedDict[str, MissingMasterPreview] = OrderedDict()
    missing_items_map: OrderedDict[str, MissingMasterPreview] = OrderedDict()

    parsed_ledgers_payloads: list[LedgerCreate] = []
    parsed_items_payloads: list[dict[str, Any]] = []
    parsed_vouchers_payloads: list[VoucherCreate] = []

    if import_target == ImportTarget.LEDGERS:
        seen_names: set[str] = set()
        seen_codes: set[str] = set()
        numeric_codes = [
            int(c) for c in used_ledger_codes if c.isdigit()
        ]
        next_num = (max(numeric_codes) + 1) if numeric_codes else 6001

        for row_num, raw_row in data_rows:
            errors: list[CellValidationIssue] = []
            warnings: list[str] = []

            name = _get_cell(raw_row, effective_map, "name")
            group_name_raw = _get_cell(raw_row, effective_map, "group_name")
            group_id_raw = _get_cell(raw_row, effective_map, "group_id")
            code_raw = _get_cell(raw_row, effective_map, "code").upper()
            op_raw = _get_cell(raw_row, effective_map, "opening_balance")
            dr_cr_raw = _get_cell(raw_row, effective_map, "opening_dr_cr").upper()
            gstin_raw = _get_cell(raw_row, effective_map, "party_gstin").upper()
            state_raw = _get_cell(raw_row, effective_map, "party_state_code")
            phone_raw = _get_cell(raw_row, effective_map, "party_phone")
            credit_days_raw = _get_cell(raw_row, effective_map, "credit_days")
            msme_raw = _get_cell(raw_row, effective_map, "is_msme_vendor")
            udyam_raw = _get_cell(raw_row, effective_map, "msme_udyam_no").upper()
            msme_days_raw = _get_cell(raw_row, effective_map, "msme_payment_terms_days")

            if not name:
                errors.append(
                    CellValidationIssue(
                        row_number=row_num, field="name", message="Ledger name is required."
                    )
                )
            else:
                low_name = name.lower()
                if low_name in ledgers_by_name or low_name in seen_names:
                    errors.append(
                        CellValidationIssue(
                            row_number=row_num,
                            field="name",
                            message=f"Duplicate ledger name '{name}'.",
                        )
                    )
                seen_names.add(low_name)

            grp = None
            if group_id_raw:
                grp = await _resolve_group_by_id_checked(db, company.id, group_id_raw)
                if grp is None:
                    errors.append(
                        CellValidationIssue(
                            row_number=row_num,
                            field="group_id",
                            message=f"Unknown Account Group id '{group_id_raw}'.",
                        )
                    )
            else:
                grp = groups_by_key.get(group_name_raw.lower()) if group_name_raw else None
                if grp is None:
                    errors.append(
                        CellValidationIssue(
                            row_number=row_num,
                            field="group_name",
                            message=f"Unknown Account Group '{group_name_raw}'.",
                        )
                    )

            if not code_raw:
                while str(next_num) in used_ledger_codes or str(next_num) in seen_codes:
                    next_num += 1
                code = str(next_num)
                seen_codes.add(code)
            else:
                code = code_raw
                if code.lower() in ledgers_by_code or code in seen_codes:
                    errors.append(
                        CellValidationIssue(
                            row_number=row_num,
                            field="code",
                            message=f"Duplicate ledger code '{code}'.",
                        )
                    )
                seen_codes.add(code)

            op_bal = _parse_decimal_cell(op_raw) if op_raw else ZERO
            if op_bal is None or op_bal < ZERO:
                errors.append(
                    CellValidationIssue(
                        row_number=row_num,
                        field="opening_balance",
                        message="opening_balance must be a non-negative decimal.",
                    )
                )
                op_bal = ZERO

            if not dr_cr_raw:
                default_side = (
                    DrCr.DR
                    if grp is not None
                    and grp.nature in (AccountNature.ASSET.value, AccountNature.EXPENSE.value)
                    else DrCr.CR
                )
                dr_cr = default_side
            elif dr_cr_raw in ("DR", "CR"):
                dr_cr = DrCr(dr_cr_raw)
            else:
                errors.append(
                    CellValidationIssue(
                        row_number=row_num,
                        field="opening_dr_cr",
                        message="opening_dr_cr must be 'DR' or 'CR'.",
                    )
                )
                dr_cr = DrCr.DR

            if gstin_raw and not validate_gstin(gstin_raw):
                errors.append(
                    CellValidationIssue(
                        row_number=row_num,
                        field="party_gstin",
                        message=f"Invalid GSTIN Mod-36 checksum or format: '{gstin_raw}'.",
                    )
                )
            eff_state = state_raw or (gstin_raw[:2] if gstin_raw else "")

            credit_days = 0
            if credit_days_raw:
                try:
                    credit_days = int(credit_days_raw)
                    if credit_days < 0:
                        raise ValueError()
                except ValueError:
                    errors.append(
                        CellValidationIssue(
                            row_number=row_num,
                            field="credit_days",
                            message="credit_days must be a non-negative integer.",
                        )
                    )

            is_msme = _parse_bool_cell(msme_raw)
            if udyam_raw and not _UDYAM_RE.match(udyam_raw):
                errors.append(
                    CellValidationIssue(
                        row_number=row_num,
                        field="msme_udyam_no",
                        message="msme_udyam_no must match UDYAM-XX-00-0000000.",
                    )
                )
            msme_days: int | None = None
            if is_msme:
                if msme_days_raw:
                    try:
                        msme_days = int(msme_days_raw)
                        if not (1 <= msme_days <= 45):
                            raise ValueError()
                    except ValueError:
                        errors.append(
                            CellValidationIssue(
                                row_number=row_num,
                                field="msme_payment_terms_days",
                                message="msme_payment_terms_days must be between 1 and 45.",
                            )
                        )
                else:
                    msme_days = 45
            elif udyam_raw:
                is_msme = True
                msme_days = 45

            parsed_info = {
                "name": name,
                "group_name": grp.name if grp else group_name_raw,
                "code": code,
                "opening_balance": str(op_bal),
                "opening_dr_cr": dr_cr.value,
                "party_gstin": gstin_raw or None,
                "party_state_code": eff_state or None,
                "is_msme_vendor": is_msme,
            }

            if not errors and grp is not None:
                parsed_ledgers_payloads.append(
                    LedgerCreate(
                        group_id=grp.id,
                        code=code,
                        name=name,
                        opening_balance=op_bal,
                        opening_dr_cr=dr_cr,
                        party_gstin=gstin_raw or None,
                        party_state_code=eff_state or None,
                        party_phone=phone_raw or None,
                        credit_days=credit_days,
                        is_msme_vendor=is_msme,
                        msme_udyam_no=udyam_raw or None,
                        msme_payment_terms_days=msme_days,
                    )
                )

            status = "ERROR" if errors else ("WARNING" if warnings else "VALID")
            preview_rows.append(
                BulkImportRowPreview(
                    row_number=row_num,
                    status=status,
                    parsed_data=parsed_info,
                    errors=errors,
                    warnings=warnings,
                )
            )

    elif import_target == ImportTarget.ITEMS:
        existing_skus = {
            s.strip().upper()
            for s in (
                await db.execute(
                    select(InventoryItem.sku).where(InventoryItem.company_id == company.id)
                )
            )
            .scalars()
            .all()
        }
        units = list(
            (
                await db.execute(
                    select(UnitOfMeasure).where(
                        UnitOfMeasure.company_id == company.id,
                        UnitOfMeasure.is_active.is_(True),
                    )
                )
            )
            .scalars()
            .all()
        )
        units_by_uqc = {u.uqc_code.upper(): u for u in units}
        units_by_sym = {u.symbol.strip().upper(): u for u in units}
        seen_skus: set[str] = set()

        for row_num, raw_row in data_rows:
            errors = []
            warnings = []

            name = _get_cell(raw_row, effective_map, "name")
            sku = _get_cell(raw_row, effective_map, "sku").upper()
            item_type_raw = _get_cell(raw_row, effective_map, "item_type").upper()
            hsn_raw = _get_cell(raw_row, effective_map, "hsn_sac_code").upper()
            uqc_raw = _get_cell(raw_row, effective_map, "uqc_code").upper()
            gst_rate_raw = _get_cell(raw_row, effective_map, "gst_rate")
            sale_raw = _get_cell(raw_row, effective_map, "sale_price")
            purch_raw = _get_cell(raw_row, effective_map, "purchase_price")
            reorder_raw = _get_cell(raw_row, effective_map, "reorder_level")
            val_raw = _get_cell(raw_row, effective_map, "valuation_method").upper()

            if not name:
                errors.append(
                    CellValidationIssue(
                        row_number=row_num, field="name", message="Item name is required."
                    )
                )
            if not sku:
                errors.append(
                    CellValidationIssue(
                        row_number=row_num, field="sku", message="SKU is required."
                    )
                )
            elif sku in existing_skus or sku in seen_skus:
                errors.append(
                    CellValidationIssue(
                        row_number=row_num, field="sku", message=f"Duplicate SKU '{sku}'."
                    )
                )
            if sku:
                seen_skus.add(sku)

            is_service = item_type_raw == ItemType.SERVICE.value or hsn_raw.startswith("99")
            eff_type = ItemType.SERVICE.value if is_service else ItemType.GOODS.value
            if item_type_raw and item_type_raw not in (ItemType.GOODS.value, ItemType.SERVICE.value):
                errors.append(
                    CellValidationIssue(
                        row_number=row_num,
                        field="item_type",
                        message="item_type must be GOODS or SERVICE.",
                    )
                )

            eff_uqc = "NA" if is_service else uqc_raw
            if eff_uqc not in VALID_GST_UQC_CODES:
                sym_match = units_by_sym.get(eff_uqc)
                if sym_match and not is_service:
                    eff_uqc = sym_match.uqc_code.upper()
                else:
                    errors.append(
                        CellValidationIssue(
                            row_number=row_num,
                            field="uqc_code",
                            message=f"Invalid GST UQC code '{uqc_raw}'.",
                        )
                    )

            unit_obj = units_by_uqc.get(eff_uqc) if eff_uqc in VALID_GST_UQC_CODES else None
            if eff_uqc in VALID_GST_UQC_CODES and unit_obj is None:
                uqc_meta = GST_UQC_BY_CODE[eff_uqc]
                missing_items_map.setdefault(
                    eff_uqc,
                    MissingMasterPreview(
                        name=f"{uqc_meta.label} ({eff_uqc})",
                        uqc_code=eff_uqc,
                        reason=f"Unit '{eff_uqc}' missing from Units of Measure.",
                    ),
                )
                if auto_create_masters:
                    warnings.append(f"Unit '{eff_uqc}' will be auto-created.")
                else:
                    errors.append(
                        CellValidationIssue(
                            row_number=row_num,
                            field="uqc_code",
                            message=f"Unknown Unit '{eff_uqc}'. Enable Auto-Create Missing Masters or create unit first.",
                        )
                    )

            gst_rate = _parse_rate_cell(gst_rate_raw) if gst_rate_raw else Decimal("18")
            if gst_rate is None or gst_rate not in _VALID_GST_RATES:
                errors.append(
                    CellValidationIssue(
                        row_number=row_num,
                        field="gst_rate",
                        message=f"Invalid GST rate '{gst_rate_raw}'. Allowed: 0, 0.1, 0.25, 1, 1.5, 3, 5, 12, 18, 28.",
                    )
                )
                gst_rate = Decimal("18")

            sale_price = _parse_decimal_cell(sale_raw) if sale_raw else ZERO
            purch_price = _parse_decimal_cell(purch_raw) if purch_raw else ZERO
            reorder = _parse_decimal_cell(reorder_raw) if reorder_raw else ZERO
            if sale_price is None or sale_price < ZERO:
                errors.append(
                    CellValidationIssue(
                        row_number=row_num, field="sale_price", message="sale_price must be >= 0."
                    )
                )
                sale_price = ZERO
            if purch_price is None or purch_price < ZERO:
                errors.append(
                    CellValidationIssue(
                        row_number=row_num, field="purchase_price", message="purchase_price must be >= 0."
                    )
                )
                purch_price = ZERO
            if reorder is None or reorder < ZERO:
                errors.append(
                    CellValidationIssue(
                        row_number=row_num, field="reorder_level", message="reorder_level must be >= 0."
                    )
                )
                reorder = ZERO

            val_method = val_raw or ValuationMethod.FIFO.value
            if val_method not in (ValuationMethod.FIFO.value, ValuationMethod.WEIGHTED_AVG.value):
                errors.append(
                    CellValidationIssue(
                        row_number=row_num,
                        field="valuation_method",
                        message="valuation_method must be FIFO or WEIGHTED_AVG.",
                    )
                )
                val_method = ValuationMethod.FIFO.value

            parsed_info = {
                "sku": sku,
                "name": name,
                "item_type": eff_type,
                "hsn_sac_code": hsn_raw or None,
                "uqc_code": eff_uqc,
                "gst_rate": str(gst_rate),
                "sale_price": str(sale_price),
                "purchase_price": str(purch_price),
            }
            if not errors:
                parsed_items_payloads.append(
                    {
                        "sku": sku,
                        "name": name,
                        "item_type": eff_type,
                        "valuation_method": val_method,
                        "hsn_sac_code": hsn_raw or None,
                        "uqc_code": eff_uqc,
                        "gst_rate": gst_rate,
                        "sale_price": sale_price,
                        "purchase_price": purch_price,
                        "reorder_level": reorder,
                    }
                )
            status = "ERROR" if errors else ("WARNING" if warnings else "VALID")
            preview_rows.append(
                BulkImportRowPreview(
                    row_number=row_num,
                    status=status,
                    parsed_data=parsed_info,
                    errors=errors,
                    warnings=warnings,
                )
            )

    else:  # VOUCHERS
        fys = list(
            (
                await db.execute(
                    select(FiscalYear)
                    .where(FiscalYear.company_id == company.id)
                    .order_by(FiscalYear.start_date.asc())
                )
            )
            .scalars()
            .all()
        )
        is_simple = any(
            k in effective_map
            for k in (
                "debit_ledger",
                "credit_ledger",
                "debit_ledger_id",
                "credit_ledger_id",
                "amount",
            )
        ) and "voucher_group" not in effective_map

        row_contexts: list[dict[str, Any]] = []
        grouped: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()

        for row_num, raw_row in data_rows:
            errors = []
            warnings = []

            v_date_raw = _get_cell(raw_row, effective_map, "voucher_date")
            v_type_raw = _get_cell(raw_row, effective_map, "voucher_type").upper()
            ref_raw = _get_cell(raw_row, effective_map, "reference_no")
            narr_raw = _get_cell(raw_row, effective_map, "narration")

            v_date = _parse_date_cell(v_date_raw)
            if v_date is None:
                errors.append(
                    CellValidationIssue(
                        row_number=row_num,
                        field="voucher_date",
                        message=f"Invalid voucher_date '{v_date_raw}'. Expected YYYY-MM-DD or DD-MM-YYYY.",
                    )
                )
            else:
                fy = _fy_for_date_in_list(fys, v_date)
                if fy is None:
                    errors.append(
                        CellValidationIssue(
                            row_number=row_num,
                            field="voucher_date",
                            message=f"Date {v_date.isoformat()} falls outside all configured Fiscal Years.",
                        )
                    )
                elif _is_fy_locked_for_date(fy, v_date):
                    errors.append(
                        CellValidationIssue(
                            row_number=row_num,
                            field="voucher_date",
                            message=f"Fiscal year {fy.label} is locked/closed for {v_date.isoformat()}.",
                        )
                    )

            try:
                v_type = VoucherType(v_type_raw)
            except ValueError:
                errors.append(
                    CellValidationIssue(
                        row_number=row_num,
                        field="voucher_type",
                        message=f"Unsupported voucher_type '{v_type_raw}'.",
                    )
                )
                v_type = VoucherType.JOURNAL

            if is_simple:
                dr_name = _get_cell(raw_row, effective_map, "debit_ledger")
                cr_name = _get_cell(raw_row, effective_map, "credit_ledger")
                dr_id_raw = _get_cell(raw_row, effective_map, "debit_ledger_id")
                cr_id_raw = _get_cell(raw_row, effective_map, "credit_ledger_id")
                amt_raw = _get_cell(raw_row, effective_map, "amount")
                amt = _parse_decimal_cell(amt_raw)

                if dr_id_raw:
                    dr_obj = await _resolve_ledger_by_id_checked(db, company.id, dr_id_raw)
                    if dr_obj is not None:
                        dr_name = dr_obj.name
                        ledgers_by_name[dr_obj.name.strip().lower()] = dr_obj
                    else:
                        errors.append(
                            CellValidationIssue(
                                row_number=row_num,
                                field="debit_ledger_id",
                                message=f"Unknown debit_ledger_id '{dr_id_raw}'.",
                            )
                        )
                elif not dr_name:
                    errors.append(
                        CellValidationIssue(
                            row_number=row_num, field="debit_ledger", message="debit_ledger is required."
                        )
                    )

                if cr_id_raw:
                    cr_obj = await _resolve_ledger_by_id_checked(db, company.id, cr_id_raw)
                    if cr_obj is not None:
                        cr_name = cr_obj.name
                        ledgers_by_name[cr_obj.name.strip().lower()] = cr_obj
                    else:
                        errors.append(
                            CellValidationIssue(
                                row_number=row_num,
                                field="credit_ledger_id",
                                message=f"Unknown credit_ledger_id '{cr_id_raw}'.",
                            )
                        )
                elif not cr_name:
                    errors.append(
                        CellValidationIssue(
                            row_number=row_num, field="credit_ledger", message="credit_ledger is required."
                        )
                    )
                if amt is None or amt <= ZERO:
                    errors.append(
                        CellValidationIssue(
                            row_number=row_num, field="amount", message="amount must be > 0."
                        )
                    )
                    amt = ZERO

                for fld, lname, side, explicit_id in (
                    ("debit_ledger", dr_name, "DR", dr_id_raw),
                    ("credit_ledger", cr_name, "CR", cr_id_raw),
                ):
                    if explicit_id:
                        continue
                    if lname and lname.lower() not in ledgers_by_name and lname.lower() not in ledgers_by_code:
                        sugg = _infer_default_group_name(v_type.value, side)
                        missing_ledgers_map.setdefault(
                            lname.lower(),
                            MissingMasterPreview(
                                name=lname,
                                suggested_group=sugg,
                                reason=f"Referenced on row {row_num} ({fld}).",
                            ),
                        )
                        if auto_create_masters:
                            warnings.append(f"Ledger '{lname}' will be auto-created under {sugg}.")
                        else:
                            errors.append(
                                CellValidationIssue(
                                    row_number=row_num,
                                    field=fld,
                                    message=f"Unknown ledger '{lname}'.",
                                )
                            )

                parsed_info = {
                    "voucher_date": v_date.isoformat() if v_date else v_date_raw,
                    "voucher_type": v_type.value,
                    "debit_ledger": dr_name,
                    "credit_ledger": cr_name,
                    "amount": str(amt),
                    "reference_no": ref_raw or None,
                    "narration": narr_raw,
                }
                row_ctx = {
                    "row_number": row_num,
                    "parsed_data": parsed_info,
                    "errors": errors,
                    "warnings": warnings,
                    "group_key": f"__simple_{row_num}",
                    "v_date": v_date,
                    "v_type": v_type,
                    "ref_no": ref_raw or None,
                    "narration": narr_raw,
                    "lines": [
                        {"ledger_name": dr_name, "dr": amt, "cr": ZERO},
                        {"ledger_name": cr_name, "dr": ZERO, "cr": amt},
                    ],
                }
                row_contexts.append(row_ctx)
                grouped[row_ctx["group_key"]] = [row_ctx]

            else:
                grp_key = _get_cell(raw_row, effective_map, "voucher_group") or f"ROW-{row_num}"
                lname = _get_cell(raw_row, effective_map, "ledger_name")
                lid_raw = _get_cell(raw_row, effective_map, "ledger_id")
                dr_raw = _get_cell(raw_row, effective_map, "debit_amount")
                cr_raw = _get_cell(raw_row, effective_map, "credit_amount")
                dr_amt = _parse_decimal_cell(dr_raw) if dr_raw else ZERO
                cr_amt = _parse_decimal_cell(cr_raw) if cr_raw else ZERO

                if dr_amt is None or cr_amt is None:
                    errors.append(
                        CellValidationIssue(
                            row_number=row_num,
                            field="debit_amount",
                            message="Invalid numeric debit_amount or credit_amount.",
                        )
                    )
                    dr_amt = ZERO
                    cr_amt = ZERO
                elif not ((dr_amt > ZERO and cr_amt == ZERO) or (cr_amt > ZERO and dr_amt == ZERO)):
                    errors.append(
                        CellValidationIssue(
                            row_number=row_num,
                            field="debit_amount",
                            message="Each line must have strictly either debit_amount > 0 OR credit_amount > 0.",
                        )
                    )

                if lid_raw:
                    l_obj = await _resolve_ledger_by_id_checked(db, company.id, lid_raw)
                    if l_obj is not None:
                        lname = l_obj.name
                        ledgers_by_name[l_obj.name.strip().lower()] = l_obj
                    else:
                        errors.append(
                            CellValidationIssue(
                                row_number=row_num,
                                field="ledger_id",
                                message=f"Unknown ledger_id '{lid_raw}'.",
                            )
                        )
                elif not lname:
                    errors.append(
                        CellValidationIssue(
                            row_number=row_num, field="ledger_name", message="ledger_name is required."
                        )
                    )
                elif lname.lower() not in ledgers_by_name and lname.lower() not in ledgers_by_code:
                    side = "CR" if cr_amt > ZERO else "DR"
                    sugg = _infer_default_group_name(v_type.value, side)
                    missing_ledgers_map.setdefault(
                        lname.lower(),
                        MissingMasterPreview(
                            name=lname,
                            suggested_group=sugg,
                            reason=f"Referenced on row {row_num} ({grp_key}).",
                        ),
                    )
                    if auto_create_masters:
                        warnings.append(f"Ledger '{lname}' will be auto-created under {sugg}.")
                    else:
                        errors.append(
                            CellValidationIssue(
                                row_number=row_num,
                                field="ledger_name",
                                message=f"Unknown ledger '{lname}'.",
                            )
                        )

                parsed_info = {
                    "voucher_group": grp_key,
                    "voucher_date": v_date.isoformat() if v_date else v_date_raw,
                    "voucher_type": v_type.value,
                    "ledger_name": lname,
                    "debit_amount": str(dr_amt),
                    "credit_amount": str(cr_amt),
                    "reference_no": ref_raw or None,
                    "narration": narr_raw,
                }
                row_ctx = {
                    "row_number": row_num,
                    "parsed_data": parsed_info,
                    "errors": errors,
                    "warnings": warnings,
                    "group_key": grp_key,
                    "v_date": v_date,
                    "v_type": v_type,
                    "ref_no": ref_raw or None,
                    "narration": narr_raw,
                    "lines": [{"ledger_name": lname, "dr": dr_amt, "cr": cr_amt}],
                }
                row_contexts.append(row_ctx)
                grouped.setdefault(grp_key, []).append(row_ctx)

        for grp_key, members in grouped.items():
            all_lines = [ln for m in members for ln in m["lines"]]
            sum_dr = quantize_money(sum((ln["dr"] for ln in all_lines), ZERO))
            sum_cr = quantize_money(sum((ln["cr"] for ln in all_lines), ZERO))
            if len(all_lines) < 2:
                for m in members:
                    m["errors"].append(
                        CellValidationIssue(
                            row_number=m["row_number"],
                            field="voucher_group",
                            message=f"Voucher group '{grp_key}' requires at least 2 lines.",
                        )
                    )
            elif sum_dr <= ZERO or sum_dr != sum_cr:
                for m in members:
                    m["errors"].append(
                        CellValidationIssue(
                            row_number=m["row_number"],
                            field="debit_amount",
                            message=(
                                f"Unbalanced voucher group '{grp_key}': "
                                f"Dr={sum_dr:.4f} != Cr={sum_cr:.4f}."
                            ),
                        )
                    )

            group_has_errors = any(m["errors"] for m in members)
            first = members[0]
            if not group_has_errors and first["v_date"] is not None:
                v_lines_spec = [
                    {
                        "ledger_name": ln["ledger_name"],
                        "debit_amount": ln["dr"],
                        "credit_amount": ln["cr"],
                    }
                    for ln in all_lines
                ]
                parsed_vouchers_payloads.append(
                    {
                        "voucher_type": first["v_type"],
                        "voucher_date": first["v_date"],
                        "reference_no": first["ref_no"],
                        "narration": first["narration"] or "",
                        "lines": v_lines_spec,
                    }
                )

        for ctx in row_contexts:
            st = "ERROR" if ctx["errors"] else ("WARNING" if ctx["warnings"] else "VALID")
            preview_rows.append(
                BulkImportRowPreview(
                    row_number=ctx["row_number"],
                    status=st,
                    parsed_data=ctx["parsed_data"],
                    errors=ctx["errors"],
                    warnings=ctx["warnings"],
                )
            )

    valid_count = sum(1 for r in preview_rows if r.status == "VALID")
    warning_count = sum(1 for r in preview_rows if r.status == "WARNING")
    error_count = sum(1 for r in preview_rows if r.status == "ERROR")

    return {
        "company": company,
        "headers": headers,
        "suggested_column_map": suggested,
        "preview_rows": preview_rows,
        "total_rows": len(preview_rows),
        "valid_count": valid_count,
        "warning_count": warning_count,
        "error_count": error_count,
        "can_commit": (error_count == 0 and len(preview_rows) > 0),
        "missing_ledgers": list(missing_ledgers_map.values()),
        "missing_items": list(missing_items_map.values()),
        "groups_by_key": groups_by_key,
        "ledgers_by_name": ledgers_by_name,
        "ledgers_by_code": ledgers_by_code,
        "parsed_ledgers_payloads": parsed_ledgers_payloads,
        "parsed_items_payloads": parsed_items_payloads,
        "parsed_vouchers_payloads": parsed_vouchers_payloads,
    }


async def dry_run_import(
    db: AsyncSession,
    company_id: int,
    *,
    filename: str | None,
    raw_bytes: bytes,
    import_target: ImportTarget,
    column_map: dict[str, str] | None,
    auto_create_masters: bool = False,
) -> BulkImportDryRunResponse:
    plan = await _evaluate_import_plan(
        db,
        company_id,
        filename=filename,
        raw_bytes=raw_bytes,
        import_target=import_target,
        column_map=column_map,
        auto_create_masters=auto_create_masters,
    )
    return BulkImportDryRunResponse(
        import_target=import_target,
        headers=plan["headers"],
        suggested_column_map=plan["suggested_column_map"],
        total_rows=plan["total_rows"],
        valid_count=plan["valid_count"],
        warning_count=plan["warning_count"],
        error_count=plan["error_count"],
        can_commit=plan["can_commit"],
        missing_ledgers=plan["missing_ledgers"],
        missing_items=plan["missing_items"],
        rows=plan["preview_rows"],
    )


async def commit_import(
    db: AsyncSession,
    company_id: int,
    *,
    filename: str | None,
    raw_bytes: bytes,
    import_target: ImportTarget,
    column_map: dict[str, str] | None,
    auto_create_masters: bool = False,
) -> BulkImportCommitResponse:
    await begin_write_transaction(db)
    try:
        company = await _get_company(db, company_id)
        await _acquire_company_write_lock(db, company.id)

        plan = await _evaluate_import_plan(
            db,
            company.id,
            filename=filename,
            raw_bytes=raw_bytes,
            import_target=import_target,
            column_map=column_map,
            auto_create_masters=auto_create_masters,
        )

        if plan["total_rows"] == 0 or plan["error_count"] > 0:
            failing = [
                {
                    "row_number": r.row_number,
                    "errors": [e.model_dump() for e in r.errors],
                }
                for r in plan["preview_rows"]
                if r.status == "ERROR"
            ][:25]
            raise AccountingError(
                "Bulk import validation failed; zero records written.",
                status_code=422,
                error_code="BULK_IMPORT_VALIDATION_FAILED",
                details={
                    "total_rows": plan["total_rows"],
                    "error_count": plan["error_count"],
                    "failing_rows": failing,
                },
            )

        auto_ledgers_count = 0
        auto_items_count = 0
        created_ids: list[int] = []
        ledgers_by_name: dict[str, Ledger] = plan["ledgers_by_name"]
        ledgers_by_code: dict[str, Ledger] = plan["ledgers_by_code"]
        groups_by_key: dict[str, AccountGroup] = plan["groups_by_key"]

        if auto_create_masters and plan["missing_ledgers"]:
            existing_codes = {
                c.strip().upper()
                for c in (
                    await db.execute(
                        select(Ledger.code).where(Ledger.company_id == company.id)
                    )
                )
                .scalars()
                .all()
            }
            numeric_codes = [int(c) for c in existing_codes if c.isdigit()]
            next_code = (max(numeric_codes) + 1) if numeric_codes else 6501

            for missing in plan["missing_ledgers"]:
                while str(next_code) in existing_codes:
                    next_code += 1
                code_str = str(next_code)
                existing_codes.add(code_str)

                grp = groups_by_key.get((missing.suggested_group or "indirect expenses").lower())
                if grp is None:
                    grp = next(iter(groups_by_key.values()))
                dr_cr = (
                    DrCr.DR
                    if grp.nature in (AccountNature.ASSET.value, AccountNature.EXPENSE.value)
                    else DrCr.CR
                )
                created_ldg = await ledger_service.create_ledger(
                    db,
                    LedgerCreate(
                        group_id=grp.id,
                        code=code_str,
                        name=missing.name,
                        opening_balance=ZERO,
                        opening_dr_cr=dr_cr,
                    ),
                    company_id=company.id,
                    commit=False,
                )
                reloaded_ldg = await db.get(Ledger, created_ldg.id)
                assert reloaded_ldg is not None
                ledgers_by_name[reloaded_ldg.name.strip().lower()] = reloaded_ldg
                ledgers_by_code[reloaded_ldg.code.strip().lower()] = reloaded_ldg
                auto_ledgers_count += 1

        if import_target == ImportTarget.LEDGERS:
            for l_payload in plan["parsed_ledgers_payloads"]:
                grp_obj = await db.get(AccountGroup, l_payload.group_id)
                _assert_same_company(grp_obj, company.id, "account group")
                created_ldg = await ledger_service.create_ledger(
                    db, l_payload, company_id=company.id, commit=False
                )
                created_ids.append(created_ldg.id)

        elif import_target == ImportTarget.ITEMS:
            units = list(
                (
                    await db.execute(
                        select(UnitOfMeasure).where(
                            UnitOfMeasure.company_id == company.id,
                            UnitOfMeasure.is_active.is_(True),
                        )
                    )
                )
                .scalars()
                .all()
            )
            units_by_uqc = {u.uqc_code.upper(): u for u in units}
            if auto_create_masters:
                for m_item in plan["missing_items"]:
                    if not m_item.uqc_code or m_item.uqc_code in units_by_uqc:
                        continue
                    meta = GST_UQC_BY_CODE[m_item.uqc_code]
                    new_u = UnitOfMeasure(
                        company_id=company.id,
                        symbol=meta.code,
                        formal_name=meta.label,
                        uqc_code=meta.code,
                        decimal_places=meta.default_decimals,
                        conversion_factor=Decimal("1.0000"),
                        is_active=True,
                    )
                    db.add(new_u)
                    await db.flush()
                    units_by_uqc[meta.code] = new_u
                    auto_items_count += 1

            slabs = list(
                (
                    await db.execute(
                        select(GstTaxSlab).where(GstTaxSlab.company_id == company.id)
                    )
                )
                .scalars()
                .all()
            )
            slab_by_rate = {quantize_money(s.igst_rate): s for s in slabs}
            hsns = list(
                (
                    await db.execute(
                        select(HsnSacCode).where(HsnSacCode.company_id == company.id)
                    )
                )
                .scalars()
                .all()
            )
            hsn_by_code = {h.code.strip().upper(): h for h in hsns}

            sales_ldg = ledgers_by_code.get("4010") or next(
                (l for l in ledgers_by_name.values() if l.group.nature == AccountNature.INCOME.value),
                None,
            )
            purch_ldg = ledgers_by_code.get("5010") or next(
                (l for l in ledgers_by_name.values() if l.group.nature == AccountNature.EXPENSE.value),
                None,
            )
            cogs_ldg = ledgers_by_code.get("5110") or purch_ldg
            inv_ldg = ledgers_by_code.get("1210")

            for item_in in plan["parsed_items_payloads"]:
                u_obj = units_by_uqc.get(item_in["uqc_code"])
                assert u_obj is not None
                _assert_same_company(u_obj, company.id, "unit of measure")
                rate_q = quantize_money(item_in["gst_rate"])
                slab = slab_by_rate.get(rate_q)
                _assert_same_company(slab, company.id, "tax slab")
                hsn_id: int | None = None
                if item_in["hsn_sac_code"]:
                    h_code = item_in["hsn_sac_code"]
                    h_obj = hsn_by_code.get(h_code)
                    if h_obj is None:
                        h_obj = HsnSacCode(
                            company_id=company.id,
                            code=h_code,
                            code_type=(
                                HsnSacType.SAC.value
                                if h_code.startswith("99") or item_in["item_type"] == ItemType.SERVICE.value
                                else HsnSacType.HSN.value
                            ),
                            description=item_in["name"][:255],
                            tax_slab_id=slab.id if slab else None,
                        )
                        db.add(h_obj)
                        await db.flush()
                        hsn_by_code[h_code] = h_obj
                    hsn_id = h_obj.id

                new_item = InventoryItem(
                    company_id=company.id,
                    sku=item_in["sku"],
                    name=item_in["name"],
                    item_type=item_in["item_type"],
                    valuation_method=item_in["valuation_method"],
                    unit_id=u_obj.id,
                    hsn_sac_id=hsn_id,
                    default_tax_slab_id=slab.id if slab else None,
                    sales_ledger_id=sales_ldg.id if sales_ldg else None,
                    purchase_ledger_id=purch_ldg.id if purch_ldg else None,
                    cogs_ledger_id=cogs_ldg.id if cogs_ldg else None,
                    inventory_ledger_id=(
                        inv_ldg.id
                        if inv_ldg and item_in["item_type"] == ItemType.GOODS.value
                        else None
                    ),
                    standard_selling_price=item_in["sale_price"],
                    standard_purchase_cost=item_in["purchase_price"],
                    reorder_level=item_in["reorder_level"],
                    is_active=True,
                )
                db.add(new_item)
                await db.flush()
                created_ids.append(new_item.id)

        else:  # VOUCHERS
            for v_in in plan["parsed_vouchers_payloads"]:
                v_lines: list[VoucherLineCreate] = []
                for ln in v_in["lines"]:
                    key = ln["ledger_name"].strip().lower()
                    ldg = ledgers_by_name.get(key) or ledgers_by_code.get(key)
                    assert ldg is not None
                    _assert_same_company(ldg, company.id, "ledger")
                    v_lines.append(
                        VoucherLineCreate(
                            ledger_id=ldg.id,
                            debit_amount=ln["debit_amount"],
                            credit_amount=ln["credit_amount"],
                        )
                    )
                created_v = await ledger_service.create_voucher(
                    db,
                    VoucherCreate(
                        voucher_type=v_in["voucher_type"],
                        voucher_date=v_in["voucher_date"],
                        reference_no=v_in["reference_no"],
                        narration=v_in["narration"],
                        status=VoucherStatus.POSTED,
                        lines=v_lines,
                    ),
                    company_id=company.id,
                    commit=False,
                    audit_reason=f"Bulk import ({filename or 'upload'})",
                )
                created_ids.append(created_v.id)

        audit_entry = await record_audit_event(
            db,
            company_id=company.id,
            entity_type=AuditEntityType.BULK_IMPORT.value,
            entity_id=0,
            entity_ref=f"{import_target.value}:{filename or 'upload'}"[:64],
            action_type=AuditActionType.CREATE.value,
            before_snapshot=None,
            after_snapshot={
                "import_target": import_target.value,
                "filename": filename or "upload",
                "created_count": len(created_ids),
                "auto_created_ledgers_count": auto_ledgers_count,
                "auto_created_items_count": auto_items_count,
                "created_ids": created_ids,
            },
            edit_reason=f"Atomic bulk import of {len(created_ids)} {import_target.value.lower()}",
        )
        await db.flush()
        audit_log_id = audit_entry.id
        await db.commit()

        return BulkImportCommitResponse(
            import_target=import_target,
            created_count=len(created_ids),
            auto_created_ledgers_count=auto_ledgers_count,
            auto_created_items_count=auto_items_count,
            created_ids=created_ids,
            audit_log_id=audit_log_id,
        )
    except AccountingError:
        await db.rollback()
        raise
    except IntegrityError as exc:
        await db.rollback()
        raise DuplicateResourceError(
            f"Bulk import aborted due to duplicate key conflict: {exc.orig}"
        ) from exc
    except Exception:
        await db.rollback()
        raise
