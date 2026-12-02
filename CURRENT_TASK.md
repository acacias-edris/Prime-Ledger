# CURRENT_TASK.md — Milestone 6 (Domestic India Edition): Multi-Company (`X-Company-Id`), Multi-FY (`Apr-Mar`) & India Automation Engine

> **Agent Execution Contract (`Gemini 4 Hydrogen` · Google Antigravity):**
> 1. Read `AGENTS.md`, `DESIGN_SYSTEM.md`, `TASK_STATE.md`, and this file before modifying code.
> 2. **Strict Domestic India Scope Lock:** Strictly `INR`, Indian Lakh/Crore formatting (`INDIAN_LAKH`), `Apr–Mar` fiscal years, and India GST/TDS/MCA compliance. Do **NOT** create `modules/multicurrency/`, `modules/tax_global/`, Plaid adapters, or any non-Indian seed company.
> 3. **Zero Heavy Daemons / Low RAM (8 GB Linux Mint):** No Redis, no Celery, no Docker, no Pandas, no Playwright. Use lightweight FastAPI triggers + standalone CLI cron runner (`python -m app.modules.automation.run_due`).
> 4. **Zero-Float Money & Model Continuity:** Reuse `Base` (`backend/app/core/database.py`), `MoneyNumeric18_4`, `ZERO`, `quantize_money`, `format_money_str` (`backend/app/core/money.py`), `Company`/`FiscalYear` (`backend/app/models/company.py`), `AccountGroup`/`Ledger`/`Voucher`/`VoucherLine` (`backend/app/models/ledger.py`), and `BankAccount`/`BankStatementLine`/`ReconciliationMatch` (`backend/app/models/banking.py`). Every `CheckConstraint` MUST have an explicit `name="..."`. Register every new model in `backend/app/models/__init__.py` and `backend/alembic/env.py`.
> 5. **2-Strike Error Cap:** If any migration, `pytest`, `npm run lint`, or `npm run build` fails after 2 targeted fixes, STOP immediately and write the full traceback, failing command, and file paths into `ERROR_LOG.md`.
> 6. **Privacy & Git Hygiene:** Never hardcode API keys or real GSTINs. Add optional env vars only to `backend/.env.example`, read them via `pydantic-settings` in `backend/app/core/config.py`, and ensure `backend/uploads/` is in `.gitignore`.

---

## 1. Multi-Company Tenant Isolation (`X-Company-Id`) & Multi-FY Engine

### 1.1 Active Tenant Dependency (`backend/app/core/tenancy.py`)
Create `backend/app/core/tenancy.py` exporting:
```python
async def get_active_company_id(
    x_company_id: int | None = Header(default=None, alias="X-Company-Id"),
    db: AsyncSession = Depends(get_db),
) -> int: ...
```
**Resolution Rules:**
1. If `x_company_id is not None`:
   - Query `SELECT id FROM companies WHERE id = :cid AND is_active = TRUE`.
   - If not found, raise `HTTPException(status_code=404, detail={"error_code": "COMPANY_NOT_FOUND", "message": f"Active company #{x_company_id} not found."})`.
   - Return `x_company_id`.
2. If `x_company_id is None`:
   - Query `SELECT id FROM companies WHERE is_active = TRUE ORDER BY id ASC LIMIT 1`.
   - If no active company exists, raise `HTTPException(status_code=404, detail={"error_code": "NO_ACTIVE_COMPANY", "message": "No active company configured."})`.
   - Return that primary `id` (guarantees 100% backward compatibility with all existing Milestone 2–5 `pytest` suites that omit `X-Company-Id`).

### 1.2 Full-Stack Tenant Isolation Audit
Audit and wire `company_id: int = Depends(get_active_company_id)` into **every** router endpoint across:
- `backend/app/modules/ledger/router.py` & `service.py`
- `backend/app/modules/inventory/router.py` & `service.py`
- `backend/app/modules/invoicing/router.py` & `service.py`
- `backend/app/modules/banking/router.py` & `service.py`
- `backend/app/modules/tax_india/router.py` & `service.py`
- `backend/app/modules/audit/router.py` & `service.py` (if present; or newly created)
- `backend/app/modules/automation/router.py` & services

**Non-Negotiable Cross-Tenant Foreign Key Defense:**
- Every `SELECT`, `UPDATE`, `PATCH`, `DELETE`, and report query MUST include `Model.company_id == company_id`.
- Before inserting/updating any voucher, invoice, stock movement, bank match, rule, or recurring template, verify that every referenced FK (`ledger_id`, `group_id`, `fiscal_year_id`, `item_id`, `godown_id`, `bank_account_id`, `statement_line_id`, `voucher_line_id`, `target_ledger_id`, `ocr_doc_id`) belongs to `company_id`. If any referenced FK belongs to another company or does not exist, reject immediately with HTTP `404` or `422`.

### 1.3 Company & Fiscal Year Management (`backend/app/modules/core/`)
Create `backend/app/modules/core/{__init__.py, schemas.py, service.py, router.py}` and mount `core_router` in `backend/app/main.py`.

#### Safe `FiscalYear` Column Extensions (`backend/app/models/company.py`)
Inspect `FiscalYear` in `backend/app/models/company.py` and extend (only if not already present):
- `lock_date: Mapped[date | None] = mapped_column(Date, nullable=True)` (dates `<= lock_date` are read-only).
- `is_closed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")` (keeps existing `is_locked` synced or treated as `is_closed` for backward compatibility).
- `Company.address: Mapped[str | None] = mapped_column(String(500), nullable=True)` (if not already present).

#### Endpoints (`/api/v1/companies` & `/api/v1/fiscal-years`)
| Method | Endpoint | Contract & Behavior |
| :--- | :--- | :--- |
| `GET` | `/api/v1/companies` | Lists all active Indian companies (`ORDER BY id ASC`) with `id`, `name`, `legal_name`, `gstin`, `state_code`, `base_currency` (`"INR"`), `number_format` (`"INDIAN_LAKH"`), `active_fiscal_year` (`{id, label, start_date, end_date, lock_date, is_closed}`). |
| `POST` | `/api/v1/companies` | Payload: `name`, `legal_name`, `gstin` (optional; validate 15-char Indian Mod-36 checksum if provided), `state_code` (`"01"`..`"38"`), `fy_start_year` (int, e.g., `2026`), `address` (optional). **Atomically bootstraps inside one DB transaction:** (1) `Company` row (`country_code="IN"`, `base_currency="INR"`, `number_format="INDIAN_LAKH"`, `fy_start_month=4`), (2) initial `Apr 1, {fy_start_year}` → `Mar 31, {fy_start_year + 1}` `FiscalYear` (`label=f"FY {y}-{str(y+1)[-2:]}"`), (3) all 28 standard Tally Account Groups, (4) core system ledgers (`Cash-in-Hand`, `Sales Account`, `Purchase Account`, `Output CGST`, `Output SGST`, `Output IGST`, `Input CGST`, `Input SGST`, `Input IGST`, `Round Off`, `Retained Earnings / Reserves & Surplus`), (5) standard Indian GST tax slabs (`0%`, `5%`, `12%`, `18%`, `28%`), and (6) core GST UQC units (`NOS`, `KGS`, `MTR`, `BOX`, `PCS`, `NA`). Returns HTTP `201`. |
| `GET` | `/api/v1/fiscal-years` | Lists all `FiscalYear` rows for active `company_id` (`ORDER BY start_date DESC`). |
| `POST` | `/api/v1/fiscal-years` | Creates a new `Apr-Mar` FY (`fy_start_year: int`) for active `company_id`. Rejects overlapping date ranges (`existing.start_date <= new_end AND existing.end_date >= new_start`) with HTTP `422`. |
| `PATCH` | `/api/v1/fiscal-years/{id}/lock` | Payload: `{ lock_date: date | None, is_closed: bool | None, reason: str | None }`. Updates FY lock state, records an `audit_logs` event (`action_type="LOCK"`, `entity_type="FISCAL_YEAR"`), and returns updated FY. |
| `POST` | `/api/v1/fiscal-years/{id}/carry-forward` | Payload: `{ target_fiscal_year_id: int | None }` (if omitted, resolves or creates FY N+1). **Idempotent Year-End Carry-Forward Algorithm:**<br>1. Compute exact closing balances for all `POSTED` vouchers in FY N (plus FY N opening balances) for every `ASSET`, `LIABILITY`, and `EQUITY` ledger.<br>2. Compute FY N P&L Net Profit/Loss (`Total Income - Total Expense`) and roll it into the company's `Retained Earnings / Reserves & Surplus` (`EQUITY`) ledger.<br>3. Upsert opening balances for FY N+1 (either via a dedicated `FiscalYearOpeningBalance` table if preferred, or by posting/updating a single deterministic `JOURNAL` opening voucher dated `FY_N+1.start_date` with `reference_no = f"OPENING-CF:{source_fy.id}"` — **prefer idempotent Opening Journal Voucher** dated `FY_N+1.start_date` so existing `opening_balance` on `Ledger` is never mutated destructively and FY N reports remain 100% intact!).<br>4. Verify `SUM(Opening Dr) == SUM(Opening Cr)` to 4 decimal places (`0.0000` diff), log `audit_logs`, and return `{source_fy_id, target_fy_id, opening_voucher_id, net_profit_transferred, total_opening_dr, total_opening_cr, difference: "0.0000"}`. |

#### Period Lock Enforcement Across Services
Verify that `create_voucher`, `update_voucher`, `cancel_voucher`, `create_invoice`, `update_invoice`, `cancel_invoice`, and `quick_add_and_reconcile` all check:
- If `fy.is_closed or fy.is_locked`: raise HTTP `422` (`PERIOD_CLOSED`).
- If `fy.lock_date is not None and txn_date <= fy.lock_date`: raise HTTP `422` (`PERIOD_LOCKED`, message includes `lock_date`).

### 1.4 Second Synthetic Indian Seed Company (`backend/app/seed/dummy_company.py`)
Extend `dummy_company.py` idempotently (safe to re-run with zero duplicates) to seed a second synthetic Indian company alongside *"Bharat Hardware & Exports Pvt. Ltd."* (State `09` UP):
- **Name:** `"Deccan Precision Components Pvt. Ltd."`
- **State Code:** `"27"` (Maharashtra)
- **Synthetic Placeholder GSTIN:** `"27AAACD1234F1Z5"` (ensure valid Mod-36 check digit via existing GSTIN validator helper; clearly synthetic)
- **Fiscal Year:** `FY 2026-27` (`2026-04-01` → `2027-03-31`)
- **Bootstrap:** Reuse the exact `bootstrap_indian_company(...)` service function from `modules/core/service.py`, plus 1 bank ledger (`ICICI Bank Current A/c`, masked `XXXXXX7712`), 1 customer (`Sahyadri Auto Systems Pvt. Ltd.`, State `27`), 1 vendor (`Pune Alloy Steels`, State `27`), and 3–4 balanced sample vouchers so live Company Switcher testing shows completely distinct books immediately.

---

## 2. Database Models & Alembic Migration

### 2.1 Audit Log Check (`backend/app/models/audit.py`)
- **Inspect first:** Check whether `backend/app/models/audit.py` and `backend/app/modules/audit/` already exist in the repo.
  - **If they exist:** Reuse them directly. Audit every query in `modules/audit/` to ensure strict `company_id == active_company_id` filtering, and wire `record_audit_event(...)` into FY lock/carry-forward, bank rule batch approval, recurring voucher creation, and OCR draft conversion.
  - **If they do NOT exist:** Create `AuditLog` (`audit_logs`) with columns `id`, `audit_uuid`, `company_id` (FK `companies.id`), `entity_type`, `entity_id`, `entity_ref`, `version_seq`, `action_type` (`CHECK IN ('CREATE','UPDATE','CANCEL','LOCK','RECLASSIFY')`), `actor_email`, `effective_date`, `logged_at_utc`, `reason`, `before_json`, `after_json`, `field_diffs_json`, `prev_record_hash` (`CHAR(64)`), `record_hash` (`CHAR(64)`), SQLite `BEFORE UPDATE` / `BEFORE DELETE` abort triggers (`RAISE(ABORT, 'MCA Rule 3(1): audit_logs is strictly append-only')`), and `GET /api/v1/audit-logs` + `GET /api/v1/audit-logs/verify-chain`.

### 2.2 Safe Column Extensions on `Voucher` (`backend/app/models/ledger.py`)
Add nullable columns (only if not already present):
- `source_ocr_doc_id: Mapped[int | None] = mapped_column(ForeignKey("ocr_documents.id", ondelete="SET NULL", use_alter=True, name="fk_vouchers_source_ocr_doc_id"), nullable=True, index=True)`
- `source_recurring_id: Mapped[int | None] = mapped_column(ForeignKey("recurring_templates.id", ondelete="SET NULL", use_alter=True, name="fk_vouchers_source_recurring_id"), nullable=True, index=True)`
- `idempotency_key: Mapped[str | None] = mapped_column(String(120), nullable=True)` with partial unique index `uq_vouchers_company_idempotency_key` on `(company_id, idempotency_key) WHERE idempotency_key IS NOT NULL`.

### 2.3 Automation Models (`backend/app/models/automation.py`)
Create `backend/app/models/automation.py` reusing `Base`, `MoneyNumeric18_4`, `ZERO`:

1. **`CategorizationRule` (`categorization_rules`):**
   - `id: Mapped[int]` (PK)
   - `company_id: Mapped[int]` (FK `companies.id`, `ondelete="RESTRICT"`, indexed)
   - `name: Mapped[str]` (`String(120)`, not null)
   - `priority: Mapped[int]` (`Integer`, default `100`, not null — lower runs first)
   - `direction: Mapped[str]` (`String(10)`, default `"ANY"`, not null)
   - `match_field: Mapped[str]` (`String(16)`, default `"NARRATION"`, not null)
   - `match_operator: Mapped[str]` (`String(16)`, default `"CONTAINS"`, not null)
   - `match_pattern: Mapped[str]` (`String(200)`, not null)
   - `min_amount: Mapped[Decimal | None]` (`MoneyNumeric18_4`, nullable)
   - `max_amount: Mapped[Decimal | None]` (`MoneyNumeric18_4`, nullable)
   - `target_ledger_id: Mapped[int]` (FK `ledgers.id`, `ondelete="RESTRICT"`, indexed)
   - `default_gst_rate: Mapped[Decimal | None]` (`MoneyNumeric18_4`, nullable)
   - `is_reverse_charge: Mapped[bool]` (`Boolean`, default `False`, not null)
   - `narration_template: Mapped[str | None]` (`String(255)`, nullable)
   - `hit_count: Mapped[int]` (`Integer`, default `0`, not null)
   - `is_active: Mapped[bool]` (`Boolean`, default `True`, not null)
   - `created_at: Mapped[datetime]` (`DateTime(timezone=True)`, default UTC now)
   - **Named `CheckConstraint`s:**
     - `ck_cat_rules_valid_direction`: `"direction IN ('DEBIT','CREDIT','ANY')"`
     - `ck_cat_rules_valid_field`: `"match_field IN ('NARRATION','REFERENCE','ANY')"`
     - `ck_cat_rules_valid_operator`: `"match_operator IN ('CONTAINS','STARTS_WITH','EXACT','REGEX')"`
     - `ck_cat_rules_amount_bounds`: `"min_amount IS NULL OR max_amount IS NULL OR min_amount <= max_amount"`
     - `ck_cat_rules_non_negative_hits`: `"hit_count >= 0"`

2. **`RecurringTemplate` (`recurring_templates`):**
   - `id: Mapped[int]` (PK)
   - `company_id: Mapped[int]` (FK `companies.id`, `ondelete="RESTRICT"`, indexed)
   - `name: Mapped[str]` (`String(120)`, not null)
   - `voucher_type: Mapped[str]` (`String(24)`, not null)
   - `frequency: Mapped[str]` (`String(16)`, not null)
   - `interval_count: Mapped[int]` (`SmallInteger`, default `1`, not null)
   - `day_of_month: Mapped[int | None]` (`SmallInteger`, nullable)
   - `start_date: Mapped[date]` (`Date`, not null)
   - `end_date: Mapped[date | None]` (`Date`, nullable)
   - `next_run_date: Mapped[date]` (`Date`, not null)
   - `last_run_date: Mapped[date | None]` (`Date`, nullable)
   - `auto_post: Mapped[bool]` (`Boolean`, default `False`, not null)
   - `template_payload_json: Mapped[str]` (`Text`, not null — JSON string of validated voucher lines with exact 4-dp decimal strings + narration)
   - `is_active: Mapped[bool]` (`Boolean`, default `True`, not null)
   - `created_at: Mapped[datetime]` (`DateTime(timezone=True)`, default UTC now)
   - **Named `CheckConstraint`s & Index:**
     - `ck_recurring_valid_vtype`: `"voucher_type IN ('JOURNAL','PAYMENT','RECEIPT','SALES','PURCHASE')"`
     - `ck_recurring_valid_freq`: `"frequency IN ('DAILY','WEEKLY','MONTHLY','QUARTERLY','ANNUAL')"`
     - `ck_recurring_positive_interval`: `"interval_count >= 1"`
     - `ck_recurring_valid_dom`: `"day_of_month IS NULL OR (day_of_month >= 1 AND day_of_month <= 31)"`
     - `ix_recurring_due`: `Index("ix_recurring_due", "is_active", "next_run_date", "company_id")`

3. **`OcrDocument` (`ocr_documents`):**
   - `id: Mapped[int]` (PK)
   - `company_id: Mapped[int]` (FK `companies.id`, `ondelete="RESTRICT"`, indexed)
   - `file_name: Mapped[str]` (`String(255)`, not null)
   - `mime_type: Mapped[str]` (`String(64)`, not null)
   - `file_size_bytes: Mapped[int]` (`Integer`, not null)
   - `file_sha256: Mapped[str]` (`String(64)`, not null)
   - `storage_path: Mapped[str]` (`String(512)`, not null)
   - `status: Mapped[str]` (`String(20)`, default `"UPLOADED"`, not null)
   - `ocr_provider: Mapped[str]` (`String(32)`, default `"MOCK"`, not null)
   - `extracted_json: Mapped[str | None]` (`Text`, nullable)
   - `confidence_score: Mapped[Decimal | None]` (`MoneyNumeric18_4`, nullable)
   - `error_message: Mapped[str | None]` (`Text`, nullable)
   - `linked_voucher_id: Mapped[int | None]` (FK `vouchers.id`, `ondelete="SET NULL"`, nullable)
   - `linked_invoice_id: Mapped[int | None]` (FK `invoices.id`, `ondelete="SET NULL"`, nullable)
   - `created_at: Mapped[datetime]` (`DateTime(timezone=True)`, default UTC now)
   - **Constraints & Indexes:**
     - `UniqueConstraint("company_id", "file_sha256", name="uq_ocr_company_sha256")`
     - `ck_ocr_valid_mime`: `"mime_type IN ('application/pdf','image/jpeg','image/png','image/webp')"`
     - `ck_ocr_valid_size`: `"file_size_bytes > 0 AND file_size_bytes <= 10485760"`
     - `ck_ocr_valid_status`: `"status IN ('UPLOADED','NEEDS_REVIEW','CONVERTED','FAILED','ARCHIVED')"`
     - `ck_ocr_valid_provider`: `"ocr_provider IN ('MOCK','EXTERNAL_VISION')"`
     - `ix_ocr_company_status`: `Index("ix_ocr_company_status", "company_id", "status", "created_at")`

### 2.4 Model Registration & Migration
- Import `CategorizationRule`, `RecurringTemplate`, `OcrDocument` in `backend/app/models/__init__.py` and `backend/alembic/env.py`.
- Generate a clean Alembic migration (`alembic revision --autogenerate -m "milestone_6_multi_company_and_automation"`) using `render_as_batch=True`. Verify `upgrade` and `downgrade` run cleanly on SQLite.

---

## 3. Explainable Bank Auto-Categorization Rules Engine (`backend/app/modules/automation/rules_service.py`)

### 3.1 Matching Algorithm
- Fetch active rules for `company_id` ordered deterministically: `ORDER BY priority ASC, id ASC`.
- **Regex Safety:** On rule create/update, if `match_operator == "REGEX"`, enforce `len(match_pattern) <= 120` and compile with `re.compile(match_pattern, re.IGNORECASE)`; on `re.error` or length breach, return HTTP `422`.
- **Evaluation against a `BankStatementLine`:**
  1. `direction`: `"DEBIT"` requires `line.withdrawal > 0`; `"CREDIT"` requires `line.deposit > 0`; `"ANY"` matches either.
  2. `min_amount` / `max_amount`: compare against `line.line_amount` (`withdrawal + deposit`).
  3. `match_field`: `"NARRATION"` → `[line.narration]`, `"REFERENCE"` → `[line.raw_ref_no, line.extracted_ref or ""]`, `"ANY"` → all of them.
  4. `match_operator`: case-insensitive `CONTAINS`, `STARTS_WITH`, `EXACT`, or `REGEX` (`re.search`).
  5. First matching rule wins. Build an explicit human-readable explanation string:
     `f"Rule #{rule.priority}: {rule.match_field.title()} {rule.match_operator.lower().replace('_', ' ')} '{rule.match_pattern}' -> {rule.target_ledger.name}"`

### 3.2 REST Endpoints (`/api/v1/automation/rules`)
- `GET /api/v1/automation/rules`: list rules for active `company_id` ordered by `priority ASC, id ASC`.
- `POST /api/v1/automation/rules`: create rule (verify `target_ledger_id` belongs to `company_id`).
- `PATCH /api/v1/automation/rules/{id}` & `DELETE /api/v1/automation/rules/{id}`: update or soft-delete (`is_active=False` or hard delete if unused).
- `POST /api/v1/automation/rules/dry-run`: accepts either `{ rule_id: int, bank_account_id: int | None }` OR an unsaved draft rule payload; evaluates against `UNRECONCILED` `BankStatementLine` rows for `company_id` and returns `{ matched_count, previews: [{ statement_line_id, txn_date, narration, amount, direction, target_ledger_id, target_ledger_name, explanation }] }`.
- `POST /api/v1/automation/rules/apply-batch`: accepts `{ items: [{ statement_line_id: int, rule_id: int }] }`. **Never auto-posts silently** — only executes on explicit user submission. For each pair inside a single transaction:
  - Validates both belong to `company_id` and statement line is `UNRECONCILED`.
  - Calls Milestone 4's `quick_add_and_reconcile` (creating a balanced `PAYMENT` for withdrawal or `RECEIPT` for deposit against `rule.target_ledger_id`, plus Input GST split if `default_gst_rate` is set), transitions line to `RECONCILED`, increments `rule.hit_count += 1`, and records an `audit_logs` entry.

### 3.3 Banking Workbench Integration (`backend/app/modules/banking/service.py`)
Update `GET /api/v1/banking/accounts/{id}/suggestions`:
- For each `UNRECONCILED` statement line, in addition to existing voucher match candidates, run `match_top_rule_for_line(db, company_id, line)`.
- Attach nullable `suggested_rule: { rule_id, rule_name, target_ledger_id, target_ledger_name, explanation, default_gst_rate }` to the response schema so `BankingReconWorkbench` can render a 1-click explainable rule chip.

---

## 4. Idempotent Recurring Voucher Engine (`backend/app/modules/automation/recurring_service.py` & `run_due.py`)

### 4.1 Exact Date-Advancement Logic
Implement `advance_next_run_date(current_run: date, frequency: str, interval_count: int, day_of_month: int | None) -> date`:
- `DAILY`: `current_run + timedelta(days=interval_count)`
- `WEEKLY`: `current_run + timedelta(weeks=interval_count)`
- `MONTHLY` / `QUARTERLY` (`* 3`) / `ANNUAL` (`* 12`): add `months` cleanly and clamp target day to `min(day_of_month or current_run.day, calendar.monthrange(target_year, target_month)[1])`.
  - Example: `day_of_month = 31` advancing from `2026-01-31` → `2026-02-28` (non-leap) or `2028-02-29` (leap) → `2026-03-31` → `2026-04-30`.

### 4.2 Idempotent Execution (`run_due_templates`)
For each active `RecurringTemplate` with `next_run_date <= as_of_date` (and `end_date is None or next_run_date <= end_date`):
1. Compute deterministic `idempotency_key = f"recurring:{template.id}:{run_date.isoformat()}"`.
2. Check if a `Voucher` with `(company_id, idempotency_key)` already exists. If yes, skip creation and only ensure `next_run_date` is advanced past `run_date`.
3. Parse `template_payload_json`, verify lines balance (`SUM(Dr) == SUM(Cr)`), create voucher with `status = "POSTED" if template.auto_post else "DRAFT"`, `source_recurring_id = template.id`, `idempotency_key = idempotency_key`.
4. Update `template.last_run_date = run_date` and `template.next_run_date = advance_next_run_date(...)` in the same transaction. If `end_date` is exceeded, set `is_active = False`.

### 4.3 REST Endpoints & Standalone CLI Runner
- `GET / POST /api/v1/automation/recurring`, `PATCH / DELETE /api/v1/automation/recurring/{id}`
- `POST /api/v1/automation/recurring/run-due`: optional body `{ as_of_date: date | None }` (defaults to `date.today()`); returns `{ processed_templates, created_vouchers, skipped_existing, voucher_ids }`.
- **CLI Entry Point (`backend/app/modules/automation/run_due.py`):**
  - Invocable via `python -m app.modules.automation.run_due [--as-of YYYY-MM-DD] [--company-id ID]`.
  - Loops over all active companies (or specified `company_id`), runs `run_due_templates`, prints structured JSON summary, and exits `0` (0 MB idle RAM; cron/systemd-ready).

---

## 5. Human-in-the-Loop OCR GST Bill Inbox (`backend/app/modules/automation/ocr_service.py`)

### 5.1 Pluggable `OcrAdapter` Interface
Define `class OcrAdapter(ABC)` with `async def extract(self, file_bytes: bytes, file_name: str, mime_type: str) -> ExtractedGstBillSchema`:
- **`MockOcrAdapter` (default when `OCR_API_KEY` is unset):**
  - Deterministically generates a realistic synthetic Indian GST purchase bill from `sha256(file_bytes)` + `file_name`: synthetic supplier name (e.g., `"Western Industrial Fasteners"`), valid synthetic 15-char GSTIN, invoice number (e.g., `"WIF/26-27/0412"`), invoice date, place of supply state code, 1–2 line items with HSN (`"7318"`), UQC (`"NOS"`), qty, rate, taxable value, and CGST/SGST (9%+9%) or IGST (18%), `confidence_score = Decimal("0.9400")`.
- **`ExternalVisionOcrAdapter`:**
  - Reads `settings.ocr_api_key` and `settings.ocr_api_url` from `config.py` (`.env`).
  - If key is missing, raises `OcrConfigurationError` (HTTP `503`, never crashes startup).
  - Sends multipart/base64 request via `httpx.AsyncClient(timeout=30.0)` and validates the returned JSON strictly through `ExtractedGstBillSchema` (Pydantic v2, exact `Decimal` strings) before persisting.

### 5.2 Upload Security & Endpoints (`/api/v1/automation/ocr/...`)
- **`POST /api/v1/automation/ocr/upload`:**
  1. Stream-read file with strict ceiling `10 * 1024 * 1024` bytes (`10 MB`); exceed → HTTP `413`.
  2. Validate BOTH declared `content_type` AND leading magic bytes:
     - PDF: `b"%PDF-"`
     - JPEG: `b"\xff\xd8\xff"`
     - PNG: `b"\x89PNG\r\n\x1a\n"`
     - WebP: `b"RIFF"` at offset 0 and `b"WEBP"` at offset 8
     - Mismatch or disallowed type (e.g. `.exe`, `.html`) → HTTP `415`.
  3. Compute `file_sha256`. Check `(company_id, file_sha256)` uniqueness → duplicate returns HTTP `409`.
  4. Sanitize filename (`re.sub(r"[^A-Za-z0-9._-]", "_", Path(filename).name)`) and save strictly inside `backend/uploads/company_{company_id}/{uuid4().hex}_{safe_name}` (verify resolved path is inside `uploads_root`).
  5. Run active `OcrAdapter`, store `extracted_json`, set `status = "NEEDS_REVIEW"`, return `OcrDocumentResponse` (HTTP `201`).
- **`GET /api/v1/automation/ocr/documents`:** paginated list filterable by `status`.
- **`GET /api/v1/automation/ocr/documents/{id}/file`:** verifies `doc.company_id == company_id`, returns `FileResponse(doc.storage_path, media_type=doc.mime_type)` for side-by-side preview & X-Ray Drawer.
- **`PATCH /api/v1/automation/ocr/documents/{id}`:** updates accountant-edited `extracted_json` fields or sets `status = "ARCHIVED"`.
- **`POST /api/v1/automation/ocr/documents/{id}/create-draft`:**
  - Payload: `{ vendor_ledger_id: int, expense_ledger_id: int, voucher_date: date | None, narration: str | None }`.
  - Validates both ledgers belong to `company_id`.
  - Builds a balanced **`DRAFT`** `PURCHASE` voucher:
    - Dr `expense_ledger_id` (taxable amount)
    - Dr `Input CGST` + Dr `Input SGST` (if intra-state) OR Dr `Input IGST` (if inter-state)
    - Cr `vendor_ledger_id` (grand total = taxable + GST)
  - Sets `voucher.status = "DRAFT"`, `voucher.source_ocr_doc_id = doc.id`, updates `doc.linked_voucher_id = voucher.id` and `doc.status = "CONVERTED"`.
  - **Never auto-posts to `POSTED`** (so Trial Balance is unaffected until the accountant explicitly reviews and posts).

---

## 6. India-Only Sandbox Feed & Filing Adapters (`backend/app/modules/automation/adapters/`)

Add optional settings to `backend/app/core/config.py` and `backend/.env.example`:
`OCR_API_KEY`, `OCR_API_URL`, `SETU_CLIENT_ID`, `SETU_CLIENT_SECRET`, `SETU_WEBHOOK_SECRET`, `GSP_API_KEY`.

1. **`setu_aa_adapter.py` (`SetuAccountAggregatorAdapter`):**
   - `initiate_consent(company_id, bank_account_id)` → returns sandbox consent handle & status (`"SANDBOX_ACTIVE"` when `SETU_CLIENT_ID` is unset).
   - `sync_fi_transactions(db, company_id, bank_account_id)` → generates/fetches deterministic RBI AA v2 FI transactions (debit/credit with UTR/UPI narration), computes `compute_statement_row_hash(...)`, and inserts idempotent `BankStatementLine` rows (`source_type="CSV"` or extend CHECK to include `"SETU_AA"` — **extend `BankStatementLine` `valid_source_type` CHECK to `('CSV','OFX','SETU_AA')`** in the M6 migration!).
   - `verify_webhook_signature(payload: bytes, signature_header: str) -> bool`: HMAC-SHA256 using `settings.setu_webhook_secret` (`hmac.compare_digest`).
2. **`india_gsp_adapter.py` (`IndiaGspFilingAdapter`):**
   - `request_otp(gstin)`, `lookup_gstin_status(gstin)` (validates 15-char Indian GSTIN regex + Mod-36 checksum; returns structured sandbox taxpayer profile with `status="ACTIVE"`, `state_code`, `mode="SANDBOX"`), `push_gstr1_sandbox(period, payload)`, `pull_gstr2b_sandbox(period)`.
3. **Endpoints:**
   - `GET /api/v1/automation/integrations/status` → returns connection mode (`"SANDBOX"` vs `"LIVE_CONFIGURED"`) for OCR, Setu AA, and India GSP (never returning raw secrets).
   - `POST /api/v1/automation/integrations/setu/sync-sandbox/{bank_account_id}` → runs idempotent sandbox FI sync and returns `{ inserted_rows, skipped_duplicates }`.
   - `POST /api/v1/automation/integrations/gsp/gstin-lookup/{gstin}` → validates and returns sandbox taxpayer metadata (HTTP `422` on invalid GSTIN format/checksum).

---

## 7. Unified Glass-Box X-Ray Endpoint (`GET /api/v1/vouchers/{id}/xray`)

Add `GET /api/v1/vouchers/{id}/xray` in `backend/app/modules/ledger/router.py` (scoped strictly to `company_id`):
- Single round-trip response returning:
  1. `voucher`: full header (`id`, `voucher_number`, `voucher_type`, `voucher_date`, `status`, `narration`, `reference_no`, `version_seq`, `source_ocr_doc_id`, `source_recurring_id`) + balanced `lines` (with `ledger_name`, `ledger_code`, `debit_amount`, `credit_amount`).
  2. `ocr_document`: nullable `{ id, file_name, mime_type, status, confidence_score, preview_url: f"/api/v1/automation/ocr/documents/{id}/file", extracted_json }`.
  3. `audit_history`: chronological list of `audit_logs` rows for `(company_id, entity_type="VOUCHER", entity_id=voucher.id)` with `version_seq`, `action_type`, `actor_email`, `logged_at_utc`, `reason`, `field_diffs_json`.
  4. `gstr2b_status`: nullable `{ match_status, supplier_gstin, portal_taxable_value, books_taxable_value, ims_action }` if linked to a purchase invoice/voucher in `gstr2b_records`.

---

## 8. Frontend Multi-Company Switcher, Automation Center & X-Ray Drawer

**Strict Frontend Guardrails:** React 19.3 (no `forwardRef`), Tailwind CSS v4.3.5 using ONLY `DESIGN_SYSTEM.md` CSS variables (zero raw hex colors), TanStack Table v9 (`useTable` + static `tableFeatures({...})` + `<table.FlexRender />`), reusable `LedgerCombobox` / `Drawer` primitives, `react-hook-form` + `zod` v4.

1. **API Client (`frontend/src/lib/api.ts`):**
   - Store `activeCompanyId` in `localStorage` (`"lp_active_company_id"`).
   - Automatically attach `X-Company-Id: <id>` header to every `fetch` request when set.
   - Export `setActiveCompanyId(id)` helper; when switched, call `queryClient.invalidateQueries()` so all dashboards, ledgers, reports, and workbenches refresh atomically for the newly selected Indian company.
2. **Topbar `CompanySwitcher.tsx` (`frontend/src/components/layout/CompanySwitcher.tsx`):**
   - Renders active company name, 2-digit State badge (e.g., `UP · 09` or `MH · 27`), and active `FY 2026–27` pill.
   - Dropdown menu:
     - Instant switch between active Indian companies (*Bharat Hardware & Exports Pvt. Ltd.* ↔ *Deccan Precision Components Pvt. Ltd.*).
     - **`+ New Indian Company`** modal (name, legal name, state code, optional GSTIN, FY start year) → calls `POST /api/v1/companies` and switches directly into the new company.
     - **`Fiscal Years & Period Lock`** drawer → lists company FYs, allows creating next `Apr–Mar` FY, setting `lock_date` / toggling `is_closed`, and clicking **"Carry Forward Closing Balances"** with live balanced confirmation banner.
3. **Automation Center (`frontend/src/features/automation/AutomationPage.tsx`):**
   - Wire into `AppShell` sidebar (`Automation`) and `Alt+G` Command Palette.
   - 4 tabs:
     1. **OCR Bill Inbox:** Drag-and-drop upload (`<= 10 MB`), TanStack Table v9 queue (`NEEDS_REVIEW`, `CONVERTED`, `ARCHIVED`), and split-screen Review Drawer showing uploaded PDF/image (`<iframe>`/`<img>` from `/file` endpoint) beside editable supplier/GSTIN/date/taxable/GST fields + `LedgerCombobox` (Vendor & Expense) + **"Create Draft Voucher"** CTA.
     2. **Bank Rules:** Priority-ordered rules table, Create/Edit Rule drawer (`LedgerCombobox`), **"Dry-Run Test"** preview drawer showing matched unreconciled bank lines + trigger reason, and **"Manual-Only Mode"** toggle (persisted in `localStorage`). Also update `BankingReconWorkbench.tsx` to display explainable rule chips (`Rule #1: ...`) with 1-click approve (hidden when Manual-Only Mode is ON).
     3. **Recurring Vouchers:** Templates table with frequency & `next_run_date` pills, Create Template drawer (`LedgerCombobox` lines with live Dr == Cr check), and 1-click **"Run Due Vouchers"** button.
     4. **India Feeds & Filing:** Status cards for **Setu RBI Account Aggregator (Sandbox)** (with 1-click **"Sync Sandbox Feed"** button) and **India GSP Filing (Sandbox)** (with interactive **"Verify GSTIN"** lookup input).
4. **Glass-Box `XRayDrawer.tsx` (`frontend/src/components/XRayDrawer.tsx`):**
   - Accessible via an `X-Ray` icon button on Day Book rows, Ledger Statement rows, and Invoices.
   - Fetches `GET /api/v1/vouchers/{id}/xray` and renders in one `Drawer`:
     - Exact Dr/Cr `voucher_lines` table (`tabular-nums`, balanced pill).
     - Side-by-side attached OCR bill preview (when `ocr_document` is present).
     - GSTR-2B match status badge (when present).
     - Chronological MCA Edit Log version diffs.

---

## 9. Comprehensive Async Pytest Suite (`backend/tests/test_domestic_m6_multi_company_and_automation.py`)

Write an isolated async pytest suite (reusing `conftest.py` test client & DB fixtures) with exact assertions proving:

1. **`test_strict_multi_company_tenant_isolation`:**
   - `POST /api/v1/companies` creates Company B (*"Deccan Precision Components Pvt. Ltd."*, state `27`, FY `2026-27`) and verifies 28 Tally account groups + core GST slabs + system ledgers + FY were atomically bootstrapped.
   - Querying `/api/v1/ledgers`, `/api/v1/vouchers`, and `/api/v1/banking/accounts` with `X-Company-Id: <Company A>` NEVER returns any Company B record.
   - Posting a voucher under `X-Company-Id: <Company A>` referencing a `ledger_id` belonging to Company B returns HTTP `404` or `422`.
   - Omitting `X-Company-Id` cleanly falls back to Company A.
2. **`test_multi_fy_lock_and_carry_forward`:**
   - `PATCH /api/v1/fiscal-years/{fy_id}/lock` sets `lock_date = "2026-06-30"`.
   - Attempting to post or edit a voucher dated `2026-06-15` returns HTTP `422`; posting a voucher dated `2026-07-01` succeeds (`201`).
   - Creating `FY 2027-28` (`2027-04-01` → `2028-03-31`) and calling `POST /api/v1/fiscal-years/{fy_26_27_id}/carry-forward` transfers `ASSET`/`LIABILITY`/`EQUITY` closing balances + P&L Net Profit into `Retained Earnings`, asserting `total_opening_dr == total_opening_cr` and `difference == "0.0000"`. Calling `carry-forward` a second time is idempotent (no duplicate opening voucher).
3. **`test_bank_categorization_rules_engine`:**
   - Creating a rule with an invalid `REGEX` (`"[unclosed"`) returns HTTP `422`.
   - Creating two overlapping rules with priorities `10` and `50`, running `POST /api/v1/automation/rules/dry-run` proves priority `10` wins and returns the exact explanation string.
   - `POST /api/v1/automation/rules/apply-batch` posts a balanced voucher, transitions the `BankStatementLine` to `RECONCILED`, and increments `rule.hit_count` from `0` to `1`.
4. **`test_recurring_vouchers_idempotency_and_month_end_clamping`:**
   - Create a monthly template with `day_of_month = 31`, `start_date = "2026-01-31"`, `auto_post = False`.
   - Call `POST /api/v1/automation/recurring/run-due` with `as_of_date = "2026-01-31"` twice: first call creates `1` `DRAFT` voucher (`source_recurring_id` set) and advances `next_run_date` to `"2026-02-28"` (clamped for non-leap Feb); second call creates `0` duplicates.
5. **`test_ocr_gst_bill_inbox_validation_and_draft_conversion`:**
   - Upload `> 10 MB` payload → HTTP `413`.
   - Upload invalid MIME / `.exe` magic bytes → HTTP `415`.
   - Upload valid synthetic PDF (`%PDF-1.4...`) → HTTP `201`, `status == "NEEDS_REVIEW"`, `MockOcrAdapter` populates structured GST fields.
   - Re-uploading the exact same bytes → HTTP `409` (per-company SHA-256 dedup).
   - `POST /api/v1/automation/ocr/documents/{id}/create-draft` creates a balanced `DRAFT` voucher linked via `source_ocr_doc_id == doc.id`, marks document `CONVERTED`, and asserts Trial Balance totals remain unchanged while status is `DRAFT`.
6. **`test_xray_endpoint_and_india_sandbox_adapters`:**
   - `GET /api/v1/vouchers/{id}/xray` on the OCR-linked voucher returns balanced `lines`, non-null `ocr_document` with valid `preview_url`, and chronological `audit_history`.
   - `POST /api/v1/automation/integrations/setu/sync-sandbox/{bank_account_id}` inserts sandbox `BankStatementLine` rows (`source_type == "SETU_AA"`) on first run and `0` duplicates on second run.
   - `POST /api/v1/automation/integrations/gsp/gstin-lookup/{gstin}` returns `200` for valid synthetic GSTIN and `422` for bad check digit.
   - `GET /api/v1/audit-logs/verify-chain` returns `valid == True`.

---

## 10. Exact CLI Verification Commands, Smoke-Test Steps & Beginner Architecture Summary

### 10.1 CLI Verification Commands
```bash
# 1. Backend migration, idempotent seed & full regression suite (Milestones 2–6)
cd backend
source .venv/bin/activate
alembic upgrade head
python -m app.seed.dummy_company
python -m app.modules.automation.run_due
pytest tests/ -v
deactivate

# 2. Frontend type-check, lint & production build
cd ../frontend
npm run lint
npm run build
```

### 10.2 Browser Smoke-Test Steps (`uvicorn app.main:app --reload` + `npm run dev`)
1. **Company Switcher:** In the topbar, switch from *Bharat Hardware & Exports Pvt. Ltd.* (`UP · 09`) to *Deccan Precision Components Pvt. Ltd.* (`MH · 27`) → verify Dashboard KPIs, Chart of Accounts, and Day Book isolate completely with zero cross-company data.
2. **Multi-FY Lock & Carry-Forward:** Open **Fiscal Years & Period Lock**, set `lock_date = 2026-06-30`, try posting a voucher dated `2026-06-15` (confirm clean inline `422` error), then test **Carry Forward** into `FY 2027-28`.
3. **OCR Bill Inbox + Glass-Box X-Ray:** Open **Automation → OCR Bill Inbox**, upload any sample PDF/PNG, review extracted GST fields side-by-side, click **Create Draft Voucher**, then open **X-Ray Drawer** on that voucher to confirm Dr/Cr lines, bill preview, and Edit Log appear together.
4. **Bank Rules & Recurring:** Create a bank rule (`NARRATION CONTAINS "CHARGES"`), run **Dry-Run**, approve a matched line in Banking, then create a monthly recurring template and click **Run Due Vouchers** twice to confirm only 1 draft voucher is created.

### 10.3 Plain-English Beginner Architecture Summary
- **Multi-Company (`X-Company-Id`):** Think of each Indian company as a separate locked filing cabinet inside the same SQLite database. Every time you switch companies in the topbar, React saves the active company ID in `localStorage` and stamps `X-Company-Id` onto every API request. FastAPI's `get_active_company_id` dependency reads that header and filters every database query to that single company, so books never mix.
- **Multi-FY & Period Lock:** Setting a `lock_date` puts a digital seal on past months so nobody can accidentally alter filed GST periods. At year-end (March 31), Carry-Forward totals up your Assets, Liabilities, Equity, and Net Profit and writes one balanced Opening Journal on April 1 of the next financial year.
- **Human-in-the-Loop Automation:** Bank Rules, Recurring Templates, and the OCR Bill Inbox do the repetitive typing for you, but they never silently corrupt your books—OCR bills and recurring entries land as reviewable `DRAFT` vouchers, and Bank Rules require your explicit click before posting and reconciling.
- **Glass-Box X-Ray:** Clicking X-Ray on any voucher fetches its exact Debit/Credit lines, the original uploaded bill image/PDF, its GSTR-2B status, and its tamper-evident MCA Edit Log history in one side-by-side drawer.