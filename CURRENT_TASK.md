# CURRENT_TASK.md — Milestone 4: Indian Bank CSV Parser, Split-Screen Reconciliation Workbench & BRS

**Target Executor:** Local coding agent (`Gemini 4 Hydrogen` in Google Antigravity)
**Scope:** Phase 3 · Banking Ingestion, Deterministic Reconciliation Engine, Split Allocation, Quick-Add Voucher, Formal BRS & Visual QA Loop #2
**Zero New Dependencies:** Uses only Python stdlib (`csv`, `io`, `re`, `hashlib`), FastAPI 0.165.0 built-in `UploadFile` (`python-multipart`), SQLAlchemy 2.1+ Async, Alembic 1.20.1, React 19.3, TanStack Table v9, TanStack Query v5, `react-hook-form`, `zod` v4, `lucide-react`, and Tailwind CSS v4.3.5. **DO NOT install `pandas`, `openpyxl`, or any PDF binary engine.**

---

## 0. Execution Guardrails & Complete File Manifest

### Mandatory Codebase Alignment Rules
1. **Database & Money Reuse:**
   - Import `Base`, `get_db`, `begin_write_transaction` from `backend/app/core/database.py`.
   - Import `MoneyNumeric18_4`, `ZERO`, `quantize_money`, `MoneyInput`, `MoneyStr`, `format_money_str` from `backend/app/core/money.py`.
   - Import `Company`, `FiscalYear` from `backend/app/models/company.py` and `AccountGroup`, `AccountNature`, `DrCr`, `Ledger`, `Voucher`, `VoucherLine`, `VoucherStatus`, `VoucherType` from `backend/app/models/ledger.py`.
   - **SQLite `MoneyNumeric18_4` Aggregation Trap:** Because SQLite stores `MoneyNumeric18_4` as a 64-bit scaled integer ($\text{value} \times 10^4$), **EVERY** SQL `func.sum(...)` over a money column MUST bind a typed fallback and explicit return type exactly as in `modules/ledger/service.py`:
     ```python
     _MONEY_ZERO = literal(ZERO, MoneyNumeric18_4())
     func.coalesce(func.sum(ReconciliationMatch.matched_amount), _MONEY_ZERO, type_=MoneyNumeric18_4())
     ```
     Never compare an untyped `func.sum(...)` result directly against a `Decimal`.
2. **Named Constraints & Batch Migrations:** Every `CheckConstraint`, `UniqueConstraint`, and `Index` MUST have an explicit `name="..."`. Register all new models in `backend/app/models/__init__.py` and verify `backend/alembic/env.py` imports them so `alembic revision --autogenerate` with `render_as_batch=True` detects all tables cleanly.
3. **Accounting Mirror Polarity (Non-Negotiable):**
   - Bank Statement `deposit > 0` (money **IN** to bank) $\iff$ `VoucherLine.debit_amount > 0` on `bank_account.ledger_id`.
   - Bank Statement `withdrawal > 0` (money **OUT** of bank) $\iff$ `VoucherLine.credit_amount > 0` on `bank_account.ledger_id`.
   - Any match violating mirror polarity MUST be rejected with **HTTP `422`**.
4. **Security & Privacy:**
   - Enforce a strict `5 MB` (`5 * 1024 * 1024` bytes) streaming upload ceiling on CSV uploads; return **HTTP `413`** immediately on breach without buffering unbounded payloads into RAM.
   - Store **only masked** account numbers (e.g., `XXXXXX4821`, max 32 chars; validate no 9+ consecutive raw digits are stored).
   - Sanitize every text cell in CSV exports starting with `=`, `+`, `-`, `@`, `\t`, or `\r` (prefixing `'`) against spreadsheet formula injection.
   - Use strictly synthetic fixtures (*Bharat Hardware & Exports Pvt. Ltd.*, dummy IFSC `HDFC0001234`, zero real bank statements or PII).
5. **Frontend Standards (`DESIGN_SYSTEM.md`):**
   - Zero raw hex colors in `.tsx` files; use only semantic CSS variables / Tailwind v4 `@theme inline` tokens from `tokens.css`.
   - Never color Debit/Credit or Withdrawal/Deposit columns red/green; both render in `--text-primary` with right-aligned `tabular-nums`. Status colors apply strictly to state pills paired with an icon + text label.
   - React 19.3 only (pass `ref` as normal prop; zero `forwardRef` or `defaultProps`).
   - TanStack Table v9 only (`useTable`, static `tableFeatures({...})` outside components, `<table.FlexRender />`; zero v8 `useReactTable` / `getCoreRowModel`).
   - `2-Strike Error Cap`: If any migration, `pytest`, `tsc`, `lint`, or `npm run build` fails, apply at most 2 targeted fixes; if still failing, stop and record the full traceback in `ERROR_LOG.md`.

### Complete File Manifest
| Action | File Path | Responsibility |
| :--- | :--- | :--- |
| Create | `backend/app/models/banking.py` | `BankAccount`, `BankStatementLine`, `ReconciliationMatch`, enums, `compute_statement_row_hash`, `before_flush` sync listener |
| Update | `backend/app/models/__init__.py` | Export `BankAccount`, `BankStatementLine`, `ReconciliationMatch` |
| Verify/Update | `backend/alembic/env.py` | Ensure `app.models.banking` is imported before `target_metadata = Base.metadata` |
| Generate | `backend/alembic/versions/<rev>_milestone_4_banking_and_reconciliation.py` | Batch-safe Alembic migration for the 3 banking tables |
| Update | `backend/app/modules/ledger/service.py` | Add `commit: bool = True` parameter to `create_voucher(...)` so `quick_add_and_reconcile` runs inside one atomic transaction |
| Create | `backend/app/modules/banking/__init__.py` | Module package init |
| Create | `backend/app/modules/banking/exceptions.py` | Banking domain exceptions subclassing `AccountingError(ValueError)` (`400`/`413`/`422`) |
| Create | `backend/app/modules/banking/parser.py` | `StatementParser` Protocol, `ParsedStatementRow`, `IndianBankCsvParser`, regex ref extractors, `sanitize_csv_cell` |
| Create | `backend/app/modules/banking/schemas.py` | Pydantic v2.14 request/response contracts with exact `MoneyStr` decimal serialization |
| Create | `backend/app/modules/banking/service.py` | Account CRUD, idempotent CSV import, deterministic scoring, auto-reconcile, 1:1 / 1:N / N:1 allocation, unmatch, ignore, quick-add, formal BRS & CSV export |
| Create | `backend/app/modules/banking/router.py` | `/api/v1/banking/...` FastAPI endpoints |
| Update | `backend/app/main.py` | Mount `banking_router` |
| Update | `backend/app/seed/dummy_company.py` | Idempotently seed 1 `BankAccount` linked to `HDFC Bank Current A/c` (`1010`) + ensure deterministic bank voucher references |
| Create | `backend/tests/fixtures/synthetic_hdfc_statement.csv` | Synthetic HDFC-format CSV fixture (preamble, Indian commas, UTR/UPI/IMPS/Cheque, duplicate intra-day charge, split deposit, unmatched charge) |
| Create | `backend/tests/test_banking_reconciliation.py` | Full async pytest suite covering all 8 mandatory test groups |
| Create | `frontend/src/lib/bankingApi.ts` | Typed fetch client for `/api/v1/banking/...` + `sanitizeCsvCell` |
| Create | `frontend/src/hooks/useBanking.ts` | TanStack Query v5 queries & mutations with automatic cache invalidation (including Dashboard KPIs & Trial Balance on quick-add) |
| Create | `frontend/src/features/banking/CsvUploadModal.tsx` | Drag-and-drop / file picker modal with 5 MB guard, bank preset dropdown, auto-reconcile toggle, and import result summary |
| Create | `frontend/src/features/banking/ReconContextInspector.tsx` | Right-pane inspector: Applied Allocations + Unmatch, Suggested Matches (1-click), Split Allocation (Zod 4 + BigInt `* 10000n`), Quick-Add Voucher (optional secondary fee line) |
| Create | `frontend/src/features/banking/BrsReportView.tsx` | Formal printable A4 Bank Reconciliation Statement (`@media print` Light Mode) + formula-safe CSV export |
| Create | `frontend/src/features/banking/BankingReconWorkbench.tsx` | Top sticky BRS summary/action bar + Desktop 2-pane / Mobile `390px` responsive split-screen workbench + keyboard navigation |
| Update | `frontend/src/components/layout/AppShell.tsx`, `frontend/src/components/ui/CommandPalette.tsx`, `frontend/src/App.tsx` | Wire live `Banking & BRS` route (remove placeholder `M4` tag if appropriate) and `Alt+G` Go-To entries |

---

## 1. Database Models, ORM Listener, Hashing & Alembic Migration

### 1.1 Enums & Tables (`backend/app/models/banking.py`)

Define `StrEnum` classes:
- `CsvPreset`: `AUTO`, `HDFC`, `SBI`, `ICICI`, `AXIS`, `GENERIC_CSV`, `OFX`
- `PaymentMode`: `UPI`, `NEFT`, `RTGS`, `IMPS`, `CHEQUE`, `OTHER`
- `StatementLineStatus`: `UNRECONCILED`, `PARTIAL`, `RECONCILED`, `IGNORED`
- `StatementSourceType`: `CSV`, `OFX`
- `MatchMethod`: `AUTO_REF`, `MANUAL`, `SPLIT`

#### Table 1: `bank_accounts` (`BankAccount`)
| Column | SQLAlchemy Type | Constraints / Default | Notes |
| :--- | :--- | :--- | :--- |
| `id` | `Mapped[int]` | `primary_key=True` | PK |
| `company_id` | `Mapped[int]` | `ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False, index=True` | Tenant boundary |
| `ledger_id` | `Mapped[int]` | `ForeignKey("ledgers.id", ondelete="RESTRICT"), nullable=False, index=True` | Must belong to a `Bank Accounts` or `Bank OD A/c` ancestor group (verified in service) |
| `bank_name` | `Mapped[str]` | `String(80), nullable=False` | e.g., `"HDFC Bank"` |
| `account_holder_name` | `Mapped[str]` | `String(160), nullable=False` | e.g., `"Bharat Hardware & Exports Pvt. Ltd."` |
| `account_number_masked` | `Mapped[str]` | `String(32), nullable=False` | Masked only, e.g. `"XXXXXX4821"` |
| `ifsc_or_routing_code` | `Mapped[str \| None]` | `String(20), nullable=True` | e.g., `"HDFC0001234"` |
| `currency_code` | `Mapped[str]` | `String(3), nullable=False, default="INR"` | ISO 4217 code |
| `default_csv_preset` | `Mapped[str]` | `String(24), nullable=False, default="AUTO"` | Enum validated by `CheckConstraint` |
| `is_active` | `Mapped[bool]` | `Boolean, nullable=False, default=True` | Soft archive |
| `created_at` | `Mapped[datetime]` | `DateTime(timezone=True), nullable=False, default=_utc_now` | UTC timestamp |

- **Named Table Constraints:**
  - `UniqueConstraint("company_id", "ledger_id", name="uq_bank_accounts_company_ledger")`
  - `CheckConstraint("default_csv_preset IN ('AUTO','HDFC','SBI','ICICI','AXIS','GENERIC_CSV','OFX')", name="ck_bank_accounts_valid_csv_preset")`
- **Relationships:** `ledger: Mapped["Ledger"] = relationship(lazy="selectin")`, `statement_lines: Mapped[list["BankStatementLine"]] = relationship(back_populates="bank_account", lazy="raise_on_sql")`.

#### Table 2: `bank_statement_lines` (`BankStatementLine`)
| Column | SQLAlchemy Type | Constraints / Default | Notes |
| :--- | :--- | :--- | :--- |
| `id` | `Mapped[int]` | `primary_key=True` | PK |
| `company_id` | `Mapped[int]` | `ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False, index=True` | Tenant boundary |
| `bank_account_id` | `Mapped[int]` | `ForeignKey("bank_accounts.id", ondelete="RESTRICT"), nullable=False, index=True` | Owning bank account |
| `txn_date` | `Mapped[date]` | `Date, nullable=False` | Transaction date |
| `value_date` | `Mapped[date \| None]` | `Date, nullable=True` | Bank value date |
| `narration` | `Mapped[str]` | `String(500), nullable=False` | Raw bank description |
| `raw_ref_no` | `Mapped[str]` | `String(120), nullable=False, default=""` | Raw Cheque/Ref cell |
| `extracted_ref` | `Mapped[str \| None]` | `String(64), nullable=True, index=True` | Canonical UTR / RRN / stripped Cheque no. |
| `payment_mode` | `Mapped[str \| None]` | `String(16), nullable=True` | `UPI\|NEFT\|RTGS\|IMPS\|CHEQUE\|OTHER` |
| `withdrawal` | `Mapped[Decimal]` | `MoneyNumeric18_4, nullable=False, default=ZERO` | Money OUT (matches Ledger Credit) |
| `deposit` | `Mapped[Decimal]` | `MoneyNumeric18_4, nullable=False, default=ZERO` | Money IN (matches Ledger Debit) |
| `closing_balance` | `Mapped[Decimal \| None]` | `MoneyNumeric18_4, nullable=True` | Running bank balance from statement |
| `allocated_amount` | `Mapped[Decimal]` | `MoneyNumeric18_4, nullable=False, default=ZERO` | Synced sum of `matches.matched_amount` |
| `status` | `Mapped[str]` | `String(16), nullable=False, default="UNRECONCILED"` | `UNRECONCILED\|PARTIAL\|RECONCILED\|IGNORED` |
| `source_type` | `Mapped[str]` | `String(16), nullable=False, default="CSV"` | `CSV\|OFX` |
| `row_hash` | `Mapped[str]` | `String(64), nullable=False` | SHA-256 hex digest |
| `imported_at` | `Mapped[datetime]` | `DateTime(timezone=True), nullable=False, default=_utc_now` | UTC ingest timestamp |

- **Named Table Constraints & Indexes:**
  - `UniqueConstraint("company_id", "row_hash", name="uq_bank_stmt_company_row_hash")`
  - `CheckConstraint("withdrawal >= 0 AND deposit >= 0 AND allocated_amount >= 0", name="ck_bank_stmt_non_negative_amounts")`
  - `CheckConstraint("(withdrawal > 0 AND deposit = 0) OR (deposit > 0 AND withdrawal = 0)", name="ck_bank_stmt_single_sided")`
  - `CheckConstraint("allocated_amount <= (withdrawal + deposit)", name="ck_bank_stmt_not_over_allocated")`
  - `CheckConstraint("status IN ('UNRECONCILED','PARTIAL','RECONCILED','IGNORED')", name="ck_bank_stmt_valid_status")`
  - `CheckConstraint("source_type IN ('CSV','OFX')", name="ck_bank_stmt_valid_source_type")`
  - `CheckConstraint("payment_mode IS NULL OR payment_mode IN ('UPI','NEFT','RTGS','IMPS','CHEQUE','OTHER')", name="ck_bank_stmt_valid_payment_mode")`
  - `Index("ix_bank_stmt_account_status_date", "company_id", "bank_account_id", "status", "txn_date")`
  - `Index("ix_bank_stmt_account_extracted_ref", "company_id", "bank_account_id", "extracted_ref")`
- **Relationships:** `bank_account: Mapped["BankAccount"] = relationship(back_populates="statement_lines", lazy="selectin")`, `matches: Mapped[list["ReconciliationMatch"]] = relationship(back_populates="statement_line", cascade="all, delete-orphan", lazy="selectin")`.
- **Helper Properties:**
  - `line_amount -> Decimal`: `quantize_money(self.withdrawal) + quantize_money(self.deposit)`
  - `remaining_amount -> Decimal`: `self.line_amount - quantize_money(self.allocated_amount)`
  - `is_deposit -> bool`: `quantize_money(self.deposit) > ZERO`

#### Table 3: `reconciliation_matches` (`ReconciliationMatch`)
| Column | SQLAlchemy Type | Constraints / Default | Notes |
| :--- | :--- | :--- | :--- |
| `id` | `Mapped[int]` | `primary_key=True` | PK |
| `company_id` | `Mapped[int]` | `ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False, index=True` | Tenant boundary |
| `statement_line_id` | `Mapped[int]` | `ForeignKey("bank_statement_lines.id", ondelete="CASCADE"), nullable=False, index=True` | Bank side |
| `voucher_line_id` | `Mapped[int]` | `ForeignKey("voucher_lines.id", ondelete="RESTRICT"), nullable=False, index=True` | Book side |
| `matched_amount` | `Mapped[Decimal]` | `MoneyNumeric18_4, nullable=False` | Allocated amount $> 0$ |
| `match_method` | `Mapped[str]` | `String(20), nullable=False` | `AUTO_REF\|MANUAL\|SPLIT` |
| `confidence_score` | `Mapped[int]` | `SmallInteger, nullable=False, default=100` | $0 \le \text{score} \le 100$ |
| `matched_at` | `Mapped[datetime]` | `DateTime(timezone=True), nullable=False, default=_utc_now` | UTC timestamp |

- **Named Table Constraints & Indexes:**
  - `UniqueConstraint("statement_line_id", "voucher_line_id", name="uq_recon_matches_stmt_voucher_line")`
  - `CheckConstraint("matched_amount > 0", name="ck_recon_matches_positive_amount")`
  - `CheckConstraint("match_method IN ('AUTO_REF','MANUAL','SPLIT')", name="ck_recon_matches_valid_method")`
  - `CheckConstraint("confidence_score >= 0 AND confidence_score <= 100", name="ck_recon_matches_score_range")`
  - `Index("ix_recon_matches_company_voucher_line", "company_id", "voucher_line_id")`
- **Relationships:** `statement_line: Mapped["BankStatementLine"] = relationship(back_populates="matches", lazy="selectin")`, `voucher_line: Mapped["VoucherLine"] = relationship(lazy="selectin")`.

### 1.2 Deterministic Row Hash (`compute_statement_row_hash`)
Implement in `backend/app/models/banking.py`:
```python
def compute_statement_row_hash(
    *,
    bank_account_id: int,
    txn_date: date,
    withdrawal: Decimal,
    deposit: Decimal,
    narration: str,
    raw_ref_no: str,
    closing_balance: Decimal | None,
    occurrence_seq: int = 1,
) -> str:
```
- Canonicalization rules before joining with `"|"` and computing `hashlib.sha256(...).hexdigest()`:
  1. `str(bank_account_id)`
  2. `txn_date.isoformat()` (`YYYY-MM-DD`)
  3. `format_money_str(quantize_money(withdrawal))` (4 dp)
  4. `format_money_str(quantize_money(deposit))` (4 dp)
  5. `re.sub(r"\s+", " ", narration.strip()).upper()`
  6. `re.sub(r"\s+", "", raw_ref_no.strip()).upper()`
  7. `format_money_str(quantize_money(closing_balance))` if `closing_balance is not None` else `"NONE"`
  8. `str(occurrence_seq)` (1-based counter per identical canonical base tuple `(bank_account_id, txn_date, withdrawal, deposit, norm_narration, norm_raw_ref, norm_closing)` inside a single parsed CSV file).
- **Why this works:** Two genuinely identical ₹118.00 SMS charges on the same date inside one CSV receive `occurrence_seq = 1` and `occurrence_seq = 2` (two distinct hashes, both inserted). Re-uploading an overlapping monthly statement produces the exact same `occurrence_seq = 1, 2` hashes on that day $\rightarrow$ **0 duplicates inserted**.

### 1.3 Synchronous ORM `before_flush` Listener
Register `@event.listens_for(Session, "before_flush")` in `backend/app/models/banking.py` following the exact non-lazy pattern in `backend/app/models/ledger.py` (never triggering SQL inside an async session):
1. Collect every touched `BankStatementLine` from `session.new | session.dirty | session.deleted` directly and via `ReconciliationMatch` where `sa_inspect(match).attrs.statement_line.loaded_value` is neither `NO_VALUE` nor `None`.
2. Skip lines in `session.deleted`.
3. For each candidate `stmt_line`:
   - Compute `line_amount = quantize_money(stmt_line.withdrawal) + quantize_money(stmt_line.deposit)`.
   - Inspect `loaded_matches = sa_inspect(stmt_line).attrs.matches.loaded_value`.
   - If `loaded_matches is not NO_VALUE`:
     - `active_matches = [m for m in loaded_matches if m not in session.deleted]`
     - Verify every `m.matched_amount > ZERO` (else raise `BankingOverAllocationError` — a `ValueError` subclass mapped to HTTP `422`).
     - `total_allocated = sum((quantize_money(m.matched_amount) for m in active_matches), ZERO)`
     - If `total_allocated > line_amount`: raise `BankingOverAllocationError(...)` (`ValueError`, HTTP `422`).
     - If `stmt_line.status == StatementLineStatus.IGNORED.value` and `total_allocated > ZERO`: raise `InvalidReconciliationError("Cannot allocate matches to an IGNORED statement line.")` (`ValueError`, HTTP `422`).
     - Set `stmt_line.allocated_amount = total_allocated`.
     - If `stmt_line.status != StatementLineStatus.IGNORED.value`:
       - `total_allocated == ZERO` $\rightarrow$ `StatementLineStatus.UNRECONCILED.value`
       - `ZERO < total_allocated < line_amount` $\rightarrow$ `StatementLineStatus.PARTIAL.value`
       - `total_allocated == line_amount` $\rightarrow$ `StatementLineStatus.RECONCILED.value`
   - Else (matches collection not loaded): validate `ZERO <= quantize_money(stmt_line.allocated_amount) <= line_amount`, raising `BankingOverAllocationError` on breach.
4. **Service Guarantee:** Every service method mutating `ReconciliationMatch` MUST load `BankStatementLine` with `selectinload(BankStatementLine.matches)` so the listener always sees the complete match list.

### 1.4 Alembic Registration
- Export `BankAccount`, `BankStatementLine`, `ReconciliationMatch` in `backend/app/models/__init__.py`.
- Verify `backend/alembic/env.py` imports `app.models` (or explicitly `app.models.banking`) before calling `Base.metadata`.
- Run `alembic revision --autogenerate -m "milestone_4_banking_and_reconciliation"` and confirm the generated migration uses `render_as_batch=True` with all explicit constraint names intact.

---

## 2. Zero-Dependency Indian Bank CSV Parser (`backend/app/modules/banking/parser.py`)

### 2.1 Extensible Parser Protocol & Data Structure
```python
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
    def parse(self, raw_bytes: bytes, *, preset: CsvPreset = CsvPreset.AUTO) -> list[ParsedStatementRow]: ...
```
*(This allows Milestone 7's `OfxStatementParser` or live Setu AA / Plaid normalizers to implement the identical `StatementParser` contract.)*

### 2.2 Streaming Size Guard & Encoding Fallback
- Constant: `MAX_CSV_BYTES = 5 * 1024 * 1024` (5 MB).
- In `router.py`, read the `UploadFile` in `64 KB` chunks (`await file.read(65536)`), accumulating into a `bytearray` and raising `PayloadTooLargeError` (**HTTP `413`**) the instant total size exceeds `MAX_CSV_BYTES`.
- Decode bytes using strict `utf-8-sig` (strips UTF-8 BOM from HDFC/SBI Excel exports) first; on `UnicodeDecodeError`, fall back to `cp1252` (`errors="strict"`, then `replace` only as last resort).
- Stream lines via `csv.reader(io.StringIO(text, newline=""))` (handles multi-line quoted narrations automatically with minimal RAM).

### 2.3 Preamble Skipping, Header Alias Detection & Footer Filtering
1. **Header Scan (First 40 Non-Empty Rows):** Normalize each cell with `re.sub(r"[^a-z0-9]+", " ", cell.lower()).strip()`. A row is detected as the header row when it contains at least:
   - a **Date** alias **AND** a **Narration** alias **AND** either (**Withdrawal** + **Deposit** aliases) OR (**Amount** + **Dr/Cr Type** aliases).
   - **Canonical Header Alias Map (covers HDFC, SBI, ICICI, Axis, Generic):**
     - `txn_date`: `date`, `txn date`, `transaction date`, `tran date`, `posting date`, `value dt` (fallback only if no txn date)
     - `value_date`: `value date`, `value dt`, `val date`, `valuedate`
     - `narration`: `narration`, `description`, `particulars`, `transaction remarks`, `remarks`, `details`, `transaction details`
     - `raw_ref_no`: `chq ref no`, `chq ref number`, `ref no cheque no`, `cheque number`, `cheque no`, `reference no`, `ref no`, `utr`, `chq no`
     - `withdrawal`: `withdrawal amt`, `withdrawal amt inr`, `debit`, `debit amount`, `withdrawal`, `dr amount`, `dr`
     - `deposit`: `deposit amt`, `deposit amt inr`, `credit`, `credit amount`, `deposit`, `cr amount`, `cr`
     - `amount` *(single-column mode)*: `amount`, `txn amount`, `transaction amount`, `transaction amount inr`, `amount inr`
     - `dr_cr` *(single-column mode)*: `dr cr`, `cr dr`, `type`, `txn type`, `transaction type`, `indicator`
     - `closing_balance`: `closing balance`, `balance`, `balance inr`, `running balance`, `available balance`
   - If no header row is found within 40 rows, raise `CsvParseError` (**HTTP `400`**) with a clear message naming the missing columns.
2. **Divider & Footer Skipping:** After the header row, skip any row where:
   - all cells are blank; OR
   - first non-empty cell matches `^[\*\-=_\s]{3,}$` (HDFC `********` divider lines); OR
   - joined row text starts with case-insensitive footer phrases (`statement summary`, `opening balance`, `closing balance`, `total`, `end of statement`, `this is a computer generated`, `disclaimer`, `generated on`, `page `), **OR** the `txn_date` cell fails to parse as a date once at least 1 valid transaction row has already been parsed (stop/skip footer cleanly).
3. **Chronological Order Normalization:** If the parsed list has $\ge 2$ rows and `rows[0].txn_date > rows[-1].txn_date` (reverse-chronological export such as some ICICI/Axis CSVs), reverse the parsed row list to chronological ascending order BEFORE assigning per-file `occurrence_seq` so `BankStatementLine.id` increases chronologically for accurate end-of-day `closing_balance` lookup.

### 2.4 Indian Amount & Date Parsing Rules
- **Indian Money Parser (`parse_indian_decimal(raw: str) -> Decimal | None`):**
  - Return `None` for empty strings, `"-"`, `"--"`, `"nil"`, `"n/a"`, `"na"`.
  - Strip currency tokens (`₹`, `Rs.`, `Rs`, `INR`, `USD`, `$`, `£`), spaces, and Indian/international commas (`1,25,000.50` $\rightarrow$ `125000.50`).
  - Handle trailing `Cr`/`Dr` suffix on `closing_balance` (e.g., `"2,45,000.00 Cr"` $\rightarrow$ `+245000.0000`, `"45,000.00 Dr"` $\rightarrow$ `-45000.0000` overdraft; for `withdrawal`/`deposit` columns strip sign only after validating single-column mode).
  - Handle parentheses negative notation `(500.00)` $\rightarrow$ `-500.0000`.
  - Parse strictly via `Decimal(cleaned)` and `quantize_money(...)` — **zero `float()` calls**.
- **Single-Column Amount + Cr/Dr Mode:**
  - Normalize flag: `CR`, `C`, `CREDIT`, `DEPOSIT`, `IN` $\rightarrow$ `deposit = abs(amt), withdrawal = ZERO`; `DR`, `D`, `DEBIT`, `WITHDRAWAL`, `OUT` $\rightarrow$ `withdrawal = abs(amt), deposit = ZERO`.
  - If no explicit `dr_cr` column exists but single `amount` column has signed numbers: positive $\rightarrow$ `deposit`, negative $\rightarrow$ `withdrawal = abs(amt)`.
  - Skip zero-amount informational rows (`withdrawal == ZERO and deposit == ZERO`); raise `CsvParseError` if both `withdrawal > ZERO` and `deposit > ZERO` on the same row.
- **Indian Date Parser (`parse_indian_date(raw: str) -> date`):**
  - Strip whitespace and optional trailing time component (`"14/10/2026 10:22:01"` $\rightarrow$ `"14/10/2026"`).
  - Try formats in exact order:
    1. `%d/%m/%Y` (HDFC/ICICI/Axis `14/10/2026`)
    2. `%d/%m/%y` (HDFC short `14/10/26`)
    3. `%d-%m-%Y` (`14-10-2026`)
    4. `%d-%m-%y` (`14-10-26`)
    5. `%d-%b-%Y` (SBI/ICICI `14-Oct-2026`)
    6. `%d %b %Y` (SBI `14 Oct 2026`)
    7. `%d-%B-%Y` (`14-October-2026`)
    8. `%Y-%m-%d` (ISO `2026-10-14`)

### 2.5 Precompiled Indian Payment Mode & Reference Extractors
Inspect `combined = f"{raw_ref_no} {narration}".upper()` in exact priority order using precompiled module-level regexes:
1. **UPI 12-Digit RRN:**
   - Detect mode `PaymentMode.UPI` if `\bUPI\b` or `UPI/` appears.
   - Extract 12-digit RRN via `re.compile(r"(?:UPI[/-](?:CR|DR|AR|P2A|P2M)?[/-]?)(\d{12})\b|\b(\d{12})\b")` (preferring token right after `UPI/.../` or standalone 12-digit sequence in `raw_ref_no` / `narration`).
2. **IMPS 12-Digit RRN:**
   - Detect mode `PaymentMode.IMPS` if `\bIMPS\b` or `MMT/IMPS` appears.
   - Extract 12-digit RRN via `re.compile(r"(?:IMPS[/-](?:P2A|P2P)?[/-]?)(\d{12})\b|\b(\d{12})\b")`.
3. **NEFT / RTGS 16–22 Char UTR:**
   - Detect mode `PaymentMode.RTGS` if `\bRTGS\b` appears; else `PaymentMode.NEFT` if `\bNEFT\b` appears.
   - Extract UTR via `re.compile(r"\b([A-Z]{4}[A-Z0-9]{12,18})\b")` (e.g., `HDFCN26288123456`, `SBINR52026101500123456`, `ICICH26288998877`, length 16–22 chars starting with 4-letter bank IFSC prefix; must contain at least 6 digits so plain English words never false-match).
4. **Cheque Number:**
   - Detect mode `PaymentMode.CHEQUE` if `CHQ|CHEQUE|CLG|CLEARING` appears in narration OR `raw_ref_no` is strictly 6–16 digits with leading zeros (e.g., `0000000000451234` $\rightarrow$ strip leading zeros $\rightarrow$ `"451234"`, keeping `"0"` never, requiring `4 <= len(stripped) <= 10`).
5. **Fallback:** If `raw_ref_no` is non-empty alphanumeric (length 4–64, not all zeros like `"0000000000000000"`), strip leading zeros if purely numeric, else uppercase stripped string; set `payment_mode = PaymentMode.OTHER` if not already set.

### 2.6 CSV Export Formula-Injection Sanitizer
Implement `sanitize_csv_cell(value: object) -> str` in `backend/app/modules/banking/parser.py`:
- If `value is None`, return `""`.
- Convert to string `s = str(value)`.
- If `s` starts with any character in `("=", "+", "-", "@", "\t", "\r")` (or `s.lstrip()` starts with `=`, `+`, `@` — note: allow strict numeric negative decimals like `"-1250.0000"` ONLY when passed via `is_numeric=True`; for all free-text cells default `is_numeric=False`, always prefix `'` whenever `s` starts with `=`, `+`, `-`, `@`, `\t`, `\r`).

---

## 3. Reconciliation, Scoring, Split Allocation, Quick-Add & BRS Service

### 3.1 Atomic Transaction Alignment (`backend/app/modules/ledger/service.py`)
Update `create_voucher(db, payload, company_id=None, *, commit: bool = True) -> VoucherRead` in `backend/app/modules/ledger/service.py`:
- When `commit=True` (existing callers): behaves identically (`begin_write_transaction(db)` $\rightarrow$ validate $\rightarrow$ `_flush_post_commit` $\rightarrow$ `commit`).
- When `commit=False` (called by `quick_add_and_reconcile` inside an already-open write transaction): skips `begin_write_transaction(db)` and `await db.commit()`, performs the two-phase `DRAFT -> flush -> POSTED -> flush` so `voucher.id` and `voucher.lines[i].id` are populated in the same uncommitted transaction, and returns `VoucherRead` (or exposes an internal `_create_voucher_orm(...) -> Voucher` returning the flushed ORM `Voucher` with loaded `lines`).

### 3.2 Banking Exceptions (`backend/app/modules/banking/exceptions.py`)
Subclass `AccountingError` (which subclasses `ValueError`, automatically handled by `app.main`'s exception handler):
- `PayloadTooLargeError(AccountingError)`: `status_code=413`, `error_code="PAYLOAD_TOO_LARGE"`
- `CsvParseError(AccountingError)`: `status_code=400`, `error_code="CSV_PARSE_ERROR"`
- `PolarityMismatchError(AccountingError)`: `status_code=422`, `error_code="POLARITY_MISMATCH"`
- `BankingOverAllocationError(AccountingError)`: `status_code=422`, `error_code="OVER_ALLOCATION"`
- `InvalidReconciliationError(AccountingError)`: `status_code=422`, `error_code="INVALID_RECONCILIATION"`

### 3.3 Core Service Methods (`backend/app/modules/banking/service.py`)

1. **`create_bank_account(db, payload, company_id=None)` & `list_bank_accounts(db, company_id=None)`:**
   - Verify `ledger` exists in `company_id`, `is_active=True`, and its ancestor group chain (`_group_ancestor_names`) includes `"Bank Accounts"` or `"Bank OD A/c"` (else raise `InvalidReconciliationError` HTTP `422`).
   - Validate `account_number_masked` does NOT contain $\ge 9$ consecutive digits (`re.search(r"\d{9,}", val)`) to enforce privacy masking (else HTTP `422`).
   - `list_bank_accounts` enriches each account with live `book_balance` / `book_dr_cr`, `latest_statement_balance`, `unreconciled_count`, and `reconciliation_variance`.

2. **`import_bank_statement(db, bank_account_id, raw_bytes, *, preset=CsvPreset.AUTO, auto_reconcile=False, date_window_days=3, company_id=None)`:**
   - Parse rows via `IndianBankCsvParser().parse(raw_bytes, preset=preset)`.
   - Compute deterministic `row_hash = compute_statement_row_hash(...)` for every parsed row.
   - Inside `begin_write_transaction(db)`:
     - Fetch existing hashes for `company_id` matching the incoming hash set in a single `SELECT row_hash FROM bank_statement_lines WHERE company_id = :cid AND row_hash IN (...)` query.
     - Insert only unseen rows (`inserted_rows`), counting collisions as `skipped_duplicates`.
     - Flush and commit (or if `auto_reconcile=True`, run `auto_reconcile_statement` in the same/immediate transaction and include `auto_reconciled` count).
   - Return `ImportStatementResponse(bank_account_id, total_parsed, inserted_rows, skipped_duplicates, auto_reconciled)`.

3. **Deterministic Match Scoring Engine (`get_match_suggestions(db, bank_account_id, *, statement_line_id=None, date_window_days=3, company_id=None)`):**
   - Load target `BankStatementLine` rows (`status IN ('UNRECONCILED', 'PARTIAL')`, filtered by `statement_line_id` if provided) with `selectinload(BankStatementLine.matches)`.
   - Query all candidate `VoucherLine` rows joined to `Voucher` where:
     - `Voucher.company_id == company.id`
     - `Voucher.status == VoucherStatus.POSTED.value`
     - `VoucherLine.ledger_id == bank_account.ledger_id`
   - Batch-compute already-matched amounts per `voucher_line_id` using dialect-safe `func.coalesce(func.sum(ReconciliationMatch.matched_amount), _MONEY_ZERO, type_=MoneyNumeric18_4())`.
   - Keep only book lines with `book_remaining = (debit_amount + credit_amount) - book_allocated > ZERO` and matching **mirror polarity**:
     - If `stmt_line.deposit > ZERO` $\rightarrow$ candidate MUST have `voucher_line.debit_amount > ZERO`.
     - If `stmt_line.withdrawal > ZERO` $\rightarrow$ candidate MUST have `voucher_line.credit_amount > ZERO`.
   - **Exact Deterministic Score Formula (Max = `100`):**
     - `amount_score`: **`+60`** if `book_remaining == stmt_line.remaining_amount` (exact 4-dp Decimal equality); else `0`.
     - `date_score`: **`+25`** if `abs((voucher.voucher_date - stmt_line.txn_date).days) <= date_window_days` (default `3`); else `0`.
     - `ref_score`: **`+15`** if `stmt_line.extracted_ref` is non-empty AND normalized `stmt_line.extracted_ref` (uppercase, stripped) appears as an exact or substring match inside any of `(voucher.reference_no, voucher.voucher_number, voucher.narration, voucher_line.line_narration)` (case-insensitive); else `0`.
     - `total_score = amount_score + date_score + ref_score`.
   - Filter candidates with `total_score > 0` (also return top mirror-polarity open book lines with `total_score == 0` in a separate `available_voucher_lines` or with `include_unscored=True` when inspecting a single line for Split Allocation).
   - Sort suggestions by `(-score, abs(day_diff), voucher_date, voucher_line.id)` and attach human-readable `match_reasons: list[str]` (e.g., `["Exact Amount", "Date ±1d", "Ref Match"]`).

4. **`auto_reconcile_statement(db, bank_account_id, *, date_window_days=3, company_id=None)`:**
   - Runs inside `begin_write_transaction(db)`.
   - Considers only `UNRECONCILED` (unallocated) statement lines and unallocated candidate book lines.
   - Builds the bipartite graph of all `(statement_line, voucher_line)` pairs with **`score == 100`**.
   - **Strict Unambiguous 1-to-1 Rule:** Commit a match (`match_method = MatchMethod.AUTO_REF`, `confidence_score = 100`, `matched_amount = stmt_line.line_amount`) **ONLY** when:
     1. `stmt_line` has **exactly 1** candidate with `score == 100`, **AND**
     2. that `voucher_line` also has **exactly 1** `stmt_line` with `score == 100` (no many-to-one or one-to-many tie).
   - Any tied `100`-score pair is intentionally skipped (`skipped_ambiguous += 1`) and left for manual confirmation.
   - Flush (invoking the `before_flush` listener to flip `allocated_amount` and `status = 'RECONCILED'`) and commit.

5. **`allocate_matches(db, payload: AllocateMatchesRequest, company_id=None)`:**
   - Supports **1:1 (`MANUAL`)**, **1:N (`SPLIT`)** (one statement line allocated across multiple voucher lines), and **N:1 (`SPLIT`)** (multiple statement lines each allocating a portion against one voucher line across separate or combined requests).
   - Runs inside `begin_write_transaction(db)`:
     - Load `BankStatementLine` with `selectinload(BankStatementLine.matches)` and `selectinload(BankStatementLine.bank_account)`. Reject if not found (`404`) or `status == 'IGNORED'` (`422`).
     - Validate no duplicate `voucher_line_id` in `payload.allocations` (`422`).
     - Load every referenced `VoucherLine` joined to `Voucher`; verify `Voucher.company_id == company.id`, `Voucher.status == 'POSTED'`, and `VoucherLine.ledger_id == bank_account.ledger_id` (else `422` / `404`).
     - **Mirror Polarity Check:** For every allocation, if `stmt_line.deposit > ZERO` assert `vline.debit_amount > ZERO`; if `stmt_line.withdrawal > ZERO` assert `vline.credit_amount > ZERO`. On violation raise `PolarityMismatchError` (**HTTP `422`**).
     - **Dual Over-Allocation Guard:**
       1. Statement side: `stmt_line.allocated_amount + sum(req.matched_amount) <= stmt_line.line_amount` (else `BankingOverAllocationError`, HTTP `422` — also re-verified by ORM `before_flush` & DB `CHECK`).
       2. Book side: for each `voucher_line_id`, compute current allocated via dialect-safe `SUM(ReconciliationMatch.matched_amount)` and assert `book_allocated + req.matched_amount <= (vline.debit_amount + vline.credit_amount)` (else `BankingOverAllocationError`, HTTP `422`).
     - Determine `match_method`: `MatchMethod.SPLIT` if `len(payload.allocations) > 1` OR `stmt_line.allocated_amount > ZERO` OR `req.matched_amount < stmt_line.line_amount` OR `req.matched_amount < book_line_total`; else `MatchMethod.MANUAL`.
     - Append `ReconciliationMatch` instances to `stmt_line.matches`, `await db.flush()`, `await db.commit()`.

6. **`unmatch_allocation(db, match_id, company_id=None)`:**
   - Inside `begin_write_transaction(db)`:
     - Load `ReconciliationMatch` with `selectinload(ReconciliationMatch.statement_line).selectinload(BankStatementLine.matches)`.
     - Verify `match.company_id == company.id` (else `404`).
     - Remove `match` from `stmt_line.matches` and call `await db.delete(match)`.
     - `await db.flush()` triggers `before_flush`, recalculating `stmt_line.allocated_amount` and transitioning `status` cleanly back to `PARTIAL` or `UNRECONCILED`.
     - `await db.commit()`.

7. **`set_statement_line_ignored(db, statement_line_id, is_ignored: bool, company_id=None)`:**
   - Inside `begin_write_transaction(db)`:
     - Load `BankStatementLine` with `selectinload(BankStatementLine.matches)`.
     - If `is_ignored=True` and `stmt_line.allocated_amount > ZERO`: raise `InvalidReconciliationError` (HTTP `422` — must unmatch first).
     - Set `status = 'IGNORED'` (when `is_ignored=True`) or `'UNRECONCILED'` (when `is_ignored=False`), flush & commit.

8. **`quick_add_and_reconcile(db, statement_line_id, payload: QuickAddVoucherRequest, company_id=None)`:**
   - Single atomic transaction (`begin_write_transaction(db)`):
     - Load `BankStatementLine` with `selectinload(BankStatementLine.matches)` and `selectinload(BankStatementLine.bank_account)`.
     - Verify `status != 'IGNORED'` and `stmt_line.remaining_amount > ZERO` (else HTTP `422`).
     - `bank_amount = stmt_line.remaining_amount` (matches the exact unallocated bank statement amount).
     - Validate `payload.voucher_type in (VoucherType.PAYMENT, VoucherType.RECEIPT, VoucherType.CONTRA)`.
     - Construct balanced double-entry `VoucherLineCreate` list:
       - **Bank leg (strict mirror polarity):**
         - If `stmt_line.deposit > ZERO` (Receipt / Contra IN): Bank ledger `debit_amount = bank_amount`.
         - If `stmt_line.withdrawal > ZERO` (Payment / Contra OUT): Bank ledger `credit_amount = bank_amount`.
       - **Offset legs:**
         - Support `payload.offset_lines` (1 or more lines; or `primary_offset_ledger_id` + optional `secondary_offset_ledger_id` & `secondary_amount` such as Bank Charges on a net receipt!).
         - **Example — Net Receipt Minus Bank Charges:** Bank deposit = `₹9,882.00`. Primary offset: Customer A/c `credit = 10,000.00`; Secondary offset: Bank Charges `debit = 118.00`; Bank leg: HDFC Bank `debit = 9,882.00` $\rightarrow$ $\sum \text{Dr} = 10,000.00 = \sum \text{Cr} = 10,000.00$!
         - **Example — Direct Bank Charge Withdrawal:** Bank withdrawal = `₹590.00`. Bank leg: HDFC Bank `credit = 590.00`; Primary offset: Bank Charges `debit = 590.00`.
       - Call Milestone 2's `create_voucher(db, voucher_payload, company_id=company.id, commit=False)` so all FY-lock, numbering, and 4-layer double-entry invariants execute atomically.
     - Locate the newly created bank `VoucherLine` (`ledger_id == bank_account.ledger_id` and matching mirror polarity).
     - Append `ReconciliationMatch(company_id=company.id, statement_line=stmt_line, voucher_line_id=bank_vline.id, matched_amount=bank_amount, match_method=MatchMethod.MANUAL.value, confidence_score=100)`.
     - `await db.flush()` $\rightarrow$ `await db.commit()` (one atomic commit!). If anything fails, `await db.rollback()` leaves zero orphan vouchers.

9. **`compute_brs(db, bank_account_id, *, as_of_date: date | None = None, company_id=None) -> BrsReportRead`:**
   - Default `as_of_date` to active FY end date or `date.today()` (whichever is relevant; if `as_of_date is None`, use `max(latest_stmt_date, latest_voucher_date, date.today())` bounded by active FY or simply `date.today()` — **standardize default to `date.today()`** unless explicitly passed in query param `as_of_date`).
   - **Step A — `books_balance_signed` (Debit-positive, exact Milestone 2 convention):**
     - Compute `opening_signed(bank_ledger) + SUM(debit_amount) - SUM(credit_amount)` over all `POSTED` vouchers on `bank_account.ledger_id` with `voucher_date <= as_of_date` (reusing `_fetch_posted_sums_by_ledger` / `_opening_signed` from `modules/ledger/service.py`).
     - Expose `books_balance_abs`, `books_balance_dr_cr`, and `books_balance_signed` (positive = favourable Dr balance, negative = Bank Overdraft Cr balance).
   - **Step B — As-of-Date Effective Matched Allocations:**
     - Compute matched sums per `voucher_line_id` and per `statement_line_id` considering ONLY `ReconciliationMatch` rows where **both** `Voucher.voucher_date <= as_of_date` AND `BankStatementLine.txn_date <= as_of_date`. (Guarantees point-in-time accuracy for historical BRS dates!)
   - **Step C — Build All 4 Timing-Difference Schedules (`<= as_of_date`):**
     1. `uncleared_payments` (**Add `+`**): `POSTED` `VoucherLine`s on `bank_account.ledger_id` with `credit_amount > 0` and `voucher_date <= as_of_date` where `unmatched = credit_amount - matched_as_of > ZERO`.
     2. `uncleared_deposits` (**Less `-`**): `POSTED` `VoucherLine`s on `bank_account.ledger_id` with `debit_amount > 0` and `voucher_date <= as_of_date` where `unmatched = debit_amount - matched_as_of > ZERO`.
     3. `direct_bank_credits` (**Add `+`**): `BankStatementLine`s (`status != 'IGNORED'`, `deposit > 0`, `txn_date <= as_of_date`) where `unmatched = deposit - matched_as_of > ZERO`.
     4. `direct_bank_debits` (**Less `-`**): `BankStatementLine`s (`status != 'IGNORED'`, `withdrawal > 0`, `txn_date <= as_of_date`) where `unmatched = withdrawal - matched_as_of > ZERO`.
   - **Step D — Formal BRS Equation:**
     $$\text{computed\_bank\_balance} = \text{books\_balance\_signed} + \sum \text{uncleared\_payments} - \sum \text{uncleared\_deposits} + \sum \text{direct\_bank\_credits} - \sum \text{direct\_bank\_debits}$$
   - **Step E — Statement Comparison & Variance:**
     - Fetch `latest_statement_line`: latest row on `bank_account_id` with `txn_date <= as_of_date` and `closing_balance IS NOT NULL`, ordered by `txn_date DESC, id DESC` `LIMIT 1`.
     - `statement_closing_balance = latest_statement_line.closing_balance` (or `None` if no closing balance imported).
     - `reconciliation_variance = quantize_money(computed_bank_balance - statement_closing_balance)` if `statement_closing_balance is not None` else `None`.
     - `is_reconciled = (reconciliation_variance == ZERO)` when `statement_closing_balance is not None` else `False`.

---

## 4. FastAPI Router & Pydantic v2.14 Schemas

### 4.1 Pydantic Schemas (`backend/app/modules/banking/schemas.py`)
All response models set `model_config = ConfigDict(from_attributes=True)` and serialize every monetary field via `MoneyStr` (exact 4-dp string, e.g. `"125000.5000"`). All request inputs parse via `MoneyInput` (rejecting raw floats).

- **Accounts:**
  - `BankAccountCreate`: `ledger_id: int`, `bank_name: str`, `account_holder_name: str`, `account_number_masked: str`, `ifsc_or_routing_code: str | None = None`, `currency_code: str = "INR"`, `default_csv_preset: CsvPreset = CsvPreset.AUTO`.
  - `BankAccountRead`: all model columns + `ledger_code: str`, `ledger_name: str`, `book_balance: MoneyStr`, `book_dr_cr: DrCr`, `latest_statement_balance: MoneyStr | None`, `unreconciled_count: int`, `reconciliation_variance: MoneyStr | None`.
- **Import:**
  - `ImportStatementResponse`: `bank_account_id: int`, `total_parsed: int`, `inserted_rows: int`, `skipped_duplicates: int`, `auto_reconciled: int`.
- **Statement Lines & Matches:**
  - `MatchAllocationRead`: `id: int`, `statement_line_id: int`, `voucher_line_id: int`, `voucher_id: int`, `voucher_number: str`, `voucher_type: VoucherType`, `voucher_date: date`, `voucher_narration: str`, `matched_amount: MoneyStr`, `match_method: MatchMethod`, `confidence_score: int`, `matched_at: datetime`.
  - `BankStatementLineRead`: all `BankStatementLine` columns + `line_amount: MoneyStr`, `remaining_amount: MoneyStr`, `best_suggestion_score: int | None`, `matches: list[MatchAllocationRead]`.
  - `StatementLinesPageRead`: `total_count: int`, `unreconciled_count: int`, `partial_count: int`, `reconciled_count: int`, `ignored_count: int`, `items: list[BankStatementLineRead]`.
- **Suggestions & Auto-Reconcile:**
  - `MatchCandidateRead`: `voucher_line_id: int`, `voucher_id: int`, `voucher_number: str`, `voucher_type: VoucherType`, `voucher_date: date`, `reference_no: str | None`, `narration: str`, `counterparty_name: str`, `line_amount: MoneyStr`, `already_allocated: MoneyStr`, `remaining_amount: MoneyStr`, `score: int`, `match_reasons: list[str]`.
  - `LineSuggestionsRead`: `statement_line_id: int`, `suggestions: list[MatchCandidateRead]`, `open_book_lines: list[MatchCandidateRead]` (unscored mirror-polarity open book lines for manual/split selection).
  - `AutoReconcileRequest`: `date_window_days: int = Field(default=3, ge=0, le=30)`.
  - `AutoReconcileResponse`: `bank_account_id: int`, `matched_count: int`, `skipped_ambiguous: int`, `matched_ids: list[int]`.
- **Manual / Split Allocation:**
  - `AllocationItemCreate`: `voucher_line_id: int`, `matched_amount: MoneyInput` (`> ZERO`).
  - `AllocateMatchesRequest`: `statement_line_id: int`, `allocations: list[AllocationItemCreate]` (`min_length=1`).
  - `IgnoreStatementLineRequest`: `is_ignored: bool = True`.
- **Quick-Add Voucher:**
  - `QuickAddOffsetLine`: `ledger_id: int`, `debit_amount: MoneyInput = ZERO`, `credit_amount: MoneyInput = ZERO`, `line_narration: str | None = None` (single-sided validator).
  - `QuickAddVoucherRequest`: `voucher_type: Literal["PAYMENT", "RECEIPT", "CONTRA"]`, `voucher_date: date | None = None` (defaults to `stmt_line.txn_date`), `reference_no: str | None = None`, `narration: str | None = None`, `offset_lines: list[QuickAddOffsetLine]` (`min_length=1`).
  - `QuickAddVoucherResponse`: `voucher: VoucherRead`, `statement_line: BankStatementLineRead`.
- **BRS Report:**
  - `BrsBookItemRead`: `voucher_line_id: int`, `voucher_id: int`, `voucher_date: date`, `voucher_number: str`, `voucher_type: VoucherType`, `particulars: str`, `reference_no: str | None`, `narration: str`, `amount: MoneyStr`.
  - `BrsStatementItemRead`: `statement_line_id: int`, `txn_date: date`, `narration: str`, `extracted_ref: str | None`, `payment_mode: PaymentMode | None`, `amount: MoneyStr`.
  - `BrsReportRead`: `bank_account_id: int`, `bank_name: str`, `account_number_masked: str`, `ifsc_or_routing_code: str | None`, `ledger_code: str`, `ledger_name: str`, `as_of_date: date`, `books_balance: MoneyStr`, `books_balance_dr_cr: DrCr`, `books_balance_signed: MoneyStr`, `uncleared_payments: list[BrsBookItemRead]`, `total_uncleared_payments: MoneyStr`, `uncleared_deposits: list[BrsBookItemRead]`, `total_uncleared_deposits: MoneyStr`, `direct_bank_credits: list[BrsStatementItemRead]`, `total_direct_bank_credits: MoneyStr`, `direct_bank_debits: list[BrsStatementItemRead]`, `total_direct_bank_debits: MoneyStr`, `computed_bank_balance: MoneyStr`, `statement_closing_balance: MoneyStr | None`, `latest_statement_date: date | None`, `reconciliation_variance: MoneyStr | None`, `is_reconciled: bool`, `ignored_lines_count: int`.

### 4.2 REST Endpoints (`backend/app/modules/banking/router.py`)
Prefix: `/api/v1/banking`, tags: `["banking"]`. Mount in `backend/app/main.py` via `app.include_router(banking_router)`.

| Method | Path | Query / Body Params | Status | Response Model |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/banking/accounts` | `company_id: int \| None` | `200` | `list[BankAccountRead]` |
| `POST` | `/api/v1/banking/accounts` | Body `BankAccountCreate`, `company_id` | `201` | `BankAccountRead` |
| `POST` | `/api/v1/banking/accounts/{account_id}/import-csv` | Multipart `file: UploadFile`, Form/Query `preset: CsvPreset = AUTO`, `auto_reconcile: bool = False`, `date_window_days: int = 3`, `company_id` | `201` | `ImportStatementResponse` (`413` if $> 5\text{ MB}$, `400` if bad CSV) |
| `GET` | `/api/v1/banking/accounts/{account_id}/statement-lines` | `status: StatementLineStatus \| None`, `from_date`, `to_date`, `search`, `company_id` | `200` | `StatementLinesPageRead` |
| `GET` | `/api/v1/banking/accounts/{account_id}/suggestions` | `statement_line_id: int \| None`, `date_window_days: int = 3`, `company_id` | `200` | `list[LineSuggestionsRead]` |
| `POST` | `/api/v1/banking/accounts/{account_id}/auto-reconcile` | Optional Body `AutoReconcileRequest`, `company_id` | `200` | `AutoReconcileResponse` |
| `POST` | `/api/v1/banking/matches` | Body `AllocateMatchesRequest`, `company_id` | `201` | `BankStatementLineRead` (`422` on polarity or over-allocation) |
| `DELETE` | `/api/v1/banking/matches/{match_id}` | `company_id` | `200` | `BankStatementLineRead` |
| `POST` | `/api/v1/banking/statement-lines/{statement_line_id}/quick-add` | Body `QuickAddVoucherRequest`, `company_id` | `201` | `QuickAddVoucherResponse` |
| `PATCH` | `/api/v1/banking/statement-lines/{statement_line_id}/ignore` | Body `IgnoreStatementLineRequest`, `company_id` | `200` | `BankStatementLineRead` |
| `GET` | `/api/v1/banking/accounts/{account_id}/brs` | `as_of_date: date \| None`, `company_id` | `200` | `BrsReportRead` |
| `GET` | `/api/v1/banking/accounts/{account_id}/brs/export-csv` | `as_of_date: date \| None`, `company_id` | `200` | `StreamingResponse` (`text/csv`, formula-injection sanitized via `sanitize_csv_cell`) |

---

## 5. Idempotent Synthetic Seed & Synthetic HDFC CSV Fixture

### 5.1 Seed Update (`backend/app/seed/dummy_company.py`)
- Idempotently check if a `BankAccount` exists for `(company.id, hdfc_ledger.id)` where `hdfc_ledger.code == "1010"` (`HDFC Bank Current A/c`).
- If absent, insert:
  - `bank_name = "HDFC Bank"`
  - `account_holder_name = "Bharat Hardware & Exports Pvt. Ltd."`
  - `account_number_masked = "XXXXXX4821"`
  - `ifsc_or_routing_code = "HDFC0001234"`
  - `currency_code = "INR"`
  - `default_csv_preset = CsvPreset.HDFC.value`
  - `is_active = True`
- Ensure existing seeded bank vouchers on `1010` (`HDFC Bank Current A/c`) remain untouched in balances (zero regression to Milestone 2/3 tests!). Inspect the exact dates, amounts, and `reference_no` values of the seeded `1010` vouchers so the synthetic CSV fixture aligns cleanly with them.

### 5.2 Synthetic HDFC CSV Fixture (`backend/tests/fixtures/synthetic_hdfc_statement.csv`)
Create a realistic, **100% synthetic** HDFC-style CSV containing:
- **6 preamble metadata lines** (synthetic account holder *Bharat Hardware & Exports Pvt. Ltd.*, masked `XXXXXX4821`, synthetic IFSC `HDFC0001234`, statement period, blank line, `********` divider).
- **Exact HDFC Header Row:** `Date,Narration,Chq./Ref.No.,Value Dt,Withdrawal Amt.,Deposit Amt.,Closing Balance`
- **Row Set (minimum 7–9 synthetic transactions with Indian comma formatting like `"1,25,000.00"` and mathematically consistent running `Closing Balance` starting from HDFC ledger opening balance):**
  1. **Exact 100-score NEFT Receipt match** (deposit matching a seeded `1010` debit voucher's exact amount, date within $\pm 1\text{ d}$, and `HDFCN26...` 16-char UTR in narration/ref).
  2. **Exact 100-score RTGS/IMPS Payment match** (withdrawal matching a seeded `1010` credit voucher's exact amount, date within $\pm 1\text{ d}$, and 12-digit IMPS RRN or 16–22 char UTR).
  3. **UPI Deposit match** (`UPI/CR/628812345678/MEHTA/...`, 12-digit RRN extracted).
  4. **Cheque Withdrawal** (`CLG CHQ PAID - 0000000000451234`, stripped `extracted_ref = "451234"`).
  5. **Split-Deposit Case (1:N):** 1 bank deposit whose amount equals the sum of 2 smaller seeded/test receipt lines (or exercises 1:N split allocation).
  6. **Unmatched Direct Bank Charge (`₹590.00` withdrawal):** `NEFT/SMS/ACCOUNT MAINT CHARGES` — exercises Quick-Add Voucher and BRS Direct Bank Debit schedule.
  7. **Two Genuinely Identical Intra-Day Bank Charges (`₹118.00` each on same date, identical narration & ref):** verifies `occurrence_seq = 1, 2` keeps both rows while re-uploading the same file yields `inserted_rows = 0`.
- **Footer block:** `********` divider line + `"Statement Summary"` + `"This is a computer generated statement..."` disclaimer (must be skipped cleanly by parser).

---

## 6. Frontend Split-Screen Reconciliation Workbench & Printable BRS

### 6.1 Navigation & API Layer
- **`frontend/src/lib/bankingApi.ts`:** Typed fetch wrappers for all 12 `/api/v1/banking/...` routes (using `/api` Vite proxy) + `sanitizeCsvCell(value: string): string` mirroring backend formula-injection protection.
- **`frontend/src/hooks/useBanking.ts`:** TanStack Query v5 hooks (`useBankAccounts`, `useStatementLines`, `useMatchSuggestions`, `useBrsReport`, `useImportBankCsv`, `useAutoReconcile`, `useAllocateMatches`, `useUnmatchAllocation`, `useQuickAddVoucher`, `useToggleIgnoreLine`). Mutations invalidate banking query keys; `useQuickAddVoucher` ALSO invalidates `['dashboard-kpis']`, `['vouchers']`, `['ledgers']`, `['trial-balance']`, `['profit-loss']`, and `['balance-sheet']` so live accounting statements reflect the new voucher instantaneously.
- **Navigation Wiring:**
  - In `AppShell.tsx` & `App.tsx`: render `BankingReconWorkbench` when `activeNav === 'banking'`.
  - In `CommandPalette.tsx` (`Alt+G`): add entries `"Banking & Reconciliation"`, `"Upload Bank Statement CSV"`, and `"Bank Reconciliation Statement (BRS)"`.

### 6.2 Top Sticky BRS Summary & Action Bar (`BankingReconWorkbench.tsx`)
Sticky bar above the workspace (`bg-surface border border-border-subtle rounded-md p-4`):
- **Left Group:**
  - Bank Account `<select>` (shows `HDFC Bank · XXXXXX4821` + IFSC).
  - Segmented View Switcher: **`Reconciliation`** | **`BRS Report`**.
- **Center Metric Strip (compact hairline dividers, `--font-num` tabular-nums):**
  - `Book Balance`: e.g., `₹5,42,100.00 Dr`
  - `Statement Balance`: e.g., `₹5,41,510.00` (or `—` nil when no CSV uploaded)
  - `Unreconciled`: pill badge with count (`4 Pending`)
  - `Variance`: status pill (`CheckCircle2` + `Matched ₹0.00` in `--status-success` / `--status-success-bg`, or `AlertTriangle` + `Variance ₹590.00` in `--status-warning` / `--status-warning-bg`)
- **Right Actions:**
  - Secondary Button: **`Auto-Reconcile`** (triggers `POST /auto-reconcile`, shows toast with matched & skipped ambiguous counts).
  - Primary Button: **`Upload Bank CSV`** (opens `CsvUploadModal.tsx`).

### 6.3 Split-Screen Reconciliation Layout (`BankingReconWorkbench.tsx` + `ReconContextInspector.tsx`)
- **Responsive Grid (Zero Horizontal Page Overflow at `390px`):**
  - Desktop (`lg:` $\ge 1024\text{px}$): 12-column split (`lg:col-span-7` Left Statement Pane + `lg:col-span-5` Sticky Right Context Inspector).
  - Mobile (`390px`): Single-column Left Statement Pane; tapping any statement row opens `ReconContextInspector` inside the existing responsive full-screen `Drawer` primitive (`44px` minimum tap targets).
- **Left Pane — Bank Statement Lines Table (TanStack Table v9):**
  - Status filter pills with counts: `Unreconciled` (default active), `Partial`, `Reconciled`, `Ignored`, `All` + debounced search input.
  - Built with `useTable` + static `tableFeatures({...})` declared outside the component + `<table.FlexRender />` (or reusing `DataTable.tsx` with `selectedRowId` & `onRowActivate`).
  - **Columns:**
    1. `Date` (`DD-MMM-YYYY`, left-aligned, `min-w-[104px]`)
    2. `Narration & Ref`: 1-line truncated narration with full tooltip + inline mono pill for `payment_mode` & `extracted_ref` (e.g., `UPI · 628812345678`)
    3. `Withdrawal (₹)`: right-aligned `font-mono tabular-nums`, `--text-primary` (`—` in `--text-disabled` when `0.00`)
    4. `Deposit (₹)`: right-aligned `font-mono tabular-nums`, `--text-primary` (`—` in `--text-disabled` when `0.00`)
    5. `Status / Match`: semantic `Badge` (always icon + label):
       - `Reconciled` (`CheckCircle2`, `--status-success`)
       - `Partial` (`Clock`, `--status-warning`, shows matched/remaining tooltip)
       - `100% Match` (`Sparkles`/`CheckCircle2`, `--status-success` when `best_suggestion_score === 100`)
       - `Suggested` (`Link2`, `--status-warning` when `60 <= score < 100`)
       - `Ignored` (`EyeOff`, muted)
       - `New` (`PlusCircle`, muted)
  - **Keyboard Interactions (input-safe, disabled when focus is inside `<input>`/`<select>`/`<textarea>`):**
    - `↑` / `↓`: move active statement row cursor and immediately sync Right Pane inspector.
    - `1` / `2` / `3`: switch Right Pane inspector tabs (`Suggested`, `Split`, `Quick-Add`).
    - `Esc`: close mobile drawer or CSV modal.
- **Right Pane — Context Inspector (`ReconContextInspector.tsx`):**
  - **Empty Selection State:** Calm prompt *"Select a bank statement line to inspect matches, split allocations, or quick-add a voucher."*
  - **Selected Line Header Card:** Date, full wrapped narration, copyable `extracted_ref` mono chip, Direction label (`Money In (Deposit)` / `Money Out (Withdrawal)`), Total / Allocated / Remaining figures (`tabular-nums`), and `Ignore` / `Restore` ghost button.
  - **Applied Allocations Section** (shown when `matches.length > 0`): lists each linked voucher (`voucher_number`, `voucher_date`, `matched_amount`, `match_method` badge) with an **`Unmatch`** button (`DELETE /matches/{id}`).
  - **Action Tabs (shown when `status !== 'IGNORED'` and `remaining_amount > 0`):**
    1. **`Suggested Matches` Tab:** Lists ranked `suggestions` from `/suggestions` with score pill (`100%`, `85%`, `60%`), match reason chips, voucher metadata, remaining book amount, and 1-click **`Match`** button (`POST /matches`).
    2. **`Split Allocation` Tab:** Uses `react-hook-form` + `zod` v4 + `BigInt` (`* 10000n` from `frontend/src/lib/decimal.ts`) over open mirror-polarity book voucher lines:
       - Checkbox to include line + editable allocation input (defaults to `min(remainingBank, bookLineRemaining)`).
       - Live sticky allocation bar: `Bank Remaining`, `Allocated Now`, `Leftover` (using `BigInt`).
       - Disables **`Apply Split Match`** if `allocatedNow === 0n` or `allocatedNow > bankRemaining` or any row exceeds its `bookLineRemaining`, displaying explicit inline error message.
    3. **`Quick-Add Voucher` Tab:** Uses `react-hook-form` + `zod` v4 + `BigInt` (`* 10000n`):
       - Voucher Type radio/pills (`PAYMENT` / `RECEIPT` / `CONTRA`, auto-defaulted from withdrawal/deposit).
       - Date (pre-filled `txn_date`), Reference No (pre-filled `extracted_ref || raw_ref_no`), Narration (pre-filled `stmt_line.narration`).
       - Primary Offset Ledger selector (from `/api/v1/ledgers`, excluding the bank's own ledger).
       - Collapsible **`+ Add Bank Charge / Fee Line`** toggle for net settlements (e.g., Party Credit `₹10,000.00` + Bank Charges Debit `₹118.00` = Net Bank Debit `₹9,882.00`), with live `Dr == Cr` BigInt verification pill and **`Post & Reconcile (Ctrl+Enter)`** CTA.

### 6.4 Formal Printable BRS View (`BrsReportView.tsx`)
- Controls bar (hidden in `@media print`): `As of Date` picker, **`Export CSV`** button (sanitized), and **`Print A4 (Ctrl+P)`** button (`window.print()`).
- Formal Print Header (`print:block`): Company Legal Name, GSTIN, Bank Name, Masked Account `XXXXXX4821`, IFSC, `"Bank Reconciliation Statement as on DD-MMM-YYYY"`.
- Structured Accounting Statement Table (`border-collapse`, right-aligned `tabular-nums`, top `1px solid var(--border-strong)` on subtotals, `border-bottom: 3px double var(--border-strong)` on final grand totals per `DESIGN_SYSTEM.md §8.6`):
  1. `Balance as per Books (Ledger Closing)` — `books_balance_signed` (displayed with `Dr`/`Cr` suffix)
  2. `Add: Cheques / Payments Issued but Not Yet Cleared by Bank` — expandable schedule (`total_uncleared_payments`; auto-expanded under `@media print`)
  3. `Less: Cheques / Receipts Deposited but Not Yet Credited by Bank` — expandable schedule (`total_uncleared_deposits`)
  4. `Add: Direct Bank Credits Not Yet Recorded in Books` — expandable schedule (`total_direct_bank_credits`)
  5. `Less: Direct Bank Debits / Charges Not Yet Recorded in Books` — expandable schedule (`total_direct_bank_debits`)
  6. `Computed Balance as per Bank Statement` (bold subtotal row)
  7. `Balance as per Bank Statement (as of <latest_statement_date>)`
  8. `Reconciliation Variance` (double-underlined row + icon/text status pill `Reconciled ₹0.00` or `Variance ₹X.XX`)

---

## 7. Exhaustive Async Pytest Suite (`backend/tests/test_banking_reconciliation.py`)

Reuse `db_session` and `client` fixtures from `backend/tests/conftest.py`. Every monetary assertion MUST compare exact `Decimal` strings (`"0.0000"`, `"125000.5000"`).

| # | Test Function | Exact Scenarios & Mandatory Assertions |
| :--- | :--- | :--- |
| 1 | `test_csv_parser_indian_banks_formats_and_size_guard` | • Parse `synthetic_hdfc_statement.csv` (preamble skip, `********` dividers, disclaimer footer skipped, Indian comma `"1,25,000.50"` $\rightarrow$ `Decimal("125000.5000")`).<br>• Parse inline synthetic SBI (`DD-MMM-YYYY`), ICICI (single `Amount` + `DR`/`CR` flag, reverse-chronological), and Axis (`cp1252` encoded bytes with `£`/smart-dash byte `0x96`) CSVs.<br>• Assert regex extraction: 12-digit UPI RRN, 12-digit IMPS RRN, 16–22 char NEFT/RTGS UTR, zero-stripped Cheque number.<br>• Upload `> 5 MB` payload to `POST /api/v1/banking/accounts/{id}/import-csv` $\rightarrow$ assert **HTTP `413`**.<br>• Assert `sanitize_csv_cell` prefixes `'` on `=CMD\|' /C calc'!A0`, `+SUM(A1:A2)`, `-2+3`, `@SUM(1,2)`. |
| 2 | `test_idempotent_csv_reupload_and_identical_intraday_charges` | • Upload `synthetic_hdfc_statement.csv` containing 2 identical intra-day ₹118.00 charges $\rightarrow$ assert **both** ₹118.00 rows are inserted (`inserted_rows == expected_total`, `skipped_duplicates == 0`).<br>• Re-upload the exact same CSV (and an overlapping slice) $\rightarrow$ assert `inserted_rows == 0` and `skipped_duplicates == expected_total`. |
| 3 | `test_mirror_polarity_enforcement` | • Attempt `POST /api/v1/banking/matches` pairing a Bank Statement `deposit > 0` with a `VoucherLine` having `credit_amount > 0` $\rightarrow$ assert **HTTP `422`** (`error_code == "POLARITY_MISMATCH"`).<br>• Attempt pairing a Bank Statement `withdrawal > 0` with a `VoucherLine` having `debit_amount > 0` $\rightarrow$ assert **HTTP `422`**. |
| 4 | `test_auto_reconcile_unambiguous_vs_ambiguous_tie` | • Create 1 unambiguous 100-score pair (exact amount + within $\pm 3\text{ d}$ + exact UTR ref) AND 2 identical-amount, identical-date, identical-ref book vouchers competing for 1 statement line (score `100` tie).<br>• Call `POST /api/v1/banking/accounts/{id}/auto-reconcile`.<br>• Assert unambiguous pair is committed (`status == "RECONCILED"`, `match_method == "AUTO_REF"`, `confidence_score == 100`) while the tied pair is skipped (`skipped_ambiguous >= 1`, line stays `"UNRECONCILED"`). |
| 5 | `test_split_allocations_and_over_allocation_guards` | • **1:N Split:** Allocate 1 bank deposit (`₹30,000.00`) across 2 book receipt debit lines (`₹18,000.00` + `₹12,000.00`) $\rightarrow$ assert `status == "RECONCILED"`, `allocated_amount == "30000.0000"`, `match_method == "SPLIT"`.<br>• **N:1 Split:** Allocate 2 separate bank deposits (`₹4,000.00` + `₹6,000.00`) against 1 book receipt debit line (`₹10,000.00`) $\rightarrow$ assert both statement lines `RECONCILED`.<br>• **Over-Allocation Guards:** Attempt allocating `> statement_line.remaining_amount` $\rightarrow$ **HTTP `422`**; attempt allocating `> voucher_line.remaining_amount` $\rightarrow$ **HTTP `422`**; verify ORM `before_flush` directly raises `ValueError` on session over-allocation. |
| 6 | `test_quick_add_voucher_atomic_post_and_reconcile` | • Pick unmatched bank charge withdrawal (`₹590.00`). Call `POST /api/v1/banking/statement-lines/{id}/quick-add` with `PAYMENT` offset to an expense ledger.<br>• Assert **HTTP `201`**, statement line transitions to `RECONCILED` (`allocated_amount == "590.0000"`), voucher is `POSTED` and balanced.<br>• Also test net-of-fee Receipt Quick-Add (`Bank Dr 9882` + `Bank Charges Dr 118` = `Customer Cr 10000`).<br>• Call `GET /api/v1/reports/trial-balance` $\rightarrow$ assert `difference == "0.0000"` and `is_balanced is True`. |
| 7 | `test_unmatch_restores_partial_and_unreconciled_state` | • From a 1:N split (`RECONCILED`), `DELETE /api/v1/banking/matches/{first_match_id}` $\rightarrow$ assert line transitions cleanly to `PARTIAL` with exact remaining `allocated_amount`.<br>• Delete the second match $\rightarrow$ assert line transitions to `UNRECONCILED` with `allocated_amount == "0.0000"`. |
| 8 | `test_formal_brs_equation_and_csv_export` | • Construct a state with all 4 timing differences active simultaneously: (a) 1 uncleared payment credit in books, (b) 1 uncleared deposit debit in books, (c) 1 unmatched direct bank credit on statement, (d) 1 unmatched direct bank debit charge on statement, plus matched lines.<br>• Call `GET /api/v1/banking/accounts/{id}/brs?as_of_date=...`.<br>• Assert exact 4-dp arithmetic: `Decimal(books_balance_signed) + Decimal(total_uncleared_payments) - Decimal(total_uncleared_deposits) + Decimal(total_direct_bank_credits) - Decimal(total_direct_bank_debits) == Decimal(computed_bank_balance)` AND `reconciliation_variance == "0.0000"` AND `is_reconciled is True`.<br>• Call `GET /api/v1/banking/accounts/{id}/brs/export-csv` $\rightarrow$ assert `200`, `text/csv`, and zero unsanitized formula-prefix cells. |

---

## 8. Verification Commands, Smoke-Test, Visual QA #2 & Architecture Summary

### 8.1 Backend Migration, Seed & Regression Gate
```bash
cd backend && source .venv/bin/activate

# 1. Generate & apply Milestone 4 migration
alembic revision --autogenerate -m "milestone_4_banking_and_reconciliation"
alembic upgrade head

# 2. Run idempotent seed twice to verify zero duplicate bank accounts
python -m app.seed.dummy_company
python -m app.seed.dummy_company

# 3. Run ENTIRE pytest suite (Milestones 2 + 3 + 4 — zero regressions)
pytest tests/ -v

deactivate && cd ..
```

### 8.2 Frontend Typecheck, Lint, Token Audit & Production Build
```bash
cd frontend

npx tsc --noEmit
npm run lint
npm run build

# Audit: zero raw hex colors in TSX
grep -rnE "#[0-9a-fA-F]{3,8}" src --include="*.tsx" || echo "PASS: Zero raw hex values in TSX"

# Audit: zero legacy TanStack Table v8 or React forwardRef patterns
grep -rnE "useReactTable|getCoreRowModel|forwardRef|defaultProps" src || echo "PASS: Strict React 19.3 + TanStack Table v9"

cd ..
```

### 8.3 Full-Stack Browser Smoke-Test Steps (2 Terminals)
```bash
# Terminal 1 (Backend)
cd backend && source .venv/bin/activate && uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

# Terminal 2 (Frontend)
cd frontend && npm run dev
```
Verify in Brave at `http://localhost:5173`:
1. Navigate to **Banking & BRS** via sidebar AND via `Alt+G` Command Palette.
2. Click **Upload Bank CSV** $\rightarrow$ upload `backend/tests/fixtures/synthetic_hdfc_statement.csv` $\rightarrow$ confirm toast displays `inserted_rows`, `skipped_duplicates = 0`, and `auto_reconciled` count.
3. Re-upload the **exact same CSV** $\rightarrow$ confirm `inserted_rows = 0` and `skipped_duplicates == total_parsed`.
4. Use `↑` / `↓` keys in Left Pane to inspect a suggested match $\rightarrow$ click **Match** $\rightarrow$ confirm line moves to `Reconciled` and Variance updates live.
5. Select an unmatched ₹590.00 bank charge $\rightarrow$ open **Quick-Add Voucher** tab $\rightarrow$ select Indirect Expense ledger $\rightarrow$ press `Ctrl+Enter` $\rightarrow$ verify line becomes `Reconciled` and **Trial Balance** remains `Difference ₹0.00`.
6. Test **Split Allocation** on the split-deposit row (verify BigInt validator blocks over-allocation, then apply valid split) and test **Unmatch** + re-match.
7. Switch to **BRS Report** tab $\rightarrow$ confirm all 4 schedules reconcile `Books ± Timing Items == Bank Closing` (`Variance ₹0.00`), download CSV, and verify `Ctrl+P` Light-Mode A4 print preview.

### 8.4 Visual QA Loop #2 Capture Checklist (`qa-screenshots/` — Gitignored)
Capture 4 screenshots via Brave DevTools (`Ctrl+Shift+M`) into `qa-screenshots/` (NEVER commit to Git):
1. `qa-screenshots/m4-recon-desktop-light-1440.png` — `1440×900`, Light Mode, Split-Screen Workbench with Left Statement Table + Right Inspector showing Suggested Matches & Sticky BRS bar.
2. `qa-screenshots/m4-recon-desktop-dark-split-1440.png` — `1440×900`, Dark Mode, Right Inspector open on **Split Allocation** or **Quick-Add Voucher** tab.
3. `qa-screenshots/m4-brs-desktop-light-1440.png` — `1440×900`, Light Mode, Formal **BRS Report** tab showing itemized timing schedules and double-underlined totals.
4. `qa-screenshots/m4-recon-mobile-light-390.png` — `390×844`, Light Mode, verifying **zero page-level horizontal scroll**, crisp 2-line mobile rows, and full-screen Inspector drawer on tap.

### 8.5 Plain-English Beginner Architecture Summary
- **Streaming Bank Parser (`parser.py`):** Think of bank CSV downloads as messy receipts with 10 lines of letterhead at the top, disclaimers at the bottom, and Indian lakh commas (`1,25,000.50`). Instead of loading heavy data-science tools like `pandas`, our lightweight Python reader scans line by line (capped at 5 MB), finds the real column headers across HDFC/SBI/ICICI/Axis, converts every rupee string directly into an exact 4-decimal `Decimal`, extracts the UTR/UPI/Cheque ID, and stamps every row with a deterministic SHA-256 fingerprint (`row_hash` + `occurrence_seq`) so re-uploading last month's overlapping statement never creates duplicates—while still keeping two genuine same-day ₹118 bank charges.
- **Mirror Polarity & Many-to-Many Matching (`banking.py` + `service.py`):** Banks and business books look at cash from opposite sides of a mirror: money **entering** your bank (`Deposit`) is a **Debit** in your accounting books, and money **leaving** (`Withdrawal`) is a **Credit**. Our scoring engine (`+60` exact amount, `+25` within 3 days, `+15` matching UTR/Cheque) only pairs valid mirror entries, auto-matches unambiguous 100% hits, and uses a `reconciliation_matches` bridge table + ORM `before_flush` safety lock so one bank line can split cleanly across multiple vouchers (1:N or N:1) without ever over-allocating a single paisa.
- **Atomic Quick-Add & Formal BRS:** When the bank deducts an unrecorded bank charge, **Quick-Add** creates the balanced double-entry voucher AND reconciles the bank line inside a single database transaction (either both succeed or both roll back, keeping Trial Balance `diff = 0.0000`). Finally, the **BRS Report** takes your book balance as of any date, adjusts for uncleared payments, uncleared deposits, direct bank credits, and direct bank charges, and proves mathematically why your books match the bank statement down to `₹0.00`.