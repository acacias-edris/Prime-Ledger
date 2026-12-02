# CURRENT_TASK.md — Milestone 5: India GST Return Suite (GSTR-1/2B/3B/IMS), NIC E-Invoice INV-01 v1.1 & TDS Engine

**Target Executor:** `Gemini 4 Hydrogen` (Google Antigravity — Local Mode)  
**Project:** LedgerPrime (Modular Monolith — FastAPI 0.165.0 + SQLAlchemy 2.1+ Async + Alembic 1.20.1 + SQLite WAL + Vite 6.4 + React 19.3 + Tailwind v4.3.5 + TanStack Table v9)  
**Dependencies:** Builds directly on Milestone 2 (`ledger.py`, `company.py`), Milestone 3 (`invoicing.py`, `gst.py`, `invoicing/service.py`), and Milestone 4 (`sanitize_csv_cell`).

---

## 0. Global Engineering & Continuity Guardrails

1. **Zero New Packages:** Pure Python standard library only (`json`, `decimal`, `datetime`, `re`, `csv`, `io`, `calendar`). Do NOT add `pandas`, `openpyxl`, `jsonschema`, or new npm dependencies.
2. **Reuse Existing Primitives:**
   - `Base` from `backend/app/core/database.py`
   - `MoneyNumeric18_4`, `ZERO`, `quantize_money` from `backend/app/core/money.py`
   - `Ledger`, `Voucher`, `VoucherLine`, `VoucherType`, `VoucherStatus` from `backend/app/models/ledger.py`
   - `Invoice`, `InvoiceLine`, `InvoiceType`, `InvoiceStatus`, `SupplyType` from `backend/app/models/invoicing.py`
   - `GstTaxSlab`, `HsnSacCode`, `HsnSacType` from `backend/app/models/gst.py`
   - `sanitize_csv_cell` from Milestone 4's banking/export utility (import directly; do not duplicate).
3. **Exact Decimal & Export Boundary Rounding:**
   - All internal arithmetic uses `decimal.Decimal` quantized to 4 decimal places (`0.0001`, `ROUND_HALF_UP`) via `quantize_money`.
   - API Pydantic schemas (`ConfigDict(from_attributes=True)`) serialize `Decimal` as exact strings (`"12500.0000"`).
   - **2-decimal rounding (`Decimal("0.01")`, `ROUND_HALF_UP`) happens strictly at the GSTN GSTR-1 JSON and NIC INV-01 JSON export boundaries** (serialized as JSON numbers rounded to 2 dp where GSTN/NIC schemas mandate numeric fields, e.g., `float(val.quantize(Decimal("0.01"), ROUND_HALF_UP))` ONLY inside the final JSON serializer helper, never during intermediate arithmetic).
4. **SQLite Scaled-Integer `MoneyNumeric18_4` Pitfalls (CRITICAL):**
   - `MoneyNumeric18_4` stores values in SQLite as 64-bit `INTEGER * 10000`.
   - **Rule A (CHECK constraints):** Never write non-zero numeric literals like `rate <= 100` in a SQL `CheckConstraint` on a `MoneyNumeric18_4` column (SQLite compares `rate_scaled <= 100`, breaking `1.0000` = `10000`). Only use `>= 0` or `> 0` in DB `CheckConstraint`s for `MoneyNumeric18_4` columns; enforce upper bounds (`<= 100`) in Pydantic and service validation.
   - **Rule B (Aggregations):** Aggregate `MoneyNumeric18_4` columns in Python `Decimal` over loaded ORM rows (using `selectinload`), or divide raw SQLite `func.sum(...)` integers by `Decimal("10000")` using the existing dialect-safe helper.
   - **Rule C (Named Constraints & Batch Mode):** Every `CheckConstraint`, `UniqueConstraint`, and `Index` MUST have an explicit `name="..."`. Keep `render_as_batch=True` in `backend/alembic/env.py`.
5. **Async Safety:** Use `selectinload(...)` for every relationship accessed after query/commit; keep `expire_on_commit=False`.
6. **Privacy & Synthetic Fixtures Only:** Extend `backend/app/seed/dummy_company.py` (*Bharat Hardware & Exports Pvt. Ltd.*, FY 2026–27). All GSTINs and PANs in seeds/tests must be clearly synthetic placeholders (`09AAAAT0001A1Z<chk>`, `AAAAT0001A`) — zero real business tax IDs.
7. **Frontend Strict Contracts:**
   - React 19.3: pass `ref` as a normal prop (never `forwardRef`).
   - Tailwind CSS v4.3.5 + `DESIGN_SYSTEM.md`: **zero raw hex colors** in TSX/CSS; use semantic variables only (`--bg-surface`, `--bg-muted`, `--text-primary`, `--text-muted`, `--border-subtle`, `--border-input`, `--accent-primary`, `--status-success`, `--status-warning`, `--status-danger`, `--status-*-bg`).
   - Tabular figures (`tabular-nums lining-nums`, right-aligned) for all amounts; `--font-mono` for GSTIN, PAN, HSN/SAC, IRN, and voucher numbers.
   - TanStack Table v9: `useTable` + static module-scope `tableFeatures({...})` + `<table.FlexRender />`.
   - `react-hook-form` + `zod` v4 with `BigInt` (`* 10000n`) preview math.
   - Printable A4 views force Light Mode via `@media print`.

---

## 1. Database Models & Alembic Migration

### 1.1 Targeted Extensions to Existing Models

#### A. `backend/app/models/ledger.py`
1. **`VoucherType` enum:** Add `TAX_SETOFF = "TAX_SETOFF"`. Update `Voucher.__table_args__` named `CheckConstraint` on `voucher_type` to include `'TAX_SETOFF'`.
2. **`DeducteeType` enum (StrEnum):**
   - `INDIVIDUAL_HUF = "INDIVIDUAL_HUF"`
   - `COMPANY_OTHER = "COMPANY_OTHER"`
3. **`Ledger` columns (add if not already present):**
   - `party_pan: Mapped[str | None]` — `String(10)`, `nullable=True`
   - `deductee_type: Mapped[str]` — `String(20)`, `nullable=False`, `default="COMPANY_OTHER"`, `server_default="COMPANY_OTHER"`
   - `default_tds_section_id: Mapped[int | None]` — `ForeignKey("tds_sections.id", ondelete="SET NULL", use_alter=True, name="fk_ledgers_default_tds_section_id")`, `nullable=True` *(use `use_alter=True` to avoid circular FK dependency between `ledgers` and `tds_sections`)*
   - Add named `CheckConstraint`: `CheckConstraint("deductee_type IN ('INDIVIDUAL_HUF', 'COMPANY_OTHER')", name="ck_ledgers_valid_deductee_type")`.

#### B. `backend/app/models/invoicing.py`
*(Note: `InvoiceLine.is_itc_eligible` ALREADY exists in `invoicing.py`. Keep it and extend `Invoice` header below.)*
1. **`Invoice` columns (add if not already present):**
   - `irn: Mapped[str | None]` — `String(64)`, `nullable=True`, indexed (`Index("ix_invoices_company_irn", "company_id", "irn")`)
   - `ack_no: Mapped[str | None]` — `String(32)`, `nullable=True`
   - `ack_date: Mapped[datetime | None]` — `DateTime(timezone=True)`, `nullable=True`
   - `signed_qr_code: Mapped[str | None]` — `Text`, `nullable=True`
   - `is_itc_eligible: Mapped[bool]` — `Boolean`, `nullable=False`, `default=True`, `server_default="1"` *(header-level Sec 17(5) blocked credit override; if header is `False`, all lines are treated as blocked credit in GSTR-3B Table 4B)*
   - `tds_section_id: Mapped[int | None]` — `ForeignKey("tds_sections.id", ondelete="RESTRICT")`, `nullable=True`
   - `tds_amount: Mapped[Decimal]` — `MoneyNumeric18_4`, `nullable=False`, `default=ZERO`, `server_default="0"`
   - Update `non_negative_invoice_totals` `CheckConstraint` to also include `AND tds_amount >= 0`.

### 1.2 New Models (`backend/app/models/tax_compliance.py`)

Register all three models in `backend/app/models/__init__.py` and import them in `backend/alembic/env.py`.

#### A. `Gstr2bRecord` (`__tablename__ = "gstr2b_records"`)
Enums (`StrEnum`):
- `Gstr2bDocCategory`: `B2B`, `B2BA`, `CDNR`, `CDNRA`, `ISD`, `IMPG`, `IMPGSEZ`
- `ImsAction`: `A`, `R`, `P`, `NAT`
- `Gstr2bReconStatus`: `EXACT_MATCH`, `VALUE_MISMATCH`, `MISSING_IN_BOOKS`, `MISSING_IN_2B`, `REJECTED_IMS`, `PENDING_IMS`

Columns:
| Column | SQLAlchemy Type | Constraints / Default |
| :--- | :--- | :--- |
| `id` | `Integer` PK | `primary_key=True` |
| `company_id` | `ForeignKey("companies.id", ondelete="RESTRICT")` | `nullable=False, index=True` |
| `return_period` | `String(6)` | `nullable=False` (`MMYYYY`, e.g. `"112026"`) |
| `doc_category` | `String(16)` | `nullable=False` |
| `supplier_gstin` | `String(15)` | `nullable=False` |
| `supplier_name` | `String(160)` | `nullable=False, default=""` |
| `supplier_filing_date` | `Date` | `nullable=True` |
| `invoice_no` | `String(40)` | `nullable=False` |
| `invoice_date` | `Date` | `nullable=False` |
| `invoice_type` | `String(8)` | `nullable=False, default="R"` |
| `place_of_supply` | `String(8)` | `nullable=False` |
| `is_reverse_charge` | `Boolean` | `nullable=False, default=False` |
| `taxable_value` | `MoneyNumeric18_4` | `nullable=False, default=ZERO` |
| `igst_amount` | `MoneyNumeric18_4` | `nullable=False, default=ZERO` |
| `cgst_amount` | `MoneyNumeric18_4` | `nullable=False, default=ZERO` |
| `sgst_amount` | `MoneyNumeric18_4` | `nullable=False, default=ZERO` |
| `cess_amount` | `MoneyNumeric18_4` | `nullable=False, default=ZERO` |
| `invoice_value` | `MoneyNumeric18_4` | `nullable=False, default=ZERO` |
| `itc_availability` | `String(1)` | `nullable=False, default="Y"` |
| `itc_reason` | `String(160)` | `nullable=True` |
| `ims_action` | `String(4)` | `nullable=False, default="NAT"` |
| `ims_pending_periods` | `SmallInteger` | `nullable=False, default=0` |
| `source_type` | `String(24)` | `nullable=True` |
| `irn` | `String(64)` | `nullable=True` |
| `matched_voucher_id` | `ForeignKey("vouchers.id", ondelete="SET NULL")` | `nullable=True` |
| `matched_invoice_id` | `ForeignKey("invoices.id", ondelete="SET NULL")` | `nullable=True` |
| `recon_status` | `String(24)` | `nullable=False, default="MISSING_IN_BOOKS"` |
| `variance_amount` | `MoneyNumeric18_4` | `nullable=False, default=ZERO` |
| `raw_payload_json` | `Text` | `nullable=True` |
| `created_at` / `updated_at` | `DateTime(timezone=True)` | `nullable=False, default=_utc_now` |

Named Constraints & Indexes:
- `UniqueConstraint("company_id", "return_period", "doc_category", "supplier_gstin", "invoice_no", name="uq_gstr2b_doc")`
- `CheckConstraint("doc_category IN ('B2B','B2BA','CDNR','CDNRA','ISD','IMPG','IMPGSEZ')", name="ck_gstr2b_doc_category")`
- `CheckConstraint("itc_availability IN ('Y','N')", name="ck_gstr2b_itc_avail")`
- `CheckConstraint("ims_action IN ('A','R','P','NAT')", name="ck_gstr2b_ims_action")`
- `CheckConstraint("ims_pending_periods >= 0", name="ck_gstr2b_ims_pending_non_neg")`
- `CheckConstraint("recon_status IN ('EXACT_MATCH','VALUE_MISMATCH','MISSING_IN_BOOKS','MISSING_IN_2B','REJECTED_IMS','PENDING_IMS')", name="ck_gstr2b_recon_status")`
- `Index("ix_gstr2b_company_period_status", "company_id", "return_period", "recon_status", "ims_action")`

#### B. `TdsSection` (`__tablename__ = "tds_sections"`)
Enum `TdsThresholdBasis(StrEnum)`: `CUMULATIVE_FULL = "CUMULATIVE_FULL"`, `EXCESS_ONLY = "EXCESS_ONLY"`.

Columns:
| Column | SQLAlchemy Type | Constraints / Default |
| :--- | :--- | :--- |
| `id` | `Integer` PK | `primary_key=True` |
| `company_id` | `ForeignKey("companies.id", ondelete="RESTRICT")` | `nullable=False, index=True` |
| `section_code` | `String(16)` | `nullable=False` (`194C`, `194J(a)`, `194J(b)`, `194I(b)`, `194H`, `194Q`) |
| `description` | `String(160)` | `nullable=False` |
| `rate_individual_huf` | `MoneyNumeric18_4` | `nullable=False` |
| `rate_company_other` | `MoneyNumeric18_4` | `nullable=False` |
| `rate_no_pan` | `MoneyNumeric18_4` | `nullable=False, default=Decimal("20.0000")` |
| `single_txn_threshold` | `MoneyNumeric18_4` | `nullable=False, default=ZERO` |
| `annual_agg_threshold` | `MoneyNumeric18_4` | `nullable=False, default=ZERO` |
| `threshold_basis` | `String(20)` | `nullable=False, default="CUMULATIVE_FULL"` |
| `tds_payable_ledger_id` | `ForeignKey("ledgers.id", ondelete="RESTRICT")` | `nullable=False` |
| `effective_from` | `Date` | `nullable=False` |
| `effective_to` | `Date` | `nullable=True` |
| `is_active` | `Boolean` | `nullable=False, default=True` |

Named Constraints:
- `UniqueConstraint("company_id", "section_code", "effective_from", name="uq_tds_sections_company_code_eff")`
- `CheckConstraint("rate_individual_huf >= 0 AND rate_company_other >= 0 AND rate_no_pan >= 0 AND single_txn_threshold >= 0 AND annual_agg_threshold >= 0", name="ck_tds_sections_non_neg")`
- `CheckConstraint("threshold_basis IN ('CUMULATIVE_FULL', 'EXCESS_ONLY')", name="ck_tds_sections_threshold_basis")`

#### C. `TdsDeduction` (`__tablename__ = "tds_deductions"`)
Columns:
| Column | SQLAlchemy Type | Constraints / Default |
| :--- | :--- | :--- |
| `id` | `Integer` PK | `primary_key=True` |
| `company_id` | `ForeignKey("companies.id", ondelete="RESTRICT")` | `nullable=False, index=True` |
| `fiscal_year_id` | `ForeignKey("fiscal_years.id", ondelete="RESTRICT")` | `nullable=False, index=True` |
| `voucher_id` | `ForeignKey("vouchers.id", ondelete="RESTRICT")` | `nullable=False, index=True` |
| `invoice_id` | `ForeignKey("invoices.id", ondelete="RESTRICT")` | `nullable=True, index=True` |
| `vendor_ledger_id` | `ForeignKey("ledgers.id", ondelete="RESTRICT")` | `nullable=False, index=True` |
| `tds_section_id` | `ForeignKey("tds_sections.id", ondelete="RESTRICT")` | `nullable=False, index=True` |
| `deduction_date` | `Date` | `nullable=False, index=True` |
| `gross_amount` | `MoneyNumeric18_4` | `nullable=False` *(the TDS-taxable base deducted on)* |
| `tds_rate_applied` | `MoneyNumeric18_4` | `nullable=False` |
| `tds_amount` | `MoneyNumeric18_4` | `nullable=False` |
| `pan_available` | `Boolean` | `nullable=False, default=True` |
| `challan_no` | `String(32)` | `nullable=True` |
| `challan_date` | `Date` | `nullable=True` |
| `bsr_code` | `String(16)` | `nullable=True` |
| `quarter` | `String(2)` | `nullable=False` (`Q1`, `Q2`, `Q3`, `Q4`) |
| `is_cancelled` | `Boolean` | `nullable=False, default=False` |
| `created_at` | `DateTime(timezone=True)` | `nullable=False, default=_utc_now` |

Named Constraints & Indexes:
- `CheckConstraint("gross_amount > 0 AND tds_rate_applied >= 0 AND tds_amount >= 0", name="ck_tds_deductions_amounts")`
- `CheckConstraint("quarter IN ('Q1','Q2','Q3','Q4')", name="ck_tds_deductions_quarter")`
- `Index("ix_tds_deductions_fy_vendor_sec", "company_id", "fiscal_year_id", "vendor_ledger_id", "tds_section_id", "is_cancelled")`

### 1.3 Alembic Migration (`backend/alembic/versions/20261129_0005_india_gst_einvoice_tds.py`)
- Generate via `alembic revision --autogenerate -m "india_gst_einvoice_tds"` and manually verify:
  1. Uses `with op.batch_alter_table(...)` for `vouchers`, `ledgers`, and `invoices`.
  2. Recreates `vouchers` `voucher_type` `CheckConstraint` including `'TAX_SETOFF'` without dropping existing rows.
  3. Creates `gstr2b_records`, `tds_sections`, and `tds_deductions` with every named constraint above.
  4. `alembic upgrade head` and `alembic downgrade -1 && alembic upgrade head` both succeed cleanly on SQLite.

### 1.4 Idempotent Seed Extension (`backend/app/seed/dummy_company.py`)
Extend `seed_dummy_company()` idempotently to ensure:
1. **System Ledgers under `GRP-DUTY` (Duties & Taxes, `opening_dr_cr="CR"`, `opening_balance=0`):**
   - `2120` — `GST Electronic Cash Ledger Payable`
   - `2131` — `TDS Payable — 194C`
   - `2132` — `TDS Payable — 194J`
   - `2133` — `TDS Payable — 194I`
   - `2134` — `TDS Payable — 194H`
   - `2135` — `TDS Payable — 194Q`
2. **Default `TdsSection` Master (effective `2026-04-01`):**
   - `194C`: Contractors — Ind/HUF `1.0000%`, Co/Other `2.0000%`, No-PAN `20.0000%`, Single `30000.0000`, Annual `100000.0000`, `CUMULATIVE_FULL`, ledger `2131`
   - `194J(a)`: Technical Services / Call Centre — Ind/HUF `2.0000%`, Co/Other `2.0000%`, No-PAN `20.0000%`, Single `0.0000`, Annual `30000.0000`, `CUMULATIVE_FULL`, ledger `2132`
   - `194J(b)`: Professional Services / Royalty — Ind/HUF `10.0000%`, Co/Other `10.0000%`, No-PAN `20.0000%`, Single `0.0000`, Annual `30000.0000`, `CUMULATIVE_FULL`, ledger `2132`
   - `194I(b)`: Rent — Land/Building/Furniture — Ind/HUF `10.0000%`, Co/Other `10.0000%`, No-PAN `20.0000%`, Single `0.0000`, Annual `240000.0000`, `CUMULATIVE_FULL`, ledger `2133`
   - `194H`: Commission or Brokerage — Ind/HUF `2.0000%`, Co/Other `2.0000%`, No-PAN `20.0000%`, Single `0.0000`, Annual `15000.0000`, `CUMULATIVE_FULL`, ledger `2134`
   - `194Q`: Purchase of Goods — Ind/HUF `0.1000%`, Co/Other `0.1000%`, No-PAN `20.0000%`, Single `0.0000`, Annual `5000000.0000`, `EXCESS_ONLY`, ledger `2135`
3. **Synthetic Vendor PANs & Valid Checksum GSTINs:** Populate synthetic `party_pan` (e.g., `"AAACM3333C"` on `2001`, `"AAACK4444D"` on `2002`, `deductee_type="COMPANY_OTHER"`) and ensure seeded synthetic party GSTINs use valid Mod-36 check characters when validating in tests (provide a deterministic `compute_gstin_check_char(first14: str) -> str` utility shared across `tax_india` and test fixtures).

---

## 2. Shared Statutory Validators & Helpers (`backend/app/modules/tax_india/validators.py`)

Centralize pure-Python statutory validators reused across GSTR-1, GSTR-2B, E-Invoice, and TDS:
1. **Valid Indian GST State Codes (`VALID_STATE_CODES`):** `01`–`38`, plus `97` (Other Territory) and `96` (Foreign Country / Export POS).
2. **Mod-36 GSTIN Validator (`validate_gstin(gstin: str) -> bool` + `compute_gstin_check_char(prefix14: str) -> str`):**
   - Regex: `^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$`.
   - Prefix state code must be in `VALID_STATE_CODES - {"96"}`.
   - Weighted Mod-36 checksum over first 14 chars (`0-9` = `0..9`, `A-Z` = `10..35`; alternating factor `1` for even index, `2` for odd index; `quotient, rem = divmod(val * factor, 36)`; `total += quotient + rem`; `check = (36 - (total % 36)) % 36`).
3. **PAN Validator (`validate_pan(pan: str | None) -> bool`):** Regex `^[A-Z]{5}[0-9]{4}[A-Z]$` (uppercase stripped).
4. **Return Period Parser (`parse_return_period(period: str) -> tuple[date, date]`):**
   - Strictly validates `MMYYYY` (`01`–`12`, `2017`–`2099`); raises `HTTP 422` otherwise.
   - Returns `(first_day_of_month, last_day_of_month)`.
5. **GSTN Export Rounding (`to_gstn_2dp(val: Decimal) -> float` and `q2(val: Decimal) -> Decimal`):**
   - `q2(val) = val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)`
   - `to_gstn_2dp(val)` converts `q2(val)` to JSON number ONLY at the GSTN/NIC JSON serialization leaf.
6. **Invoice Number Normalizer (`normalize_invoice_no(raw: str) -> str`):**
   - Uppercase, strip whitespace, collapse leading zeros after separators, and remove non-alphanumeric separators (`-`, `/`, ` `) ONLY as a secondary fuzzy key when exact normalized uppercase string does not match.

---

## 3. GSTR-1 Offline JSON v3.2.4 Exporter & Pre-Export Validator (`backend/app/modules/tax_india/gstr1_service.py`)

### 3.1 Source Dataset & Period Filtering
Query `Invoice` (`selectinload(Invoice.lines)`) for `company_id` where `invoice_date BETWEEN period_start AND period_end` and `invoice_type IN ('SALES', 'CREDIT_NOTE', 'DEBIT_NOTE')`:
- **Outward Taxable/Export/CDN buckets (`b2b`, `b2cl`, `b2cs`, `cdnr`, `exp`, `hsn`):** Include ONLY `status == 'POSTED'`. Exclude `DRAFT` and `CANCELLED`.
  - Include ONLY Sales-side notes in `cdnr` / `b2cs` / `hsn` (i.e., `CREDIT_NOTE` and `DEBIT_NOTE` whose `original_invoice_id` references a `SALES` invoice OR whose `party_ledger_id` is under Sundry Debtors / Customer; exclude Purchase Debit/Credit notes).
- **Document Summary (`doc_issue` — Table 13):** Include BOTH `POSTED` and `CANCELLED` `SALES` invoices (and separate doc_num groups for Credit Notes / Debit Notes if present) so `totnum`, `cancel`, and `net_issue = totnum - cancel` accurately reflect Milestone 3 soft-cancelled invoices.

### 3.2 Exact GSTN Offline Tool v3.2.4 JSON Structure

Top-level JSON keys:
```json
{
  "gstin": "<company.gstin>",
  "fp": "112026",
  "version": "GST3.2.4",
  "hash": "hash",
  "b2b": [],
  "b2cl": [],
  "b2cs": [],
  "cdnr": [],
  "exp": [],
  "hsn": {
    "hsn_b2b": [],
    "hsn_b2c": []
  },
  "doc_issue": {
    "doc_det": []
  }
}
```

#### Table-by-Table Bucketing Rules:
1. **`b2b` (Table 4A — Registered B2B Supplies):**
   - Condition: `invoice_type == 'SALES'`, `supply_type IN ('REGULAR', 'SEZ_LUT', 'SEZ_WPAY')`, and `party_gstin_snapshot` is non-empty.
   - Group by `ctin` (`party_gstin_snapshot`) -> `inv` array.
   - Each `inv` object:
     - `inum`: `invoice_number`
     - `idt`: `DD-MM-YYYY` (`invoice_date.strftime("%d-%m-%Y")`)
     - `val`: `to_gstn_2dp(grand_total)`
     - `pos`: 2-digit `place_of_supply`
     - `rchrg`: `"Y"` if `is_rcm` else `"N"`
     - `inv_typ`: `"SEWP"` (`SEZ_WPAY`), `"SEWOP"` (`SEZ_LUT`), else `"R"`
     - `itms`: group invoice lines by effective combined rate `rt = cgst_rate + sgst_rate + igst_rate`. Item index `num = int(rt) * 100 + idx` (or sequential `101, 102...`). Each `itm_det`:
       - `rt`: `to_gstn_2dp(rt)`, `txval`: `to_gstn_2dp(sum_taxable)`, `csamt`: `to_gstn_2dp(sum_cess)`.
       - If `is_inter_state`: include `iamt: to_gstn_2dp(sum_igst)`.
       - Else (intra-state): include `camt: to_gstn_2dp(sum_cgst)` and `samt: to_gstn_2dp(sum_sgst)`.
2. **`b2cl` (Table 5 — Unregistered Inter-State Large Invoices > ₹1,00,000.00):**
   - Condition: `invoice_type == 'SALES'`, `supply_type == 'REGULAR'`, `party_gstin_snapshot` is empty/null, `is_inter_state == True`, AND `grand_total > Decimal("100000.0000")` *(updated ₹1 Lakh statutory threshold)*.
   - Group by `pos` -> `inv` array (`inum`, `idt`, `val`, `itms` with `rt`, `txval`, `iamt`, `csamt`).
3. **`b2cs` (Table 7 — Unregistered Small Supplies Consolidated):**
   - Condition: Unregistered (`party_gstin_snapshot` empty/null) `REGULAR` Sales where `(not is_inter_state)` OR `(is_inter_state and grand_total <= Decimal("100000.0000"))`, PLUS unregistered Sales Credit/Debit Notes (Credit Notes **subtract** `txval`, `iamt`, `camt`, `samt`, `csamt`; Debit Notes **add**).
   - Group by `(sply_ty: "INTER" | "INTRA", pos, rt)` -> flat array of `{ "sply_ty", "typ": "OE", "pos", "rt", "txval", "iamt" (if INTER) / "camt"+"samt" (if INTRA), "csamt" }`.
4. **`cdnr` (Table 9B — Registered Credit/Debit Notes):**
   - Condition: Sales-side `CREDIT_NOTE` or `DEBIT_NOTE` with `party_gstin_snapshot` present.
   - Group by `ctin` -> `nt` array:
     - `ntty`: `"C"` for `CREDIT_NOTE`, `"D"` for `DEBIT_NOTE`
     - `nt_num`: `invoice_number`, `nt_dt`: `DD-MM-YYYY`, `val`: `to_gstn_2dp(grand_total)`, `pos`, `rchrg`, `inv_typ` (`"R"`/`"SEWP"`/`"SEWOP"`), `itms` grouped by rate.
5. **`exp` (Table 6A — Exports):**
   - Condition: `invoice_type == 'SALES'` and `supply_type IN ('EXPORT_WPAY', 'EXPORT_LUT')`.
   - Group by `exp_typ`: `"WPAY"` (`EXPORT_WPAY`) or `"WOPAY"` (`EXPORT_LUT`) -> `inv` array (`inum`, `idt`, `val`, `itms` with `txval`, `rt`, `iamt`, `csamt`).
6. **`hsn` (Table 12A `hsn_b2b` & Table 12B `hsn_b2c` — Strictly Split):**
   - **B2B classification:** Lines from invoices/notes where `party_gstin_snapshot` is present OR `supply_type IN ('EXPORT_LUT', 'EXPORT_WPAY', 'SEZ_LUT', 'SEZ_WPAY')` -> aggregate into **`hsn.hsn_b2b`**.
   - **B2C classification:** Lines from unregistered `REGULAR` invoices/notes -> aggregate into **`hsn.hsn_b2c`**.
   - **Sign convention:** `SALES` and Sales `DEBIT_NOTE` add (`+1`); Sales `CREDIT_NOTE` subtracts (`-1`) from `qty`, `txval`, `iamt`, `camt`, `samt`, `csamt`.
   - **SAC Service Rule:** If `hsn_sac_code` starts with `"99"` (or matches an `HsnSacCode` with `code_type == 'SAC'`), force `uqc = "NA"` and `qty = 0` (per GSTN Table 12 advisory).
   - Group each table by `(hsn_sc, uqc, rt)` -> sequential `num` (`1..N`), `{ "num", "hsn_sc", "desc", "uqc", "qty", "rt", "txval", "iamt", "camt", "samt", "csamt" }`.
7. **`doc_issue` (Table 13 — Documents Issued):**
   - Group by document category (`doc_num = 1`: Invoices for outward supply; `doc_num = 4`: Debit Note; `doc_num = 5`: Credit Note).
   - Sort each group's invoices by `invoice_number` lexicographically/numerically to compute continuous series `from`, `to`, `totnum`, `cancel` (count where `status == 'CANCELLED'`), and `net_issue = totnum - cancel`.

### 3.3 Pre-Export Validation Checker (`validate_gstr1(db, company_id, period)`)
Returns `Gstr1ValidationResult(is_valid: bool, blocking_errors: list[ValidationIssue], warnings: list[ValidationIssue])` where `ValidationIssue = { code, severity, invoice_id, invoice_number, field, message }`:
- **Blocking Errors (prevent export when `strict=True`, surfaced in UI banner):**
  1. `INVALID_COMPANY_GSTIN`: Company's own GSTIN fails `validate_gstin`.
  2. `INVALID_PARTY_GSTIN`: Registered B2B/CDNR invoice has `party_gstin_snapshot` failing `validate_gstin` (Mod-36 checksum or format).
  3. `MISSING_HSN_SAC`: Posted outward invoice line has empty `hsn_sac_code` or invalid length (not 4, 6, or 8 digits).
  4. `INVALID_POS`: `place_of_supply` not in `VALID_STATE_CODES` (or export invoice not using `"96"`).
  5. `SAC_INVALID_UQC`: Line with `99xxxx` SAC code has `uqc_code != "NA"`.
  6. `TAX_TYPE_POS_MISMATCH`: Intra-state (`origin == pos`) invoice carrying `igst_total > 0`, or inter-state carrying `cgst_total > 0` or `sgst_total > 0`.
- **Warnings (non-blocking):**
  - `LARGE_B2C_INTERSTATE`: Flags B2CL invoices `> ₹1,00,000` for review.
  - `CANCELLED_DOCS_PRESENT`: Informational count of cancelled invoices included in Table 13.

---

## 4. GSTR-2B JSON Importer, 3-Way Books Recon & IMS Action Engine (`backend/app/modules/tax_india/gstr2b_service.py`)

### 4.1 GSTR-2B JSON Importer (`import_gstr2b_json`)
- **Size Guard:** Stream/read upload bytes; if `len(raw_bytes) > 5 * 1024 * 1024` (5 MB), immediately raise `HTTP 413 Payload Too Large`.
- **Supported GSTN Payload Path:** Parse `payload["data"]["docdata"]` (also gracefully accept top-level `docdata` for simplified fixtures):
  - `docdata.b2b[]` -> supplier block (`ctin`, `trdnm`, `supfildt`) -> `inv[]` (`inum`, `dt` in `DD-MM-YYYY`, `val`, `pos`, `rev` `"Y"/"N"`, `typ`, `txval`, `igst`/`iamt`, `cgst`/`camt`, `sgst`/`samt`, `cess`/`csamt`, `itcavl` `"Y"/"N"`, `rsn`, `srctyp`, `irn`). Support both official GSTR-2B keys (`igst`, `cgst`, `sgst`, `cess`) and item-level `items[]` summing if nested.
  - `docdata.cdnr[]` -> supplier block (`ctin`, `trdnm`, `supfildt`) -> `nt[]` (`ntnum` -> `invoice_no`, `dt`, `ntty` `"C"/"D"`, `val`, `pos`, `rev`, `txval`, `igst`, `cgst`, `sgst`, `cess`, `itcavl`, `rsn`).
- **Idempotency (Upsert on `uq_gstr2b_doc`):**
  - Lookup existing row by `(company_id, return_period, doc_category, supplier_gstin, invoice_no)`.
  - If exists: update portal fields (`taxable_value`, tax amounts, `itc_availability`, `raw_payload_json`), **preserving** user-selected `ims_action` and `ims_pending_periods` unless newly imported.
  - If new: insert with `ims_action = "NAT"`, `ims_pending_periods = 0`.
- Automatically invoke `reconcile_gstr2b_period(db, company_id, period, tolerance=Decimal("1.0000"))` at the end of import.

### 4.2 3-Way Reconciliation Engine (`reconcile_gstr2b_period`)
Compare all `Gstr2bRecord` rows for `(company_id, return_period)` against all **POSTED** `PURCHASE` invoices and Purchase-side `DEBIT_NOTE`s for the same `(company_id, return_period)`:
1. **Matching Keys:**
   - Primary exact key: `(party_gstin_snapshot.upper().strip(), (supplier_invoice_no or invoice_number).upper().strip())`.
   - Fallback normalized key: `(party_gstin_snapshot.upper().strip(), strip_alnum(supplier_invoice_no or invoice_number))`.
2. **Classification Logic (in strict priority order):**
   - **IMS Overrides First (on portal record):**
     - If `record.ims_action == 'R'` -> `recon_status = 'REJECTED_IMS'`.
     - Else if `record.ims_action == 'P'` -> `recon_status = 'PENDING_IMS'`.
   - **Portal Record Matched to Book Invoice (when `ims_action IN ('A', 'NAT')`):**
     - Link `matched_invoice_id = inv.id`, `matched_voucher_id = inv.voucher_id`.
     - Compute variances (`portal - book`):
       - `taxable_diff = abs(record.taxable_value - inv.taxable_total)`
       - `igst_diff = abs(record.igst_amount - inv.igst_total)`
       - `cgst_diff = abs(record.cgst_amount - inv.cgst_total)`
       - `sgst_diff = abs(record.sgst_amount - inv.sgst_total)`
       - `total_tax_variance = (record.igst_amount + record.cgst_amount + record.sgst_amount + record.cess_amount) - inv.tax_total`
     - If `max(taxable_diff, igst_diff, cgst_diff, sgst_diff) <= tolerance` (default `Decimal("1.0000")`):
       - `recon_status = 'EXACT_MATCH'`, `variance_amount = total_tax_variance`.
     - Else:
       - `recon_status = 'VALUE_MISMATCH'`, `variance_amount = total_tax_variance`.
   - **Portal Record with NO Matching Book Invoice (and `ims_action IN ('A', 'NAT')`):**
     - `recon_status = 'MISSING_IN_BOOKS'`, `matched_invoice_id = None`, `matched_voucher_id = None`, `variance_amount = portal_total_tax`.
     - Include a pre-filled `draft_purchase_payload` in the API response (supplier GSTIN, invoice no/date, POS, taxable value, tax breakup, RCM flag) enabling 1-click **"Draft Purchase Invoice"** handoff to `InvoiceBuilderPage`.
   - **Book Purchase Invoices with NO Matching Portal Record:**
     - Returned in the reconciliation report's `missing_in_2b` list (`recon_status = 'MISSING_IN_2B'`) with full book taxable/IGST/CGST/SGST totals so accountants can follow up with non-filing suppliers.

### 4.3 IMS Action Manager (`update_ims_action`)
Endpoint: `PATCH /api/v1/tax/india/gstr2b/records/{record_id}/ims-action`  
Payload: `{ "ims_action": "A" | "R" | "P" | "NAT" }`
- **Statutory Guards (MANDATORY — return HTTP `422 Unprocessable Entity`):**
  1. **RCM Bypass Guard:** If `new_action == "P"` AND `record.is_reverse_charge is True` -> reject with `HTTP 422`, `error_code = "IMS_RCM_PENDING_FORBIDDEN"`, message `"Reverse Charge (RCM) supplies bypass IMS and cannot be marked Pending."`
  2. **Inward Credit Note 1-Period Pending Cap (Oct 2025 GSTN Advisory):** If `new_action == "P"` AND `record.doc_category in ("CDNR", "CDNRA")` AND `record.ims_pending_periods >= 1` -> reject with `HTTP 422`, `error_code = "IMS_CDNR_PENDING_CAP_EXCEEDED"`, message `"Inward Credit Notes can be kept Pending for a maximum of 1 tax period."`
- When transitioning into `"P"` from non-`"P"`, increment `record.ims_pending_periods += 1`.
- Re-run classification for the affected record immediately and commit.

### 4.4 Formula-Safe Mismatch CSV Export (`export_gstr2b_mismatch_csv`)
- Streams CSV via `csv.writer` + `io.StringIO` containing all `VALUE_MISMATCH`, `MISSING_IN_BOOKS`, `MISSING_IN_2B`, `REJECTED_IMS`, and `PENDING_IMS` rows.
- Columns: `Recon Status,Doc Category,Supplier GSTIN,Supplier Name,Invoice No,Invoice Date,IMS Action,Portal Taxable,Book Taxable,Portal IGST,Book IGST,Portal CGST,Book CGST,Portal SGST,Book SGST,Tax Variance`.
- **Security:** Pass EVERY string cell through `sanitize_csv_cell(...)` from Milestone 4 (neutralizing `=`, `+`, `-`, `@`, `\t`, `\r` Excel/Calc formula injection).

---

## 5. GSTR-3B Summary & Rule 88A / Rule 86B Optimal ITC Set-Off Engine (`backend/app/modules/tax_india/gstr3b_service.py`)

### 5.1 GSTR-3B Table Computation (`compute_gstr3b(db, company_id, period)`)

1. **Table 3.1 — Outward Supplies & Inward RCM Liability:**
   - **3.1(a) Outward taxable supplies (other than zero-rated, nil, exempt):** Sum of posted `SALES` + Sales `DEBIT_NOTE` minus Sales `CREDIT_NOTE` where `supply_type == 'REGULAR'` and `is_rcm == False` -> `{ taxable_value, igst, cgst, sgst, cess }`.
   - **3.1(b) Outward zero-rated supplies (Exports & SEZ):** Sum of posted `SALES`/Sales Notes where `supply_type IN ('EXPORT_LUT', 'EXPORT_WPAY', 'SEZ_LUT', 'SEZ_WPAY')` -> `{ taxable_value, igst, cess }`.
   - **3.1(d) Inward supplies liable to Reverse Charge (RCM):** Sum of posted `PURCHASE` invoices where `is_rcm == True` -> `{ taxable_value, igst, cgst, sgst, cess }`. *(CRITICAL: RCM output liability MUST be kept segregated from 3.1(a)/(b) because per Section 49(4) CGST Act it can ONLY be discharged via Electronic Cash Ledger, NEVER via ITC.)*
2. **Table 4A — Eligible ITC (Strictly GSTR-2B Driven):**
   - **4A(3) Inward supplies liable to RCM:** Eligible RCM purchases (`is_rcm == True` and `is_itc_eligible == True`).
   - **4A(5) All other ITC:** Strictly sum `Gstr2bRecord` for `(company_id, period)` where:
     - `is_reverse_charge == False`
     - `itc_availability == 'Y'`
     - `ims_action IN ('A', 'NAT')` (excludes `R` and `P`)
     - `recon_status IN ('EXACT_MATCH', 'VALUE_MISMATCH')` (note: for `VALUE_MISMATCH`, take `min(portal_tax, book_tax)` per head under Sec 16(2)(aa) conservatism!)
     - `doc_category IN ('B2B', 'B2BA')` adds; `doc_category IN ('CDNR', 'CDNRA')` subtracts.
     - Exclude any matched book invoice flagged `Invoice.is_itc_eligible == False` (or line-level `InvoiceLine.is_itc_eligible == False`) — route those to **Table 4B(1) / Sec 17(5) Blocked Credits** instead.
3. **Table 4B — ITC Reversed / Ineligible (Sec 17(5)):**
   - Sum of tax on posted Purchase Invoices/Lines where `is_itc_eligible == False` + Purchase `DEBIT_NOTE` ITC reversals.
   - **Net Eligible ITC (4C)** = `max(ZERO, Table 4A - Table 4B)` per head (`igst`, `cgst`, `sgst`, `cess`).

### 5.2 Exact Rule 88A / Sections 49A & 49B + Rule 86B Solver (`solve_itc_setoff`)

Implement as a pure, stateless, deterministic function taking exact `Decimal` inputs (so unit tests can test the solver directly AND end-to-end via HTTP):
```python
def solve_itc_setoff(
    *,
    output_normal: TaxHeads,        # igst, cgst, sgst, cess (Table 3.1a + 3.1b)
    output_rcm: TaxHeads,           # igst, cgst, sgst, cess (Table 3.1d -> 100% Cash)
    available_itc: TaxHeads,        # igst, cgst, sgst, cess (Electronic Credit Ledger)
    monthly_taxable_turnover: Decimal,  # Table 3.1(a) taxable_value ONLY (excl. exempt & zero-rated)
) -> ItcSetoffMatrix:
```

**Algorithm (Zero Float, Exact `Decimal`):**
1. **Step 1 — Input IGST $\rightarrow$ Output IGST (Mandatory First):**
   - `igst_to_igst = min(avail_igst, out_igst)`
   - `avail_igst -= igst_to_igst`; `out_igst -= igst_to_igst`
2. **Step 2 — Exhaust ALL Remaining Input IGST $\rightarrow$ Output CGST & Output SGST (Optimal Shortfall-First Split):**
   - Compute credit shortfalls before touching Input CGST/SGST:
     - `shortfall_cgst = max(ZERO, out_cgst - avail_cgst)`
     - `shortfall_sgst = max(ZERO, out_sgst - avail_sgst)`
   - **Pass 2a (Eliminate cash shortfalls & avoid stranding CGST/SGST credit):**
     - `igst_to_cgst_1 = min(avail_igst, shortfall_cgst)` -> deduct from `avail_igst` and `out_cgst`
     - `igst_to_sgst_1 = min(avail_igst, shortfall_sgst)` -> deduct from `avail_igst` and `out_sgst`
   - **Pass 2b (Mandatory Rule 88A full exhaustion before CGST/SGST credit use):**
     - If `avail_igst > ZERO`:
       - `igst_to_cgst_2 = min(avail_igst, out_cgst)` -> deduct from `avail_igst` and `out_cgst`
       - `igst_to_sgst_2 = min(avail_igst, out_sgst)` -> deduct from `avail_igst` and `out_sgst`
   - `igst_to_cgst = igst_to_cgst_1 + igst_to_cgst_2`
   - `igst_to_sgst = igst_to_sgst_1 + igst_to_sgst_2`
   - **Invariant Check:** At end of Step 2, EITHER `avail_igst == ZERO` OR `(out_igst == ZERO and out_cgst == ZERO and out_sgst == ZERO)`.
3. **Step 3 — Input CGST $\rightarrow$ Output CGST, then Output IGST (NEVER Output SGST):**
   - Only executes if `avail_igst == ZERO` (Rule 88A guard).
   - `cgst_to_cgst = min(avail_cgst, out_cgst)` -> deduct
   - `cgst_to_igst = min(avail_cgst, out_igst)` -> deduct
   - `cgst_to_sgst = ZERO` *(statutorily forbidden by Sec 49(5)(e))*
4. **Step 4 — Input SGST $\rightarrow$ Output SGST, then Output IGST (NEVER Output CGST):**
   - Only executes if `avail_igst == ZERO` (Rule 88A guard).
   - `sgst_to_sgst = min(avail_sgst, out_sgst)` -> deduct
   - `sgst_to_igst = min(avail_sgst, out_igst)` -> deduct
   - `sgst_to_cgst = ZERO` *(statutorily forbidden by Sec 49(5)(f))*
5. **Step 5 — Input Cess $\rightarrow$ Output Cess ONLY:**
   - `cess_to_cess = min(avail_cess, out_cess)` -> deduct
6. **Step 6 — Rule 86B Check (99% ITC Utilization Cap):**
   - `rule_86b_triggered = monthly_taxable_turnover > Decimal("5000000.0000")`
   - `total_normal_output = output_normal.igst + output_normal.cgst + output_normal.sgst + output_normal.cess`
   - `max_itc_cap = quantize_money(total_normal_output * Decimal("0.99"))` if `rule_86b_triggered` else `total_normal_output`
   - `total_itc_used = igst_to_igst + igst_to_cgst + igst_to_sgst + cgst_to_cgst + cgst_to_igst + sgst_to_sgst + sgst_to_igst + cess_to_cess`
   - If `rule_86b_triggered and total_itc_used > max_itc_cap`:
     - `excess_itc = total_itc_used - max_itc_cap`
     - Trim `excess_itc` strictly in **reverse statutory priority order** so Input IGST remains exhausted first:
       1. `sgst_to_igst`, `cgst_to_igst`, `sgst_to_sgst`, `cgst_to_cgst`, `cess_to_cess`, `igst_to_sgst`, `igst_to_cgst`, `igst_to_igst`.
     - Restore trimmed amount back to `closing_itc` and add to `cash_normal` per corresponding output head!
7. **Step 7 — Final Cash Ledger Payable:**
   - `cash_normal.{head} = remaining output_normal.{head}`
   - `cash_rcm.{head} = output_rcm.{head}` *(always 100% cash)*
   - `total_cash_payable.{head} = cash_normal.{head} + cash_rcm.{head}`
   - Return complete `ItcSetoffMatrix` including utilization grid, `closing_itc`, `cash_normal`, `cash_rcm`, `total_cash_payable`, `rule_86b_triggered`, `max_itc_cap`, and `min_cash_required`.

### 5.3 Atomic `TAX_SETOFF` Voucher Posting (`post_gstr3b_setoff`)
Endpoint: `POST /api/v1/tax/india/gstr3b/{period}/post-setoff`
1. **Idempotency / Duplicate Period Guard:** Check for an existing `POSTED` voucher with `voucher_type == 'TAX_SETOFF'` and `reference_no == f"GSTR3B-{period}"` for `company_id`. If found, raise **`HTTP 409 Conflict`** (`error_code = "GSTR3B_SETOFF_ALREADY_POSTED"`).
2. Compute `Gstr3bComputation` for `period` (using `solve_itc_setoff`).
3. If total output tax (normal + RCM) is `ZERO`, raise `HTTP 422` (`"No output GST liability to set off for this period."`).
4. Build balanced `Voucher(voucher_type=VoucherType.TAX_SETOFF, voucher_date=period_end, reference_no=f"GSTR3B-{period}", status=VoucherStatus.POSTED)`:
   - **Debit lines (clearing Output Tax Liabilities):**
     - `Dr Output IGST` (`output_normal.igst`) — if `> 0`
     - `Dr Output CGST` (`output_normal.cgst`) — if `> 0`
     - `Dr Output SGST` (`output_normal.sgst`) — if `> 0`
     - `Dr RCM Output Tax Payable` (`output_rcm.total`) — if `> 0`
   - **Credit lines (consuming Input ITC + booking Cash Payable):**
     - `Cr Input IGST` (`igst_to_igst + igst_to_cgst + igst_to_sgst`) — if `> 0`
     - `Cr Input CGST` (`cgst_to_cgst + cgst_to_igst`) — if `> 0`
     - `Cr Input SGST` (`sgst_to_sgst + sgst_to_igst`) — if `> 0`
     - `Cr GST Electronic Cash Ledger Payable` (`total_cash_payable.total`) — if `> 0`
5. Assert `SUM(Dr) == SUM(Cr)` before flushing via existing `Voucher` double-entry flush hook; return created voucher summary.

---

## 6. NIC E-Invoice INV-01 v1.1 Payload Generator & IRN Lock (`backend/app/modules/tax_india/einvoice_service.py`)

### 6.1 Eligibility & INV-01 v1.1 Payload Builder (`build_einvoice_payload(db, company_id, invoice_id)`)
- Eligible invoices: `status == 'POSTED'`, `invoice_type IN ('SALES', 'CREDIT_NOTE', 'DEBIT_NOTE')`, and (`party_gstin_snapshot` present OR `supply_type IN ('EXPORT_LUT', 'EXPORT_WPAY', 'SEZ_LUT', 'SEZ_WPAY')`). Reject non-eligible invoices with `HTTP 422`.
- Exact NIC `INV-01` Version `1.1` JSON contract:
  - `"Version": "1.1"`
  - `"TranDtls"`: `{ "TaxSch": "GST", "SupTyp": "B2B"|"SEZWP"|"SEZWOP"|"EXPWP"|"EXPWOP", "RegRev": "Y"|"N", "IgstOnIntra": "N" }`
  - `"DocDtls"`: `{ "Typ": "INV"|"CRN"|"DBN", "No": invoice.invoice_number, "Dt": "DD/MM/YYYY" }`
  - `"SellerDtls"`: `{ "Gstin", "LglNm", "TrdNm", "Addr1", "Loc", "Pin" (int 6-digit), "Stcd": company.state_code }` (read from Company profile/address with sensible synthetic defaults if optional address fields are blank, flagging validation warnings if missing)
  - `"BuyerDtls"`: `{ "Gstin": party_gstin or "URP" (for exports), "LglNm", "Pos": invoice.place_of_supply, "Addr1", "Loc", "Pin" (int 6-digit; 999999 for export), "Stcd": party_state or "96" }`
  - `"ShipDtls"`: Optional object included when shipping address differs or godown dispatch address is specified.
  - `"ItemList"`: Array of items (`SlNo: "1"..`, `PrdDesc`, `IsServc: "Y"` if SAC `"99"` else `"N"`, `HsnCd`, `Qty`, `Unit` (`"NA"` for SAC), `UnitPrice`, `TotAmt`, `Discount`, `AssAmt` = `taxable_amount`, `GstRt`, `IgstAmt`, `CgstAmt`, `SgstAmt`, `CesAmt`, `TotItemVal`), all monetary amounts rounded strictly at export boundary via `to_gstn_2dp`.
  - `"ValDtls"`: `{ "AssVal", "CgstVal", "SgstVal", "IgstVal", "CesVal", "Discount", "RndOffAmt", "TotInvVal" }`.

### 6.2 Strict NIC Validation Checks
Return `{ "payload": {...}, "is_valid": bool, "window_30_day_status": "OK"|"WARNING"|"EXPIRED", "days_since_invoice": int, "errors": [...], "warnings": [...] }`:
1. **30-Day Reporting Window Check (NIC Turnover-Tier Advisory):**
   - `days_since = (date.today() - invoice.invoice_date).days`
   - `<= 25 days`: `"OK"`; `26..30 days`: `"WARNING"`; `> 30 days`: `"EXPIRED"` (adds warning/block flag `EINVOICE_30_DAY_WINDOW_EXCEEDED`).
2. **Pincode & State Code:** 6-digit numeric pincode (`100000`–`999999`, or `999999` for export) and 2-digit state code in `VALID_STATE_CODES`.
3. **HSN & UQC:** Valid 4/6/8-digit HSN/SAC; if `IsServc == "Y"`, `Unit` MUST be `"NA"`.
4. **`ValDtls` Reconciliation Tolerance (`±₹0.01`):**
   - Compute `expected_tot = AssVal + CgstVal + SgstVal + IgstVal + CesVal + RndOffAmt`.
   - Assert `abs(expected_tot - TotInvVal) <= Decimal("0.01")`; otherwise add blocking validation error `VALDTLS_MISMATCH`.

### 6.3 Record IRN & Statutory Edit/Cancel Lock (`record_irn`)
Endpoint: `POST /api/v1/tax/india/einvoice/{invoice_id}/record-irn`  
Payload: `{ "irn": str, "ack_no": str, "ack_date": datetime, "signed_qr_code": str }`
1. Validate `irn` matches `^[0-9a-fA-F]{64}$` (64-char SHA-256 hex) and is not already recorded on another invoice (`HTTP 409` if duplicate IRN or invoice already has an IRN).
2. Persist `irn`, `ack_no`, `ack_date`, `signed_qr_code` on `Invoice` (and mirror onto linked `Voucher` if those columns exist).
3. **Update Milestone 3 Guard (`backend/app/modules/invoicing/service.py`):**
   - **Edit Guard:** Any `PUT`/`PATCH` update attempt on an `Invoice` where `invoice.irn is not None` MUST be rejected with **`HTTP 422 Unprocessable Entity`**, `error_code = "IRN_LOCKED_INVOICE"`, message `"Invoice is locked by an E-Invoice IRN. Direct edits are prohibited; issue a linked Credit/Debit Note instead."`
   - **Cancel Guard:** Cancelling an IRN-locked invoice requires `force_irn_cancel=True` AND `(datetime.now(timezone.utc) - invoice.ack_date) <= timedelta(hours=24)` (NIC 24-hour cancellation window); beyond 24 hours, reject with `HTTP 422` (`"IRN cancellation window (24h) expired; issue a Credit Note instead."`).

---

## 7. India TDS Engine (`backend/app/modules/tax_india/tds_service.py`)

### 7.1 Cumulative Threshold & Section 206AA Calculator (`preview_tds_deduction`)
Inputs: `company_id`, `fiscal_year_id`, `vendor_ledger_id`, `tds_section_id`, `gross_amount` (taxable value excluding GST per CBDT Circular 23/2017), `deduction_date`.

Algorithm (Exact `Decimal`):
1. Load `vendor_ledger` and `tds_section` (verify both belong to `company_id` and section is active on `deduction_date`).
2. **Determine Applicable Rate & Sec 206AA Fallback:**
   - `pan_valid = validate_pan(vendor_ledger.party_pan)`
   - If `not pan_valid`:
     - `rate = section.rate_no_pan` (default `Decimal("20.0000")`)
     - `sec_206aa_applied = True`
   - Else:
     - `rate = section.rate_individual_huf` if `vendor_ledger.deductee_type == "INDIVIDUAL_HUF"` else `section.rate_company_other`
     - `sec_206aa_applied = False`
3. **Compute Prior FY Gross & Prior Taxed Base:**
   - `prior_gross`: Sum of `Invoice.taxable_total` for all `POSTED` `PURCHASE` invoices matching `(company_id, fiscal_year_id, party_ledger_id=vendor_ledger_id, tds_section_id=section.id)` *(strictly excludes `DRAFT` and `CANCELLED` invoices)*.
   - `prior_taxed_base`: Sum of `TdsDeduction.gross_amount` for all active (`is_cancelled == False`) rows matching `(company_id, fiscal_year_id, vendor_ledger_id, tds_section_id)`.
   - `prior_untaxed_gross = max(ZERO, prior_gross - prior_taxed_base)`.
   - `cumulative_gross = prior_gross + gross_amount`.
4. **Evaluate Trigger Thresholds:**
   - `single_triggered = (section.single_txn_threshold > ZERO) and (gross_amount > section.single_txn_threshold)`
   - `annual_triggered = (section.annual_agg_threshold > ZERO) and (cumulative_gross > section.annual_agg_threshold)`
   - `no_threshold = (section.single_txn_threshold == ZERO and section.annual_agg_threshold == ZERO)`
   - `is_triggered = single_triggered or annual_triggered or no_threshold`
5. **Compute Taxable Base & TDS Amount:**
   - If `not is_triggered`:
     - `tds_base = ZERO`, `tds_amount = ZERO`, `trigger_reason = "BELOW_THRESHOLD"`
   - Else if `section.threshold_basis == "EXCESS_ONLY"` (Section `194Q`):
     - `total_excess = max(ZERO, cumulative_gross - section.annual_agg_threshold)`
     - `tds_base = max(ZERO, total_excess - prior_taxed_base)`
     - `trigger_reason = "ANNUAL_EXCESS_194Q"`
   - Else (`CUMULATIVE_FULL` — `194C`, `194J(a)`, `194J(b)`, `194I(b)`, `194H`):
     - If `annual_triggered`:
       - `tds_base = prior_untaxed_gross + gross_amount` *(deducts TDS on entire cumulative untaxed FY amount)*
       - `trigger_reason = "ANNUAL_AGGREGATE_CATCHUP"` if `prior_untaxed_gross > ZERO` else `"ANNUAL_AGGREGATE"`
     - Else:
       - `tds_base = gross_amount`
       - `trigger_reason = "SINGLE_TXN_THRESHOLD"`
   - `tds_amount = quantize_money(tds_base * rate / Decimal("100"))`
6. **Quarter Helper (`get_indian_fy_quarter(d: date) -> str`):**
   - Apr–Jun -> `"Q1"`, Jul–Sep -> `"Q2"`, Oct–Dec -> `"Q3"`, Jan–Mar -> `"Q4"`.

### 7.2 Purchase Invoice Double-Entry Integration (`backend/app/modules/invoicing/service.py`)
Extend Purchase Invoice creation/posting cleanly:
1. Accept optional `tds_section_id: int | None = None` on `InvoiceCreate` (for `invoice_type == 'PURCHASE'`).
2. When posting a Purchase Invoice with `tds_section_id` present:
   - Call `preview_tds_deduction(...)` using `gross_amount = invoice.taxable_total` (GST excluded per CBDT Circular 23/2017).
   - Store `invoice.tds_section_id = tds_section_id` and `invoice.tds_amount = calc.tds_amount`.
   - **Double-Entry Voucher Adjustment (keeping $\sum \text{Dr} = \sum \text{Cr}$):**
     - If `calc.tds_amount > ZERO`:
       - Reduce `Cr Vendor Ledger` by `calc.tds_amount` (i.e., `net_vendor_payable = gross_vendor_credit - calc.tds_amount`, guarded to be `>= 0`).
       - Add `Cr section.tds_payable_ledger_id` for `calc.tds_amount` with `line_narration = f"TDS u/s {section.section_code} @ {calc.rate}%"`.
       - Insert a `TdsDeduction` record linked to `voucher.id` and `invoice.id` with `gross_amount = calc.tds_base`, `tds_rate_applied = calc.rate`, `tds_amount = calc.tds_amount`, `pan_available = calc.pan_valid`, `quarter = get_indian_fy_quarter(invoice.invoice_date)`.
3. **Cancellation Consistency:** When cancelling a Purchase Invoice (`cancel_invoice`), mark any linked `TdsDeduction` rows `is_cancelled = True` in the same transaction so the vendor's FY cumulative gross and Challan 281 / Form 26Q reports stay 100% consistent.

### 7.3 Challan ITNS 281 & Form 26Q Reports
1. **Monthly Challan ITNS 281 Summary (`get_challan_281_summary(db, company_id, period)`):**
   - Groups active `TdsDeduction` rows in `period` (`MMYYYY`) by `section_code`: `deduction_count`, `total_gross`, `total_tds`, `deposited_tds` (where `challan_no` is present), `pending_tds`, and statutory `due_date` (`7th` of the following month; `30th April` for March deductions).
   - Provide `PATCH /api/v1/tax/india/tds/deductions/{id}/challan` to record `challan_no`, `challan_date`, `bsr_code`.
2. **Quarterly Form 26Q Deductee Schedule (`get_form_26q_schedule(db, company_id, fiscal_year_id, quarter)`):**
   - Lists all active `TdsDeduction` rows for `(fiscal_year_id, quarter)` with vendor name, `party_pan` (or `"PANNOTAVBL"` badge), `deductee_type`, `section_code`, `deduction_date`, `gross_amount`, `tds_rate_applied`, `tds_amount`, `sec_206aa_flag`, `challan_no`, `bsr_code`, `challan_date`.
   - Formula-safe CSV export via `sanitize_csv_cell`.

---

## 8. Pydantic Contracts & REST API Endpoints

### 8.1 File Paths
- Schemas: `backend/app/modules/tax_india/schemas.py`
- Router: `backend/app/modules/tax_india/router.py` (prefix `/api/v1/tax/india`, mounted in `backend/app/main.py`)

### 8.2 Complete Endpoint Matrix

| Method | Path | Service Function | Notes / Status Codes |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/tax/india/gstr1/{period}/summary` | `get_gstr1_summary` | Returns table KPI counts/totals + `validation` object + preview rows |
| `GET` | `/api/v1/tax/india/gstr1/{period}/export-json` | `export_gstr1_json` | Query `strict: bool = True` (`validate_default=True`). Returns GSTN v3.2.4 JSON (`Content-Disposition: attachment; filename="GSTR1_{period}.json"`); `422` if `strict=True` and blocking errors exist |
| `POST` | `/api/v1/tax/india/gstr2b/{period}/import-json` | `import_gstr2b_json` | Multipart `file: UploadFile` (max 5 MB -> `413`), query `tolerance: Decimal = Decimal("1.0000")`. Upserts records & returns recon summary |
| `GET` | `/api/v1/tax/india/gstr2b/{period}/reconciliation` | `get_gstr2b_reconciliation` | Query `tolerance: Decimal = Decimal("1.0000")`. Returns 4-bucket KPI counts/totals, portal recon rows (with `draft_purchase_payload` for `MISSING_IN_BOOKS`), and `missing_in_2b` book rows |
| `PATCH` | `/api/v1/tax/india/gstr2b/records/{record_id}/ims-action` | `update_ims_action` | Body `{ "ims_action": "A"|"R"|"P"|"NAT" }`. Enforces RCM & 1-period CDNR guards (`422`) |
| `GET` | `/api/v1/tax/india/gstr2b/{period}/export-mismatch-csv` | `export_gstr2b_mismatch_csv` | Returns formula-safe `text/csv` (`sanitize_csv_cell`) |
| `GET` | `/api/v1/tax/india/gstr3b/{period}/compute` | `compute_gstr3b` | Returns Table 3.1, 4A, 4B, 4C, Rule 88A/86B `ItcSetoffMatrix`, and `already_posted_voucher_id` |
| `POST` | `/api/v1/tax/india/gstr3b/{period}/post-setoff` | `post_gstr3b_setoff` | Atomically posts balanced `TAX_SETOFF` voucher (`201`); `409` if already posted for period |
| `GET` | `/api/v1/tax/india/einvoice/eligible` | `list_einvoice_eligible` | Query `period: str | None = None`. Lists B2B/Export/CDNR invoices with IRN status & 30-day window status |
| `GET` | `/api/v1/tax/india/einvoice/{invoice_id}/payload` | `build_einvoice_payload` | Returns NIC `INV-01 v1.1` JSON + validation errors/warnings + 30-day window check |
| `POST` | `/api/v1/tax/india/einvoice/{invoice_id}/record-irn` | `record_irn` | Records 64-char hex `irn`, `ack_no`, `ack_date`, `signed_qr_code`; locks invoice (`409` if already locked) |
| `GET` / `POST` | `/api/v1/tax/india/tds/sections` | `list_tds_sections` / `create_tds_section` | List/create active TDS sections |
| `POST` | `/api/v1/tax/india/tds/preview` | `preview_tds_deduction` | Stateless preview for `InvoiceBuilderPage` (`vendor_ledger_id`, `tds_section_id`, `gross_amount`, `deduction_date`) |
| `GET` | `/api/v1/tax/india/tds/challan-281/{period}` | `get_challan_281_summary` | Monthly ITNS 281 summary grouped by section with statutory due dates |
| `PATCH` | `/api/v1/tax/india/tds/deductions/{id}/challan` | `record_tds_challan` | Updates `challan_no`, `challan_date`, `bsr_code` |
| `GET` | `/api/v1/tax/india/tds/form-26q` | `get_form_26q_schedule` | Query `fiscal_year_id: int`, `quarter: str` (`Q1`–`Q4`) |
| `GET` | `/api/v1/tax/india/tds/form-26q/export-csv` | `export_form_26q_csv` | Formula-safe CSV download (`sanitize_csv_cell`) |

*(All `Decimal` fields in Pydantic response schemas serialize via `@field_serializer` or `PlainSerializer(lambda v: str(v))` so wire values remain exact decimal strings.)*

---

## 9. Frontend India Compliance Hub (`frontend/src/features/tax/`)

### 9.1 Navigation & State Architecture
- **API & Query Hooks (`frontend/src/hooks/useIndiaTax.ts`):** Typed fetch wrappers + TanStack Query v5 hooks (`useGstr1Summary`, `useGstr2bRecon`, `useImportGstr2b`, `useUpdateImsAction`, `useGstr3bCompute`, `usePostTaxSetoff`, `useEinvoiceList`, `useEinvoicePayload`, `useRecordIrn`, `useTdsSections`, `useTdsPreview`, `useChallan281`, `useForm26q`) invalidating `['india-tax']` and `['accounting']` on mutations.
- **AppShell & `Alt+G` Wiring:** Add `GST & Tax` sidebar nav item (`FileSpreadsheet` or `Landmark` Lucide icon) and register `GST & Tax Hub`, `GSTR-1 Export`, `GSTR-2B & IMS Recon`, `GSTR-3B ITC Set-Off`, `E-Invoice INV-01`, and `TDS & Form 26Q` in `CommandPalette.tsx` (`Alt+G`) and `App.tsx`.
- **Shared Period Selector Header (`ComplianceHubPage.tsx`):** Clean month/year picker storing GSTN `MMYYYY` (default `"112026"` -> displays `Nov 2026`), Company GSTIN mono chip, and 5 accessible tabs (`role="tablist"`).

### 9.2 Five Focused Workbench Tabs
All tables MUST use TanStack Table v9 (`useTable` + static module-scope `tableFeatures({...})` + `<table.FlexRender />`), semantic `DESIGN_SYSTEM.md` tokens only, right-aligned tabular amounts, `--font-mono` for codes/IDs, and paired icon+text status pills.

1. **Tab 1 — `Gstr1Tab.tsx`:**
   - **Pre-Export Validation Banner:** Green `--status-success-bg` pill if 0 blocking errors, or `--status-danger-bg` expandable error list showing exact `invoice_number`, field, and fix guidance.
   - **KPI Strip (6 compact cards):** `B2B`, `B2CL (> ₹1L)`, `B2CS`, `CDNR`, `HSN (12A B2B / 12B B2C)`, `Doc Issue (Issued / Cancelled)`.
   - **Sub-view Table Switcher:** Preview tables for B2B, B2CL/B2CS, CDNR, Split HSN (`hsn_b2b` vs `hsn_b2c`), and Doc Issue.
   - **Primary CTA:** **"Download GSTR-1 v3.2.4 JSON"** (disabled with tooltip when blocking validation errors exist).

2. **Tab 2 — `Gstr2bImsTab.tsx`:**
   - **JSON Upload Dropzone:** Accepts `.json` up to 5 MB; shows upload progress + toast with matched/mismatched counts.
   - **4-Bucket KPI Strip:** `Exact Match` (`--status-success`), `Value Mismatch` (`--status-warning`), `Missing in Books` (`--status-danger`), `Missing in 2B` (`--status-danger`).
   - **Side-by-Side Reconciliation Table:** Displays Supplier GSTIN/Name, Invoice No/Date, Portal vs Book Taxable & Tax, Tax Variance, Recon Status badge, and an **inline IMS Action selector (`A` / `R` / `P` / `NAT`)** that calls `PATCH /ims-action` and displays API 422 statutory guard errors inline (e.g., RCM pending block or 1-period CDNR cap).
   - **Row Actions:** For `MISSING_IN_BOOKS`, a 1-click **"Draft Purchase"** button that navigates to `InvoiceBuilderPage` (`F9`) pre-populated with `draft_purchase_payload`.
   - **Toolbar CTA:** **"Export Mismatch CSV"**.

3. **Tab 3 — `Gstr3bSetoffTab.tsx`:**
   - **Summary Cards:** Table 3.1 (Outward Taxable, Zero-Rated, RCM Cash Liability), Table 4A (Eligible ITC from 2B), Table 4B (Sec 17(5) Blocked / Reversals), Table 4C (Net Eligible ITC).
   - **Rule 88A / Rule 86B Interactive Offset Matrix:** Clean hairline grid (`1px solid var(--border-subtle)`) displaying rows `Output IGST`, `Output CGST`, `Output SGST`, `Output Cess`, `RCM Cash Liability` against columns `Paid via Input IGST`, `Paid via Input CGST`, `Paid via Input SGST`, `Paid via Input Cess`, `Electronic Cash Payable`, plus a Rule 86B 99%-cap alert banner whenever monthly taxable turnover exceeds `₹50,00,000`.
   - **Primary CTA:** **"Post TAX_SETOFF Voucher"** (disabled with `Posted: SETOFF/...` badge if already posted for the selected period; triggers confirmation modal showing Dr/Cr voucher preview, posts atomically, and invalidates Trial Balance cache).

4. **Tab 4 — `EinvoiceTab.tsx`:**
   - **Eligible Invoices Table:** Invoice No, Date, Customer GSTIN, Supply Type, Grand Total, **30-Day Window Badge** (`OK` / `Warning` / `Expired`), and **IRN Status Badge** (`Generated` with truncated mono IRN + copy button, or `Pending`).
   - **"Preview INV-01 v1.1 JSON" Drawer:** Displays validation checklist, formatted JSON preview, and **"Download INV-01 JSON"** button.
   - **"Record IRN" Modal (`react-hook-form` + `zod` v4):** Validates 64-char hex IRN, Ack No, Ack Date, and Signed QR Code; locks invoice on save.

5. **Tab 5 — `TdsComplianceTab.tsx`:**
   - **Section Master Table:** Displays seeded `194C`, `194J(a)`, `194J(b)`, `194I(b)`, `194H`, `194Q` rates, thresholds, and Sec 206AA fallback rate.
   - **Monthly Challan ITNS 281 Summary:** Grouped by section with due date (7th of next month) and Pending vs Deposited totals.
   - **Quarterly Form 26Q Deductee Table:** Quarter selector (`Q1`–`Q4`), inline **"Record Challan"** popover (`challan_no`, `bsr_code`, `challan_date`), and high-visibility **`Sec 206AA (20%)`** warning badge (`--status-warning`) on missing-PAN rows.
   - **Toolbar Actions:** **"Export 26Q CSV"** + **"Print A4 Schedule"** (`window.print()` with `@media print` Light Mode styling).

### 9.3 Purchase Invoice (`F9`) TDS Integration (`frontend/src/features/vouchers/InvoiceBuilderPage.tsx`)
- When `invoiceType === 'PURCHASE'`:
  - Add an optional **TDS Section** dropdown (auto-preselected from vendor ledger's `default_tds_section_id` if configured).
  - Trigger debounced `useTdsPreview` (or `BigInt` `* 10000n` local preview fallback + authoritative server preview) showing: Applied Rate, Trigger Status (`Below Threshold` / `Single Txn` / `Cumulative Catch-Up` / `Sec 206AA 20% No-PAN`), TDS Deducted, and **Net Vendor Payable** (`Grand Total - TDS Amount`).
  - Include `tds_section_id` in the `POST /api/v1/invoices` payload.

---

## 10. Exhaustive Async Pytest Suite & Synthetic Fixtures

### 10.1 Synthetic Fixture (`backend/tests/fixtures/synthetic_gstr2b.json`)
Create a clean, deterministic synthetic GSTR-2B JSON fixture (`rtnprd: "112026"`) using valid Mod-36 synthetic GSTINs containing:
1. 1 B2B invoice matching a posted Purchase Invoice exactly (within `₹0.50` tolerance) -> **`EXACT_MATCH`**.
2. 1 B2B invoice with a `₹180.00` IGST mismatch against a posted Purchase Invoice -> **`VALUE_MISMATCH`**.
3. 1 B2B invoice present in portal JSON but absent in books (with supplier name starting with `=SUM(A1:A2) Test Traders` to test CSV formula sanitization!) -> **`MISSING_IN_BOOKS`**.
4. 1 B2B Reverse Charge invoice (`rev: "Y"`) -> tests **IMS RCM pending guard**.
5. 1 Inward Credit Note (`docdata.cdnr`) -> tests **IMS 1-period Credit Note pending cap**.
*(Also post 1 Purchase Invoice in test setup absent from `synthetic_gstr2b.json` -> **`MISSING_IN_2B`**.)*

### 10.2 Exact Pytest Test Cases & Numeric Assertions (`backend/tests/test_india_tax_suite.py`)

Use isolated async SQLite DB + `httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")` following existing `backend/tests/conftest.py`.

1. **`test_gstr1_v324_export_and_validation`:**
   - Seed/post in period `112026`:
     - 1 Registered B2B intra-state invoice (`₹50,000` taxable, CGST 9% `4,500`, SGST 9% `4,500`, HSN `85444290`).
     - 1 Unregistered Inter-State invoice (`₹1,20,000` taxable + IGST 18% `21,600` = `₹1,41,600 > ₹1,00,000`) -> MUST land in **`b2cl`** and **`hsn.hsn_b2c`**.
     - 1 Unregistered Intra-State invoice (`₹10,000` taxable, CGST `900`, SGST `900`, SAC `998314`, `uqc = "NA"`) -> MUST land in **`b2cs`** and **`hsn.hsn_b2c`** with `uqc == "NA"`.
     - 1 Registered Sales Credit Note (`₹5,000` taxable) -> MUST land in **`cdnr`** (`ntty == "C"`) and net down **`hsn.hsn_b2b`**.
     - 1 Export LUT invoice (`supply_type = "EXPORT_LUT"`) -> MUST land in **`exp`** (`exp_typ == "WOPAY"`).
     - 1 Soft-cancelled Sales Invoice (`status = "CANCELLED"`) -> MUST NOT appear in `b2b`/`b2cl`/`b2cs`/`hsn`, and MUST increment `doc_issue.doc_det[0].docs[0].cancel >= 1` with `net_issue == totnum - cancel`.
   - Assert exported JSON has `version == "GST3.2.4"`, `hsn_b2b` and `hsn_b2c` are strictly separated, SAC line has `uqc == "NA"`, and invalid GSTIN triggers blocking pre-export validation error (`HTTP 422` when `strict=true`).

2. **`test_gstr2b_import_3way_recon_and_csv_sanitization`:**
   - Upload `synthetic_gstr2b.json` twice -> assert second upload is idempotent (0 duplicate rows).
   - Assert payload `> 5 MB` returns **`HTTP 413`**.
   - Assert reconciliation classifies all 4 buckets accurately: `exact_match >= 1`, `value_mismatch >= 1` (exact `variance_amount == "180.0000"`), `missing_in_books >= 1` (includes `draft_purchase_payload`), `missing_in_2b >= 1`.
   - Call `/export-mismatch-csv` -> assert `=SUM(A1:A2) Test Traders` is prefixed/escaped by `sanitize_csv_cell` (e.g., `"'=SUM(A1:A2) Test Traders"`).

3. **`test_ims_statutory_guards`:**
   - `PATCH /ims-action` with `{"ims_action": "P"}` on RCM record (`is_reverse_charge=True`) -> assert **`HTTP 422`** (`IMS_RCM_PENDING_FORBIDDEN`).
   - `PATCH /ims-action` with `{"ims_action": "P"}` on inward `CDNR` record first time -> assert **`HTTP 200`**, `ims_pending_periods == 1`, `recon_status == "PENDING_IMS"`.
   - Switch to `"NAT"` or attempt `"P"` again when `ims_pending_periods >= 1` -> assert **`HTTP 422`** (`IMS_CDNR_PENDING_CAP_EXCEEDED`).
   - Switch a matched record to `"R"` -> assert `recon_status == "REJECTED_IMS"` and verify its ITC is immediately excluded from `GET /gstr3b/112026/compute` Table 4A.

4. **`test_rule_88a_optimal_setoff_and_rule_86b_cap`:**
   - **Subtest A — Rule 88A Exact Proof:**
     - Call `solve_itc_setoff` with:
       - `output_normal = TaxHeads(igst=4000, cgst=8000, sgst=8000, cess=0)`
       - `output_rcm = TaxHeads(igst=0, cgst=0, sgst=0, cess=0)`
       - `available_itc = TaxHeads(igst=10000, cgst=5000, sgst=5000, cess=0)`
       - `monthly_taxable_turnover = Decimal("100000.0000")`
     - Assert:
       - `igst_to_igst == Decimal("4000.0000")`
       - `igst_to_cgst + igst_to_sgst == Decimal("6000.0000")` (specifically `3000.0000` each) -> `closing_itc.igst == Decimal("0.0000")` (Input IGST completely exhausted BEFORE CGST/SGST touched!)
       - `cgst_to_cgst == Decimal("5000.0000")`, `cgst_to_sgst == Decimal("0.0000")`
       - `sgst_to_sgst == Decimal("5000.0000")`, `sgst_to_cgst == Decimal("0.0000")`
       - `total_cash_payable.total == Decimal("0.0000")`
   - **Subtest B — Anti-Stranding & Zero Cross-Utilization Proof:**
     - `output_normal = (igst=0, cgst=10000, sgst=10000)`, `available_itc = (igst=6000, cgst=10000, sgst=4000)`
     - Assert solver allocates all `6000` Input IGST to `Output SGST` (`igst_to_sgst == 6000`, `igst_to_cgst == 0`), resulting in `total_cash_payable.total == Decimal("0.0000")`.
     - Also assert with `output_normal = (igst=0, cgst=5000, sgst=0)`, `available_itc = (igst=0, cgst=0, sgst=5000)` -> `sgst_to_cgst == Decimal("0.0000")`, `cash_normal.cgst == Decimal("5000.0000")`.
   - **Subtest C — Rule 86B 99% Cap + RCM 100% Cash Proof:**
     - `monthly_taxable_turnover = Decimal("6000000.0000")` (`> ₹50,00,000`), `output_normal = (igst=100000, cgst=0, sgst=0)`, `output_rcm = (igst=2000, cgst=0, sgst=0)`, `available_itc = (igst=200000, cgst=0, sgst=0)`.
     - Assert `rule_86b_triggered is True`, `max_itc_cap == Decimal("99000.0000")`, `total_itc_used == Decimal("99000.0000")`, `cash_normal.igst == Decimal("1000.0000")` (1% mandatory cash), `cash_rcm.igst == Decimal("2000.0000")` (100% RCM cash), `total_cash_payable.igst == Decimal("3000.0000")`.

5. **`test_gstr3b_post_setoff_atomic_and_idempotent`:**
   - Call `POST /api/v1/tax/india/gstr3b/112026/post-setoff` -> assert `HTTP 201`, `voucher_type == "TAX_SETOFF"`.
   - Fetch `GET /api/v1/reports/trial-balance` -> assert `difference == "0.0000"`.
   - Call `POST /api/v1/tax/india/gstr3b/112026/post-setoff` a second time -> assert **`HTTP 409 Conflict`**.

6. **`test_einvoice_inv01_v11_and_irn_lock`:**
   - Call `GET /api/v1/tax/india/einvoice/{b2b_invoice_id}/payload` -> assert `payload["Version"] == "1.1"`, `payload["TranDtls"]["SupTyp"] == "B2B"`, `is_valid is True`, and `abs(sum_val_dtls - TotInvVal) <= 0.01`.
   - Call `POST /api/v1/tax/india/einvoice/{b2b_invoice_id}/record-irn` with synthetic 64-char hex IRN -> assert `HTTP 200`.
   - Attempt to edit that invoice via `PUT`/`PATCH /api/v1/invoices/{b2b_invoice_id}` -> assert **`HTTP 422`** (`IRN_LOCKED_INVOICE`).

7. **`test_tds_194c_cumulative_194q_excess_and_206aa_no_pan`:**
   - **Subtest A — Section `194C` Single-Txn & Cumulative Aggregate Catch-Up:**
     - Create a Company vendor with valid synthetic PAN (`"AAACT1234A"`).
     - Test cumulative catch-up across 4 sub-single-threshold bills under seeded `194C` (`single=30,000`, `annual=1,00,000`, rate `2%`): `₹28,000` + `₹28,000` + `₹28,000` + `₹26,000` = `₹1,10,000`:
       - Bills 1–3: each `<= 30,000` and cumulative `<= 1,00,000` -> `tds_amount == "0.0000"`.
       - Bill 4 (`₹26,000`): crosses `₹1,10,000 > ₹1,00,000` -> deducts `2%` on **entire cumulative untaxed `₹1,10,000.0000`** = **`₹2,200.0000`**!
     - Also test a custom-threshold contractor section (`single=0`, `annual=1,00,000`, rate `2%`, `CUMULATIVE_FULL`) with 3 bills of `₹40,000` + `₹40,000` + `₹30,000` = `₹1,10,000`: Bills 1–2 deduct `0.0000`, Bill 3 deducts `2%` on full `₹1,10,000.0000` = **`₹2,200.0000`**.
     - *(Clarification note for agent: Keeping seeded `194C` `single_txn_threshold = 30,000` enforces statutory single-bill TDS on any single bill `> ₹30,000`, while testing BOTH subtests proves both the statutory `₹30k` single trigger and the `₹1,10,000` cumulative catch-up math without breaking either rule!)*
   - **Subtest B — Section `194Q` Excess-Over-₹50L Trigger:**
     - Post Purchase Bills to a PAN-verified vendor under `194Q` (`0.1%`, `annual=50,00,000`, `EXCESS_ONLY`):
       - Bill 1 (`₹30,00,000`): `tds_amount == "0.0000"`.
       - Bill 2 (`₹25,00,000`, cumulative `₹55,00,000`): deducts `0.1%` strictly on excess `₹5,00,000` -> **`₹500.0000`**.
       - Bill 3 (`₹10,00,000`, cumulative `₹65,00,000`): deducts `0.1%` on incremental excess `₹10,00,000` -> **`₹1,000.0000`**.
   - **Subtest C — Section 206AA No-PAN 20% Fallback & Cancellation Consistency:**
     - Post a `₹40,000` Purchase Invoice (`194C`) to a vendor with `party_pan = None` -> assert `tds_rate_applied == "20.0000"`, `tds_amount == "8000.0000"`, `pan_available is False`.
     - Verify `GET /api/v1/reports/trial-balance` has **`difference == "0.0000"`** after all TDS-deducted purchases.
     - Cancel the no-PAN Purchase Invoice -> assert its `TdsDeduction.is_cancelled is True`, Challan ITNS 281 and Form 26Q exclude the cancelled deduction, and Trial Balance remains `difference == "0.0000"`.

---

## 11. Exact CLI Verification Commands & Browser Smoke-Test Steps

### 11.1 Backend Migration, Seed & Full Regression Suite
```bash
cd ~/projects/ledgerprime/backend
source .venv/bin/activate
alembic upgrade head
python -m app.seed.dummy_company
pytest tests/ -v
deactivate
```
**Exit Criteria:** 100% PASS across all Milestone 2, 3, 4, and 5 pytest suites; zero `MissingGreenlet` or SQLite constraint errors.

### 11.2 Frontend Lint & Production Build
```bash
cd ~/projects/ledgerprime/frontend
npm run lint
npm run build
```
**Exit Criteria:** Exit code `0`, zero TypeScript errors, zero raw hex colors introduced.

### 11.3 Live Full-Stack Smoke Test (Brave Browser on Linux Mint)
Start Backend (`uvicorn app.main:app --reload` in `backend/`) and Frontend (`npm run dev` in `frontend/`), then open `http://localhost:5173`:
1. Press `Alt+G`, type `GST`, and navigate to **GST & Tax Hub**; select period `112026` (`Nov 2026`).
2. **GSTR-1 Tab:** Confirm Pre-Export Validation banner loads cleanly, verify `B2B`, `B2CL`, `B2CS`, `HSN B2B/B2C`, and `Doc Issue` cards, and click **"Download GSTR-1 v3.2.4 JSON"** to verify valid JSON download.
3. **GSTR-2B & IMS Tab:** Upload `backend/tests/fixtures/synthetic_gstr2b.json`, verify all 4 recon buckets populate, attempt setting `P` (Pending) on the RCM row (confirm 422 statutory error toast appears), set `P` on the CDNR row once, and click **"Export Mismatch CSV"**.
4. **GSTR-3B Tab:** Inspect the **Rule 88A Offset Matrix**, confirm Input IGST exhausts before Input CGST/SGST and zero CGST $\leftrightarrow$ SGST cross-utilization occurs, click **"Post TAX_SETOFF Voucher"**, then jump to **Trial Balance** (`Alt+G`) and confirm `Difference = ₹0.00`.
5. **E-Invoice Tab:** Open **"Preview INV-01 v1.1 JSON"** on a B2B Sales Invoice, click **"Record IRN"** with a synthetic 64-char hex string, and verify editing that invoice is now blocked.
6. **TDS & Form 26Q Tab + `F9` Purchase Builder:** Press `F9` (`Alt+9`), select a vendor + TDS section `194C`, verify live TDS preview and Net Vendor Payable update, post the Purchase Invoice, then inspect **TDS & Form 26Q** for updated Challan ITNS 281 totals and click **"Export 26Q CSV"** + **"Print A4 Schedule"**.

---

## 12. Plain-English Beginner Architecture Summary (Copy into `TASK_STATE.md` upon Completion)

Milestone 5 turns LedgerPrime's day-to-day invoices and double-entry vouchers into filing-ready Indian statutory tax outputs without adding a single heavy library:

- **One Source of Truth, Five Statutory Views (`backend/app/modules/tax_india/`):** Instead of maintaining separate tax spreadsheets, every GST return (`GSTR-1`, `GSTR-2B`, `GSTR-3B`), NIC E-Invoice (`INV-01 v1.1`), and TDS schedule (`ITNS 281` / `Form 26Q`) reads directly from your posted `Invoice`, `InvoiceLine`, and `Voucher` tables. Internal ledgers stay exact to 4 decimal places (`MoneyNumeric18_4`), while 2-decimal rounding happens strictly when exporting JSON files for government portals.
- **GSTR-1 & Table 12/13 Precision (`gstr1_service.py`):** Every outward sale is routed into `b2b`, `b2cl` (`> ₹1,00,000` inter-state unregistered), `b2cs`, `cdnr`, or `exp`, while HSN summaries strictly split into `hsn_b2b` (Table 12A) and `hsn_b2c` (Table 12B) with `uqc = "NA"` for SAC services. Even soft-cancelled invoices are tracked accurately in `doc_issue` (Table 13) without polluting revenue totals.
- **GSTR-2B & IMS Safety Gates (`gstr2b_service.py`):** Uploading the portal's GSTR-2B JSON reconciles supplier invoices against your Purchase Register into 4 clear action buckets (`Exact Match`, `Value Mismatch`, `Missing in Books`, `Missing in 2B`) and enforces India's IMS statutory guards (RCM invoices cannot be marked Pending, and inward Credit Notes cap Pending at 1 period).
- **Rule 88A / Rule 86B Tax Optimizer (`gstr3b_service.py`):** Before you pay tax in cash, the pure-`Decimal` solver exhausts Input IGST first (against Output IGST, then optimally across CGST/SGST to prevent stranded credit), strictly forbids cross-using CGST against SGST, keeps RCM liability 100% in cash, enforces the Rule 86B 99% ITC cap when monthly taxable turnover exceeds ₹50 Lakh, and posts a single balanced `TAX_SETOFF` voucher.
- **IRN Lock & Cumulative TDS (`einvoice_service.py` + `tds_service.py`):** Recording an E-Invoice IRN freezes the invoice against accidental edits (requiring a Credit/Debit Note for corrections), while selecting a TDS section on a Purchase Invoice automatically tracks FY cumulative vendor spend (`194C` catch-up vs `194Q` excess-over-₹50L), applies the `20%` Section 206AA fallback when a vendor PAN is missing, and keeps your Trial Balance locked at `0.0000` difference.