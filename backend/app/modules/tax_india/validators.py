from __future__ import annotations

import calendar
import re
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from app.modules.ledger.exceptions import AccountingError

PAISE_QUANT = Decimal("0.01")
MOD36_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"

VALID_STATE_CODES: frozenset[str] = frozenset(
    {f"{i:02d}" for i in range(1, 39)} | {"97", "96"}
)
_GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
_PAN_RE = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
_PERIOD_RE = re.compile(r"^(0[1-9]|1[0-2])(201[7-9]|20[2-9][0-9])$")
_IRN_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_ALNUM_RE = re.compile(r"[^A-Z0-9]+")
_SEP_ZERO_RE = re.compile(r"(^|[-/\s])0+(?=[0-9A-Z])")


def compute_gstin_check_char(prefix14: str) -> str:
    """Computes the 15th weighted Mod-36 GSTIN check character per GSTN spec."""
    normalized = (prefix14 or "").strip().upper()
    if len(normalized) != 14:
        raise AccountingError(
            "GSTIN prefix must be exactly 14 characters.",
            status_code=422,
            error_code="INVALID_GSTIN_PREFIX",
        )
    total = 0
    for idx, ch in enumerate(normalized):
        if ch not in MOD36_ALPHABET:
            raise AccountingError(
                f"Invalid GSTIN character '{ch}'.",
                status_code=422,
                error_code="INVALID_GSTIN_CHAR",
            )
        val = MOD36_ALPHABET.index(ch)
        factor = 1 if idx % 2 == 0 else 2
        quotient, rem = divmod(val * factor, 36)
        total += quotient + rem
    check = (36 - (total % 36)) % 36
    return MOD36_ALPHABET[check]


def validate_gstin(gstin: str | None) -> bool:
    """Validates Indian 15-char GSTIN regex, state code, and Mod-36 check character."""
    if not gstin:
        return False
    norm = gstin.strip().upper()
    if not _GSTIN_RE.match(norm):
        return False
    state_code = norm[:2]
    if state_code not in (VALID_STATE_CODES - {"96"}):
        return False
    return norm[14] == compute_gstin_check_char(norm[:14])


def validate_pan(pan: str | None) -> bool:
    """Validates 10-character Indian PAN format."""
    if not pan:
        return False
    return bool(_PAN_RE.match(pan.strip().upper()))


def validate_irn(irn: str | None) -> bool:
    """Validates 64-char hex NIC Invoice Reference Number."""
    if not irn:
        return False
    return bool(_IRN_RE.match(irn.strip()))


def parse_return_period(period: str) -> tuple[date, date]:
    """Parses GSTN MMYYYY period string (e.g. '112026') into month start/end dates."""
    cleaned = (period or "").strip()
    if not _PERIOD_RE.match(cleaned):
        raise AccountingError(
            f"Invalid return period '{period}'. Expected MMYYYY between 012017 and 122099.",
            status_code=422,
            error_code="INVALID_RETURN_PERIOD",
        )
    month = int(cleaned[:2])
    year = int(cleaned[2:])
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, 1), date(year, month, last_day)


def q2(val: Decimal) -> Decimal:
    """Rounds exact Decimal to 2 decimal places using ROUND_HALF_UP for statutory JSON exports."""
    if isinstance(val, float):
        raise TypeError("Python float is forbidden in statutory tax math.")
    return val.quantize(PAISE_QUANT, rounding=ROUND_HALF_UP)


def to_gstn_2dp(val: Decimal) -> float:
    """
    Leaf-only serializer converting exact Decimal to a 2dp JSON number strictly at the
    GSTN/NIC JSON export boundary. Never call this during intermediate accounting math.
    """
    return float(q2(val))


def normalize_invoice_no_exact(raw: str | None) -> str:
    """Returns trimmed uppercase invoice number string for primary exact match."""
    return " ".join((raw or "").strip().upper().split())


def normalize_invoice_no(raw: str | None) -> str:
    """
    Normalizes invoice number for secondary fuzzy matching: uppercase, trimmed,
    collapses leading zeros after separators, and strips non-alphanumeric separators.
    """
    exact = normalize_invoice_no_exact(raw)
    if not exact:
        return ""
    collapsed = _SEP_ZERO_RE.sub(r"\1", exact)
    return _ALNUM_RE.sub("", collapsed)


def normalize_gst_invoice_no(raw: str | None) -> str:
    """
    Normalizes GST invoice numbers identically for GSTR-2A vs GSTR-2B matching:
    trim whitespace, uppercase, strip '/', '-', and spaces, and strip leading zeros
    only when the resulting token is pure digits (e.g. 'INV/26-27/0042' -> 'INV26270042',
    '000123' -> '123').
    """
    cleaned = (raw or "").strip().upper()
    if not cleaned:
        return ""
    stripped = re.sub(r"[/\-\s]+", "", cleaned)
    if stripped.isdigit():
        return stripped.lstrip("0") or "0"
    return stripped


def get_indian_fy_quarter(d: date) -> str:
    """Maps a calendar date to Indian Financial Year quarter (Apr-Jun = Q1 .. Jan-Mar = Q4)."""
    if 4 <= d.month <= 6:
        return "Q1"
    if 7 <= d.month <= 9:
        return "Q2"
    if 10 <= d.month <= 12:
        return "Q3"
    return "Q4"


def parse_indian_fy_quarter_dates(fy_start_date: date, quarter: str) -> tuple[date, date]:
    """Returns inclusive (start_date, end_date) for an Indian FY quarter within a FiscalYear."""
    q_norm = (quarter or "").strip().upper()
    start_year = fy_start_date.year
    if q_norm == "Q1":
        return date(start_year, 4, 1), date(start_year, 6, 30)
    if q_norm == "Q2":
        return date(start_year, 7, 1), date(start_year, 9, 30)
    if q_norm == "Q3":
        return date(start_year, 10, 1), date(start_year, 12, 31)
    if q_norm == "Q4":
        end_year = start_year + 1
        return date(end_year, 1, 1), date(end_year, 3, 31)
    raise AccountingError(
        f"Invalid quarter '{quarter}'. Expected Q1, Q2, Q3, or Q4.",
        status_code=422,
        error_code="INVALID_QUARTER",
    )


def tds_challan_due_date(period_end: date) -> date:
    """Returns ITNS 281 deposit due date: April 30 for March, else 7th of next month."""
    if period_end.month == 3:
        return date(period_end.year, 4, 30)
    if period_end.month == 12:
        return date(period_end.year + 1, 1, 7)
    return date(period_end.year, period_end.month + 1, 7)
