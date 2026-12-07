from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
import io
import re
from typing import Any, Literal

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.core.money import ZERO, quantize_money
from app.modules.banking.parser import sanitize_csv_cell

INDIAN_MONEY_FORMAT = "#,##,##0.00"
QTY_FORMAT = "#,##0.000"
PERCENT_FORMAT = "0.00%"
DATE_FORMAT = "DD-MMM-YYYY"

_FORBIDDEN_SHEET_CHARS_RE = re.compile(r"[\[\]:\*\?/\\]+")
_MULTI_SPACE_RE = re.compile(r"\s+")
_PAISE_QUANT = Decimal("0.01")


@dataclass(frozen=True)
class ColumnSpec:
    key: str
    header: str
    col_type: Literal["text", "money", "qty", "date", "int", "percent"]
    width_hint: int | None = None
    sum_in_footer: bool = False


@dataclass(frozen=True)
class SheetSpec:
    title: str
    report_title: str
    company_name: str
    company_gstin: str | None
    fy_label: str
    period_label: str
    columns: list[ColumnSpec]
    rows: list[dict[str, Any]]
    footer_label: str = "Grand Total"
    use_sum_formulas: bool = True
    explicit_totals: dict[str, Decimal] | None = None
    freeze_col: str = "B"
    row_hyperlinks: dict[int, tuple[str, str]] | None = None
    back_link_sheet: str | None = None


def escape_excel_sheet_ref(sheet_name: str) -> str:
    return sheet_name.replace("'", "''")


def sanitize_sheet_name(raw: str, used: set[str]) -> str:
    """
    Sanitizes an Excel worksheet name:
    - Strips forbidden []:*?/\\ characters
    - Collapses repeated whitespace and strips leading/trailing apostrophes
    - Guarantees length <= 31 chars and case-insensitive uniqueness via _2, _3...
    """
    cleaned = _FORBIDDEN_SHEET_CHARS_RE.sub(" ", raw or "")
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip(" '")
    if not cleaned:
        cleaned = "Sheet"
    base = cleaned[:31].rstrip(" '")
    if not base:
        base = "Sheet"

    candidate = base
    idx = 2
    while candidate.lower() in used:
        suffix = f"_{idx}"
        trimmed = base[: 31 - len(suffix)].rstrip(" '")
        if not trimmed:
            trimmed = "Sheet"[: 31 - len(suffix)]
        candidate = f"{trimmed}{suffix}"
        idx += 1

    used.add(candidate.lower())
    return candidate


def _coerce_decimal(val: Any) -> Decimal:
    if val is None or val == "":
        return ZERO
    if isinstance(val, Decimal):
        return quantize_money(val)
    if isinstance(val, float):
        return quantize_money(Decimal(str(val)))
    return quantize_money(val)


def _coerce_date(val: Any) -> date | None:
    if val is None or val == "":
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    if isinstance(val, str):
        s = val.strip()[:10]
        try:
            return date.fromisoformat(s)
        except ValueError:
            return None
    return None


def _is_numeric_col(col_type: str) -> bool:
    return col_type in ("money", "qty", "int", "percent")


def build_xlsx_workbook(sheets: list[SheetSpec]) -> bytes:
    """
    Builds a LedgerPrime Swiss-Precision multi-sheet .xlsx workbook using openpyxl.
    All monetary/qty cells are stored as true numeric cells with Excel formats and
    live =SUM() footer formulas; all text cells are formula-injection neutralized.
    """
    wb = Workbook()
    # Remove default sheet after creating first real sheet or rename it
    default_ws = wb.active

    used_names: set[str] = set()
    allocated_titles: list[str] = []
    for sheet in sheets:
        allocated_titles.append(sanitize_sheet_name(sheet.title, used_names))

    # Styles matching DESIGN_SYSTEM.md palette
    font_company = Font(name="Calibri", size=13, bold=True, color="0F172A")
    font_meta = Font(name="Calibri", size=9.5, bold=False, color="475569")
    font_report = Font(name="Calibri", size=11, bold=True, color="0F4C81")
    font_link = Font(name="Calibri", size=10, bold=False, color="0F4C81", underline="single")
    font_header = Font(name="Calibri", size=10, bold=True, color="0F172A")
    font_body = Font(name="Calibri", size=10, bold=False, color="0F172A")
    font_footer = Font(name="Calibri", size=10, bold=True, color="0F172A")

    fill_header = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")
    fill_footer = PatternFill(start_color="F6F8FA", end_color="F6F8FA", fill_type="solid")

    border_header = Border(bottom=Side(style="thin", color="94A3B8"))
    border_body = Border(bottom=Side(style="thin", color="E2E8F0"))
    border_footer = Border(
        top=Side(style="thin", color="94A3B8"),
        bottom=Side(style="double", color="0F172A"),
    )

    align_left = Alignment(horizontal="left", vertical="center")
    align_right = Alignment(horizontal="right", vertical="center")
    align_header_left = Alignment(horizontal="left", vertical="center", wrap_text=True)
    align_header_right = Alignment(horizontal="right", vertical="center", wrap_text=True)

    for sheet_idx, (sheet, safe_title) in enumerate(zip(sheets, allocated_titles)):
        if sheet_idx == 0 and default_ws is not None:
            ws = default_ws
            ws.title = safe_title
        else:
            ws = wb.create_sheet(title=safe_title)

        num_cols = max(1, len(sheet.columns))
        last_col = get_column_letter(num_cols)

        # Row 1: Company Name
        ws.merge_cells(f"A1:{last_col}1")
        c1 = ws["A1"]
        c1.value = sanitize_csv_cell(sheet.company_name, is_numeric=False)
        c1.font = font_company
        c1.alignment = align_left
        ws.row_dimensions[1].height = 22

        # Row 2: GSTIN | FY | Period
        gstin_text = sheet.company_gstin.strip().upper() if sheet.company_gstin else "Unregistered"
        meta_line = f"GSTIN: {gstin_text}  |  {sheet.fy_label}  |  Period: {sheet.period_label}"
        ws.merge_cells(f"A2:{last_col}2")
        c2 = ws["A2"]
        c2.value = sanitize_csv_cell(meta_line, is_numeric=False)
        c2.font = font_meta
        c2.alignment = align_left
        ws.row_dimensions[2].height = 16

        # Row 3: Report Title (+ optional Back to Index hyperlink)
        if sheet.back_link_sheet and num_cols >= 2:
            prev_col = get_column_letter(num_cols - 1)
            ws.merge_cells(f"A3:{prev_col}3")
            c3 = ws["A3"]
            c3.value = sanitize_csv_cell(sheet.report_title, is_numeric=False)
            c3.font = font_report
            c3.alignment = align_left

            back_cell = ws[f"{last_col}3"]
            back_cell.value = "← Back to Index"
            back_cell.font = font_link
            back_cell.alignment = align_right
            escaped_back = escape_excel_sheet_ref(sheet.back_link_sheet)
            back_cell.hyperlink = f"#'{escaped_back}'!A1"
        else:
            ws.merge_cells(f"A3:{last_col}3")
            c3 = ws["A3"]
            c3.value = sanitize_csv_cell(sheet.report_title, is_numeric=False)
            c3.font = font_report
            c3.alignment = align_left
        ws.row_dimensions[3].height = 18

        # Row 4: Spacer
        ws.row_dimensions[4].height = 6

        # Track column max rendered lengths for auto-fit
        max_lens: list[int] = [
            max(len(col.header), col.width_hint or 0) for col in sheet.columns
        ]

        # Row 5: Column Headers
        ws.row_dimensions[5].height = 24
        col_key_to_idx: dict[str, int] = {}
        for col_idx, col in enumerate(sheet.columns, start=1):
            col_key_to_idx[col.key] = col_idx
            cell = ws.cell(row=5, column=col_idx)
            cell.value = sanitize_csv_cell(col.header, is_numeric=False)
            cell.font = font_header
            cell.fill = fill_header
            cell.border = border_header
            cell.alignment = (
                align_header_right if _is_numeric_col(col.col_type) else align_header_left
            )

        # Freeze panes
        freeze_col = sheet.freeze_col or "B"
        ws.freeze_panes = f"{freeze_col}6"

        # Data rows (6 .. 5 + len(rows))
        for r_idx, row_dict in enumerate(sheet.rows):
            excel_row = 6 + r_idx
            ws.row_dimensions[excel_row].height = 19
            row_hl = sheet.row_hyperlinks.get(r_idx) if sheet.row_hyperlinks else None

            for c_idx, col in enumerate(sheet.columns, start=1):
                cell = ws.cell(row=excel_row, column=c_idx)
                raw_val = row_dict.get(col.key)
                cell.font = font_body
                cell.border = border_body
                is_num = _is_numeric_col(col.col_type)
                cell.alignment = align_right if is_num else align_left

                rendered_len = 0
                if col.col_type == "money":
                    if raw_val is not None and raw_val != "":
                        dec_val = _coerce_decimal(raw_val)
                        cell.value = float(dec_val)
                        cell.number_format = INDIAN_MONEY_FORMAT
                        rendered_len = len(f"{dec_val:,.2f}")
                elif col.col_type == "qty":
                    if raw_val is not None and raw_val != "":
                        dec_val = _coerce_decimal(raw_val)
                        cell.value = float(dec_val)
                        cell.number_format = QTY_FORMAT
                        rendered_len = len(f"{dec_val:,.3f}")
                elif col.col_type == "int":
                    if raw_val is not None and raw_val != "":
                        int_val = int(raw_val)
                        cell.value = int_val
                        cell.number_format = "#,##0"
                        rendered_len = len(f"{int_val:,}")
                elif col.col_type == "percent":
                    if raw_val is not None and raw_val != "":
                        dec_val = _coerce_decimal(raw_val)
                        cell.value = float(dec_val)
                        cell.number_format = PERCENT_FORMAT
                        rendered_len = 8
                elif col.col_type == "date":
                    dt_val = _coerce_date(raw_val)
                    if dt_val is not None:
                        cell.value = dt_val
                        cell.number_format = DATE_FORMAT
                        rendered_len = 12
                    elif raw_val is not None and raw_val != "":
                        txt = sanitize_csv_cell(raw_val, is_numeric=False)
                        cell.value = txt
                        rendered_len = len(txt)
                else:
                    txt = sanitize_csv_cell(raw_val, is_numeric=False)
                    cell.value = txt
                    rendered_len = len(txt)

                if row_hl is not None and row_hl[0] == col.key:
                    cell.hyperlink = row_hl[1]
                    cell.font = font_link

                if rendered_len > max_lens[c_idx - 1]:
                    max_lens[c_idx - 1] = rendered_len

        # Footer Row
        has_footer = bool(sheet.footer_label) or any(c.sum_in_footer for c in sheet.columns)
        if has_footer:
            footer_row = 6 + len(sheet.rows)
            ws.row_dimensions[footer_row].height = 21
            last_data_row = 5 + len(sheet.rows)
            for c_idx, col in enumerate(sheet.columns, start=1):
                cell = ws.cell(row=footer_row, column=c_idx)
                cell.font = font_footer
                cell.fill = fill_footer
                cell.border = border_footer
                is_num = _is_numeric_col(col.col_type)
                cell.alignment = align_right if is_num else align_left

                if c_idx == 1 and not col.sum_in_footer:
                    cell.value = sanitize_csv_cell(sheet.footer_label, is_numeric=False)
                    if len(sheet.footer_label) > max_lens[0]:
                        max_lens[0] = len(sheet.footer_label)
                elif col.sum_in_footer:
                    col_letter = get_column_letter(c_idx)
                    if sheet.use_sum_formulas and len(sheet.rows) > 0:
                        cell.value = f"=SUM({col_letter}6:{col_letter}{last_data_row})"
                    elif (
                        not sheet.use_sum_formulas
                        and sheet.explicit_totals is not None
                        and col.key in sheet.explicit_totals
                    ):
                        tot_dec = _coerce_decimal(sheet.explicit_totals[col.key])
                        cell.value = float(tot_dec)
                    else:
                        cell.value = 0 if col.col_type == "int" else 0.0

                    if col.col_type == "money":
                        cell.number_format = INDIAN_MONEY_FORMAT
                    elif col.col_type == "qty":
                        cell.number_format = QTY_FORMAT
                    elif col.col_type == "int":
                        cell.number_format = "#,##0"
                    elif col.col_type == "percent":
                        cell.number_format = PERCENT_FORMAT

        # Auto-fit column widths clamped strictly between 10 and 48
        for c_idx, width_val in enumerate(max_lens, start=1):
            col_letter = get_column_letter(c_idx)
            clamped = max(10, min(48, width_val + 3))
            ws.column_dimensions[col_letter].width = clamped

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_csv_bytes(sheet: SheetSpec) -> bytes:
    """
    Companion UTF-8 BOM CSV builder using the exact same ColumnSpec metadata.
    Numeric cells emit plain unformatted exact Decimal strings with raw '-' sign;
    text cells pass through sanitize_csv_cell against spreadsheet formula injection.
    """
    sio = io.StringIO()
    writer = csv.writer(sio)
    writer.writerow([sanitize_csv_cell(col.header, is_numeric=False) for col in sheet.columns])

    for row_dict in sheet.rows:
        out_row: list[str] = []
        for col in sheet.columns:
            raw_val = row_dict.get(col.key)
            if raw_val is None or raw_val == "":
                out_row.append("")
                continue
            if col.col_type == "money":
                dec = _coerce_decimal(raw_val).quantize(_PAISE_QUANT, rounding=ROUND_HALF_UP)
                out_row.append(f"{dec:.2f}")
            elif col.col_type == "qty":
                dec = _coerce_decimal(raw_val).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
                out_row.append(f"{dec:.3f}")
            elif col.col_type == "int":
                out_row.append(str(int(raw_val)))
            elif col.col_type == "percent":
                dec = _coerce_decimal(raw_val) * Decimal("100")
                out_row.append(f"{dec.quantize(_PAISE_QUANT, rounding=ROUND_HALF_UP):.2f}")
            elif col.col_type == "date":
                dt_val = _coerce_date(raw_val)
                out_row.append(dt_val.isoformat() if dt_val else sanitize_csv_cell(raw_val, is_numeric=False))
            else:
                out_row.append(sanitize_csv_cell(raw_val, is_numeric=False))
        writer.writerow(out_row)

    return ("\ufeff" + sio.getvalue()).encode("utf-8")
