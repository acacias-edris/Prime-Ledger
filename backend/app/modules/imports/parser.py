from __future__ import annotations

import csv
from datetime import date, datetime
from decimal import Decimal
import io
import re
from typing import Any

from fastapi import UploadFile
import openpyxl

from app.models.imports import ImportTarget
from app.modules.ledger.exceptions import AccountingError

MAX_IMPORT_BYTES = 5 * 1024 * 1024  # 5 MB strict streaming limit
MAX_IMPORT_ROWS = 2500  # Strict row cap preventing XML zip-bomb / memory exhaustion
_HEADER_NORM_RE = re.compile(r"[^a-z0-9]+")

_LEDGER_ALIASES: dict[str, tuple[str, ...]] = {
    "name": ("name", "ledger_name", "ledger", "account_name", "party_name", "particulars"),
    "group_name": ("group_name", "group", "account_group", "parent_group", "under", "under_group"),
    "group_id": ("group_id", "account_group_id"),
    "code": ("code", "ledger_code", "account_code"),
    "opening_balance": ("opening_balance", "opening", "open_bal", "op_balance"),
    "opening_dr_cr": ("opening_dr_cr", "dr_cr", "opening_side", "side"),
    "party_gstin": ("party_gstin", "gstin", "gst_no", "gstin_uin"),
    "party_state_code": ("party_state_code", "state_code", "state", "pos"),
    "party_phone": ("party_phone", "phone", "mobile", "whatsapp", "whatsapp_no", "contact_no"),
    "credit_days": ("credit_days", "payment_terms", "terms_days"),
    "is_msme_vendor": ("is_msme_vendor", "is_msme", "msme", "msme_vendor"),
    "msme_udyam_no": ("msme_udyam_no", "udyam_no", "udyam", "udyam_registration"),
    "msme_payment_terms_days": ("msme_payment_terms_days", "msme_days", "msme_terms_days"),
}

_ITEM_ALIASES: dict[str, tuple[str, ...]] = {
    "name": ("name", "item_name", "product_name", "description", "stock_item"),
    "sku": ("sku", "item_code", "code", "part_no"),
    "item_type": ("item_type", "type", "goods_or_service"),
    "hsn_sac_code": ("hsn_sac_code", "hsn", "sac", "hsn_code", "sac_code", "hsn_sac"),
    "uqc_code": ("uqc_code", "uqc", "unit", "uom"),
    "gst_rate": ("gst_rate", "tax_rate", "gst_pct", "rate_pct"),
    "sale_price": ("sale_price", "selling_price", "standard_selling_price", "rate"),
    "purchase_price": ("purchase_price", "cost", "standard_purchase_cost", "purchase_cost"),
    "reorder_level": ("reorder_level", "reorder_qty", "min_stock"),
    "valuation_method": ("valuation_method", "costing_method", "valuation"),
}

_VOUCHER_GROUPED_ALIASES: dict[str, tuple[str, ...]] = {
    "voucher_group": ("voucher_group", "group_id", "vch_group", "vch_ref", "entry_no"),
    "voucher_date": ("voucher_date", "date", "vch_date", "txn_date"),
    "voucher_type": ("voucher_type", "type", "vch_type"),
    "ledger_name": ("ledger_name", "ledger", "account", "account_name", "particulars"),
    "ledger_id": ("ledger_id", "account_id"),
    "debit_amount": ("debit_amount", "debit", "dr", "dr_amount"),
    "credit_amount": ("credit_amount", "credit", "cr", "cr_amount"),
    "reference_no": ("reference_no", "ref_no", "ref", "invoice_no", "bill_no"),
    "narration": ("narration", "memo", "remarks", "description"),
}

_VOUCHER_SIMPLE_ALIASES: dict[str, tuple[str, ...]] = {
    "voucher_date": ("voucher_date", "date", "vch_date", "txn_date"),
    "voucher_type": ("voucher_type", "type", "vch_type"),
    "debit_ledger": ("debit_ledger", "dr_ledger", "from_debit", "debit_account"),
    "debit_ledger_id": ("debit_ledger_id", "dr_ledger_id"),
    "credit_ledger": ("credit_ledger", "cr_ledger", "to_credit", "credit_account"),
    "credit_ledger_id": ("credit_ledger_id", "cr_ledger_id"),
    "amount": ("amount", "value", "txn_amount"),
    "reference_no": ("reference_no", "ref_no", "ref", "invoice_no", "bill_no"),
    "narration": ("narration", "memo", "remarks", "description"),
}


def _norm_header(header: str) -> str:
    return _HEADER_NORM_RE.sub("_", header.strip().lower()).strip("_")


async def read_upload_bounded(
    upload: UploadFile, max_bytes: int = MAX_IMPORT_BYTES
) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(64 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise AccountingError(
                f"Import file exceeds maximum allowed size of {max_bytes // (1024 * 1024)} MB.",
                status_code=413,
                error_code="PAYLOAD_TOO_LARGE",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _cell_to_clean_str(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, datetime):
        return val.date().isoformat()
    if isinstance(val, date):
        return val.isoformat()
    if isinstance(val, bool):
        return "TRUE" if val else "FALSE"
    if isinstance(val, Decimal):
        return format(val, "f")
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        # Convert openpyxl numeric values via str->Decimal to avoid noisy float artifacts
        d = Decimal(str(val))
        return format(d, "f")
    return str(val).strip()


def parse_tabular_import_bytes(
    filename: str | None, raw_bytes: bytes
) -> tuple[list[str], list[tuple[int, dict[str, str]]]]:
    """
    Parses .csv or .xlsx into (headers, [(excel_row_number, {header: value_str}), ...]).
    Rejects legacy binary .xls/.xlsm and unknown types with HTTP 415.
    """
    if len(raw_bytes) > MAX_IMPORT_BYTES:
        raise AccountingError(
            "Import file exceeds maximum 5 MB limit.",
            status_code=413,
            error_code="PAYLOAD_TOO_LARGE",
        )

    fname = (filename or "upload.csv").strip().lower()
    if fname.endswith(".xls") or fname.endswith(".xlsm"):
        raise AccountingError(
            "Legacy .xls and macro-enabled .xlsm files are not supported. Save the workbook as clean .xlsx or .csv.",
            status_code=415,
            error_code="UNSUPPORTED_MEDIA_TYPE",
        )

    if fname.endswith(".xlsx"):
        try:
            wb = openpyxl.load_workbook(
                io.BytesIO(raw_bytes), read_only=True, data_only=True
            )
        except Exception as exc:
            raise AccountingError(
                f"Unable to open .xlsx workbook: {exc}",
                status_code=422,
                error_code="INVALID_XLSX_FILE",
            ) from exc
        try:
            ws = wb.worksheets[0]
            raw_rows: list[list[str]] = []
            for row in ws.iter_rows(values_only=True):
                cleaned_row = [_cell_to_clean_str(c) for c in row]
                if any(c != "" for c in cleaned_row):
                    raw_rows.append(cleaned_row)
                    if len(raw_rows) > MAX_IMPORT_ROWS + 1:
                        raise AccountingError(
                            f"Import file exceeds the maximum {MAX_IMPORT_ROWS} row limit.",
                            status_code=422,
                            error_code="IMPORT_ROW_LIMIT_EXCEEDED",
                        )
        finally:
            wb.close()
    elif fname.endswith(".csv"):
        decoded: str | None = None
        for enc in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                decoded = raw_bytes.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if decoded is None:
            raise AccountingError(
                "Unable to decode CSV text as UTF-8 or CP1252.",
                status_code=422,
                error_code="INVALID_CSV_ENCODING",
            )
        reader = csv.reader(io.StringIO(decoded))
        raw_rows = []
        for row in reader:
            cleaned_row = [c.strip() for c in row]
            if any(c != "" for c in cleaned_row):
                raw_rows.append(cleaned_row)
                if len(raw_rows) > MAX_IMPORT_ROWS + 1:
                    raise AccountingError(
                        f"Import file exceeds the maximum {MAX_IMPORT_ROWS} row limit.",
                        status_code=422,
                        error_code="IMPORT_ROW_LIMIT_EXCEEDED",
                    )
    else:
        raise AccountingError(
            "Unsupported file extension. Upload a .csv or .xlsx file.",
            status_code=415,
            error_code="UNSUPPORTED_MEDIA_TYPE",
        )

    if not raw_rows:
        return [], []

    headers = [h.strip() for h in raw_rows[0] if h.strip()]
    if not headers:
        return [], []

    header_positions = [idx for idx, h in enumerate(raw_rows[0]) if h.strip()]
    data_rows: list[tuple[int, dict[str, str]]] = []
    for offset, row in enumerate(raw_rows[1:], start=2):
        rec: dict[str, str] = {}
        non_empty = False
        for hdr, pos in zip(headers, header_positions):
            val = row[pos].strip() if pos < len(row) else ""
            if val:
                non_empty = True
            rec[hdr] = val
        if non_empty:
            data_rows.append((offset, rec))

    return headers, data_rows


def _match_aliases(
    headers: list[str], alias_table: dict[str, tuple[str, ...]]
) -> dict[str, str]:
    norm_to_header = {_norm_header(h): h for h in headers}
    mapping: dict[str, str] = {}
    for canonical, aliases in alias_table.items():
        for alias in aliases:
            if alias in norm_to_header:
                mapping[canonical] = norm_to_header[alias]
                break
    return mapping


def suggest_column_map(headers: list[str], import_target: ImportTarget) -> dict[str, str]:
    if import_target == ImportTarget.LEDGERS:
        return _match_aliases(headers, _LEDGER_ALIASES)
    if import_target == ImportTarget.ITEMS:
        return _match_aliases(headers, _ITEM_ALIASES)

    norm_headers = {_norm_header(h) for h in headers}
    has_simple = bool(
        {"debit_ledger", "dr_ledger", "credit_ledger", "cr_ledger"} & norm_headers
    )
    has_grouped = bool(
        {"voucher_group", "group_id", "ledger_name", "debit_amount", "credit_amount"}
        & norm_headers
    )
    if has_simple and not has_grouped:
        return _match_aliases(headers, _VOUCHER_SIMPLE_ALIASES)
    if has_grouped:
        return _match_aliases(headers, _VOUCHER_GROUPED_ALIASES)
    simple_map = _match_aliases(headers, _VOUCHER_SIMPLE_ALIASES)
    if "debit_ledger" in simple_map or "credit_ledger" in simple_map:
        return simple_map
    return _match_aliases(headers, _VOUCHER_GROUPED_ALIASES)
