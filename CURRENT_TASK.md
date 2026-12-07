# CURRENT_TASK.md — Milestone 7B (Domestic India Edition)

**Milestone:** 7B — No-Macro Bulk Import Studio, Unlimited Batch Recategorize, Pre-Close Cleanup Radar, Proactive ITC & MSME 43B(h) Shields (`wa.me` Chaser), Visual GST Invoice Studio (Offline UPI QR), Dual-Persona Workspace & `390px` Owner Pocket Brief

**Execution Agent:** Gemini 4 Hydrogen (Google Antigravity — New Worktree Mode)

**Target Stack:** FastAPI 0.165.0 · Pydantic v2.14+ · SQLAlchemy 2.1+ Async · Alembic 1.20.1 (`render_as_batch=True`) · `openpyxl` · Vite 6.4 · React 19.3 · Tailwind CSS v4.3.5 · TanStack Table v9 · `qrcode`

---

## 0. Scope Lock, Pre-Flight Inspection & File Manifest

### Mandatory Pre-Flight Read List (Read Before Editing Any File)

Inspect these existing repository files first so every import, field name, enum, trigger, and UI primitive matches the live codebase verbatim:

* `AGENTS.md`, `DESIGN_SYSTEM.md`, `TASK_STATE.md`
* `backend/app/core/database.py`, `backend/app/core/money.py`, `backend/app/core/tenancy.py`
* `backend/app/models/__init__.py`, `backend/app/models/company.py`, `backend/app/models/ledger.py`, `backend/app/models/invoicing.py`, `backend/app/models/inventory.py`, `backend/app/models/banking.py`, `backend/app/models/tax_compliance.py`, `backend/app/models/audit.py`
* `backend/alembic/env.py` and the latest Alembic migrations under `backend/alembic/versions/` (specifically inspect the SQLite V2 voucher/audit trigger definitions before implementing batch recategorization)
* `backend/app/modules/banking/parser.py` (`sanitize_csv_cell`)
* `backend/app/modules/audit/service.py` (`record_audit_event`)
* `backend/app/modules/core/` (`router.py`, `schemas.py`, `service.py`)
* `backend/app/modules/ledger/` (`router.py`, `schemas.py`, `service.py`, `exceptions.py`)
* `backend/app/modules/tax_india/` (`validators.py`, `uqc_master.py`, `gstr2b_service.py`, `router.py`, `schemas.py`)
* `backend/app/modules/reporting/` (`router.py`, `schemas.py`, `service.py`, `excel_exporter.py`)
* `backend/app/main.py` and `backend/app/seed/dummy_company.py`
* `frontend/src/lib/api.ts`, `frontend/src/lib/format.ts`, `frontend/src/lib/gstUqc.ts`, `frontend/src/hooks/useKeymap.ts`, `frontend/src/hooks/useIndiaTax.ts`, `frontend/src/hooks/useAccounting.ts`
* `frontend/src/components/layout/AppShell.tsx`, `frontend/src/components/ui/CommandPalette.tsx`, `frontend/src/components/ui/DataTable.tsx`, `frontend/src/components/ui/Drawer.tsx`, `frontend/src/components/ui/LedgerCombobox.tsx`, `frontend/src/components/ui/UqcCombobox.tsx`
* `frontend/src/features/accounting/` (`DayBookView.tsx`, `CreateLedgerDrawer.tsx`, `LedgerStatementView.tsx`, `XRayDrawer.tsx`)
* `frontend/src/features/vouchers/` (`InvoiceBuilderPage.tsx`, `TaxInvoicePrintView.tsx`, `QuickVoucherDrawer.tsx`)
* `frontend/src/features/tax/Gstr2bImsTab.tsx`, `frontend/src/features/dashboard/FinancialCommandPage.tsx`, `frontend/src/App.tsx`



### Strict Engineering & Domestic Scope Guardrails

* **Domestic India Lock:** Strictly `INR`, `INDIAN_LAKH` Indian Lakh/Crore formatting, `Apr–Mar` Fiscal Years, and India GST/TDS/MCA compliance only. Zero Forex, zero US/UK tax, zero Plaid.
* **Zero Floating-Point Money:** All backend arithmetic MUST use `decimal.Decimal` quantized via `quantize_money` (`0.0001`, `ROUND_HALF_UP`). Pydantic v2 response schemas serialize all monetary amounts as exact 4-dp decimal strings. Never use Python `float` for money or rate math.
* **Tenant Isolation & Audit Atomicity:** Every endpoint resolves `company_id` via `Depends(get_active_company_id)` (`X-Company-Id`). Every financial mutation writes tamper-evident `audit_logs` rows inside the same transaction.
* **Named Constraints & SQLite Trigger Safety:** Every `CheckConstraint`, `UniqueConstraint`, and `Index` MUST have an explicit `name="..."`. The Alembic migration MUST ONLY alter `ledgers` and `companies` and create `import_mapping_presets` — NEVER alter `vouchers`, `voucher_lines`, or `audit_logs` so existing SQLite append-only and `version_seq` triggers remain completely intact.
* **Frontend Design System & Runtime Lock:** Use ONLY semantic CSS variables from `DESIGN_SYSTEM.md` (zero raw hex colors in TSX/CSS), React 19.3 (zero `forwardRef`), TanStack Table v9 (`useTable` + static `tableFeatures({...})` + `<table.FlexRender />`), `lucide-react` icons, and client-side `qrcode` (already installed in `frontend/package.json`) for UPI SVG QR generation. Never convey status by color alone.



### File Manifest

| Action | Path | Responsibility |
| --- | --- | --- |
| Modify | `backend/app/models/ledger.py` | Add `party_phone`, `is_msme_vendor`, `msme_udyam_no`, `msme_payment_terms_days` + named CHECK constraint |
| Modify | `backend/app/models/company.py` | Add `invoice_template_json` (`Text`, nullable) |
| Create | `backend/app/models/imports.py` | `ImportMappingPreset` (`import_mapping_presets`) ORM model + named constraints |
| Modify | `backend/app/models/__init__.py`, `backend/alembic/env.py` | Export and register `ImportMappingPreset` |
| Create | `backend/alembic/versions/<rev>_m7b_imports_msme_invoice_studio.py` | Batch-safe migration for `ledgers`, `companies`, and `import_mapping_presets` |
| Modify | `backend/app/modules/ledger/` (`schemas.py`, `service.py`, `router.py`) | Expose MSME/phone fields on Ledger DTOs + `POST /api/v1/vouchers/batch-recategorize` |
| Create | `backend/app/modules/imports/` (`__init__.py`, `parser.py`, `schemas.py`, `service.py`, `router.py`) | No-macro `.csv`/`.xlsx` bulk import presets, dry-run validator, and atomic commit engine |
| Create | `backend/app/modules/reporting/health_service.py` | 7-check Pre-Close Cleanup Radar diagnostic engine |
| Modify | `backend/app/modules/reporting/` (`schemas.py`, `router.py`) | Mount `GET /api/v1/reports/health-check` |
| Create | `backend/app/modules/tax_india/vendor_grade_service.py` | Vendor GST Filing Reliability Grades (`A`/`B`/`C`/`HOLD_RISK`) |
| Modify | `backend/app/modules/tax_india/` (`schemas.py`, `router.py`) | Mount `GET /api/v1/tax/india/vendor-grades` |
| Modify | `backend/app/modules/core/` (`schemas.py`, `service.py`, `router.py`) | `GET / PUT /api/v1/companies/current/invoice-template` with strict logo & UPI VPA validation |
| Modify | `backend/app/main.py` | Mount `imports_router` |
| Create | `backend/tests/test_m7b_imports_health_and_ux_moat.py` | Full async pytest suite covering all 5 required verification scenarios |
| Create | `frontend/src/lib/chaser.ts` | Zero-cost `wa.me` & `mailto:` chaser message/URL builders + UPI deep-link formatter |
| Create | `frontend/src/api/imports.ts`, `frontend/src/hooks/useImports.ts` | Bulk Import Studio & Batch Recategorize API wrappers + TanStack Query hooks |
| Create | `frontend/src/hooks/useWorkspacePersona.ts` | Persistent `ACCOUNTANT` / `OWNER` persona context (`localStorage`) |
| Create | `frontend/src/components/ui/VendorGradeBadge.tsx` | Accessible Grade (`A`/`B`/`C`/`Hold Risk`) pill with icon + semantic token |
| Create | `frontend/src/components/layout/HoldAltOverlay.tsx` | 450ms guided Hold-`Alt` desktop shortcut discovery overlay |
| Create | `frontend/src/features/imports/BulkImportPage.tsx` | Drag-drop column mapper, preset manager, dry-run TanStack Table v9 preview, atomic commit |
| Create | `frontend/src/features/reports/CleanupRadarView.tsx` | 7-check severity-grouped Cleanup Radar with `XRayDrawer` & ledger drill-down |
| Create | `frontend/src/features/settings/InvoiceStudioView.tsx` | Live side-by-side Visual GST Invoice customizer + UPI QR preview |
| Create | `frontend/src/features/dashboard/OwnerPocketBrief.tsx` | Dedicated `390px` mobile-first Owner Pocket Brief dashboard |
| Modify | `CreateLedgerDrawer.tsx`, `DayBookView.tsx`, `Gstr2bImsTab.tsx`, `InvoiceBuilderPage.tsx`, `QuickVoucherDrawer.tsx`, `TaxInvoicePrintView.tsx`, `AppShell.tsx`, `CommandPalette.tsx`, `FinancialCommandPage.tsx`, `App.tsx`, `useIndiaTax.ts`, `reporting.ts` | Wire MSME/phone inputs, batch recategorize bar, vendor grades + chasers, UPI QR print view, Accountant/Owner toggle, Hold-`Alt`, and Pocket Brief |

---

## 1. Database Models & Lightweight Alembic Migration

Reuse `Base` (`app.core.database`), `MoneyNumeric18_4` / `ZERO` (`app.core.money`), and `_utc_now()` matching existing models.

### 1.1 Extend `Ledger` (`backend/app/models/ledger.py`)

Add 4 nullable/safe-default columns to `Ledger` without breaking existing rows:

| Column | SQLAlchemy Type | Constraints / Default | Notes |
| --- | --- | --- | --- |
| `party_phone` | `Mapped[str | None]` | `String(24)`, `nullable=True` | WhatsApp/phone digits for zero-cost `wa.me` chasers |
| `is_msme_vendor` | `Mapped[bool]` | `Boolean`, `nullable=False`, `default=False`, `server_default="0"` | Flags Micro/Small Enterprise suppliers covered by Sec 43B(h) |
| `msme_udyam_no` | `Mapped[str | None]` | `String(32)`, `nullable=True` | Uppercase Udyam Registration No. (e.g., `UDYAM-UP-00-0000001`) |
| `msme_payment_terms_days` | `Mapped[int | None]` | `SmallInteger`, `nullable=True` | Written payment term cap (1..45 days per Income Tax Act Sec 43B(h)) |

* **Named CheckConstraint on `ledgers.__table_args__`:**
* `CheckConstraint("msme_payment_terms_days IS NULL OR (msme_payment_terms_days >= 1 AND msme_payment_terms_days <= 45)", name="ck_ledgers_msme_payment_terms_43bh")`



### 1.2 Extend `Company` (`backend/app/models/company.py`)

Add 1 nullable column to `Company`:

* `invoice_template_json: Mapped[str | None] = mapped_column(Text, nullable=True)` — stores serialized JSON validated by `InvoiceTemplateConfig` (layout, header style, bank details, UPI VPA/payee, logo data URL `<= 150 KB`, signatory title, and column toggles).

### 1.3 Create `ImportMappingPreset` (`backend/app/models/imports.py`)

Define `ImportTarget(StrEnum)` with values `LEDGERS`, `ITEMS`, `VOUCHERS`.

| Column | SQLAlchemy Type | Constraints / Default | Notes |
| --- | --- | --- | --- |
| `id` | `Mapped[int]` | `primary_key=True` | Surrogate PK |
| `company_id` | `Mapped[int]` | `ForeignKey("companies.id", ondelete="RESTRICT")`, `nullable=False`, `index=True` | Tenant boundary |
| `name` | `Mapped[str]` | `String(120)`, `nullable=False` | User-friendly preset name (e.g., `"Tally Ledger Export"`) |
| `import_target` | `Mapped[str]` | `String(16)`, `nullable=False` | `'LEDGERS'`, `'ITEMS'`, or `'VOUCHERS'` |
| `column_map_json` | `Mapped[str]` | `Text`, `nullable=False` | JSON mapping `{canonical_field: source_column_header}` |
| `created_at` | `Mapped[datetime]` | `DateTime(timezone=True)`, `nullable=False`, `default=_utc_now` | UTC creation timestamp |

* **Named Constraints & Indexes on `import_mapping_presets`:**
* `UniqueConstraint("company_id", "import_target", "name", name="uq_import_preset_company_name")`
* `CheckConstraint("import_target IN ('LEDGERS','ITEMS','VOUCHERS')", name="ck_import_preset_target")`
* `Index("ix_import_presets_company_target", "company_id", "import_target")`



### 1.4 Registration, Alembic Migration & Ledger DTO Updates

1. Export `ImportMappingPreset` and `ImportTarget` in `backend/app/models/__init__.py` and verify `backend/alembic/env.py` imports `app.models`.
2. Run `alembic revision --autogenerate -m "m7b_imports_msme_invoice_studio"`. Inspect the generated revision before applying:
* Uses `batch_alter_table("ledgers")` for the 4 new columns + `ck_ledgers_msme_payment_terms_43bh`.
* Uses `batch_alter_table("companies")` for `invoice_template_json`.
* Creates `import_mapping_presets` and its index/constraints.
* **Zero operations on `vouchers`, `voucher_lines`, or `audit_logs**` so all existing SQLite immutability and `version_seq` triggers stay untouched.




3. Update `LedgerCreate`, `LedgerUpdate`, and `LedgerRead` (`backend/app/modules/ledger/schemas.py`), `create_ledger`/`update_ledger` (`service.py`), and `CreateLedgerDrawer.tsx`:
* Expose optional `party_phone` (strip spaces/punctuation on normalize, allow up to 24 chars), `is_msme_vendor` (bool), `msme_udyam_no` (if provided, strip/upper and validate `^UDYAM-[A-Z]{2}-\d{2}-\d{7}$` with HTTP `422` on invalid format), and `msme_payment_terms_days` (`1..45`, default `45` if `is_msme_vendor=True` and omitted, or `None` if `is_msme_vendor=False`).
* In `CreateLedgerDrawer.tsx`, show a compact **"MSME Vendor (Sec 43B(h))"** toggle when creating/editing Sundry Creditors (or any party ledger), revealing `Udyam No.` and `Payment Terms (1–45 days)` inputs plus `WhatsApp / Phone`.



---

## 2. No-Macro Bulk Import Studio & Unlimited Batch Recategorize

### 2.1 Bulk Import Pipeline (`backend/app/modules/imports/`)

Create package `backend/app/modules/imports/` (`__init__.py`, `parser.py`, `schemas.py`, `service.py`, `router.py`) and mount `imports_router` in `backend/app/main.py`.

#### File Parsing & Security Guard (`parser.py`)

* **Size Cap:** `MAX_IMPORT_BYTES = 5 * 1024 * 1024` (5 MB). Read upload stream incrementally up to `MAX_IMPORT_BYTES + 1`; if exceeded, raise HTTP `413 Payload Too Large` immediately (memory-safe on 8 GB RAM).


* **Supported Formats:**
* `.csv`: Decode UTF-8 with BOM (`utf-8-sig`, fallback `cp1252`), parse with stdlib `csv.reader`, skip completely blank rows.
* `.xlsx`: Open via `openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)` (first sheet), normalize `Decimal` / `date` / `str` values cleanly without float precision drift (convert Excel numbers via `Decimal(str(val))`), close workbook explicitly. Reject legacy binary `.xls` or `.xlsm` with HTTP `415 Unsupported Media Type` explaining to save as `.xlsx` or `.csv`.


* **Row Ceiling Safety:** Trim leading/trailing whitespace on headers and string cells; sanitize untrusted cell values when exporting error reports via `sanitize_csv_cell`.

#### Preset CRUD Endpoints

* `GET /api/v1/imports/presets?import_target=LEDGERS|ITEMS|VOUCHERS`: List tenant-scoped presets ordered by `name ASC`.
* `POST /api/v1/imports/presets`: Create/save preset (`name`, `import_target`, `column_map: dict[str, str]`); reject duplicate `(company_id, import_target, name)` with HTTP `409`.
* `DELETE /api/v1/imports/presets/{preset_id}`: Delete tenant-verified preset (HTTP `404` if missing/foreign tenant).

#### Dry-Run Validation Endpoint (`POST /api/v1/imports/dry-run`)

* **Request (`multipart/form-data`):** `file: UploadFile`, `import_target: ImportTarget`, `column_map_json: str` (JSON object `{canonical_field: source_header}` — if empty `{}` or omitted, run deterministic auto-header matcher using alias tables and return the detected `suggested_column_map`), `auto_create_masters: bool = False`.
* **Zero DB Writes:** Strictly read-only queries against `company_id`'s existing `AccountGroup`, `Ledger`, `UnitOfMeasure`, `Item`, and `FiscalYear` tables.
* **Target-Specific Validation Rules:**
1. **`LEDGERS`** (canonical fields: `name*`, `group_name*`, `code`, `opening_balance`, `opening_dr_cr`, `party_gstin`, `party_state_code`, `party_phone`, `credit_days`, `is_msme_vendor`, `msme_udyam_no`, `msme_payment_terms_days`):
* Verify `group_name` matches an existing `AccountGroup` (case-insensitive by name or code).
* Validate `party_gstin` using existing Mod-36 checksum validator from `app.modules.tax_india.validators` (invalid checksum → `ERROR`); auto-derive `party_state_code = gstin[:2]` if blank.
* Validate `opening_balance >= 0` (exact `Decimal`), `opening_dr_cr in ("DR", "CR")`, `msme_payment_terms_days` in `1..45`, and `msme_udyam_no` regex if provided.
* Detect duplicate `name` or `code` against DB or earlier rows in the same file (`ERROR`).


2. **`ITEMS`** (canonical fields: `name*`, `sku*`, `item_type`, `hsn_sac_code`, `uqc_code*`, `gst_rate`, `sale_price`, `purchase_price`, `reorder_level`, `valuation_method`):
* Validate `uqc_code` strictly against `VALID_GST_UQC_CODES` (`app.modules.tax_india.uqc_master`), auto-enforcing `NA` when `item_type == "SERVICE"` or `hsn_sac_code` starts with `"99"`.


* Validate `gst_rate` in `{0, 0.1, 0.25, 1, 1.5, 3, 5, 12, 18, 28}` (exact `Decimal`) and non-negative prices/reorder levels.
* Detect duplicate `sku` against DB or within file (`ERROR`); collect missing `UnitOfMeasure` rows for valid UQCs into `missing_items_units[]` if auto-create is enabled.


3. **`VOUCHERS`** (supports **two** clean layouts detected from `column_map`):
* *Grouped Multi-Line Layout:* `voucher_group*`, `voucher_date*`, `voucher_type*`, `ledger_name*`, `debit_amount`, `credit_amount`, `reference_no`, `narration`. Group rows by `voucher_group`; verify each group has `>= 2` lines, mutually exclusive Dr/Cr (`> 0`), exact `SUM(debit_amount) == SUM(credit_amount)` (`0.0000` tolerance), and `voucher_date` falls inside an open/unlocked `FiscalYear`.
* *Simple 2-Leg Layout:* `voucher_date*`, `voucher_type*`, `debit_ledger*`, `credit_ledger*`, `amount*` (`> 0`), `reference_no`, `narration`. Synthesize balanced 2-line voucher per row.
* **Missing Masters Handling:** If a referenced `ledger_name` does not exist in `company_id`, add it to `missing_ledgers[]` (with inferred default group: `Sundry Debtors` for Sales debit, `Sundry Creditors` for Purchase credit, `Indirect Expenses` for Payment/Journal debits, `Direct Incomes`/`Indirect Incomes` for Receipt credits). When `auto_create_masters=True`, mark row as `WARNING` (`"Ledger '<name>' will be auto-created"`); when `auto_create_masters=False`, mark row as `ERROR` (`"Unknown ledger '<name>'"`).




* **Dry-Run Response (`BulkImportDryRunResponse`):** `import_target`, `headers: list[str]`, `suggested_column_map: dict[str, str]`, `total_rows`, `valid_count`, `warning_count`, `error_count`, `can_commit: bool` (`error_count == 0 and total_rows > 0`), `missing_ledgers: list[MissingMasterPreview]`, `missing_items: list[MissingMasterPreview]`, `rows: list[BulkImportRowPreview]` (each with `row_number`, `status: 'VALID'|'WARNING'|'ERROR'`, `parsed_data`, `errors: list[CellValidationIssue]`, `warnings: list[str]`).

#### Atomic Commit Endpoint (`POST /api/v1/imports/commit`)

* **Request (`multipart/form-data`):** Identical inputs (`file`, `import_target`, `column_map_json`, `auto_create_masters: bool = False`).
* **Strict Atomic Guarantee:**
1. Re-run the full validation pipeline inside `begin_write_transaction(db)` + `_acquire_company_write_lock(db, company.id)`.
2. If `error_count > 0` or `total_rows == 0`, abort immediately and raise HTTP `422 Unprocessable Entity` with structured `details` (`error_count`, first 25 failing rows) — zero DB rows written.
3. If `auto_create_masters=True`, create all `missing_ledgers` (with fresh sequential codes) and/or missing `UnitOfMeasure` records inside the same transaction first.
4. Insert target entities:
* `LEDGERS`: create ledgers via `ledger_service.create_ledger(..., commit=False)` (or equivalent internal helper with audit).
* `ITEMS`: create items via `inventory_service.create_item(..., commit=False)`.
* `VOUCHERS`: create each balanced voucher via `ledger_service.create_voucher(..., commit=False)` so auto-numbering, `before_flush` double-entry checks, FY lock guards, and per-voucher `VOUCHER` `audit_logs` rows execute identically to manual entry.


5. Record one summary `record_audit_event(entity_type="BULK_IMPORT", entity_id=0, entity_ref=f"{import_target}:{file_name}", action_type="CREATE", after_snapshot={"created_count": ..., "auto_created_masters": ...})`.
6. `await db.commit()` and return `BulkImportCommitResponse` (`import_target`, `created_count`, `auto_created_ledgers_count`, `auto_created_items_count`, `created_ids`, `audit_log_id`).



### 2.2 Unlimited Context-Rich Batch Recategorize (`POST /api/v1/vouchers/batch-recategorize`)

Implement in `backend/app/modules/ledger/` (`schemas.py`, `service.py`, `router.py`).

#### Pydantic Contract

* **`BatchRecategorizeRequest`:**
* `voucher_ids: list[int]` (`min_length=1`, deduplicated preserving order — **NO 25-row cap**)
* `from_ledger_id: int`
* `to_ledger_id: int` (validator: `from_ledger_id != to_ledger_id`, else HTTP `422`)
* `edit_reason: str` (stripped `min_length=3`, `max_length=300`)
* `skip_locked: bool = False` (default `False` = strict atomic rejection on any locked/blocked voucher)


* **`BatchRecategorizeResponse`:**
* `updated_count: int`, `updated_voucher_ids: list[int]`, `skipped_count: int`, `skipped: list[BatchRecategorizeBlockedItem]`, `from_ledger_name: str`, `to_ledger_name: str`, `audit_events_written: int`.



#### Safety Locks & Atomic Execution Algorithm

Inside `begin_write_transaction(db)` + `_acquire_company_write_lock(db, company.id)`:

1. Verify both `from_ledger_id` and `to_ledger_id` exist, are active, and belong to `company_id` (HTTP `404` if missing/foreign tenant).
2. Batch-load all requested `Voucher` rows (`where(Voucher.company_id == company.id, Voucher.id.in_(unique_ids))`) with `selectinload(Voucher.lines)` and `selectinload(Voucher.fiscal_year)`. If `len(vouchers) != len(unique_ids)`, raise HTTP `404` (`VOUCHER_NOT_FOUND`).
3. Batch-query external lock tables in 2 SQL calls (zero N+1):
* `invoice_backed_voucher_ids`: `Invoice.voucher_id` where `company_id == company.id` and `voucher_id.in_(unique_ids)`.
* `reconciled_voucher_ids`: distinct `VoucherLine.voucher_id` joined to `BankMatchAllocation` (inspect exact table/model name in `backend/app/models/banking.py`) where `voucher_id.in_(unique_ids)`.


4. Evaluate **all 4 safety locks** on every voucher:
* **Lock 1 — Locked/Closed Fiscal Year:** `fy.is_closed or fy.is_locked or (fy.lock_date is not None and v.voucher_date <= fy.lock_date)` → code `LOCKED_FISCAL_YEAR`.
* **Lock 2 — Cancelled Voucher:** `v.status == VoucherStatus.CANCELLED.value` → code `CANCELLED_VOUCHER`.
* **Lock 3 — Invoice-Backed Voucher:** `v.id in invoice_backed_voucher_ids` → code `INVOICE_BACKED_VOUCHER` (must edit via audited Invoice Editor so GST/FIFO stay in sync).
* **Lock 4 — BRS-Reconciled Voucher:** `v.id in reconciled_voucher_ids` → code `BRS_RECONCILED_VOUCHER` (unmatch in Banking Workbench first).


5. If any voucher fails a safety lock and `not payload.skip_locked`, roll back and raise `AccountingError(..., status_code=409, error_code=first_block_code, details={"blocked_vouchers": [...]})` (zero partial mutations!).
6. For each eligible voucher containing at least one line with `line.ledger_id == from_ledger_id`:
* Capture `before_snapshot` (including `version_seq` and serialized `lines`).
* Swap `line.ledger_id = to_ledger_id` on matching line(s) — keeping `debit_amount` and `credit_amount` untouched so `SUM(Dr) == SUM(Cr)` holds strictly.
* Increment `v.version_seq += 1` and update `v.updated_at = _utc_now()` (explicitly satisfying the SQLite V2 `version_seq` trigger).
* Flush and call `record_audit_event(db, company_id=company.id, entity_type="VOUCHER", entity_id=v.id, entity_ref=v.voucher_number, action_type="UPDATE", reason=payload.edit_reason, before_snapshot=before_snapshot, after_snapshot=after_snapshot)`.


7. `await db.commit()`.

---

## 3. Pre-Close Cleanup Radar, Vendor ITC Grades & Invoice Template API

### 3.1 Pre-Close Cleanup Radar (`backend/app/modules/reporting/health_service.py`)

Mount `GET /api/v1/reports/health-check` on `backend/app/modules/reporting/router.py` (tenant-scoped via `get_active_company_id`).

* **Query Params:** `from_date: date | None = None`, `to_date: date | None = None` (default to active FY `start_date`..`end_date`), `as_of_date: date | None = None` (defaults to `to_date` when explicitly supplied, else `date.today()` — used as `ref_date` for aging/cliff calculations so tests are 100% deterministic).
* **Invoice Normalization Helper (`normalize_bill_ref(raw: str) -> str`):**
* Shared helper for `DUPLICATE_VENDOR_BILLS` so `"INV-0042"` and `"INV/42"` normalize to the EXACT same key `"INV42"`:
1. Uppercase and split on non-alphanumeric characters (`re.findall(r"[A-Z]+|\d+", raw.upper())`).
2. For each purely numeric token, strip leading zeros (`tok.lstrip("0") or "0"`).
3. Join all tokens with `""` (`"INV-0042"` → `["INV", "0042"]` → `"INV42"`; `"INV/42"` → `["INV", "42"]` → `"INV42"`).





#### Exact Specification of All 7 Deterministic SQL Diagnostics

| # | `code` | Default Severity | Exact Detection Rule & `impact_amount` |
| --- | --- | --- | --- |
| 1 | `NEGATIVE_CASH_OR_BANK` | `CRITICAL` | Compute closing balances via `get_trial_balance(..., to_date=to_date)` for ledgers under Cash (`GRP-CASH`) and Bank (`GRP-BANK`, excluding Bank OD/CC liability groups). Flag any ledger with `closing_side == "CR"` and `closing_balance > ZERO`. `impact_amount` = sum of abnormal Cr balances. |
| 2 | `UNCLEARED_SUSPENSE` | `CRITICAL` | From the same Trial Balance, select any ledger whose ledger name or group name contains `"suspense"`, `"clearing"`, or `"opening balance diff"` (case-insensitive) with `closing_balance > ZERO`. `impact_amount` = sum of uncleared balances. |
| 3 | `DUPLICATE_VENDOR_BILLS` | `CRITICAL` | Query `POSTED` `Invoice` rows where `invoice_type == "PURCHASE"` and `invoice_date` in `[from_date, to_date]`. Group by `(upper(party_gstin) or f"LDG:{party_ledger_id}", normalize_bill_ref(supplier_invoice_no or invoice_number))`. Flag every group with `len(invoices) >= 2`. `impact_amount` = sum of duplicate `grand_total` values (excluding the first original bill per group). |
| 4 | `EXPENSE_OUTLIER_3X` | `WARNING` | Let `window_days = (to_date - from_date).days`, `prior_end = from_date - timedelta(days=1)`, `prior_start = prior_end - timedelta(days=window_days)`. Sum net Debit movement (`SUM(dr - cr)`) per `EXPENSE` ledger in `[from_date, to_date]` (`curr`) and `[prior_start, prior_end]` (`prev`). Flag every ledger where `prev > ZERO` and `curr > quantize_money(prev * Decimal("3.0000"))`. `impact_amount` = sum of `(curr - prev)` excess spend. |
| 5 | `RULE_37_180_DAY_CLIFF` | `CRITICAL` if any bill `>= 180` days or Sec 16(4) `<= 30` days away, else `WARNING` | Query `POSTED` `PURCHASE` invoices with `is_itc_eligible == True` and `tax_total > ZERO` where `invoice_date <= ref_date`. Determine unpaid balance per invoice (subtract settled/allocated payment amounts from `grand_total`; inspect `BillAllocation` / `Invoice.payment_status` in codebase). Flag unpaid invoices (`unpaid > ZERO`) where `(ref_date - invoice_date).days >= 150`. **Sec 16(4) Addendum:** Also check prior-FY purchase invoices with `tax_total > ZERO` whose `Gstr2bRecord` is missing/unmatched where `ref_date <= date(prior_fy.end_date.year, 11, 30)` and emit a countdown item (`days_to_nov_30`). `impact_amount` = sum of ITC (`tax_total`) at reversal/lapse risk. |
| 6 | `MSME_43BH_45_DAY_CLIFF` | `CRITICAL` if any bill `days_aged > limit_days`, else `WARNING` | Query `POSTED` `PURCHASE` invoices where `party_ledger.is_msme_vendor == True` and `unpaid_amount > ZERO`. Compute `limit_days = min(party_ledger.msme_payment_terms_days or 45, 45)` and `days_aged = (ref_date - invoice_date).days`. Flag every invoice with `days_aged >= 30` (`WARNING` if `30 <= days_aged <= limit_days`, `CRITICAL` if `days_aged > limit_days`). Include `msme_udyam_no` and `party_phone` in each drill-down record. `impact_amount` = sum of unpaid `grand_total` at Sec 43B(h) disallowance risk. |
| 7 | `UNRECONCILED_BANK_ITEMS` | `WARNING` | Query `BankStatementLine` joined to `BankAccount` for `company_id` where `status IN ("UNRECONCILED", "PARTIAL")` and `(ref_date - txn_date).days > 15`. `impact_amount` = sum of `abs(deposit_amount - withdrawal_amount)` (or remaining unmatched amount). |

* **Response Schema (`CleanupRadarResponse`):** `company_id`, `from_date`, `to_date`, `as_of_date`, `summary` (`critical_count`, `warning_count`, `info_count`, `passed_checks`, `total_checks: 7`), `checks: list[HealthCheckItemRead]` (always returns all 7 checks in deterministic order so passed checks show clean `"0 issues"` green badges in the UI, each with `code`, `severity`, `status: 'PASS'|'FLAGGED'`, `title`, `description`, `count`, `impact_amount`, `drilldown_records: list[HealthDrilldownRecord]`).

### 3.2 Vendor GST Filing Reliability Grades (`GET /api/v1/tax/india/vendor-grades`)

Implement in `backend/app/modules/tax_india/vendor_grade_service.py` and mount on `backend/app/modules/tax_india/router.py`.

* **Query Params:** Optional `fiscal_year_id: int | None = None` (defaults to all posted purchase history in active FY or full company history when omitted).
* **Scoring Algorithm (Exact `Decimal`):**
1. Load all `POSTED` `PURCHASE` invoices for `company_id` where `tax_total > ZERO` (with `party_ledger`), plus all `Gstr2bRecord` rows for `company_id` matching those invoices or supplier GSTINs.
2. Group purchase invoices by `party_ledger_id`. For each invoice, inspect linked `Gstr2bRecord` (via `matched_invoice_id` or `(supplier_gstin, normalized_invoice_no)`):
* `EXACT_MATCH` → increment `exact_matches`.
* `VALUE_MISMATCH` → increment `mismatched_bills`, add `abs(variance_amount)` to `gst_at_risk`, add to `missing_invoices[]` with `issue_type="VALUE_MISMATCH"`.
* No matching `Gstr2bRecord` OR `recon_status == "MISSING_IN_2B"` OR `ims_action == "R"` → increment `missing_in_2b_count`, add `inv.tax_total` to `gst_at_risk`, add to `missing_invoices[]` with `issue_type="MISSING_IN_2B"`.


3. Compute `match_rate = quantize_money((Decimal(exact_matches) / Decimal(total_bills)) * Decimal("100"))` (when `total_bills > 0`).
4. **Deterministic Grade Assignment:**
* `HOLD_RISK`: `missing_in_2b_count >= 2` OR `match_rate < Decimal("60.0000")`
* `A`: `match_rate >= Decimal("95.0000")`
* `B`: `Decimal("80.0000") <= match_rate < Decimal("95.0000")`
* `C`: `Decimal("60.0000") <= match_rate < Decimal("80.0000")`




* **Response Schema (`VendorGradesResponse`):** `company_id`, `total_vendors_scored`, `total_gst_at_risk`, `vendors: list[VendorGradeRead]` (ordered by `gst_at_risk DESC`, `match_rate ASC`), where each item exposes `vendor_ledger_id`, `vendor_name`, `vendor_gstin`, `party_phone`, `is_msme_vendor`, `msme_udyam_no`, `grade`, `match_rate`, `total_bills`, `exact_matches`, `mismatched_bills`, `missing_in_2b_count`, `gst_at_risk`, `missing_invoices: list[VendorRiskInvoiceRead]`.

### 3.3 Visual Invoice Template Config API (`GET / PUT /api/v1/companies/current/invoice-template`)

Implement in `backend/app/modules/core/` (`schemas.py`, `service.py`, `router.py`), scoped strictly by `Depends(get_active_company_id)`.

#### Pydantic Contract (`InvoiceTemplateConfig`)

* `layout: Literal["CLASSIC_GST", "CLEAN_MODERN", "COMPACT_SERVICE"] = "CLASSIC_GST"`
* `header_style: Literal["MONOCHROME", "SUBTLE_SLATE", "CLASSIC_BORDERED"] = "MONOCHROME"`
* `bank_name: str | None = Field(default=None, max_length=120)`
* `bank_ifsc: str | None = Field(default=None, max_length=16)` (if non-empty, uppercase and validate `^[A-Z]{4}0[A-Z0-9]{6}$`)
* `bank_account_masked: str | None = Field(default=None, max_length=32)`
* `bank_branch: str | None = Field(default=None, max_length=120)`
* `upi_vpa: str | None = Field(default=None, max_length=320)` — validator: if non-empty, strip and match `^[a-zA-Z0-9._-]{2,256}@[a-zA-Z]{2,64}$`, else raise `ValueError` (HTTP `422`).
* `upi_payee_name: str | None = Field(default=None, max_length=120)`
* `logo_data_url: str | None = None` — strict security & size validator:
* Must match `^data:image/(png|jpeg|jpg|webp);base64,[A-Za-z0-9+/=\s]+$` (disallow raw `image/svg+xml` script vectors or non-image URIs).
* Validate valid base64 decode AND both encoded string length and decoded byte size `<= 153600` (150 KB). Reject violations with HTTP `422`.


* `signatory_title: str = Field(default="Authorised Signatory", max_length=80)`
* `terms_and_conditions: str | None = Field(default=None, max_length=1000)`
* Visibility toggles: `show_hsn: bool = True`, `show_uqc: bool = True`, `show_discount: bool = True`, `show_upi_qr: bool = True`, `show_bank_details: bool = True`, `show_batch_expiry: bool = True`.

#### Persistence & Audit

* `GET /api/v1/companies/current/invoice-template`: Load active company, deserialize `invoice_template_json` into `InvoiceTemplateConfig` (returning defaults if `None`), include `company_id` and `company_legal_name`.
* `PUT /api/v1/companies/current/invoice-template`: Validate payload, save `model_dump_json()` to `company.invoice_template_json` inside `begin_write_transaction(db)`, and call `record_audit_event(entity_type="COMPANY", entity_id=company.id, entity_ref=company.name, action_type="UPDATE", reason="Updated visual GST invoice template", before_snapshot=..., after_snapshot=...)`.

---

## 4. Frontend UX Moat, Visual Invoice Studio & `390px` Owner Pocket Brief

### 4.1 Zero-Cost `wa.me` / `mailto:` Chaser & UPI Helper (`frontend/src/lib/chaser.ts`)

Pure TypeScript utilities (zero external API keys, zero raw hex):

* `normalizeIndianWhatsAppPhone(raw?: string | null): string | null`: Strip non-digits; if 12 digits starting with `91`, keep; if 11 digits starting with `0`, drop leading `0` and prefix `91`; if 10 digits, prefix `91`; else return `null`.
* `buildUpiDeepLink({ vpa, payeeName, amount2dp, invoiceNumber }): string`: Returns `upi://pay?pa=${encodeURIComponent(vpa)}&pn=${encodeURIComponent(payeeName)}&am=${amount2dp}&cu=INR&tn=${encodeURIComponent(invoiceNumber)}`.
* `buildGstr2bVendorChaserText({ companyName, vendorName, missingInvoices, totalGstAtRisk }): string`: Crisp, polite Indian business message listing exact invoice numbers, dates, and `₹` GST amount missing/mismatched in GSTR-2B requesting GSTR-1 filing/amendment before the 11th cutoff.
* `buildOverdueReceivableChaserText({ companyName, partyName, overdueInvoices, totalDue, upiUri? }): string`: Polite payment reminder listing exact overdue invoice numbers, total `₹` balance, and optional UPI payment details.
* `buildWhatsAppChaserUrl(phone: string | null | undefined, message: string): string`: Returns `[https://wa.me/$](https://wa.me/$){normalized}?text=${encodeURIComponent(message)}` when phone is valid, or `[https://wa.me/?text=$](https://wa.me/?text=$){encodeURIComponent(message)}` fallback so the user can pick a contact in WhatsApp Web/Desktop if phone is blank.
* `buildMailtoChaserUrl(email: string | undefined, subject: string, body: string): string`.

### 4.2 No-Macro Bulk Import Studio (`frontend/src/features/imports/BulkImportPage.tsx`)

* Add `"Bulk Import"` to `AppShell.tsx` navigation and `CommandPalette.tsx` (`Alt+G`).
* **4-Step Single-Screen Flow:**
1. **Target & File Dropzone:** Segmented selector (`Ledgers`, `Items`, `Vouchers`) + drag-and-drop `.csv` / `.xlsx` upload card (client-side 5 MB check + inline sample CSV download buttons for all 3 targets).
2. **Interactive Column Mapper + Presets:** Dropdowns mapping each canonical field (`*` required badge) to uploaded file columns (auto-seeded from `suggested_column_map`), plus Saved Preset selector, **"Save Preset"** inline input, and Delete preset button.
3. **Live Dry-Run Preview (TanStack Table v9):** `useTable` + static `tableFeatures` + `<table.FlexRender />` rendering every row with semantic icon+text status pills (`CheckCircle2` Valid, `AlertTriangle` Warning, `XCircle` Error + exact cell reasons), filter tabs (`All`, `Errors`, `Warnings`, `Valid`), and a Missing Masters preview banner listing auto-creatable ledgers/items with the **"Auto-Create Missing Masters"** toggle.
4. **Atomic Commit Bar:** Primary CTA **`Commit N Rows Atomically`** disabled whenever `error_count > 0`; on success displays created count + link to view Day Book / Chart of Accounts / Inventory and invalidates relevant TanStack Query caches.



### 4.3 Unlimited Batch Recategorize on `DayBookView.tsx`

* Add a leading checkbox column to `DayBookView.tsx` (row checkboxes + select-all checkbox covering **all** currently filtered/loaded rows — zero 25-row cap) with `Shift+Click` range selection support.
* When `selectedVoucherIds.length > 0`, show a sticky bottom floating bar (`bg-raised`, `border-strong`, `--shadow-md`):
* Shows **`{N} vouchers selected`** + **`Recategorize Ledger...`** primary button + **`Clear`**.


* Clicking **`Recategorize Ledger...`** opens a `Drawer` containing:
* **From Ledger** (`LedgerCombobox`, auto-populated with common ledgers present in the selected vouchers)
* **To Ledger** (`LedgerCombobox`)
* **Mandatory MCA Edit Reason** (`<input>` min 3 chars)
* Optional checkbox: *Skip locked / invoice-backed / reconciled vouchers automatically* (`skip_locked`)
* On error (`409`), display the exact list of blocked voucher numbers and lock reasons cleanly inside an inline `--status-danger-bg` banner. On success, clear selection, show confirmation toast/banner, and invalidate Day Book / Trial Balance / Ledger Statement queries.



### 4.4 Pre-Close Cleanup Radar (`frontend/src/features/reports/CleanupRadarView.tsx`)

* Add `"Cleanup Radar"` under Reports in `AppShell.tsx` and `CommandPalette.tsx` (`Alt+G`).
* **Top Bar:** Date Range / FY picker, **`Re-Run Diagnostics`** button, and 3 KPI summary pills (`Critical Issues`, `Warnings`, `Checks Passed / 7`).
* **7 Severity-Grouped Diagnostic Cards:** Sorted `CRITICAL` → `WARNING` → `PASS`. Each card displays icon (`XCircle` / `AlertTriangle` / `CheckCircle2`), title, issue count, right-aligned tabular `₹` impact amount, and an expandable drill-down table:
* Clicking any voucher/invoice drill-down row opens the existing **`XRayDrawer`** immediately (glass-box audit inspection).


* Clicking any ledger-only drill-down row (`NEGATIVE_CASH_OR_BANK`, `UNCLEARED_SUSPENSE`, `EXPENSE_OUTLIER_3X`) navigates directly to `LedgerStatementView` for that ledger.
* `MSME_43BH_45_DAY_CLIFF` and `RULE_37_180_DAY_CLIFF` rows display Udyam No / days aged pill (`e.g. 48d / 45d cap`) and a 1-click **`WhatsApp`** chaser button.



### 4.5 Vendor ITC Grade Pills & Chaser Wiring

* Create `frontend/src/components/ui/VendorGradeBadge.tsx` rendering icon + grade label + match rate tooltip using `DESIGN_SYSTEM.md` tokens (`A` → `--status-success`, `B` → `--accent-primary`, `C` → `--status-warning`, `HOLD_RISK` → `--status-danger`).
* **Surface in 3 Live Workflows:**
1. **`Gstr2bImsTab.tsx`:** Display `<VendorGradeBadge/>` beside each supplier row + **`WhatsApp Chaser`** (`wa.me` anchor in new tab) and **`Copy Message`** buttons on `MISSING_IN_2B` and `VALUE_MISMATCH` rows.
2. **`InvoiceBuilderPage.tsx` (`F9` Purchase):** When a vendor is selected, show their live `<VendorGradeBadge/>` (plus MSME 43B(h) badge if `is_msme_vendor`) right beneath the party combobox, highlighting any existing `gst_at_risk` with 1-click chaser trigger.
3. **`QuickVoucherDrawer.tsx` (`F5` Payment):** When paying a vendor with Grade `C` or `HOLD_RISK`, render a compact inline `--status-warning-bg` / `--status-danger-bg` ITC Shield strip (`"Vendor Grade: HOLD RISK · ₹X GST missing in GSTR-2B"`) with **`WhatsApp Chaser`** and **`Copy`** buttons so the accountant has payment leverage before releasing full GST.





### 4.6 Visual GST Invoice Studio (`InvoiceStudioView.tsx`) & `TaxInvoicePrintView.tsx` Upgrade

* **Create `frontend/src/features/settings/InvoiceStudioView.tsx**` (add `"Invoice Studio"` under Settings/Workspace in `AppShell.tsx` and `Alt+G`):
* Left pane (controls): Layout picker (`CLASSIC_GST`, `CLEAN_MODERN`, `COMPACT_SERVICE`), Header style selector (`MONOCHROME`, `SUBTLE_SLATE`, `CLASSIC_BORDERED`), Logo uploader (`accept="image/png,image/jpeg,image/webp"`, client-side `<= 150 KB` guard + Base64 preview + Clear button), Bank Name / IFSC / Masked Account / Branch inputs, UPI VPA (with live regex check) & Payee Name inputs, Signatory Title, Terms textarea, and visibility toggles (`show_hsn`, `show_uqc`, `show_discount`, `show_upi_qr`, `show_bank_details`, `show_batch_expiry`).
* Right pane (live preview): Scaled live A4 miniature invoice preview using the exact same layout rules + live client-side SVG UPI QR rendered via `QRCode.toString(upiUri, { type: 'svg', margin: 1, width: 108 })`.
* Save button calls `PUT /api/v1/companies/current/invoice-template` and invalidates `["invoice-template", activeCompanyId]`.


* **Upgrade `frontend/src/features/vouchers/TaxInvoicePrintView.tsx`:**
* Fetch `useInvoiceTemplate()` (`GET /api/v1/companies/current/invoice-template`). Fallback cleanly to default `CLASSIC_GST` if unconfigured.
* Respect `layout` density spacing, `header_style` semantic border/fill classes, optional `logo_data_url` beside Seller heading, and column toggles (`show_hsn`, `show_uqc`, `show_discount`, `show_batch_expiry`) while preserving all existing HSN Summary & statutory fields.


* When `show_bank_details` is enabled and bank fields exist, render a crisp **Bank Details** block inside the bottom-left footer section.
* When `show_upi_qr` is enabled, `upi_vpa` is present, `inv.invoice_type === "SALES"`, and `inv.status !== "CANCELLED"`, generate a scannable client-side SVG QR code via `qrcode` encoding `upi://pay?pa={vpa}&pn={payee}&am={grandTotal2dp}&cu=INR&tn={inv.invoice_number}` (`grandTotal2dp` formatted to exact 2 decimal places without commas, e.g., `118000.00`), rendering it cleanly inside a `print-keep-together` box with label `"Scan to Pay via UPI"` + VPA in `--font-mono`. Guarantee 100% crisp `@media print` Light Mode output.





### 4.7 Dual-Persona Workspace Toggle, Hold-`Alt` Hints & `390px` Owner Pocket Brief

* **`frontend/src/hooks/useWorkspacePersona.ts`:** React context + hook storing `persona: 'ACCOUNTANT' | 'OWNER'` in `localStorage` (`lp_workspace_persona_v1`, default `'ACCOUNTANT'`).
* **`AppShell.tsx` Dual-Persona Switcher:**
* Add a compact segmented toggle **`Accountant` | `Owner**` in the topbar (and inside the mobile slide-over drawer).
* In **`ACCOUNTANT`** mode: preserve exact Tally navigation labels (`Day Book`, `Chart of Accounts`, `Trial Balance`, `Profit & Loss`, `Balance Sheet`, `Columnar Register`, `Cleanup Radar`, `GST & Tax Hub`, `Bulk Import`, `Invoice Studio`) and persistent `<Kbd>` chips.
* In **`OWNER`** mode: remap sidebar labels to plain English (`Home Brief`, `Money In` → Sales Invoices, `Money Out` → Purchase Bills, `Who Owes Me` → Aging/Receivables, `Bank & Cash` → Banking, `Taxes & Cash Risks` → Cleanup Radar / Compliance Hub, `Invoice Look` → Invoice Studio, `Import Data` → Bulk Import) while hitting the **exact same backend endpoints** so every balance is 100% identical. Hide dense `<Kbd>` chips by default in Owner mode.


* **Guided Hold-`Alt` Discovery (`frontend/src/components/layout/HoldAltOverlay.tsx`):**
* Mount once inside `AppShell.tsx` (desktop `>= 1024px` only).
* On `keydown` when `e.key === "Alt"` (and no other modifier/key pressed, and focus not inside `input`/`textarea`/`select`), start a `450ms` timer. If `Alt` is still held after `450ms`, reveal a non-blocking floating keycap HUD bar (`--bg-raised`, `--border-strong`, `--shadow-md`, `--z-modal`) showing core shortcuts (`Alt+G` Go To · `Alt+4..9` Vouchers · `Alt+C` New Party · `Alt+Q` Quick Voucher · `Ctrl+E` Export · `F8` Columnar).
* Cancel timer and hide overlay immediately on any other keydown (so `Alt+G`, `Alt+4..9`, etc. trigger instantaneously without interference), `keyup` of `Alt`, or `window.blur`. Respect `prefers-reduced-motion`.




* **`390px` Owner Pocket Brief (`frontend/src/features/dashboard/OwnerPocketBrief.tsx`):**
* Inside `FinancialCommandPage.tsx`, when `persona === 'OWNER'` on viewports `< 768px` (and via a subtle `"Pocket Brief"` view toggle on larger screens in Owner mode), render `OwnerPocketBrief` — strictly single-column, zero horizontal overflow at `390px`, every interactive control `>= 44px` tall:


1. **Live Cash & Bank Card:** Total liquid cash + bank balance in `--fs-kpi` tabular INR + itemized Cash/Bank rows.
2. **Overdue Receivables Card:** Total overdue AR + top 5 overdue customers with a 1-tap **`WhatsApp Remind`** button (`wa.me` link pre-filled with overdue amount + company UPI link if configured).
3. **Pending OCR Bills Card:** Count of `NEEDS_REVIEW` documents from `GET /api/v1/automation/ocr/documents` + 1-tap **`Review Bills`** navigation button.
4. **Low-Stock & MSME 43B(h) Shield Card:** Count/top items at or below reorder level + unpaid MSME Sec 43B(h) bills approaching or past 45 days from `GET /api/v1/reports/health-check`.





---

## 5. Comprehensive Async Pytest Suite (`backend/tests/test_m7b_imports_health_and_ux_moat.py`)

Reuse the existing async SQLite test fixture and `httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")` from `backend/tests/conftest.py`. Seed both Indian companies (`Bharat Hardware` & `Deccan Precision`) to verify strict `X-Company-Id` tenant isolation.

### Mandatory Test Cases & Exact Numeric Assertions

1. **`test_bulk_import_dry_run_commit_auto_masters_and_size_limit`:**
* **Invalid File Rejection:** Upload a `.csv` with (a) an invalid Mod-36 GSTIN (`27AAPFU0939F1ZA`) for `LEDGERS`, and (b) an unbalanced voucher group (`Dr 1000.00` vs `Cr 900.00`) for `VOUCHERS`.
* Assert `POST /api/v1/imports/dry-run` returns `200` with `error_count >= 1`, `can_commit is False`, and exact cell error reasons.
* Assert `POST /api/v1/imports/commit` on the invalid CSV returns HTTP `422` and creates ZERO database rows.


* **Valid 10-Row Atomic Commit + Auto-Create Masters:** Upload a valid 10-row `VOUCHERS` CSV referencing 2 brand-new expense/party ledgers not yet in DB.
* Assert dry-run with `auto_create_masters=False` flags `error_count > 0`; dry-run with `auto_create_masters=True` returns `error_count == 0`, `can_commit is True`, and lists both missing ledgers in `missing_ledgers`.
* Assert `POST /api/v1/imports/commit` with `auto_create_masters=True` returns `200`, `created_count == 10`, `auto_created_ledgers_count == 2`.
* Assert live `GET /api/v1/reports/trial-balance` remains strictly balanced (`total_debit == total_credit`, drift `Decimal("0.0000")`).
* Assert `audit_logs` contains 1 `BULK_IMPORT` summary event plus 10 `VOUCHER` `CREATE` events.


* **Preset CRUD & 5 MB Guard:** Save, list, and delete an `ImportMappingPreset`; upload a `> 5 MB` synthetic payload to `/api/v1/imports/dry-run` and assert HTTP `413`.


2. **`test_unlimited_batch_recategorize_30_vouchers_and_safety_locks`:**
* Create 30 unlocked `POSTED` `PAYMENT` vouchers debiting `Office Expenses` (`₹1,000.0000` each) and crediting `Cash`.
* Call `POST /api/v1/vouchers/batch-recategorize` with all 30 `voucher_ids` (proving no 25-row cap), swapping `Office Expenses` → `Repairs & Maintenance` with `edit_reason="Reclassify annual workshop repairs"`.
* Assert HTTP `200`, `updated_count == 30`, `audit_events_written == 30`.
* Assert every one of the 30 vouchers now has `version_seq >= 2` (bumped by 1), lines point to `Repairs & Maintenance`, 30 `VOUCHER` `UPDATE` rows exist in `audit_logs`, and Trial Balance remains strictly balanced (`Decimal("0.0000")` drift).
* **BRS-Reconciled Safety Lock:** Create a bank payment voucher, match/reconcile it against a `BankStatementLine`, and submit it to `POST /api/v1/vouchers/batch-recategorize` (`skip_locked=False`).
* Assert HTTP `409` with `error_code == "BRS_RECONCILED_VOUCHER"` and confirm the voucher's `ledger_id` and `version_seq` are completely unchanged.


3. **`test_pre_close_cleanup_radar_all_7_checks`:**
* Seed isolated test fixtures for a clean company/FY targeting all 7 checks:
1. Overdraw `Cash` ledger by `₹5,000.0000` (abnormal Cr closing balance → `NEGATIVE_CASH_OR_BANK`).
2. Post `₹2,500.0000` into a `Suspense A/c` ledger (`UNCLEARED_SUSPENSE`).
3. Post two `PURCHASE` invoices from the same vendor GSTIN with `supplier_invoice_no="INV-0042"` and `supplier_invoice_no="INV/42"` (`DUPLICATE_VENDOR_BILLS` normalized match).
4. Post `₹10,000.0000` expense in prior window and `₹45,000.0000` (`4.5x`) in current window for `Travelling Expenses` (`EXPENSE_OUTLIER_3X`).
5. Post an unpaid ITC-eligible `PURCHASE` invoice dated 165 days before `as_of_date` (`RULE_37_180_DAY_CLIFF`).
6. Create an MSME vendor (`is_msme_vendor=True`, `msme_udyam_no="UDYAM-UP-01-0001234"`, `msme_payment_terms_days=30`) and post an unpaid `PURCHASE` invoice dated 38 days before `as_of_date` (`MSME_43BH_45_DAY_CLIFF`, `severity == "CRITICAL"`).
7. Insert an `UNRECONCILED` `BankStatementLine` dated 25 days before `as_of_date` (`UNRECONCILED_BANK_ITEMS`).


* Call `GET /api/v1/reports/health-check?from_date=...&to_date=...&as_of_date=...`.
* Assert HTTP `200`, `len(checks) == 7`, and EVERY ONE of the 7 codes has `status == "FLAGGED"`, `count >= 1`, exact expected `impact_amount`, and populated `drilldown_records`.


4. **`test_vendor_itc_reliability_grades`:**
* Create Vendor Alpha (`party_phone="9876543210"`) with 2 posted GST purchase bills (`₹1,800.0000` GST each) both matched `EXACT_MATCH` in `gstr2b_records`.
* Create Vendor Beta (`party_phone="9123456789"`) with 2 posted GST purchase bills (`₹3,600.0000` GST each = `₹7,200.0000` total GST) absent from `gstr2b_records`.
* Call `GET /api/v1/tax/india/vendor-grades`.
* Assert Vendor Alpha has `grade == "A"`, `match_rate == "100.0000"`, `gst_at_risk == "0.0000"`.
* Assert Vendor Beta has `grade == "HOLD_RISK"`, `missing_in_2b_count == 2`, `gst_at_risk == "7200.0000"`, `len(missing_invoices) == 2`, and `party_phone == "9123456789"`.


5. **`test_visual_invoice_template_validation_and_tenant_isolation`:**
* Call `PUT /api/v1/companies/current/invoice-template` on Company A with valid `layout="CLEAN_MODERN"`, `upi_vpa="bharathardware@upi"`, `upi_payee_name="Bharat Hardware"`, small valid PNG `logo_data_url`, and `show_upi_qr=True`.
* Assert HTTP `200` and `GET /api/v1/companies/current/invoice-template` on Company A returns the exact persisted config, while `GET` with `X-Company-Id: <Company B>` still returns default `CLASSIC_GST` with `upi_vpa is None`.
* Assert `PUT` with invalid UPI VPA (`"not-a-valid-vpa"`) returns HTTP `422`.
* Assert `PUT` with a base64 PNG `logo_data_url` exceeding `150 KB` (e.g., 160 KB decoded) returns HTTP `422`.
* Assert `PUT` with a non-image data URI (`data:text/html;base64,...`) returns HTTP `422`.
* Assert `audit_logs` recorded the Company A template update.



---

## 6. Exact Verification Commands, Live Checklist & Completion Protocol

### 6.1 Backend Verification Commands (Must Pass 100%)

```bash
cd backend
source .venv/bin/activate
alembic upgrade head
alembic downgrade -1
alembic upgrade head
pytest tests/test_m7b_imports_health_and_ux_moat.py -v
pytest tests/ -v
deactivate

```

### 6.2 Frontend Verification Commands (Must Pass 0 Errors, 0 Warnings)

Note: Use `-f json` for ESLint on Node 18 / ESLint 10 compatibility.

```bash
cd frontend
npx eslint . -f json --max-warnings 0
npx tsc --noEmit
npm run build

```

### 6.3 Live Desktop (`1440×900`) & Mobile (`390×844`) Smoke Test Checklist

1. **Bulk Import Studio:** Drop a 5-row synthetic `.csv` with 1 intentionally broken GSTIN/unbalanced row → confirm red error pill blocks commit → fix row and enable **"Auto-Create Missing Masters"** → commit atomically → verify Trial Balance remains `₹0.00` difference.
2. **Unlimited Batch Recategorize:** Open **Day Book**, select multiple unlocked vouchers via checkboxes, click **`Recategorize Ledger...`**, enter MCA reason, apply, and verify updated lines + `XRayDrawer` MCA Edit Log diff.
3. **Cleanup Radar & `wa.me` Chaser:** Open **Cleanup Radar**, expand flagged diagnostic cards (including MSME 43B(h) and Rule 37 180-day alerts), click a voucher row to open `XRayDrawer`, and click **`WhatsApp Chaser`** to verify a clean pre-filled `[https://wa.me/91](https://wa.me/91)...` URL opens.
4. **Vendor ITC Grades:** Open **Compliance Hub → GSTR-2B / IMS**, **F9 Purchase**, and **F5 Payment**; verify Vendor Grade pills (`A` / `B` / `C` / `Hold Risk`) render with icon + semantic token alongside 1-click chaser buttons.
5. **Visual GST Invoice Studio & UPI QR Print (`Ctrl+P`):** Open **Invoice Studio**, enter dummy UPI VPA `bharathardware@upi` and upload a `< 150 KB` PNG logo, save, open any posted Sales Invoice Print Preview, and confirm the scannable client-side SVG UPI QR renders crisply in Light Mode `@media print`.
6. **Dual-Persona, Hold-`Alt` & `390px` Owner Pocket Brief:** Toggle **Accountant ↔ Owner** in topbar (confirm plain-English labels match exact figures), hold **`Alt`** for `450ms` on desktop (confirm shortcut overlay fades in and vanishes cleanly on release), then resize Brave DevTools to **`390×844`** in Owner mode to verify **`OwnerPocketBrief`** renders all 4 cards with `>= 44px` tap targets and zero horizontal overflow (Light & Dark Mode).



### 6.4 Failure Cap & `TASK_STATE.md` Handoff

* **2-Strike Error Cap:** If any migration, pytest, ESLint, or TypeScript check fails, attempt at most 2 targeted fixes. If still failing after 2 attempts, STOP immediately and record the failing command, involved file paths, and full terminal traceback in `ERROR_LOG.md`.


* **On Success — Update `TASK_STATE.md`:** Append a **Milestone 7B Completed** section containing:
1. Complete list of created and modified files.
2. Exact Alembic upgrade/downgrade/upgrade result, `pytest tests/ -v` pass count, and frontend `eslint` / `tsc` / `vite build` summary.
3. **Beginner Architecture Summary:** A concise plain-English explanation of how the Bulk Import dry-run/commit pipeline, Batch Recategorize safety locks, 7-check Cleanup Radar, Vendor ITC Grades + `wa.me` Chaser, Visual Invoice Studio UPI QR, and Dual-Persona Owner Pocket Brief connect end-to-end across backend and frontend.


4. **Next Milestone:** Milestone 8 (Auth/ACL F1+F11, Dual-Vendor Security Audit, Neon PostgreSQL + RLS Cutover, Visual QA Gate #3, and Production/Offline Deploy).
