from __future__ import annotations

from collections import defaultdict
import csv
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import io
import re
from typing import Protocol

from app.core.money import ZERO, quantize_money
from app.models.banking import (
    CsvPreset,
    PaymentMode,
    canonical_statement_base_tuple,
)
from app.modules.banking.exceptions import CsvParseError, PayloadTooLargeError

MAX_CSV_BYTES = 5 * 1024 * 1024  # 5 MB strict streaming upload limit
_HEADER_SCAN_LIMIT = 40

# Precompiled Indian payment mode & reference extractors
_UPI_DETECT_RE = re.compile(r"\bUPI\b|UPI/")
_UPI_ANCHORED_RRN_RE = re.compile(r"UPI[/-](?:CR|DR|AR|P2A|P2M)?[/-]?(\d{12})\b")

_IMPS_DETECT_RE = re.compile(r"\bIMPS\b|MMT/IMPS")
_IMPS_ANCHORED_RRN_RE = re.compile(r"IMPS[/-](?:P2A|P2P)?[/-]?(\d{12})\b")
_ANY_12_DIGIT_RE = re.compile(r"\b(\d{12})\b")

_RTGS_DETECT_RE = re.compile(r"\bRTGS\b")
_NEFT_DETECT_RE = re.compile(r"\bNEFT\b")
_UTR_RE = re.compile(r"\b([A-Z]{4}[A-Z0-9]{12,18})\b")

_CHEQUE_DETECT_RE = re.compile(r"\b(?:CHQ|CHEQUE|CLG|CLEARING)\b")
_CHEQUE_NUM_RE = re.compile(r"\b0*(\d{4,10})\b")
_PURE_DIGITS_6_16_RE = re.compile(r"^\d{6,16}$")

_HEADER_NORM_RE = re.compile(r"[^a-z0-9]+")
_DIVIDER_ROW_RE = re.compile(r"^[\*\-=_\s]{3,}$")
_TIME_SUFFIX_RE = re.compile(
    r"(?:[T\s]+\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AP]M)?)$",
    re.IGNORECASE,
)
_CURRENCY_TOKEN_RE = re.compile(
    r"\b(?:rs\.?|inr|usd|gbp)(?=\s|\d|\(|-|$)|[₹$£]", re.IGNORECASE
)
_DRCR_WRAPPER_RE = re.compile(
    r"^(?:(?P<pre>CR|DR)(?:\.\s*|\s+)|\((?P<pre_p>CR|DR)\)\s*)|"
    r"(?:\s*\((?P<post_p>CR|DR)\)|\s+(?P<post>CR|DR)\.?)$",
    re.IGNORECASE,
)
_FORMULA_DANGEROUS_PREFIXES = ("=", "+", "-", "@", "|", "\t", "\r", "\n")
_MULTI_SPACE_RE = re.compile(r"\s+")
_STRICT_NUMERIC_RE = re.compile(r"^-?\d+(?:\.\d+)?$")

_FOOTER_PHRASES: tuple[str, ...] = (
    "statement summary",
    "opening balance",
    "closing balance",
    "total",
    "end of statement",
    "this is a computer generated",
    "disclaimer",
    "generated on",
    "page ",
)

_HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "txn_date": (
        "date",
        "txn date",
        "transaction date",
        "tran date",
        "posting date",
        "txndate",
    ),
    "value_date": (
        "value date",
        "value dt",
        "val date",
        "valuedate",
    ),
    "narration": (
        "narration",
        "description",
        "particulars",
        "transaction remarks",
        "remarks",
        "details",
        "transaction details",
    ),
    "raw_ref_no": (
        "chq ref no",
        "chq ref number",
        "ref no cheque no",
        "cheque number",
        "cheque no",
        "reference no",
        "ref no",
        "utr",
        "chq no",
        "cheque ref no",
        "instrument no",
        "reference",
    ),
    "withdrawal": (
        "withdrawal amt",
        "withdrawal amt inr",
        "debit",
        "debit amount",
        "withdrawal",
        "dr amount",
        "dr",
        "debit amt",
    ),
    "deposit": (
        "deposit amt",
        "deposit amt inr",
        "credit",
        "credit amount",
        "deposit",
        "cr amount",
        "cr",
        "credit amt",
    ),
    "amount": (
        "amount",
        "txn amount",
        "transaction amount",
        "transaction amount inr",
        "amount inr",
    ),
    "dr_cr": (
        "dr cr",
        "cr dr",
        "type",
        "txn type",
        "transaction type",
        "indicator",
        "cr dr indicator",
    ),
    "closing_balance": (
        "closing balance",
        "balance",
        "balance inr",
        "running balance",
        "available balance",
        "closing bal",
    ),
}

_ALIAS_TO_CANONICAL: dict[str, str] = {
    alias: canonical
    for canonical, aliases in _HEADER_ALIASES.items()
    for alias in aliases
}

_DATE_FORMATS: tuple[str, ...] = (
    "%d/%m/%Y",
    "%d/%m/%y",
    "%d-%m-%Y",
    "%d-%m-%y",
    "%d-%b-%Y",
    "%d %b %Y",
    "%d-%B-%Y",
    "%Y-%m-%d",
    "%d %B %Y",
    "%d-%b-%y",
)

_NIL_TOKENS = frozenset({"", "-", "--", "nil", "n/a", "na", "null"})
_CR_TOKENS = frozenset({"CR", "C", "CREDIT", "DEPOSIT", "IN"})
_DR_TOKENS = frozenset({"DR", "D", "DEBIT", "WITHDRAWAL", "OUT"})


@dataclass(frozen=True, slots=True)
class ParsedStatementRow:
    txn_date: date
    value_date: date | None
    narration: str
    raw_ref_no: str
    extracted_ref: str | None
    payment_mode: PaymentMode | None
    withdrawal: Decimal
    deposit: Decimal
    closing_balance: Decimal | None
    occurrence_seq: int


class StatementParser(Protocol):
    def parse(
        self, raw_bytes: bytes, *, preset: CsvPreset = CsvPreset.AUTO
    ) -> list[ParsedStatementRow]: ...


def sanitize_csv_cell(value: object, *, is_numeric: bool = False) -> str:
    """Neutralizes spreadsheet formula-injection prefixes (=, +, -, @, |, tab, CR, LF) and control newlines."""
    if value is None:
        return ""
    s = str(value)
    if is_numeric and _STRICT_NUMERIC_RE.match(s.strip()):
        return s.strip()
    cleaned = s.replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    stripped = cleaned.lstrip(" \t")
    if cleaned.startswith(_FORMULA_DANGEROUS_PREFIXES) or stripped.startswith(
        _FORMULA_DANGEROUS_PREFIXES
    ):
        return f"'{cleaned}"
    return cleaned


def decode_csv_bytes(raw_bytes: bytes) -> str:
    if len(raw_bytes) > MAX_CSV_BYTES:
        raise PayloadTooLargeError(
            f"CSV upload exceeds the {MAX_CSV_BYTES // (1024 * 1024)} MB maximum limit."
        )
    if not raw_bytes or not raw_bytes.strip():
        raise CsvParseError("Uploaded CSV file is empty.")
    try:
        return raw_bytes.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError:
        try:
            return raw_bytes.decode("cp1252", errors="strict")
        except UnicodeDecodeError:
            return raw_bytes.decode("cp1252", errors="replace")


def parse_indian_decimal(
    raw: str | None, *, allow_drcr_sign: bool = False
) -> Decimal | None:
    """
    Parses Indian/international formatted currency strings including:
    '1,25,000.50', '(500.00)', '₹(500.00)', '2,45,000.00 Cr', '1,00,000.00 (Dr)', 'Dr. 50,000'.
    """
    if raw is None:
        return None
    s = _MULTI_SPACE_RE.sub(" ", raw.strip())
    if s.lower() in _NIL_TOKENS:
        return None

    sign = 1
    s = s.replace("\u2212", "-")
    s = _CURRENCY_TOKEN_RE.sub("", s).strip()

    m_drcr = _DRCR_WRAPPER_RE.search(s)
    if m_drcr:
        marker = (
            m_drcr.group("pre")
            or m_drcr.group("pre_p")
            or m_drcr.group("post")
            or m_drcr.group("post_p")
            or ""
        ).upper()
        s = _DRCR_WRAPPER_RE.sub("", s).strip()
        if allow_drcr_sign and marker == "DR":
            sign = -1

    s = _CURRENCY_TOKEN_RE.sub("", s).strip()
    if s.startswith("(") and s.endswith(")"):
        sign = -1
        s = s[1:-1].strip()

    s = s.replace(",", "").replace(" ", "")
    if not s or s.lower() in _NIL_TOKENS:
        return None

    try:
        dec = Decimal(s)
    except InvalidOperation as exc:
        raise CsvParseError(f"Invalid monetary value in CSV: {raw!r}") from exc

    if not dec.is_finite():
        raise CsvParseError(f"Non-finite monetary value in CSV: {raw!r}")

    if sign < 0:
        dec = -abs(dec) if dec > 0 else dec
    return quantize_money(dec)


def parse_indian_date(raw: str) -> date:
    cleaned = _TIME_SUFFIX_RE.sub("", raw.strip()).strip()
    if not cleaned:
        raise CsvParseError("Missing transaction date in CSV row.")
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    raise CsvParseError(f"Unrecognized date format in CSV: {raw!r}")


def _strip_leading_zeros(digits: str) -> str:
    stripped = digits.lstrip("0")
    return stripped


def _first_nonzero_12_digit(text: str, anchored_re: re.Pattern[str]) -> str | None:
    m = anchored_re.search(text)
    if m and set(m.group(1)) != {"0"}:
        return m.group(1)
    for m2 in _ANY_12_DIGIT_RE.finditer(text):
        if set(m2.group(1)) != {"0"}:
            return m2.group(1)
    return None


def extract_payment_mode_and_ref(
    narration: str, raw_ref_no: str
) -> tuple[PaymentMode | None, str | None]:
    raw_ref_clean = _MULTI_SPACE_RE.sub("", raw_ref_no.strip()).upper()
    if raw_ref_clean and set(raw_ref_clean) == {"0"}:
        raw_ref_clean = ""

    narr_upper = narration.upper()
    combined = f"{narr_upper} {raw_ref_clean}".strip()

    payment_mode: PaymentMode | None = None
    extracted_ref: str | None = None

    if _UPI_DETECT_RE.search(combined):
        payment_mode = PaymentMode.UPI
        extracted_ref = _first_nonzero_12_digit(combined, _UPI_ANCHORED_RRN_RE)
        if extracted_ref is None and raw_ref_clean.isdigit() and len(raw_ref_clean) > 12:
            stripped = _strip_leading_zeros(raw_ref_clean)
            if len(stripped) == 12:
                extracted_ref = stripped

    elif _IMPS_DETECT_RE.search(combined):
        payment_mode = PaymentMode.IMPS
        extracted_ref = _first_nonzero_12_digit(combined, _IMPS_ANCHORED_RRN_RE)
        if extracted_ref is None and raw_ref_clean.isdigit() and len(raw_ref_clean) > 12:
            stripped = _strip_leading_zeros(raw_ref_clean)
            if len(stripped) == 12:
                extracted_ref = stripped

    elif _RTGS_DETECT_RE.search(combined) or _NEFT_DETECT_RE.search(combined):
        payment_mode = (
            PaymentMode.RTGS if _RTGS_DETECT_RE.search(combined) else PaymentMode.NEFT
        )
        for m in _UTR_RE.finditer(combined):
            token = m.group(1)
            if sum(1 for ch in token if ch.isdigit()) >= 6:
                extracted_ref = token
                break

    elif _CHEQUE_DETECT_RE.search(combined) or (
        raw_ref_clean and _PURE_DIGITS_6_16_RE.match(raw_ref_clean)
    ):
        payment_mode = PaymentMode.CHEQUE
        if raw_ref_clean.isdigit():
            stripped = _strip_leading_zeros(raw_ref_clean)
            if 4 <= len(stripped) <= 10:
                extracted_ref = stripped
        if extracted_ref is None:
            for m in _CHEQUE_NUM_RE.finditer(combined):
                stripped = _strip_leading_zeros(m.group(1))
                if 4 <= len(stripped) <= 10:
                    extracted_ref = stripped
                    break

    if extracted_ref is None and raw_ref_clean:
        if raw_ref_clean.isdigit():
            stripped = _strip_leading_zeros(raw_ref_clean)
            if 4 <= len(stripped) <= 64:
                extracted_ref = stripped
        elif 4 <= len(raw_ref_clean) <= 64:
            extracted_ref = raw_ref_clean

    if payment_mode is None and (raw_ref_clean or narration.strip()):
        payment_mode = PaymentMode.OTHER

    return payment_mode, extracted_ref


def _normalize_header_cell(cell: str) -> str:
    return _HEADER_NORM_RE.sub(" ", cell.lower()).strip()


def _detect_header_mapping(
    rows: list[list[str]],
) -> tuple[int, dict[str, int]]:
    non_empty_checked = 0
    for idx, row in enumerate(rows):
        if not any(cell.strip() for cell in row):
            continue
        non_empty_checked += 1
        if non_empty_checked > _HEADER_SCAN_LIMIT:
            break

        mapping: dict[str, int] = {}
        for col_idx, raw_cell in enumerate(row):
            norm = _normalize_header_cell(raw_cell)
            canonical = _ALIAS_TO_CANONICAL.get(norm)
            if canonical and canonical not in mapping:
                mapping[canonical] = col_idx

        has_date = "txn_date" in mapping or "value_date" in mapping
        has_narration = "narration" in mapping
        has_two_col = "withdrawal" in mapping and "deposit" in mapping
        has_single_col = "amount" in mapping

        if has_date and has_narration and (has_two_col or has_single_col):
            if "txn_date" not in mapping and "value_date" in mapping:
                mapping["txn_date"] = mapping["value_date"]
            return idx, mapping

    raise CsvParseError(
        "Could not detect bank statement header within first 40 non-empty rows. "
        "Required columns: Date, Narration/Particulars, and either Withdrawal+Deposit or Amount."
    )


def _is_divider_or_footer_row(row: list[str]) -> bool:
    non_empty = [cell.strip() for cell in row if cell.strip()]
    if not non_empty:
        return True
    if _DIVIDER_ROW_RE.match(non_empty[0]):
        return True
    joined = _MULTI_SPACE_RE.sub(" ", " ".join(non_empty)).lower()
    return any(joined.startswith(phrase) for phrase in _FOOTER_PHRASES)


@dataclass(frozen=True, slots=True)
class _RawParsedRow:
    txn_date: date
    value_date: date | None
    narration: str
    raw_ref_no: str
    extracted_ref: str | None
    payment_mode: PaymentMode | None
    withdrawal: Decimal
    deposit: Decimal
    closing_balance: Decimal | None


def _is_reverse_chronological(rows: list[_RawParsedRow]) -> bool:
    if len(rows) < 2:
        return False
    if rows[0].txn_date != rows[-1].txn_date:
        return rows[0].txn_date > rows[-1].txn_date

    asc_hits = 0
    desc_hits = 0
    for a, b in zip(rows, rows[1:]):
        if a.closing_balance is None or b.closing_balance is None:
            continue
        if quantize_money(a.closing_balance - b.withdrawal + b.deposit) == b.closing_balance:
            asc_hits += 1
        if quantize_money(b.closing_balance - a.withdrawal + a.deposit) == a.closing_balance:
            desc_hits += 1
    return desc_hits > asc_hits


class IndianBankCsvParser:
    """
    Zero-dependency streaming parser supporting HDFC, SBI, ICICI, Axis, and generic
    Indian/global CSV exports without pandas.
    """

    def parse(
        self, raw_bytes: bytes, *, preset: CsvPreset = CsvPreset.AUTO
    ) -> list[ParsedStatementRow]:
        if preset == CsvPreset.OFX:
            raise CsvParseError(
                "OFX import is not enabled yet; please export your bank statement as CSV."
            )

        text = decode_csv_bytes(raw_bytes)
        reader = csv.reader(io.StringIO(text, newline=""))
        all_rows = list(reader)
        if not all_rows:
            raise CsvParseError("Uploaded CSV file contains no rows.")

        header_idx, col_map = _detect_header_mapping(all_rows)
        two_col_mode = "withdrawal" in col_map and "deposit" in col_map

        def _cell(row: list[str], key: str) -> str:
            idx = col_map.get(key)
            if idx is None or idx >= len(row):
                return ""
            return row[idx].strip()

        raw_parsed: list[_RawParsedRow] = []
        for row in all_rows[header_idx + 1 :]:
            if _is_divider_or_footer_row(row):
                continue

            raw_txn_date = _cell(row, "txn_date")
            if not raw_txn_date:
                continue

            try:
                txn_date = parse_indian_date(raw_txn_date)
            except CsvParseError:
                if raw_parsed:
                    amt_cells = (
                        (_cell(row, "withdrawal"), _cell(row, "deposit"))
                        if two_col_mode
                        else (_cell(row, "amount"),)
                    )
                    has_money = False
                    for c in amt_cells:
                        try:
                            val = parse_indian_decimal(c, allow_drcr_sign=True)
                            if val is not None and val != ZERO:
                                has_money = True
                        except CsvParseError:
                            pass
                    if not has_money:
                        continue
                raise

            raw_val_date = _cell(row, "value_date")
            value_date: date | None = None
            if raw_val_date and raw_val_date.lower() not in _NIL_TOKENS:
                try:
                    value_date = parse_indian_date(raw_val_date)
                except CsvParseError:
                    value_date = None

            narration = _MULTI_SPACE_RE.sub(" ", _cell(row, "narration")).strip()
            if not narration:
                narration = "Bank Statement Entry"
            narration = narration[:500]

            raw_ref_no = _MULTI_SPACE_RE.sub(" ", _cell(row, "raw_ref_no")).strip()[:120]
            closing_balance = parse_indian_decimal(
                _cell(row, "closing_balance"), allow_drcr_sign=True
            )

            withdrawal = ZERO
            deposit = ZERO
            if two_col_mode:
                w_val = parse_indian_decimal(_cell(row, "withdrawal"))
                d_val = parse_indian_decimal(_cell(row, "deposit"))
                withdrawal = abs(w_val) if w_val is not None else ZERO
                deposit = abs(d_val) if d_val is not None else ZERO
                if withdrawal > ZERO and deposit > ZERO:
                    raise CsvParseError(
                        f"Row on {txn_date.isoformat()} has both withdrawal and deposit > 0."
                    )
            else:
                amt_raw = _cell(row, "amount")
                dr_cr_flag = _cell(row, "dr_cr").strip().upper().rstrip(".")
                if dr_cr_flag:
                    amt_val = parse_indian_decimal(amt_raw, allow_drcr_sign=False)
                    if amt_val is not None and amt_val != ZERO:
                        if dr_cr_flag in _CR_TOKENS:
                            deposit = abs(amt_val)
                        elif dr_cr_flag in _DR_TOKENS:
                            withdrawal = abs(amt_val)
                        else:
                            raise CsvParseError(
                                f"Unrecognized Dr/Cr indicator {dr_cr_flag!r} on {txn_date.isoformat()}."
                            )
                else:
                    amt_val = parse_indian_decimal(amt_raw, allow_drcr_sign=True)
                    if amt_val is not None and amt_val != ZERO:
                        if amt_val > ZERO:
                            deposit = amt_val
                        else:
                            withdrawal = abs(amt_val)

            if withdrawal == ZERO and deposit == ZERO:
                continue

            payment_mode, extracted_ref = extract_payment_mode_and_ref(
                narration, raw_ref_no
            )
            raw_parsed.append(
                _RawParsedRow(
                    txn_date=txn_date,
                    value_date=value_date,
                    narration=narration,
                    raw_ref_no=raw_ref_no,
                    extracted_ref=extracted_ref,
                    payment_mode=payment_mode,
                    withdrawal=withdrawal,
                    deposit=deposit,
                    closing_balance=closing_balance,
                )
            )

        if not raw_parsed:
            raise CsvParseError(
                "No valid financial transactions were found after the statement header."
            )

        # Normalize reverse-chronological exports (multi-day or same-day ICICI/Axis) to ascending order
        if _is_reverse_chronological(raw_parsed):
            raw_parsed.reverse()

        seen_counts: dict[tuple[str, str, str, str, str, str], int] = defaultdict(int)
        result: list[ParsedStatementRow] = []
        for row in raw_parsed:
            base_key = canonical_statement_base_tuple(
                txn_date=row.txn_date,
                withdrawal=row.withdrawal,
                deposit=row.deposit,
                narration=row.narration,
                raw_ref_no=row.raw_ref_no,
                closing_balance=row.closing_balance,
            )
            seen_counts[base_key] += 1
            result.append(
                ParsedStatementRow(
                    txn_date=row.txn_date,
                    value_date=row.value_date,
                    narration=row.narration,
                    raw_ref_no=row.raw_ref_no,
                    extracted_ref=row.extracted_ref,
                    payment_mode=row.payment_mode,
                    withdrawal=row.withdrawal,
                    deposit=row.deposit,
                    closing_balance=row.closing_balance,
                    occurrence_seq=seen_counts[base_key],
                )
            )

        return result
