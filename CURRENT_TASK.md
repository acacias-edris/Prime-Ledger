# CURRENT_TASK.md — Milestone 7A (Domestic India Edition)

**Milestone:** 7A — CompuGST-Grade 12-Month YTD GST Reconciliation (GSTR-1/3B/2B/2A + DRC-01B/01C), Auto GSTR-9/9C Builder, Multi-Company CA Compliance Board, Tally `F8` Columnar Register & Universal `Ctrl+E` Configurable Excel (`openpyxl`) Export Engine

**Execution Agent:** Gemini 4 Hydrogen (Google Antigravity — New Worktree Mode)

**Target Stack:** FastAPI 0.165.0 · Pydantic v2.14+ · SQLAlchemy 2.1+ Async · Alembic 1.20.1 (`render_as_batch=True`) · `openpyxl` · Vite 6.4 · React 19.3 · Tailwind CSS v4.3.5 · TanStack Table v9

---

## 0. Scope Lock, Pre-Flight Inspection & Non-Negotiable Invariants

### Mandatory Pre-Flight Read List (Read Before Editing Any File)

Inspect these existing repository files first so every import, field name, enum, and UI primitive matches the live codebase verbatim:

* `AGENTS.md`, `DESIGN_SYSTEM.md`, `TASK_STATE.md`
* `backend/app/core/database.py`, `backend/app/core/money.py`, `backend/app/core/tenancy.py`
* `backend/app/models/__init__.py`, `backend/app/models/company.py`, `backend/app/models/ledger.py`, `backend/app/models/invoicing.py`, `backend/app/models/tax_compliance.py`, `backend/app/models/audit.py`
* `backend/alembic/env.py` and the latest migration file under `backend/alembic/versions/`
* `backend/app/modules/banking/parser.py` (`sanitize_csv_cell`)
* `backend/app/modules/audit/service.py` (`record_audit_event`)
* `backend/app/modules/ledger/service.py` (Trial Balance, Profit & Loss, Balance Sheet, Ledger Statement, Day Book, `_get_company`, `_acquire_company_write_lock`)
* `backend/app/modules/tax_india/` (`router.py`, `schemas.py`, `validators.py`, `gstr1_service.py`, `gstr2b_service.py`, `gstr3b_service.py`, `tds_service.py`)
* `backend/app/main.py` and `backend/app/seed/dummy_company.py`
* `frontend/src/lib/api.ts`, `frontend/src/hooks/useKeymap.ts`, `frontend/src/hooks/useIndiaTax.ts`, `frontend/src/hooks/useAccounting.ts`
* `frontend/src/components/layout/AppShell.tsx`, `frontend/src/components/ui/CommandPalette.tsx`, `frontend/src/components/ui/DataTable.tsx`, `frontend/src/components/ui/Drawer.tsx`
* `frontend/src/features/accounting/` (`ChartOfAccountsView.tsx`, `DayBookView.tsx`, `LedgerStatementView.tsx`, `TrialBalanceView.tsx`, `ProfitLossView.tsx`, `BalanceSheetView.tsx`)
* `frontend/src/features/vouchers/InvoiceListPage.tsx` and `frontend/src/features/tax/ComplianceHubPage.tsx`



### Strict Engineering & Domestic Scope Guardrails

* **Domestic India Lock:** Strictly `INR`, `INDIAN_LAKH` Lakh/Crore grouping, `Apr–Mar` Fiscal Years, and India GST/TDS/MCA compliance only. Zero Forex/multi-currency, zero US/UK tax, zero Plaid.
* **Zero Floating-Point Money:** All backend arithmetic MUST use `decimal.Decimal` quantized via `quantize_money` (`ROUND_HALF_UP` to `0.0001`). Pydantic v2 response schemas serialize all monetary fields as exact 4-dp decimal strings. The SOLE permitted conversion to `float` is at final `openpyxl` worksheet cell assignment (`cell.value = float(val)`).
* **Zero Heavy Dependencies:** Use `openpyxl` (already pinned in `backend/requirements.txt`) and Python stdlib (`csv`, `io`, `json`, `re`) only. Do NOT install Pandas, WeasyPrint, or Playwright.
* **Tenant Continuity:** Every single-company read/write endpoint MUST resolve `company_id` via `Depends(get_active_company_id)` (`X-Company-Id` header) and filter every SQL query by `company_id`.
* **Constraint Naming & SQLite Trigger Safety:** Every `CheckConstraint`, `UniqueConstraint`, and `Index` MUST carry an explicit `name="..."`. Keep the Alembic migration strictly additive (two new tables only) so existing SQLite `audit_logs` immutability triggers remain intact.
* **Design System Lock:** Use ONLY semantic CSS variables from `DESIGN_SYSTEM.md` (`tokens.css` / `index.css`). Zero raw hex colors in TSX/CSS, zero `forwardRef` (React 19.3 ref-as-prop), `lucide-react` icons only, tabular right-aligned numbers (`--font-num` / `--font-mono`), and never convey status by color alone.



### File Manifest

| Action | Path | Responsibility |
| --- | --- | --- |
| Create | `backend/app/models/gst_recon.py` | `GstPortalSnapshot` and `Gstr2aRecord` ORM models + named constraints |
| Modify | `backend/app/models/__init__.py`, `backend/alembic/env.py` | Export and register new models for Alembic autogenerate |
| Create | `backend/alembic/versions/<rev>_m7a_gst_recon_tables.py` | Batch-safe migration creating `gst_portal_snapshots` & `gstr2a_records` |
| Create | `backend/app/modules/tax_india/ytd_recon_service.py` | Portal snapshot upserts, GSTR-2A importer, 12-month YTD recon, DRC-01B/01C, Portal Ledger Mirror, CA Compliance Board |
| Create | `backend/app/modules/tax_india/gstr9_service.py` | Auto GSTR-9 (Tables 4–9, 17) + GSTR-9C (Tables 5, 9, 12) + 3-sheet `.xlsx` builder |
| Modify | `backend/app/modules/tax_india/schemas.py`, `router.py` | Pydantic v2 contracts and REST endpoints for YTD Recon, GSTR-9/9C, and CA Board |
| Create | `backend/app/modules/reporting/__init__.py` | Reporting package initializer |
| Create | `backend/app/modules/reporting/excel_exporter.py` | Shared zero-pandas `openpyxl` workbook engine + companion CSV exporter |
| Create | `backend/app/modules/reporting/schemas.py` | Columnar Register, Universal Export, and Multi-Ledger Audit Pack Pydantic schemas |
| Create | `backend/app/modules/reporting/service.py` | `F8` Columnar pivot engine, 7-report universal export adapters, Multi-Ledger Audit Pack builder |
| Create | `backend/app/modules/reporting/router.py` | `/api/v1/reports/columnar-register`, `/export`, `/audit-pack-xlsx` |
| Modify | `backend/app/main.py` | Mount `reporting_router` |
| Create | `backend/tests/test_m7a_ytd_gst_and_excel_reporting.py` | Full async pytest suite with exact `Decimal` and `openpyxl` assertions |
| Create | `frontend/src/api/reporting.ts` | Typed reporting/export API client + binary blob download helper |
| Create | `frontend/src/hooks/useReporting.ts` | TanStack Query v5 hooks for Columnar Register, Universal Export, and Audit Pack |
| Modify | `frontend/src/hooks/useIndiaTax.ts` | Add hooks for YTD Recon, Portal Snapshot, GSTR-2A import, GSTR-9/9C, CA Compliance Board |
| Create | `frontend/src/components/reporting/ExportConfigDrawer.tsx` | Universal `Ctrl+E` configurable export drawer with 3 saved presets + `localStorage` memory |
| Create | `frontend/src/features/reports/ColumnarRegisterView.tsx` | Live Tally `F8` pivoted TanStack Table v9 view + toggle bar + sticky totals |
| Create | `frontend/src/features/tax/YtdGstReconTab.tsx` | 12-Month Apr–Mar matrix, DRC-01B/01C pills, Snapshot/2A upload modals, Late-Filer drawer, Ledger Mirror |
| Create | `frontend/src/features/tax/Gstr9AnnualTab.tsx` | Live GSTR-9 & GSTR-9C tie-out cards + 1-click `.xlsx` download |
| Create | `frontend/src/features/tax/CaComplianceBoardTab.tsx` | Multi-company GSTR-1 / IMS / GSTR-3B / TDS / 3-Year Time-Bar board |
| Modify | `ComplianceHubPage.tsx`, `ChartOfAccountsView.tsx`, `LedgerStatementView.tsx`, `DayBookView.tsx`, `TrialBalanceView.tsx`, `ProfitLossView.tsx`, `BalanceSheetView.tsx`, `InvoiceListPage.tsx`, `AppShell.tsx`, `CommandPalette.tsx`, `useKeymap.ts`, `App.tsx` | Wire 3 new tax tabs, `Ctrl+E` export trigger, `F8` Columnar shortcut, and CoA Audit Pack export button |

---

## 1. Database Models & Alembic Migration (`backend/app/models/gst_recon.py`)

Reuse `Base` (`app.core.database`), `MoneyNumeric18_4` and `ZERO` (`app.core.money`), and UTC helper `_utc_now()` matching `backend/app/models/tax_compliance.py`.

### 1.1 `GstPortalSnapshot` (`__tablename__ = "gst_portal_snapshots"`)

Define `StrEnum` classes `GstPortalSnapshotType` (`GSTR1_FILED`, `GSTR3B_FILED`, `PORTAL_LEDGER`) and `GstFilingStatus` (`PENDING`, `IN_PROGRESS`, `FILED`).

| Column | SQLAlchemy Type | Constraints / Default | Notes |
| --- | --- | --- | --- |
| `id` | `Mapped[int]` | `primary_key=True` | Surrogate PK |
| `company_id` | `Mapped[int]` | `ForeignKey("companies.id", ondelete="RESTRICT")`, `nullable=False`, `index=True` | Tenant boundary |
| `fiscal_year_id` | `Mapped[int]` | `ForeignKey("fiscal_years.id", ondelete="RESTRICT")`, `nullable=False`, `index=True` | Links snapshot to Apr–Mar FY |
| `period_mmyyyy` | `Mapped[str]` | `String(6)`, `nullable=False` | GSTN period `MMYYYY` (e.g. `"102026"`) |
| `snapshot_type` | `Mapped[str]` | `String(24)`, `nullable=False` | `GSTR1_FILED`, `GSTR3B_FILED`, or `PORTAL_LEDGER` |
| `filing_status` | `Mapped[str]` | `String(16)`, `nullable=False`, `default="PENDING"` | `PENDING`, `IN_PROGRESS`, or `FILED` |
| `filing_date` | `Mapped[date | None]` | `Date`, `nullable=True` | Portal filing date |
| `arn` | `Mapped[str | None]` | `String(32)`, `nullable=True` | GSTN Acknowledgement Reference Number |
| `outward_taxable` | `Mapped[Decimal]` | `MoneyNumeric18_4`, `nullable=False`, `default=ZERO` | Total outward taxable value |
| `outward_igst` | `Mapped[Decimal]` | `MoneyNumeric18_4`, `nullable=False`, `default=ZERO` | Outward IGST |
| `outward_cgst` | `Mapped[Decimal]` | `MoneyNumeric18_4`, `nullable=False`, `default=ZERO` | Outward CGST |
| `outward_sgst` | `Mapped[Decimal]` | `MoneyNumeric18_4`, `nullable=False`, `default=ZERO` | Outward SGST |
| `outward_cess` | `Mapped[Decimal]` | `MoneyNumeric18_4`, `nullable=False`, `default=ZERO` | Outward Compensation Cess |
| `itc_igst` | `Mapped[Decimal]` | `MoneyNumeric18_4`, `nullable=False`, `default=ZERO` | GSTR-3B Table 4 net ITC IGST |
| `itc_cgst` | `Mapped[Decimal]` | `MoneyNumeric18_4`, `nullable=False`, `default=ZERO` | GSTR-3B Table 4 net ITC CGST |
| `itc_sgst` | `Mapped[Decimal]` | `MoneyNumeric18_4`, `nullable=False`, `default=ZERO` | GSTR-3B Table 4 net ITC SGST |
| `itc_cess` | `Mapped[Decimal]` | `MoneyNumeric18_4`, `nullable=False`, `default=ZERO` | GSTR-3B Table 4 net ITC Cess |
| `cash_ledger_balance` | `Mapped[Decimal]` | `MoneyNumeric18_4`, `nullable=False`, `default=ZERO` | Electronic Cash Ledger balance (`PORTAL_LEDGER`) |
| `credit_ledger_balance` | `Mapped[Decimal]` | `MoneyNumeric18_4`, `nullable=False`, `default=ZERO` | Electronic Credit Ledger balance (`PORTAL_LEDGER`) |
| `liability_ledger_balance` | `Mapped[Decimal]` | `MoneyNumeric18_4`, `nullable=False`, `default=ZERO` | Electronic Liability Register balance (`PORTAL_LEDGER`) |
| `raw_json` | `Mapped[str | None]` | `Text`, `nullable=True` | Raw uploaded GSTN JSON payload for audit traceability |
| `updated_at` | `Mapped[datetime]` | `DateTime(timezone=True)`, `nullable=False`, `default=_utc_now`, `onupdate=_utc_now` | UTC last-updated timestamp |

**Named Constraints & Indexes on `gst_portal_snapshots`:**

* `UniqueConstraint("company_id", "period_mmyyyy", "snapshot_type", name="uq_gst_portal_snap_key")`
* `CheckConstraint("snapshot_type IN ('GSTR1_FILED','GSTR3B_FILED','PORTAL_LEDGER')", name="ck_gst_portal_snap_type")`
* `CheckConstraint("filing_status IN ('PENDING','IN_PROGRESS','FILED')", name="ck_gst_portal_snap_status")`
* `CheckConstraint("length(period_mmyyyy) = 6", name="ck_gst_portal_snap_period_len")`
* `Index("ix_gst_portal_snap_company_fy_period", "company_id", "fiscal_year_id", "period_mmyyyy")`

### 1.2 `Gstr2aRecord` (`__tablename__ = "gstr2a_records"`)

| Column | SQLAlchemy Type | Constraints / Default | Notes |
| --- | --- | --- | --- |
| `id` | `Mapped[int]` | `primary_key=True` | Surrogate PK |
| `company_id` | `Mapped[int]` | `ForeignKey("companies.id", ondelete="RESTRICT")`, `nullable=False`, `index=True` | Tenant boundary |
| `period_mmyyyy` | `Mapped[str]` | `String(6)`, `nullable=False` | Return period `MMYYYY` |
| `supplier_gstin` | `Mapped[str]` | `String(15)`, `nullable=False` | Uppercase 15-char supplier GSTIN (`ctin`) |
| `supplier_name` | `Mapped[str | None]` | `String(160)`, `nullable=True` | Supplier trade/legal name (`trdnm` / `cname`) |
| `invoice_number` | `Mapped[str]` | `String(64)`, `nullable=False` | Raw supplier invoice number (`inum`) |
| `normalized_invoice_no` | `Mapped[str]` | `String(64)`, `nullable=False` | Normalized token for 2A-vs-2B matching |
| `invoice_date` | `Mapped[date]` | `Date`, `nullable=False` | Supplier invoice date (`idt`) |
| `taxable_value` | `Mapped[Decimal]` | `MoneyNumeric18_4`, `nullable=False`, `default=ZERO` | Sum of `txval` across rate items |
| `igst_amount` | `Mapped[Decimal]` | `MoneyNumeric18_4`, `nullable=False`, `default=ZERO` | Sum of `iamt` |
| `cgst_amount` | `Mapped[Decimal]` | `MoneyNumeric18_4`, `nullable=False`, `default=ZERO` | Sum of `camt` |
| `sgst_amount` | `Mapped[Decimal]` | `MoneyNumeric18_4`, `nullable=False`, `default=ZERO` | Sum of `samt` |
| `cess_amount` | `Mapped[Decimal]` | `MoneyNumeric18_4`, `nullable=False`, `default=ZERO` | Sum of `csamt` |
| `counterparty_filing_status` | `Mapped[str]` | `String(8)`, `nullable=False`, `default="Y"` | `'Y'` or `'N'` (`cfs` / `cfs3b`) |
| `gstr1_filing_date` | `Mapped[date | None]` | `Date`, `nullable=True` | Counterparty GSTR-1 filing date (`fldtr1`) |
| `imported_at` | `Mapped[datetime]` | `DateTime(timezone=True)`, `nullable=False`, `default=_utc_now` | UTC import timestamp |

**Named Constraints & Indexes on `gstr2a_records`:**

* `UniqueConstraint("company_id", "period_mmyyyy", "supplier_gstin", "normalized_invoice_no", name="uq_gstr2a_key")`
* `CheckConstraint("counterparty_filing_status IN ('Y','N')", name="ck_gstr2a_cf_status")`
* `CheckConstraint("length(period_mmyyyy) = 6", name="ck_gstr2a_period_len")`
* `Index("ix_gstr2a_company_period_gstin", "company_id", "period_mmyyyy", "supplier_gstin")`

### 1.3 Registration & Migration Rules

1. Import and export `GstPortalSnapshot`, `GstPortalSnapshotType`, `GstFilingStatus`, and `Gstr2aRecord` in `backend/app/models/__init__.py`.
2. Ensure `backend/alembic/env.py` imports `app.models` (including `gst_recon`) so `Base.metadata` discovers both tables.
3. Generate migration via `alembic revision --autogenerate -m "m7a_gst_recon_tables"`. Manually inspect the generated script to verify:
* Only `create_table("gst_portal_snapshots", ...)` and `create_table("gstr2a_records", ...)` plus their indexes exist.
* Zero unintended diffs on `audit_logs`, `vouchers`, or existing tables, preserving all SQLite append-only triggers.
* Clean `downgrade()` drops both tables in reverse order.



---

## 2. 12-Month YTD GST Reconciliation, GSTR-9/9C & CA Compliance Board

All services live in `backend/app/modules/tax_india/` and reuse `parse_return_period` (`validators.py`), `Gstr2bRecord` / `TdsDeduction` (`models/tax_compliance.py`), `Invoice` / `InvoiceLine` (`models/invoicing.py`), `Ledger` / `AccountGroup` / `Voucher` (`models/ledger.py`), `record_audit_event` (`modules/audit/service.py`), and `gstr3b_service.py` / `ledger/service.py`.

### 2.1 Invoice Number Normalization Contract

Reuse the existing normalizer in `gstr2b_service.py` if already defined; otherwise define a shared helper `normalize_gst_invoice_no(raw: str) -> str` in `validators.py` and apply it identically to both `gstr2a_records.normalized_invoice_no` and `gstr2b_records.invoice_no` during 2A-vs-2B set matching:

* Trim whitespace, uppercase, strip `/`, `-`, spaces, and leading zeros on pure-digit tokens (e.g. `"INV/26-27/0042"` → `"INV26270042"`, `"000123"` → `"123"`).

### 2.2 Portal Snapshot & GSTR-2A Importers (`ytd_recon_service.py`)

**Constant:** `MAX_GST_JSON_BYTES = 5 * 1024 * 1024` (5 MB). Reject oversized payloads with HTTP `413 Payload Too Large` before JSON parsing.

#### Endpoint A: `POST /api/v1/tax/india/portal-snapshots/{period}`

* **Auth/Tenant:** `company_id: int = Depends(get_active_company_id)`. Validate `period` via `parse_return_period(period)`.
* **Dual Input Modes:** Support BOTH:
1. `application/json` body matching `PortalSnapshotUpsertRequest` (manual summary entry: `snapshot_type`, `filing_status`, `filing_date`, `arn`, `outward_*`, `itc_*`, `cash_ledger_balance`, `credit_ledger_balance`, `liability_ledger_balance`, optional `gstn_json` dict).
2. `multipart/form-data` upload (`snapshot_type`, optional `filing_status`, `filing_date`, `arn`, and `file: UploadFile` containing GSTN filed GSTR-1 / GSTR-3B / Portal Ledger JSON). Read stream up to `MAX_GST_JSON_BYTES + 1`; if length exceeds `MAX_GST_JSON_BYTES`, raise HTTP `413`.


* **GSTN JSON Extraction Rules:**
* `GSTR1_FILED`: Sum `txval`, `iamt`, `camt`, `samt`, `csamt` across `b2b[].inv[].itms[].itm_det`, `b2cl[].inv[].itms[].itm_det`, `b2cs[]`, `exp[].inv[].itms[].itm_det`, and `cdnr[].nt[]` / `cdnur[]` (multiply Credit Notes `ntty == "C"` by `-1`, Debit Notes `"D"` by `+1`). Default `filing_status = "FILED"` when parsed from a filed GSTN JSON unless explicitly provided.
* `GSTR3B_FILED`: Read `sup_details` (`osup_det`, `osup_zero`, `osup_nil_exmp`, `isup_rev`) for outward taxable/taxes; read `itc_elg.itc_avl` minus `itc_elg.itc_rev` (or `itc_net` if present) for `itc_igst`, `itc_cgst`, `itc_sgst`, `itc_cess`.
* `PORTAL_LEDGER`: Read `cash_ledger_balance` (or `cash_bal.tot_rng_bal`), `credit_ledger_balance` (or `itc_bal.tot_rng_bal`), `liability_ledger_balance` (or `liab_bal.tot_rng_bal`).


* **Transaction & Audit:** Resolve `fiscal_year_id` by finding the company's `FiscalYear` covering `period_start` (raise HTTP `422` if no matching FY exists). Inside `begin_write_transaction(db)` + `_acquire_company_write_lock(db, company.id)`, upsert by `(company_id, period_mmyyyy, snapshot_type)`, capture `before_snapshot` / `after_snapshot`, and call `record_audit_event(entity_type="GST_PORTAL_SNAPSHOT", entity_id=snap.id, entity_ref=f"{snap.snapshot_type}-{period}", action_type="CREATE"|"UPDATE", ...)`.
* **Response (`200 OK`):** `GstPortalSnapshotRead` (all money fields serialized as 4-dp `Decimal` strings).

#### Endpoint B: `POST /api/v1/tax/india/gstr2a/{period}/import-json`

* **Input:** Accepts `multipart/form-data` (`file: UploadFile`) OR raw `application/json` body (enforce `MAX_GST_JSON_BYTES` HTTP `413` guard on both).
* **Parser Logic:** Iterate `b2b` (and `b2ba`, if present) supplier blocks (`ctin`, `trdnm`/`cname`, `cfs`/`cfs3b`, `fldtr1`), and each invoice (`inum`, `idt` supporting `DD-MM-YYYY` and `YYYY-MM-DD`, `itms[].itm_det` summing `txval`, `iamt`, `camt`, `samt`, `csamt` as exact `Decimal`). Normalize `supplier_gstin` (strip/upper) and `normalized_invoice_no`.
* **Idempotency:** Upsert on `uq_gstr2a_key (company_id, period_mmyyyy, supplier_gstin, normalized_invoice_no)`. On conflict, update taxable/tax amounts, `counterparty_filing_status`, `gstr1_filing_date`, and `imported_at` without duplicating rows.
* **Response (`200 OK`):** `Gstr2aImportResponse` (`period_mmyyyy`, `imported_count`, `updated_count`, `total_records`, `total_taxable`, `total_igst`, `total_cgst`, `total_sgst`, `total_cess`, `total_tax`).

### 2.3 12-Month Consolidated YTD GST Matrix (`GET /api/v1/tax/india/ytd-recon`)

* **Query Param:** `fiscal_year_id: int | None = None` (defaults to the active company's current/latest `FiscalYear`; HTTP `404` if not found for `company_id`).
* **Period Generation:** Generate exact ordered list of 12 `MMYYYY` strings from `fy.start_date` (April) through `fy.end_date` (March), e.g., `["042026", "052026", ..., "032027"]`, with human labels (`"Apr 2026"` .. `"Mar 2027"`).
* **Batched Data Loading (Zero N+1 Queries):**
1. All `POSTED` `Invoice` rows (with `selectinload(Invoice.lines)`) where `company_id == cid` and `invoice_date` between `fy.start_date` and `fy.end_date`.
2. All `GstPortalSnapshot` rows where `company_id == cid` and `period_mmyyyy.in_(fy_periods)`.
3. All `Gstr2bRecord` rows where `company_id == cid` and `return_period.in_(fy_periods)`.
4. All `Gstr2aRecord` rows where `company_id == cid` and `period_mmyyyy.in_(fy_periods)`.


* **Per-Month & YTD Computation Algorithm (Exact `Decimal`):**
1. **Outward Supply Recon (Books vs. GSTR-1 vs. GSTR-3B):**
* Classify outward invoices identically to `gstr3b_service.py` (Sales `+1`, Sales Debit Note `+1`, Sales Credit Note `-1`, excluding inward RCM).


* `books_outward_taxable`, `books_outward_tax` = sum of `igst + cgst + sgst + cess`.
* `gstr1_taxable`, `gstr1_tax` from `GSTR1_FILED` snapshot (`ZERO` if absent); `gstr1_status = snap.filing_status` or `"PENDING"`.
* `gstr3b_outward_taxable`, `gstr3b_outward_tax` from `GSTR3B_FILED` snapshot (`ZERO` if absent); `gstr3b_status = snap.filing_status` or `"PENDING"`.
* `diff_books_vs_1_tax = quantize_money(books_outward_tax - gstr1_tax)`.
* `diff_1_vs_3b_tax = quantize_money(gstr1_tax - gstr3b_outward_tax)`.
* **`drc_01b_risk`**: `True` whenever `gstr1_snap is not None and gstr3b_snap is not None and diff_1_vs_3b_tax > ZERO` (Rule 88C — GSTR-1 liability exceeds GSTR-3B discharged liability).


2. **Input Tax Credit Recon (Books Purchase vs. GSTR-2B vs. GSTR-2A vs. GSTR-3B):**
* `books_itc_total`: Sum eligible ITC on posted `PURCHASE` invoices (lines where `invoice.is_itc_eligible and line.is_itc_eligible`) minus eligible ITC reversed on purchase `DEBIT_NOTE` invoices.
* `gstr2b_itc_total`: Sum `igst + cgst + sgst + cess` from `gstr2b_records` where `itc_availability == "Y"` and `ims_action != "R"` (multiply `CDNR`/`CDNRA` by `-1`).
* `gstr2a_itc_total`: Sum `igst + cgst + sgst + cess` from `gstr2a_records`.
* `gstr3b_itc_total`: Sum `itc_igst + itc_cgst + itc_sgst + itc_cess` from `GSTR3B_FILED` snapshot (`ZERO` if absent).
* `diff_3b_vs_2b_itc = quantize_money(gstr3b_itc_total - gstr2b_itc_total)`.
* `diff_books_vs_2b_itc = quantize_money(books_itc_total - gstr2b_itc_total)`.
* **`drc_01c_risk`**: `True` whenever `gstr3b_snap is not None and diff_3b_vs_2b_itc > ZERO` (Rule 88D — GSTR-3B ITC claimed exceeds GSTR-2B available ITC).
* **Late-Filing Vendors (`late_filing_2a_only`):** For each month, build `keys_2b = {(r.supplier_gstin.upper(), normalize_gst_invoice_no(r.invoice_no)) for r in recs_2b}`. Every `Gstr2aRecord` whose `(r.supplier_gstin.upper(), r.normalized_invoice_no)` is NOT in `keys_2b` is emitted into `late_filing_2a_only` with `period_mmyyyy`, `supplier_gstin`, `supplier_name`, `invoice_number`, `invoice_date`, `taxable_value`, `total_itc`, `counterparty_filing_status`, `gstr1_filing_date`, and `reason = "Present in GSTR-2A but absent in GSTR-2B (likely filed after 11th cutoff — ITC deferred to next period)"`.


3. **Portal Electronic Ledger Mirror (`portal_ledger_mirror`):**
* Fetch latest `PORTAL_LEDGER` snapshot in the FY (ordered by calendar month desc).
* Query live GL closing balances as of `fy.end_date` (reusing Trial Balance calculator in `ledger/service.py`) for all ledgers under `GRP-DUTY` (`Duties & Taxes`):


* **Electronic Cash Ledger:** Match ledgers whose lowercase name contains `"electronic cash"` or `"gst cash"` (signed asset/credit net).
* **Electronic Credit Ledger:** Sum net Debit closing balances of Input GST ledgers (`"input igst"`, `"input cgst"`, `"input sgst"`, `"input cess"`).
* **Electronic Liability Ledger:** Sum net Credit closing balances of Output GST ledgers (`"output igst"`, `"output cgst"`, `"output sgst"`, `"output cess"`, excluding cash ledger).


* Compute `variance = quantize_money(portal_balance - books_gl_balance)` for each of the 3 heads, returning `status`: `"NO_SNAPSHOT"` (if no `PORTAL_LEDGER` snapshot exists), `"MATCHED"` (`variance == ZERO`), or `"VARIANCE"`.




* **Response Schema (`YtdGstReconResponse`):** `company_id`, `company_gstin`, `fiscal_year_id`, `fiscal_year_label`, `months: list[YtdReconMonthRow]` (always length 12), `ytd_totals: YtdReconTotalsRow`, `drc_01b_risk_months: list[str]`, `drc_01c_risk_months: list[str]`, `late_filing_2a_only: list[LateFiler2aItem]`, `portal_ledger_mirror: PortalLedgerMirrorRead`.

### 2.4 Auto GSTR-9 & GSTR-9C Annual Return Builder (`gstr9_service.py`)

#### Endpoints

* `GET /api/v1/tax/india/gstr9?fiscal_year_id=...` → `Gstr9AnnualResponse`
* `GET /api/v1/tax/india/gstr9/export-xlsx?fiscal_year_id=...` → Binary `.xlsx` (`{company_slug}_gstr9_9c_{fy_slug}.xlsx`)

#### GSTR-9 Calculation Specification (FY Scope)

1. **Table 4 (Outward & RCM Taxable Supplies):**
* `4A` B2C (outward taxable where customer GSTIN is null/empty), `4B` B2B (outward taxable with valid 15-char customer GSTIN), `4C` Exports with payment of tax (`EXPORT_WPAY`), `4D` SEZ with payment (`SEZ_WPAY`), `4G` Inward supplies liable to RCM (`PURCHASE` with `is_rcm=True`), `4I`/`4J` Outward Credit/Debit Notes (signed net), `4N` Subtotal (`4A + 4B + 4C + 4D + 4G + net CDNR`).


2. **Table 5 (Outward Exempt, Nil, Non-GST & Zero-Rated Without Tax):**
* `5A` Exports without payment (`EXPORT_LUT`), `5B` SEZ without payment (`SEZ_LUT`), `5D`/`5E`/`5F` Nil-rated/Exempt outward lines (`line_rate == ZERO` on non-zero-rated supplies), `5N` Total Annual Turnover per GSTR-9 (`Table 4N taxable - Table 4G RCM taxable + Table 5 subtotal`).


3. **Table 6 (ITC Availed):**
* `6A`: Sum of `itc_igst/cgst/sgst/cess` from 12-month `GSTR3B_FILED` snapshots. If zero `GSTR3B_FILED` snapshots exist for the FY, fall back to live FY books eligible ITC and set `table_6_source = "BOOKS_FALLBACK"` (otherwise `"GSTR3B_SNAPSHOTS"`).
* `6B`: Inward non-RCM supplies eligible ITC (from Books Purchase invoices).
* `6C`/`6D`: Inward RCM eligible ITC (from Books RCM Purchase invoices).
* `6O`: Total ITC Availed (`6B + 6C + 6D`).


4. **Table 7 (ITC Reversed & Ineligible):**
* `7E`: Section 17(5) blocked credits (from Purchase lines where `not (inv.is_itc_eligible and line.is_itc_eligible)`) + Purchase Debit Note ITC reversals.
* `7I`: Total Reversals; `7J`: Net ITC Available (`max(ZERO, 6O - 7I)`).


5. **Table 8 (GSTR-2B / 2A ITC Comparison):**
* `8A`: Total FY ITC auto-populated from `gstr2b_records` (`itc_availability == "Y"`, `ims_action != "R"`, CDNR subtracted); also include informational `gstr2a_total_itc`.
* `8B`: ITC as per Table `6B`.
* `8C`: ITC on FY inward supplies availed in next FY (defaults to `"0.0000"`).
* `8D`: Difference `8A - (8B + 8C)`.


6. **Table 9 (Tax Paid — Cash vs. ITC):**
* Per tax head (`IGST`, `CGST`, `SGST`, `Cess`): `tax_payable` (Table 4N total), `paid_through_itc` (sum of `CR` credits on Input GST ledgers inside posted `TAX_SETOFF` vouchers during FY, or fallback to `min(tax_payable, table_7j)` when no setoff vouchers posted), `paid_in_cash` (`max(ZERO, tax_payable - paid_through_itc)`).


7. **Table 17 (Outward HSN Summary):**
* Group all FY outward posted `InvoiceLine` rows by `(hsn_code or "UNCLASSIFIED", uqc or "OTH", combined_gst_rate)`: compute `total_quantity`, `taxable_value`, `igst`, `cgst`, `sgst`, `cess` (Credit Notes subtract, Debit Notes add).



#### GSTR-9C Reconciliation Specification (Live P&L / GL Tie-Out)

* **Direct Service Reuse:** Call `get_profit_and_loss(db, company_id=company.id, from_date=fy.start_date, to_date=fy.end_date)` (inspect exact function signature and response fields in `backend/app/modules/ledger/service.py`).
* **Table 5 (Annual Turnover Tie-Out):**
* `5A` (`audited_turnover_pnl`): Extract total operating revenue from live P&L (specifically Sales Accounts + Direct Incomes matching GST outward supplies; inspect `dummy_company.py` and `ledger/service.py` so seeded Bharat Hardware sales revenue matches `Invoice` outward turnover cleanly to `0.0000` when all sales are invoiced via `Invoice`, and document how direct journal sales vs. invoiced sales surface as `5R` variance!).
* `5P` (`adjusted_turnover`): Equals `5A` (structured placeholder `adjustments_5b_to_5o = "0.0000"`).
* `5Q` (`gstr9_turnover`): Equals GSTR-9 `Table 5N`.
* `5R` (`unreconciled_turnover`): `quantize_money(5P - 5Q)`.


* **Table 9 (Rate-Wise Tax Payable Tie-Out):**
* Group outward `InvoiceLine` tax by slab (`0%`, `5%`, `12%`, `18%`, `28%`, `RCM`) comparing Books Tax Payable (`9P`) vs. GSTR-9 Tax Paid (`9Q`), with `unreconciled_tax = 9P - 9Q`.


* **Table 12 (ITC Tie-Out):**
* `12A` / `12E` (`itc_per_books`): Net eligible ITC booked in FY purchases/GL.
* `12F` (`itc_per_gstr9`): GSTR-9 Table `7J` Net ITC.
* `12G` (`unreconciled_itc`): `quantize_money(12E - 12F)`.



#### Multi-Sheet Excel Export (`GET /api/v1/tax/india/gstr9/export-xlsx`)

Invoke `build_xlsx_workbook` from `excel_exporter.py` with 3 `SheetSpec` worksheets:

1. **`GSTR-9 Summary`** — Section, Description, Taxable Value, IGST, CGST, SGST, Cess, Total Tax (`=SUM()` subtotal/total rows).
2. **`GSTR-9C Turnover & ITC Recon`** — Table 5 Turnover Tie-Out, Table 9 Rate-Wise Recon, and Table 12 ITC Tie-Out.
3. **`Table 17 HSN`** — HSN/SAC, UQC, GST Rate %, Total Qty, Taxable Value, IGST, CGST, SGST, Cess with `=SUM()` footer.

### 2.5 Multi-Company CA Compliance Command Board (`GET /api/v1/tax/india/ca-compliance-board`)

* **Query Param:** `period_mmyyyy: str | None = None` (default: previous calendar month relative to `date.today()`, formatted `MMYYYY`).
* **Company Query:** Load all `Company` rows where `is_active.is_(True)` and `country_code == "IN"`, ordered by `name ASC`.
* **Mandatory Security Comment in Code:**
```python
# TODO(M8-F11): Scope CA Compliance Board companies by current_user memberships
# once authentication and company_memberships RBAC land in Milestone 8.

```




* **Statutory Due-Date & Status Engine (For Next Month Following `period_mmyyyy`):**
Let `next_month_y, next_month_m` be the calendar month immediately following `period_mmyyyy`:
1. **GSTR-1 (Due 11th):** `due = date(next_month_y, next_month_m, 11)`. Check `GstPortalSnapshot(GSTR1_FILED)`: if `FILED` → `FILED`; else if snapshot is `IN_PROGRESS` or posted outward invoices exist for period → `OVERDUE` if `today > due` else `IN_PROGRESS`; else `OVERDUE` if `today > due` else `PENDING`.
2. **IMS Cutoff (Due 14th):** `due = date(next_month_y, next_month_m, 14)`. Inspect `Gstr2bRecord` for period: if `GSTR3B_FILED` is `FILED` or (records exist and zero records have `ims_action == "NAT"` with `recon_status == "MISSING_IN_BOOKS"`) → `FILED`; else if records exist → `OVERDUE` if `today > due` else `IN_PROGRESS`; else `OVERDUE` if `today > due` else `PENDING`.
3. **GSTR-3B (Due 20th):** `due = date(next_month_y, next_month_m, 20)`. Check `GstPortalSnapshot(GSTR3B_FILED)`: if `FILED` → `FILED`; else if `TAX_SETOFF` voucher posted for period or snapshot `IN_PROGRESS` → `OVERDUE` if `today > due` else `IN_PROGRESS`; else `OVERDUE` if `today > due` else `PENDING`.
4. **TDS ITNS 281 Challan (Due 7th; 30th April for March):** If `period_month == 3`, `due = date(next_month_y, 4, 30)`, else `due = date(next_month_y, next_month_m, 7)`. Query active (`is_cancelled == False`) `TdsDeduction` rows in `[period_start, period_end]`: if count is 0 → `FILED` (with `note = "Nil TDS"`), if all rows have non-empty `challan_no` → `FILED`, if partial `challan_no` → `OVERDUE` if `today > due` else `IN_PROGRESS`, else `OVERDUE` if `today > due` else `PENDING`.


* **3-Year Statutory Filing Time-Bar Detector (Finance Act 2023):**
* For each company, inspect the requested period AND any earlier unfiled periods in the company's fiscal years where posted invoices exist without a `FILED` `GSTR1_FILED` or `GSTR3B_FILED` snapshot.
* Compute `time_bar_date = date(due.year + 3, due.month, min(due.day, 28))` (exact 3-year statutory bar from original due date) and `days_remaining = (time_bar_date - today).days`.
* Emit `time_bar_alerts: list[TimeBarAlertRead]` for any return where `days_remaining <= 180` (`severity = "TIME_BARRED"` if `days_remaining <= 0` else `"APPROACHING_3YR_BAR"`).


* **Response Schema (`CaComplianceBoardResponse`):** `period_mmyyyy`, `as_of_date`, `summary_counts` (`total_companies`, `fully_filed`, `overdue_returns`, `time_bar_warnings`), `companies: list[CaCompanyComplianceRow]` (each carrying `company_id`, `company_name`, `gstin`, `state_code`, `gstr1`, `ims`, `gstr3b`, `tds_281` pillar objects with `status`, `due_date`, `filing_date`, `arn_or_ref`, `days_delta`, plus `time_bar_alerts`).

---

## 3. Shared Native Excel Engine (`backend/app/modules/reporting/excel_exporter.py`)

Build one clean, zero-pandas workbook & CSV engine shared across GSTR-9/9C, Columnar Register, Universal `Ctrl+E` Exports, and Multi-Ledger Audit Packs.

### 3.1 Core Data Structures

* `ColumnSpec` (frozen dataclass):
* `key: str`
* `header: str`
* `col_type: Literal["text", "money", "qty", "date", "int", "percent"]`
* `width_hint: int | None = None`
* `sum_in_footer: bool = False`


* `SheetSpec` (frozen dataclass):
* `title: str` (sanitized automatically)
* `report_title: str`
* `company_name: str`
* `company_gstin: str | None`
* `fy_label: str`
* `period_label: str`
* `columns: list[ColumnSpec]`
* `rows: list[dict[str, Any]]`
* `footer_label: str = "Grand Total"`
* `use_sum_formulas: bool = True`
* `explicit_totals: dict[str, Decimal] | None = None` (used only when `use_sum_formulas=False`, e.g., Balance Sheet or non-additive ratios)
* `freeze_col: str = "B"` (freezes header + first column via `ws.freeze_panes = f"{freeze_col}6"`)
* `row_hyperlinks: dict[int, tuple[str, str]] | None = None` (maps 0-based row index → `(column_key, internal_excel_target)` e.g., `#'Sales A_c'!A1`)
* `back_link_sheet: str | None = None` (adds `"← Back to Index"` hyperlink in Row 3 right-most cell for Audit Pack child tabs)



### 3.2 Mandatory Excel Accounting & Security Rules

1. **Number Format Constants:**
* `INDIAN_MONEY_FORMAT = "#,##,##0.00"`
* `QTY_FORMAT = "#,##0.000"`
* `PERCENT_FORMAT = "0.00%"`
* `DATE_FORMAT = "DD-MMM-YYYY"`


2. **Real Numeric Cells Only:**
* For `col_type == "money"`: convert `Decimal` (or decimal string) via `quantize_money(val)` then assign `cell.value = float(dec_val)` and `cell.number_format = INDIAN_MONEY_FORMAT`. Never assign a formatted string like `"₹12,000.00"`.
* For `col_type == "qty"`: assign `float(quantize_money(val))` with `QTY_FORMAT`.
* For `col_type == "int"`: assign `int(val)` with `"#,##0"`.
* For `col_type == "date"`: assign native Python `date` object with `DATE_FORMAT`.


3. **Excel Formula-Injection Neutralization:**
* For EVERY `col_type == "text"` cell (and letterhead metadata), pass value through `sanitize_csv_cell(val, is_numeric=False)` imported from `app.modules.banking.parser` BEFORE assigning `cell.value`. Any string starting with `=`, `+`, `-`, `@`, `|`, `\t`, `\r`, or `\n` is prefixed with `'` so Excel/LibreOffice never executes formulas from untrusted narrations or party names.




4. **LedgerPrime Swiss-Precision Letterhead & Borders:**
* Row 1: `company_name` (Bold 13pt `#0F172A`), merged across `A1:{last_col}1`.
* Row 2: `GSTIN: {gstin or 'Unregistered'}  |  {fy_label}  |  Period: {period_label}` (9.5pt `#475569`), merged across `A2:{last_col}2`.
* Row 3: `report_title` (Bold 11pt `#0F4C81`), merged across `A3:{last_col}3` (or leaving last col free for `back_link_sheet`).
* Row 4: Blank spacer row (`height = 6`).
* Row 5: Column Headers — Bold 10pt `#0F172A`, fill `#F1F5F9`, thin bottom border `#94A3B8`, `wrap_text=True`, right-aligned for numeric columns and left-aligned for text/date columns.
* Frozen Panes: `ws.freeze_panes = f"{sheet.freeze_col}6"`.
* Data Rows (`6` to `5 + len(rows)`): 10pt `#0F172A`, thin bottom hairline `#E2E8F0`.
* Grand Total Footer Row (`footer_row = 6 + len(rows)`): Bold 10pt `#0F172A`, fill `#F6F8FA`, `Border(top=Side(style="thin", color="94A3B8"), bottom=Side(style="double", color="0F172A"))`.
* Column A gets `sheet.footer_label`.
* Every column with `sum_in_footer=True`: if `use_sum_formulas and len(rows) > 0`, assign `f"=SUM({col_letter}6:{col_letter}{5 + len(rows)})"` and set `cell.number_format = INDIAN_MONEY_FORMAT` (or `QTY_FORMAT`); if `len(rows) == 0`, assign `0.0`.




5. **Auto-Fit Column Widths:** Measure `max(len(header), max_rendered_row_len) + 3` for each column, clamped strictly between `10` and `48`.
6. **Collision-Free Sheet Name Sanitizer (`sanitize_sheet_name(raw: str, used: set[str]) -> str`):**
* Replace forbidden Excel characters (`[]:*?/\\`) with space, collapse repeated spaces, strip leading/trailing apostrophes/whitespace, fallback to `"Sheet"` if empty.
* Truncate base to max `31` chars. If lowercase name already exists in `used`, append `_2`, `_3`, ... trimming base to `31 - len(suffix)` so length NEVER exceeds 31 chars and case-insensitive uniqueness is guaranteed. Add final lowercase name to `used`.


7. **Companion Streaming CSV Builder (`build_csv_bytes(sheet: SheetSpec) -> bytes`):**
* Uses `io.StringIO` + `csv.writer`, prepending UTF-8 BOM (`\ufeff`).
* Writes header row + data rows using identical `ColumnSpec` list: numeric cells formatted as plain exact `Decimal` strings (`quantize_money(v)` quantized to 2dp for money, raw `-` sign, zero currency symbols per `DESIGN_SYSTEM.md §8.13`); text cells passed through `sanitize_csv_cell`.





---

## 4. Tally `F8` Columnar Register & Universal `Ctrl+E` Export (`backend/app/modules/reporting/`)

Create `backend/app/modules/reporting/` (`__init__.py`, `excel_exporter.py`, `schemas.py`, `service.py`, `router.py`) and mount `reporting_router` in `backend/app/main.py`.

### 4.1 Columnar Register Pivot Engine (`GET /api/v1/reports/columnar-register`)

#### Query Parameters

* `register_type`: `Literal["SALES", "PURCHASE", "CREDIT_NOTE", "DEBIT_NOTE", "LEDGER"]`
* `ledger_id: int | None = None` (strictly required when `register_type == "LEDGER"`; return HTTP `422` if omitted or HTTP `404` if ledger does not belong to `company_id`)
* `from_date: date | None = None`, `to_date: date | None = None` (default to active FY `start_date`..`end_date`; return HTTP `422` if `from_date > to_date`)
* Boolean toggles:
* `include_gstin: bool = True`
* `include_pan: bool = False`
* `include_ref_no: bool = True`
* `include_pos: bool = True`
* `include_qty: bool = False`
* `include_narration: bool = False`
* `include_gstr2b_status: bool = False`



#### Exact Pivot & Tie-Out Algorithm

1. **Fetch Vouchers:** Query `POSTED` `Voucher` rows for `company_id` within `[from_date, to_date]` filtered by `voucher_type == register_type` (or for `LEDGER`, all `POSTED` vouchers having at least one `VoucherLine.ledger_id == ledger_id`), ordered by `(voucher_date ASC, id ASC)`, eager-loading `lines -> ledger -> group`. Also batch-load linked `Invoice` rows (with `selectinload(Invoice.lines)`) by `voucher_id` and linked `Gstr2bRecord` rows by `matched_voucher_id` / `matched_invoice_id`.
2. **Anchor Line & Inventory COGS Pair Isolation:**
* For `SALES` / `PURCHASE` / `CREDIT_NOTE` / `DEBIT_NOTE`: Anchor line is the `Invoice.party_ledger_id` line (or the `GRP-DEBT` / `GRP-CRED` / `GRP-BANK` / `GRP-CASH` party leg for raw vouchers without an `Invoice`).
* For `LEDGER`: Anchor line is the queried `ledger_id` leg.
* **Perpetual Inventory COGS Guard:** On Sales/Credit Note vouchers that include an internal perpetual COGS pair (`COGS` / `Cost of Goods Sold` Debit paired with `Stock-in-Hand` / `Inventory` Credit of identical value), exclude the matched COGS + Stock-in-Hand pair from the columnar register columns so horizontal columns represent the pure invoice/tax/charge breakdown and tie strictly to `Gross Total`.




3. **Airtight Sign Convention (Mathematical Zero-Drift Identity):**
* Determine register polarity:
* `SALES` / `DEBIT_NOTE` (outward): `gross_total = anchor_dr - anchor_cr`; each dynamic non-anchor line contributes `line.credit_amount - line.debit_amount`.
* `PURCHASE` / `CREDIT_NOTE` (inward): `gross_total = anchor_cr - anchor_dr`; each dynamic non-anchor line contributes `line.debit_amount - line.credit_amount`.
* `LEDGER`: Compute net anchor side (`anchor_dr - anchor_cr` for Dr-normal ledgers, `anchor_cr - anchor_dr` for Cr-normal ledgers); each contra line uses the opposite sign so `SUM(dynamic_values) == gross_total` holds identically.


* **Check on TDS + Round-Off Example (Purchase):**
* Taxable Purchase `100,000.0000` (Dr → `+100000.0000`) + Input IGST `18,000.0000` (Dr → `+18000.0000`) + TDS Payable `2,000.0000` (Cr → `-2000.0000`) + Round Off `0.4000` (Dr → `+0.4000`) = Gross Total Payable `116,000.4000` (Cr).
* Row sum of dynamic columns `== 116,000.4000 == gross_total` (exact `Decimal("0.0000")` drift!).




4. **Dynamic Column Discovery & Deterministic Ordering:**
* Collect every distinct `ledger_id` touched by non-anchor lines across all fetched vouchers into `dynamic_columns: list[ColumnarDynamicColumn]` (`key = f"ldg_{ledger.id}"`, `ledger_id`, `ledger_code`, `label = ledger.name`, `category`).
* Sort dynamic columns deterministically by category priority then `ledger.code ASC`:
1. `TAXABLE` (Sales / Purchase / Income / Expense base ledgers)
2. `CGST` (names matching `cgst`)
3. `SGST` (names matching `sgst` / `utgst`)
4. `IGST` (names matching `igst`)
5. `CESS` (names matching `cess`)
6. `OTHER_CHARGE` (Freight, Packing, Discount, etc.)
7. `TDS` (names matching `tds`)
8. `ROUND_OFF` (names matching `round off` / `round-off`)




5. **Metadata Enrichment:**
* `party_gstin`: `party_ledger.party_gstin` (when `include_gstin`).
* `party_pan`: `party_ledger.party_pan` if column exists on `Ledger`, else `party_gstin[2:12]` when `party_gstin` has length 15 (when `include_pan`).
* `ref_no`: `voucher.reference_no` or `invoice.supplier_invoice_no` (when `include_ref_no`).
* `place_of_supply`: `invoice.place_of_supply` or `party_ledger.party_state_code` (when `include_pos`).
* `quantity_summary` + `total_quantity`: summed quantity + UQC label from `invoice.lines` (when `include_qty`).
* `narration`: `voucher.narration` (when `include_narration`).
* `gstr2b_status`: linked `Gstr2bRecord.recon_status` if matched, `"MISSING_IN_2B"` for posted purchases without a match, `"N/A"` for sales/other (when `include_gstr2b_status`).


6. **Response Schema (`ColumnarRegisterResponse`):**
* `company_id`, `register_type`, `ledger_id`, `ledger_name`, `from_date`, `to_date`, `dynamic_columns: list[ColumnarDynamicColumn]`, `rows: list[ColumnarRowRead]` (each containing base fields, optional fields, `taxable_value`, `dynamic_values: dict[str, Decimal]`, `gross_total`), `totals: ColumnarTotalsRead` (`taxable_value`, `dynamic_totals: dict[str, Decimal]`, `gross_total`, `row_count`).



### 4.2 Universal Configurable Export Endpoint (`POST /api/v1/reports/export`)

#### Request Schema (`ReportExportRequest`)

* `report_type`: `Literal["COLUMNAR", "LEDGER_STATEMENT", "DAY_BOOK", "TRIAL_BALANCE", "PROFIT_LOSS", "BALANCE_SHEET", "YTD_GST_RECON"]`
* `format`: `Literal["XLSX", "CSV"] = "XLSX"`
* `preset`: `Literal["GST_COLUMNAR", "CA_AUDIT_DETAILED", "PARTY_CONFIRMATION", "CUSTOM"] = "CUSTOM"`
* Scope/filter fields: `from_date: date | None = None`, `to_date: date | None = None`, `fiscal_year_id: int | None = None`, `register_type: str | None = None`, `ledger_id: int | None = None`, `voucher_type: str | None = None`, `status: str | None = None`, `search: str | None = None`
* Configuration toggles:
* `condensed_vs_detailed: Literal["CONDENSED", "DETAILED"] = "DETAILED"`
* `show_narration: bool = False`
* `show_voucher_no: bool = True`
* `show_running_balance: bool = True`
* `show_opening_balance: bool = True`
* `show_party_gstin: bool = True`
* `show_party_pan: bool = False`
* `show_qty: bool = False`
* `show_gstr2b_status: bool = False`
* `include_zero_balances: bool = False`



#### Preset Resolution & Report Adapters

* When `preset != "CUSTOM"`, apply the preset's canonical toggle profile (explicitly allow non-default overrides if user modifies a preset):
* `GST_COLUMNAR`: `DETAILED`, GSTIN + PAN + Voucher No + Qty + GSTR-2B Status ON, Narration OFF.
* `CA_AUDIT_DETAILED`: `DETAILED`, Narration + Voucher No + Opening + Running Balance + GSTIN ON.
* `PARTY_CONFIRMATION`: `CONDENSED`, Voucher No + Opening + Running Balance ON, Narration + GSTIN + PAN + GSTR-2B OFF.


* Build `SheetSpec` by delegating strictly to existing services (zero duplicated accounting SQL):
* `COLUMNAR` → `get_columnar_register(...)` (one flat sheet with all visible base + dynamic tax/charge columns + `=SUM()` footer).
* `LEDGER_STATEMENT` → `ledger_service.get_ledger_statement(...)` (respects `show_opening_balance`, `show_voucher_no`, `show_narration`, `show_running_balance`, `show_party_gstin`).
* `DAY_BOOK` → `ledger_service.get_day_book(...)` (in `DETAILED` mode emits one row per voucher line with ledger name; in `CONDENSED` mode emits one summary row per voucher).
* `TRIAL_BALANCE` → `ledger_service.get_trial_balance(...)` (in `CONDENSED` mode groups by primary/account group; in `DETAILED` mode lists every ledger with Opening Dr/Cr, Period Dr/Cr, Closing Dr/Cr + `=SUM()` footer).
* `PROFIT_LOSS` → `ledger_service.get_profit_and_loss(...)` (Trading & P&L rows with Gross Profit & Net Profit).
* `BALANCE_SHEET` → `ledger_service.get_balance_sheet(...)` (Assets, Liabilities, Equity + Current Period P&L).
* `YTD_GST_RECON` → `ytd_recon_service.get_ytd_gst_recon(...)` (12-month Apr–Mar recon table with `=SUM()` YTD footer + DRC risk status columns).


* **Binary Response Headers:**
* Filename slug: `{company_slug}_{report_type.lower()}_{from_str}_{to_str}.{ext}` (strip non-`[a-z0-9_-]`).
* `.xlsx`: `media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"`.
* `.csv`: `media_type="text/csv; charset=utf-8"`.
* `Content-Disposition: attachment; filename="..."` + `Access-Control-Expose-Headers: Content-Disposition`.



### 4.3 1-Click Multi-Ledger Excel Audit Pack (`POST /api/v1/reports/audit-pack-xlsx`)

#### Request Schema (`AuditPackRequest`)

* `group_id: int | None = None`
* `ledger_ids: list[int] | None = None` (validate that at least one of `group_id` or non-empty `ledger_ids` is supplied; else HTTP `422`)
* `from_date: date | None = None`, `to_date: date | None = None` (default to active FY bounds)
* `include_narration: bool = True`
* `include_zero_ledgers: bool = False`

#### Workbook Generation Flow

1. Resolve target ledgers strictly scoped to `company_id`:
* If `group_id` is supplied, verify group belongs to `company_id` (HTTP `404` otherwise) and recursively gather `group_id` plus all descendant `AccountGroup` IDs; fetch all active `Ledger` rows in those groups ordered by `code ASC`.
* If `ledger_ids` is supplied, fetch matching `Ledger` rows belonging to `company_id` ordered by `code ASC`.


2. For each resolved ledger, call `ledger_service.get_ledger_statement(...)` for `[from_date, to_date]`. If `not include_zero_ledgers`, skip ledgers with zero opening balance AND zero transactions in the period (unless every ledger in the group is zero, in which case keep them so the pack is never empty).
3. Allocate collision-free worksheet names via `sanitize_sheet_name(f"{ledger.code} {ledger.name}", used_names)` (guaranteed ≤ 31 chars).
4. Construct **`Index & Summary`** (`SheetSpec` #1):
* Columns: `Code`, `Ledger Name`, `Account Group`, `Opening Dr`, `Opening Cr`, `Period Dr`, `Period Cr`, `Closing Dr`, `Closing Cr`, `Txns`, `Go To Sheet`.
* Each row sets an internal Excel hyperlink on `Ledger Name` / `Go To Sheet` pointing to `#'{escaped_sheet_name}'!A1` (single quotes doubled per Excel spec).
* Footer row uses live `=SUM()` formulas across all 6 monetary columns.


5. Construct one `SheetSpec` per ledger (`SheetSpec` #2..N+1):
* Columns: `Date`, `Voucher No`, `Voucher Type`, `Particulars`, (`Narration` when `include_narration=True`), `Debit`, `Credit`, `Running Balance`, `Dr/Cr`.
* First row shows Opening Balance (if non-zero); subsequent rows show chronological entries; footer row uses `=SUM()` on `Debit` and `Credit`.
* Set `back_link_sheet="Index & Summary"` so Row 3 includes a clickable return link.


6. Return binary `.xlsx` stream with filename `{company_slug}_audit_pack_{group_or_custom}_{from_date}_{to_date}.xlsx`.

---

## 5. Frontend Views, `F8: Columnar` & `Ctrl+E` Universal Export Drawer

All frontend code MUST follow `DESIGN_SYSTEM.md` (semantic CSS variables only, zero raw hex, `lucide-react` icons, tabular figures, Light + Dark mode parity), React 19.3 (no `forwardRef`), and TanStack Table v9 (`useTable` + static `tableFeatures({...})` + `table.FlexRender`).

### 5.1 Typed API Client & Hooks

* **Create `frontend/src/api/reporting.ts`:**
* Reuse the active `X-Company-Id` header retrieval from `frontend/src/lib/api.ts` (never hardcode company ID `1`).
* Export `fetchColumnarRegister(params)`, `exportReportBinary(payload)`, `exportAuditPackXlsx(payload)`, and `downloadBlobResponse(response, fallbackFilename)` (reads `Content-Disposition` filename, creates temporary object URL, clicks anchor, revokes URL).


* **Create `frontend/src/hooks/useReporting.ts`:**
* `useColumnarRegister(params, enabled)` — TanStack Query keyed by `["columnar-register", activeCompanyId, params]`.
* `useExportReport()` & `useAuditPackExport()` — mutations handling loading state, blob download, and error banner surfacing.


* **Extend `frontend/src/hooks/useIndiaTax.ts`:**
* Add `useYtdGstRecon(fiscalYearId)`, `useUpsertPortalSnapshot()`, `useImportGstr2a()`, `useGstr9Report(fiscalYearId)`, `useExportGstr9Xlsx()`, and `useCaComplianceBoard(periodMmyyyy)`. All mutations invalidate `["ytd-gst-recon"]`, `["gstr9"]`, and `["ca-compliance-board"]` queries.



### 5.2 Universal `ExportConfigDrawer.tsx` (`Ctrl+E`)

* **Path:** `frontend/src/components/reporting/ExportConfigDrawer.tsx`
* **Props:** `open`, `onClose`, `reportType`, `defaultFilters` (active `from_date`, `to_date`, `fiscal_year_id`, `register_type`, `ledger_id`, `voucher_type`, `status`, `search`), optional `initialToggles`, and optional `onPrint?: () => void` (defaults to `window.print()`).
* **Global Keyboard Binding (`Ctrl+E` / `Cmd+E`):**
* Add a reusable hook `useReportExportShortcut(onOpen)` (or register inside `useKeymap.ts`) active whenever one of the 7 report screens is mounted: listens for `(e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "e"` (ignoring when focus is inside a text `input`/`textarea` unless modifier held cleanly), calls `e.preventDefault()` to block the browser search bar, and opens `ExportConfigDrawer`.


* **Drawer UI Structure:**
1. **Header:** Title `"Configure & Export"` + active report badge + `Ctrl+E` Kbd chip.
2. **Preset Chips Row (3 One-Click Presets):**
* **GST Columnar Sheet** (`GST_COLUMNAR`)
* **CA Audit Detailed** (`CA_AUDIT_DETAILED`)
* **Party Confirmation Clean** (`PARTY_CONFIRMATION`)
* Active preset uses `--accent-primary` border/highlight; flipping any checkbox transitions preset indicator to `Custom`.


3. **Format Selector:** Segmented control — **Native Excel (`.xlsx`)** (default), **CSV (`.csv`)**, **A4 Print (PDF)**.
4. **Domestic-India-Only Options Panel:**
* Radio/segmented toggle: **Detailed** vs. **Condensed**.
* Clean checkboxes (render report-applicable toggles without clutter): *Show Narration*, *Show Voucher No.*, *Show Opening Balance*, *Show Running Balance*, *Party GSTIN*, *Party PAN*, *Quantity / UQC*, *GSTR-2B Match Status*, *Include Zero-Balance Ledgers*.
* Strictly zero legacy Service Tax / CST / Excise / Forex checkboxes.


5. **Sticky Footer:** `Cancel` button + primary CTA (`Download .xlsx` / `Download .csv` / `Print A4`) showing inline spinner during download and error banner on failure.
6. **Persistence:** Save and restore last-used toggles per `reportType` in `localStorage` (`lp_export_prefs_v1`).


* **Toolbar Wiring (All 7 Screens):** Add an explicit secondary button **`Export`** with trailing `Ctrl+E` Kbd chip and mount `ExportConfigDrawer` on:
1. `LedgerStatementView.tsx`
2. `DayBookView.tsx`
3. `TrialBalanceView.tsx`
4. `ProfitLossView.tsx`
5. `BalanceSheetView.tsx`
6. `ColumnarRegisterView.tsx`
7. `YtdGstReconTab.tsx`



### 5.3 Live `F8` Columnar Register (`ColumnarRegisterView.tsx`)

* **Path:** `frontend/src/features/reports/ColumnarRegisterView.tsx`
* **Navigation & `F8` Shortcut:**
* Add **"Columnar Register"** under Reports in `AppShell.tsx` sidebar and `"Columnar Register (F8)"` in `CommandPalette.tsx` (`Alt+G`).
* Add an **`F8: Columnar`** button on `InvoiceListPage.tsx` (opening Columnar Register pre-selected to the active Sales/Purchase register and date window) and on `LedgerStatementView.tsx` (opening Columnar Register in `LEDGER` mode pre-selected to the active `ledgerId`). Bind `F8` (when not inside a drawer/input) on those two screens to switch directly into Columnar mode.


* **View Layout:**
* **Header Row:** Title `"Columnar Register"`, Register Type segmented switcher (`Sales`, `Purchase`, `Credit Note`, `Debit Note`, `Ledger`), conditional `LedgerCombobox` when `Ledger` selected, Date Range pickers, and **`Export (Ctrl+E)`** button.
* **Live Toggle Bar:** Compact chip toggles for `GSTIN`, `PAN`, `Ref No`, `POS`, `Qty/UQC`, `Narration`, and `GSTR-2B Status` — flipping any toggle refetches or updates columns live.
* **Pivoted Accounting Table:** TanStack Table v9 (`useTable` + static `tableFeatures` + `table.FlexRender`) inside a single `.table-scroll` container (`overflow: auto`), sticky first column (`Date` / `Party Name` with `--shadow-sticky-col`), right-aligned `--font-num` tabular columns for `Taxable Value`, every dynamically discovered horizontal tax/charge/TDS/round-off column, and `Gross Total`.
* **Sticky Grand Total Footer:** Bold `--bg-row-group` row with top `1px solid var(--border-strong)` and bottom `3px double var(--border-strong)` across all numeric columns.





### 5.4 Multi-Ledger Audit Pack on `ChartOfAccountsView.tsx`

* Beside the existing Account Group filter bar, add an **`Export Audit Pack (.xlsx)`** button (icon: `FileSpreadsheet`).
* Clicking it calls `POST /api/v1/reports/audit-pack-xlsx` with the currently selected `group_id` (or all filtered `ledger_ids` when "All Groups" is selected) for the active FY date range, displaying a loading state and downloading the multi-sheet workbook cleanly.

### 5.5 Compliance Hub Extensions (`frontend/src/features/tax/`)

Extend `ComplianceHubPage.tsx` with 3 new tabs alongside existing GSTR-1, GSTR-2B/IMS, GSTR-3B, E-Invoice, and TDS tabs:

1. **`YtdGstReconTab.tsx` (`YTD Recon (1/3B/2B/2A)`):**
* **Top KPI Strip (4 Cards):** YTD Outward Tax (Books), GSTR-1 vs. 3B Variance (highlights `DRC-01B Risk` count), 3B vs. 2B ITC Variance (highlights `DRC-01C Risk` count), and Late-Filing Vendors (2A-only count).
* **Action Bar:** FY selector, **"Record Portal Snapshot"** button, **"Import GSTR-2A JSON"** button, **"Late-Filer 2A-Only (N)"** drawer button, and **`Export (Ctrl+E)`** button.
* **12-Month Apr–Mar Matrix:** TanStack Table v9 showing Month, Books Outward Tax, GSTR-1 Tax, GSTR-3B Outward Tax, `1 vs 3B Diff` + `DRC-01B` pill (`AlertTriangle` + `--status-danger-bg`), Books ITC, GSTR-2B ITC, GSTR-2A ITC, GSTR-3B ITC, `3B vs 2B Diff` + `DRC-01C` pill, and sticky **YTD Total** row.
* **Portal Snapshot Drawer:** Toggle between *Manual Summary Entry* (`snapshot_type`, `period`, `filing_status`, `filing_date`, `arn`, monetary inputs) and *Upload GSTN JSON* (GSTR-1 / GSTR-3B / Portal Ledger file ≤ 5 MB).
* **GSTR-2A Import Drawer:** Period selector + `.json` file upload (≤ 5 MB) showing imported/updated count summary.
* **Late-Filing Vendors Drawer:** Lists every `late_filing_2a_only` invoice (Supplier GSTIN, Name, Invoice No, Date, Taxable Value, ITC Deferred, Filing Date, Reason).
* **Portal Electronic Ledger vs. GL Mirror Card:** Compact 3-row reconciliation table comparing Portal Cash / Credit / Liability Ledger snapshot balances against live GL `Duties & Taxes` balances with Variance + `Matched` / `Variance` / `No Snapshot` status pill.


2. **`Gstr9AnnualTab.tsx` (`GSTR-9 / 9C Annual`):**
* **Header Bar:** FY selector + primary CTA **`Download GSTR-9 / 9C Pack (.xlsx)`** (`GET /api/v1/tax/india/gstr9/export-xlsx`).
* **GSTR-9C Executive Tie-Out Banner (2 Side-by-Side Cards):**
* *Table 5 Turnover Recon:* Audited P&L Turnover (`5A`) vs. GSTR-9 Turnover (`5Q`) → Unreconciled Diff (`5R`) with `CheckCircle2` green pill when `0.00` or `AlertTriangle` warning pill when non-zero.
* *Table 12 ITC Recon:* Books Eligible ITC (`12E`) vs. GSTR-9 Net ITC (`12F`) → Unreconciled Diff (`12G`).


* **Structured GSTR-9 / 9C Tables:** Clean section tables for Table 4 (Outward Taxable), Table 5 (Exempt/Zero-Rated), Table 6 & 7 (ITC Availed & Sec 17(5) Reversals), Table 8 (2B vs Books ITC), Table 9 (Tax Paid Cash vs ITC), GSTR-9C Table 9 (Rate-Wise Tax Tie-Out), and Table 17 (Outward HSN Summary).


3. **`CaComplianceBoardTab.tsx` (`CA Compliance Board`):**
* **Header Bar:** Return Period selector (`MMYYYY`, defaults to previous month) + 4 urgency summary pills (`Total Active Clients`, `Fully Filed`, `Overdue Returns`, `3-Yr Time-Bar Alerts`).
* **Cross-Company Matrix (TanStack Table v9):** Columns for `Company Name`, `GSTIN` (`--font-mono`), `State`, `GSTR-1 (11th)`, `IMS Cutoff (14th)`, `GSTR-3B (20th)`, `TDS 281 (7th)`, `3-Yr Time-Bar`, and `Action` (**"Switch & Open"** button that switches active `X-Company-Id` and navigates to that company's `YTD Recon` tab).
* **Status Pills (Icon + Text always):** `FILED` (`CheckCircle2`, `--status-success`), `IN_PROGRESS` (`Clock`, `--accent-primary`), `PENDING` (`Clock`, `--status-warning`), `OVERDUE` (`XCircle`, `--status-danger`), `APPROACHING_3YR_BAR` / `TIME_BARRED` (`ShieldAlert`, `--status-danger`).



---

## 6. Comprehensive Async Pytest Suite (`backend/tests/test_m7a_ytd_gst_and_excel_reporting.py`)

Reuse the existing async SQLite test fixture and `httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")` from `backend/tests/conftest.py`. Seed both Indian companies (`Bharat Hardware & Exports Pvt. Ltd.` and `Deccan Precision Components Pvt. Ltd.`) so multi-company tests run deterministically.

### Mandatory Test Cases & Exact Numeric Assertions

1. **`test_ytd_recon_drc01b_drc01c_and_2a_late_filers`:**
* Upsert `GSTR1_FILED` snapshot for `102026` with `outward_taxable="100000.0000"`, `outward_igst="18000.0000"`.
* Upsert `GSTR3B_FILED` snapshot for `102026` with `outward_taxable="80000.0000"`, `outward_igst="14400.0000"`, `itc_igst="12000.0000"`.
* Seed/import one `Gstr2bRecord` for `102026` with `igst_amount="9000.0000"`, `invoice_no="SUP/26/001"`.
* Import GSTR-2A JSON for `102026` containing BOTH `SUP/26/001` (`igst="9000.0000"`) AND late-filed invoice `SUP/26/002` (`igst="3000.0000"`, `gstr1_filing_date="2026-11-15"`).
* Assert `GET /api/v1/tax/india/ytd-recon`:
* `len(months) == 12` (`042026` through `032027`).
* Month `102026`: `diff_1_vs_3b_tax == "3600.0000"`, `drc_01b_risk is True`, `"102026" in drc_01b_risk_months`.
* Month `102026`: `diff_3b_vs_2b_itc == "3000.0000"`, `drc_01c_risk is True`, `"102026" in drc_01c_risk_months`.
* `late_filing_2a_only` contains exactly `SUP/26/002` with `total_itc == "3000.0000"` and does NOT contain `SUP/26/001`.


* Upsert `PORTAL_LEDGER` snapshot with `cash_ledger_balance="25000.0000"` and assert `portal_ledger_mirror.cash.portal_balance == "25000.0000"` and exact `variance == portal_balance - books_gl_balance`.
* Assert uploading a payload larger than 5 MB to `portal-snapshots` or `gstr2a/import-json` returns HTTP `413`.
* Assert `audit_logs` recorded an entry for the `GST_PORTAL_SNAPSHOT` upsert.


2. **`test_gstr9_and_gstr9c_tieout_and_xlsx_export`:**
* Create a clean test Indian company (or use isolated FY) with posted Sales Invoices (intra-state 18% + inter-state 18% + 1 Credit Note) and Purchase Invoices (including 1 Sec 17(5) ineligible line).
* Call `GET /api/v1/reports/profit-loss` and `GET /api/v1/tax/india/gstr9`.
* Assert `gstr9c.table_5.audited_turnover_pnl` equals live P&L revenue to exact `Decimal("0.0000")` difference, and `gstr9c.table_5.unreconciled_turnover == "0.0000"`.
* Assert `gstr9.table_7.sec_17_5_blocked_total` equals exact blocked purchase tax.
* Assert `gstr9.table_17_hsn` total `taxable_value` equals `gstr9.table_4.net_taxable_excluding_rcm + gstr9.table_5.subtotal_taxable`.
* Call `GET /api/v1/tax/india/gstr9/export-xlsx`, load bytes via `openpyxl.load_workbook(io.BytesIO(resp.content))`, and assert `wb.sheetnames == ["GSTR-9 Summary", "GSTR-9C Turnover & ITC Recon", "Table 17 HSN"]` with numeric float cells and valid `=SUM(...)` footer formulas.


3. **`test_ca_compliance_board_and_tenant_isolation`:**
* Upsert `GSTR1_FILED` (`FILED`) for Company A (`Bharat Hardware`) for `102026`, leaving Company B (`Deccan Precision`) unfiled.
* Call `GET /api/v1/tax/india/ca-compliance-board?period_mmyyyy=102026`.
* Assert both `Bharat Hardware` and `Deccan Precision` appear in `companies`; Company A shows `gstr1.status == "FILED"`, Company B shows `gstr1.status in ("PENDING", "OVERDUE", "IN_PROGRESS")`.
* Assert single-company endpoints (`GET /api/v1/tax/india/ytd-recon` and `GET /api/v1/reports/columnar-register`) called with `X-Company-Id: <Company B>` contain ZERO snapshots, GSTR-2A records, or vouchers belonging to Company A.


4. **`test_columnar_register_sales_and_purchase_pivot_math`:**
* Post a Sales invoice (`Taxable 100,000.0000`, `Output CGST 9% = 9,000.0000`, `Output SGST 9% = 9,000.0000`, `Round Off = +0.5000`, `Gross = 118,000.5000`) and a Purchase invoice with TDS (`Taxable 50,000.0000`, `Input IGST 18% = 9,000.0000`, `TDS 194C 2% = 1,000.0000` Cr, `Gross Payable = 58,000.0000`).
* Call `GET /api/v1/reports/columnar-register?register_type=SALES&include_gstin=true&include_pan=true&include_narration=true`:
* Assert every row satisfies `sum(Decimal(v) for v in row["dynamic_values"].values()) == Decimal(row["gross_total"])` (`Decimal("0.0000")` drift).
* Assert `totals.gross_total` equals exact sum of row `gross_total` values.


* Call `GET /api/v1/reports/columnar-register?register_type=PURCHASE&include_gstr2b_status=true`:
* Assert dynamic columns contain Purchase, Input IGST, and TDS Payable (`-1000.0000`), and `sum(dynamic_values) == Decimal("58000.0000") == Decimal(row["gross_total"])`.




5. **`test_universal_excel_export_numeric_cells_sum_formulas_and_injection_defense`:**
* Post a voucher containing malicious narration `=HYPERLINK("[http://evil.example](http://evil.example)","Click")` and a party/line note `+SUM(A1:A5)`.
* Call `POST /api/v1/reports/export` with `report_type="DAY_BOOK"`, `format="XLSX"`, `preset="CA_AUDIT_DETAILED"`.
* Parse binary response with `openpyxl.load_workbook(io.BytesIO(resp.content), data_only=False)`:
* Assert HTTP `200`, `Content-Type` is `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`, and `Content-Disposition` ends with `.xlsx`.
* Assert monetary Debit/Credit cells have `isinstance(cell.value, (int, float))` (NEVER `str`) and `cell.number_format == "#,##,##0.00"`.
* Assert footer Debit/Credit cells start with `"=SUM("`.
* Assert the malicious narration cell value starts with `"'=HYPERLINK("` (neutralized!) and NOT `"=HYPERLINK("`.
* Assert `ws.freeze_panes` is set (non-None).


* Repeat with `format="CSV"` and assert UTF-8 output neutralizes `'=HYPERLINK(...)`.


6. **`test_multi_ledger_audit_pack_xlsx_sheets_and_long_name_sanitization`:**
* Create two ledgers under `Indirect Expenses` with long colliding 35+ character prefixes and forbidden Excel sheet characters:
* `"Office Maintenance & Utility Expense [North/Unit:1]"`
* `"Office Maintenance & Utility Expense [North/Unit:2]"`


* Post one balanced voucher touching both ledgers.
* Call `POST /api/v1/reports/audit-pack-xlsx` with `group_id=<Indirect Expenses id>`.
* Load workbook via `openpyxl.load_workbook(io.BytesIO(resp.content), data_only=False)`:
* Assert `wb.sheetnames[0] == "Index & Summary"`.
* Assert every sheet name has `len(name) <= 31`, zero forbidden chars, and one child sheet exists per active ledger in the group.
* Assert `Index & Summary` contains internal hyperlinks (`cell.hyperlink is not None`) pointing to valid child sheet names and `=SUM(...)` footer formulas.





---

## 7. Exact Verification Commands, Live Browser Checklist & Completion Protocol

### 7.1 Backend Verification Commands (Must Pass 100%)

```bash
cd backend
source .venv/bin/activate
alembic upgrade head
alembic downgrade -1
alembic upgrade head
pytest tests/test_m7a_ytd_gst_and_excel_reporting.py -v
pytest tests/ -v
deactivate

```

### 7.2 Frontend Verification Commands (Must Pass 0 Errors, 0 Warnings)

Note: Use the explicit `-f json` ESLint flag for the Node 18 / ESLint 10 compatibility workaround.

```bash
cd frontend
npx eslint . -f json --max-warnings 0
npx tsc --noEmit
npm run build

```

### 7.3 Live 3-Minute Brave + LibreOffice Calc Smoke Test Checklist

1. **Columnar Register (`F8`) & `Ctrl+E` Excel Export:** Open **Reports → Columnar Register**, switch between `Sales` and `Purchase`, toggle `GSTIN`, `Qty/UQC`, and `Narration`, verify horizontal dynamic tax/TDS columns sum cleanly to `Gross Total`, press **`Ctrl+E`** (confirm Brave search bar is intercepted), select **GST Columnar Sheet**, download `.xlsx`, and open in **LibreOffice Calc** to confirm monetary cells are real numbers (not text), formatted `#,##,##0.00`, with working `=SUM()` grand totals and frozen header rows.
2. **Multi-Ledger Audit Pack:** Open **Chart of Accounts**, filter by **Indirect Expenses**, click **Export Audit Pack (.xlsx)**, open in **LibreOffice Calc**, verify `Index & Summary` links jump cleanly to individual ledger tabs and back.
3. **Compliance Hub (3 New Tabs — Light & Dark Mode):**
* **YTD Recon (1/3B/2B/2A):** Record a test GSTR-1 / GSTR-3B portal snapshot, verify `DRC-01B` / `DRC-01C` risk pills render with icon + semantic color, test GSTR-2A JSON import, open Late-Filing Vendors drawer, and inspect Portal Electronic Ledger vs. GL Mirror card.
* **GSTR-9 / 9C Annual:** Verify Table 5 Audited P&L Turnover tie-out and download the 3-sheet GSTR-9/9C `.xlsx` pack.
* **CA Compliance Board:** Verify both `Bharat Hardware` and `Deccan Precision` appear with GSTR-1 / IMS / GSTR-3B / TDS 281 status pills, click **Switch & Open** to jump into the second company cleanly.


4. **Universal `Ctrl+E` Coverage Check:** Press `Ctrl+E` on **Ledger Statement**, **Day Book**, **Trial Balance**, **Profit & Loss**, and **Balance Sheet**, confirming `ExportConfigDrawer` opens and remembers toggled preferences across reloads.



### 7.4 Failure Cap & `TASK_STATE.md` Handoff

* **2-Strike Error Cap:** If any migration, pytest, ESLint, or TypeScript check fails, attempt at most 2 targeted fixes. If still failing after 2 attempts, STOP and record the failing command, involved files, and full traceback in `ERROR_LOG.md`.


* **On Success — Update `TASK_STATE.md`:** Append a **Milestone 7A Completed** section listing:
1. All created/modified files.
2. Exact Alembic round-trip result, `pytest tests/ -v` pass count, and frontend `eslint` / `tsc` / `vite build` output summary.
3. **Beginner Architecture Summary:** A concise plain-English explanation of how the YTD GST Recon engine, GSTR-9/9C tie-out, shared `openpyxl` Excel exporter, Tally `F8` Columnar pivot, and `Ctrl+E` Export Drawer connect end-to-end across backend and frontend.
4. **Next Milestone:** Milestone 7B (Bulk Import Studio, Cash-Flow Shields, Cleanup Radar & Visual Invoice/Owner UX).
