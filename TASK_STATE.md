# Task State (Session Handoff Bridge)

- **Last Updated:** 2026-11-29 01:38 IST
- **Active Milestone:** Milestone 4 — Indian Bank CSV Parser, Split-Screen Reconciliation Workbench & Formal BRS
- **Status:** Milestone 4 Visual QA Loop #2 Polish Built - Ready for Screenshot Re-Capture
- **Next Step:** Run full-stack smoke-test (`uvicorn` + `vite dev`) and re-capture Visual QA Loop #2 screenshots (`m4-recon-desktop-light-1440.png`, `m4-recon-desktop-dark-split-1440.png`, `m4-brs-desktop-light-1440.png`, `m4-recon-mobile-light-390.png`) into gitignored `qa-screenshots/`.
- **Last Account / Tool Used:** Local Linux Mint Workspace
- **Git / Sync Status:** Uncommitted Milestone 2 Round-2 audit + Milestone 3 + Milestone 4 + Visual QA #2 Polish Pass changes in working tree on `main` (building on commit `c076122`, ahead 1 of `origin/main`, not pushed); `*.db`, `*.db-journal`, `*.db-wal`, and `*.db-shm` ignored in [.gitignore](file:///home/acacia/projects/ledgerprime/.gitignore)

---

## Milestone 4 Verification Summary

- **Alembic Migration:**
  - Schema migration: [4547681e7674_milestone_4_banking_and_reconciliation.py](file:///home/acacia/projects/ledgerprime/backend/alembic/versions/4547681e7674_milestone_4_banking_and_reconciliation.py) (`bank_accounts`, `bank_statement_lines`, `reconciliation_matches` with `MoneyNumeric18_4()`, explicit constraint names, and `render_as_batch=True`).
  - Verified full round-trip `alembic downgrade -1 && alembic upgrade head` (`4547681e7674 (head)`).
- **Idempotent Synthetic Seed (`python -m app.seed.dummy_company`):**
  - Run 1 after migration seeded `bank_accounts=1` (`HDFC Bank · XXXXXX4821` linked to ledger `1010` `HDFC Bank Current A/c`).
  - Run 2 reported `groups_created=0, ledgers_created=0, vouchers_created=0, bank_accounts=0, m3_ledgers=0, slabs=0, hsn_sac=0, units=0, godowns=0, items=0, invoices=0`.
- **Full Backend Pytest Suite (`cd backend && source .venv/bin/activate && pytest tests/ -v`, unchanged backend since last full run):**
  - **`48 passed in 120.41s (0:02:00)`** (19 Milestone 2 regression tests + 21 Milestone 3 & Audit Round-1/2 tests + 8 Milestone 4 banking & reconciliation tests in [test_banking_reconciliation.py](file:///home/acacia/projects/ledgerprime/backend/tests/test_banking_reconciliation.py), 0 failures, 0 warnings).
- **Post-Polish Frontend Verification (`cd frontend && npx tsc --noEmit && npm run lint && npm run build`):**
  - `npx tsc --noEmit` -> exit code `0` (0 errors).
  - `npm run lint` (`eslint .`) -> exit code `0` (0 errors, 0 warnings).
  - `npm run build` (`tsc -b && vite build`) -> exit code `0`, **`2458 modules transformed`**, built in `9.19s` (`dist/index.html 1.43 kB`, `dist/assets/index-3DzuhuEb.css 46.62 kB`, `dist/assets/vendor-icons-o9Vj8iyV.js 22.23 kB`, `dist/assets/vendor-zod-BN_tIRek.js 90.77 kB`, `dist/assets/index-DpHGicd4.js 304.31 kB`, `dist/assets/vendor-ybnFLLDo.js 354.00 kB`).
- **Frontend Design & Stack Hygiene Audits:**
  - `grep -rnE "#[0-9a-fA-F]{3,8}" src --include="*.tsx"` -> zero matches (`PASS: Zero raw hex values in TSX`).
  - `grep -rnE "useReactTable|getCoreRowModel|forwardRef|defaultProps" src` -> zero matches (`PASS: Strict React 19.3 + TanStack Table v9`).

## Milestone 4 Completed Files

### Backend
- [banking.py](file:///home/acacia/projects/ledgerprime/backend/app/models/banking.py) — `BankAccount`, `BankStatementLine`, `ReconciliationMatch` ORM models, StrEnums (`CsvPreset`, `PaymentMode`, `StatementLineStatus`, `StatementSourceType`, `MatchMethod`), canonical `compute_statement_row_hash`, and synchronous `before_flush` allocation/status sync safety listener.
- [models/__init__.py](file:///home/acacia/projects/ledgerprime/backend/app/models/__init__.py) — Exports Milestone 4 banking models and enums alongside M1–M3 models.
- [4547681e7674_milestone_4_banking_and_reconciliation.py](file:///home/acacia/projects/ledgerprime/backend/alembic/versions/4547681e7674_milestone_4_banking_and_reconciliation.py) — Batch-safe Alembic migration creating `bank_accounts`, `bank_statement_lines`, and `reconciliation_matches`.
- [ledger/service.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/ledger/service.py) — Adds `commit: bool = True` to `create_voucher` and `_flush_post_commit` so `quick_add_and_reconcile` runs inside one atomic transaction.
- [banking/__init__.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/banking/__init__.py) — Banking module init.
- [banking/exceptions.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/banking/exceptions.py) — Subclasses `AccountingError` for `PayloadTooLargeError` (413), `CsvParseError` (400), `PolarityMismatchError` (422), `BankingOverAllocationError` (422), and `InvalidReconciliationError` (422).
- [banking/parser.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/banking/parser.py) — Zero-dependency streaming `IndianBankCsvParser` (`StatementParser` protocol, 5 MB guard, UTF-8-SIG/CP1252 fallback, HDFC/SBI/ICICI/Axis alias header detection, Indian lakh-comma & date parsing, UPI/IMPS/NEFT/RTGS/Cheque regex extraction, reverse-chronological normalization, `occurrence_seq` tracking, and `sanitize_csv_cell`).
- [banking/schemas.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/banking/schemas.py) — Pydantic v2.14 request/response contracts with `MoneyStr` / `MoneyInput` exact decimal validation and masked-account privacy checks.
- [banking/service.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/banking/service.py) — Account CRUD, idempotent CSV import, deterministic match scoring (`+60` amount, `+25` ±3d date, `+15` ref substring), strict unambiguous 1-to-1 auto-reconciliation, 1:1 / 1:N / N:1 allocation with mirror polarity & dual over-allocation guards, unmatch, ignore/restore, atomic quick-add voucher + match, formal point-in-time BRS, and formula-safe BRS CSV export.
- [banking/router.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/banking/router.py) — `/api/v1/banking/...` FastAPI routes with 64 KB chunked 5 MB streaming upload guard.
- [main.py](file:///home/acacia/projects/ledgerprime/backend/app/main.py) — Mounts `banking_router`.
- [dummy_company.py](file:///home/acacia/projects/ledgerprime/backend/app/seed/dummy_company.py) — Idempotently seeds `HDFC Bank · XXXXXX4821` (`HDFC0001234`) linked to ledger `1010` (`HDFC Bank Current A/c`).
- [synthetic_hdfc_statement.csv](file:///home/acacia/projects/ledgerprime/backend/tests/fixtures/synthetic_hdfc_statement.csv) — Synthetic 11-row HDFC CSV fixture covering preamble, Indian commas, UTR/UPI/IMPS/Cheque refs, split deposit, unmatched charge, identical intra-day ₹118.00 fees, and summary footer.
- [test_banking_reconciliation.py](file:///home/acacia/projects/ledgerprime/backend/tests/test_banking_reconciliation.py) — 8 async pytest suites covering CSV parsing/size guard, idempotent re-uploads, mirror polarity, auto-reconcile tie safety, 1:N/N:1 splits & over-allocation guards, atomic quick-add, unmatch state transitions, and formal BRS + CSV sanitization.

### Frontend
- [Button.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/components/ui/Button.tsx), [Kbd.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/components/ui/Kbd.tsx), [Input.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/components/ui/Input.tsx) — Semantic disabled `primary` state (`bg-muted` / `text-disabled-text` / `border-border-input`), clean `on-accent` / disabled shortcut badge contrast, and `font-medium` tabular mono numeric inputs (`tabular-mono font-medium`).
- [bankingApi.ts](file:///home/acacia/projects/ledgerprime/frontend/src/lib/bankingApi.ts) — Typed fetch wrappers for all 12 `/api/v1/banking/...` routes + `sanitizeCsvCell`.
- [useBanking.ts](file:///home/acacia/projects/ledgerprime/frontend/src/hooks/useBanking.ts) — TanStack Query v5 hooks invalidating banking and accounting query keys on quick-add.
- [CsvUploadModal.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/features/banking/CsvUploadModal.tsx) — Drag-and-drop CSV upload modal with 5 MB client guard, preset selector, auto-reconcile toggle, and import summary card.
- [ReconContextInspector.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/features/banking/ReconContextInspector.tsx) — Context inspector with Applied Allocations + Unmatch, locked-layout selected header (`Money In`/`Money Out` badge, plain uppercase payment mode, hover-darkened copy button, `Ignore`), crisp elevated `Suggested | Split | Quick-Add` segmented track, Split Allocation (`react-hook-form` + Zod v4 + BigInt `* 10000n`, `font-medium` mono inputs), and Quick-Add Voucher with single-plus collapsible Bank Charge / Fee line and live `Dr == Cr` proof.
- [BrsReportView.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/features/banking/BrsReportView.tsx) — Printable A4 Bank Reconciliation Statement (`@media print` Light Mode) with `--control-h` date control, `"Collapse schedules"` / `"Expand all"` toggle, accessible `<button aria-expanded>` schedule controls, decimal-aligned tabular amounts (`Dr`/`Cr`/`)` spacer slot), double-underlined reconciliation variance, and sanitized CSV download.
- [BankingReconWorkbench.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/features/banking/BankingReconWorkbench.tsx) — 58/42 desktop split (`min-[1360px]:grid-cols-[minmax(640px,1fr)_440px]`), restrained `<StatusIndicator>` KPI summary strip, single bordered status pill per row (`px-2 py-0.5`, plain uppercase `payment_mode`), `320px` Narration floor + `96px` Status cap + `112px` `.num-cell pr-4 font-medium` Withdrawal/Deposit columns, hover/active-only sort cues with `py-3` (`12px`) cell padding & `mt-1` (`4px`) ref gap, and `overflow-x-auto snap-x snap-mandatory` mobile filter rail (`h-11` / `px-4`) with `24px` trailing fade gradient.
- [AppShell.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/components/layout/AppShell.tsx), [CommandPalette.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/components/ui/CommandPalette.tsx), [App.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/App.tsx) — Promotes `Banking & BRS` to core navigation, registers `Alt+G` Go-To banking/upload/BRS commands, and wires `/banking`, `/banking/brs`, `Esc`, and `Ctrl+Enter`.

## Plain-English Beginner Architecture Summary (Milestone 4)

- **Streaming Indian Bank CSV Parser ([parser.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/banking/parser.py)):** Bank CSV exports include letterhead preambles, asterisk dividers, lakh commas (`1,25,000.50`), different date layouts, and summary footers. Instead of installing heavy libraries like `pandas`, our Python parser streams uploads up to 5 MB line by line, locates the real header columns across HDFC/SBI/ICICI/Axis layouts, parses every rupee figure directly into an exact 4-decimal `Decimal`, extracts UPI/IMPS/NEFT/RTGS/Cheque reference numbers with precompiled regexes, and computes a deterministic SHA-256 `row_hash` (with an `occurrence_seq` counter) so re-uploading overlapping statements skips duplicates while keeping legitimate same-day duplicate bank charges.
- **Mirror Polarity & Split-Screen Matching ([banking.py](file:///home/acacia/projects/ledgerprime/backend/app/models/banking.py), [service.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/banking/service.py), [BankingReconWorkbench.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/features/banking/BankingReconWorkbench.tsx), [ReconContextInspector.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/features/banking/ReconContextInspector.tsx), [Button.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/components/ui/Button.tsx), [Kbd.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/components/ui/Kbd.tsx)):** Bank statements and company books sit on opposite sides of a mirror: money entering the bank (`Deposit`) must match a `Debit` in your bank ledger, and money leaving (`Withdrawal`) must match a `Credit`. Our scoring engine awards up to 100 points (`+60` exact amount, `+25` date within ±3 days, `+15` UTR/Cheque ref match), auto-reconciles only unambiguous 1-to-1 100% hits, and stores manual or 1:N / N:1 splits in `reconciliation_matches` guarded by both service checks and a synchronous SQLAlchemy `before_flush` listener so neither bank lines nor book lines can ever be over-allocated. On the UI side, the Visual QA #2 polish pass tightened the sticky hierarchy (`top-14` single-row BRS KPI bar above `top-[136px]` inspector), removed clutter dividers, added crisp Light/Dark contrast for segmented tabs and disabled primary buttons, and enforced `44px` mobile tap targets without horizontal overflow.
- **Atomic Quick-Add & Formal Printable BRS ([ledger/service.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/ledger/service.py), [BrsReportView.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/features/banking/BrsReportView.tsx)):** When a bank line has no voucher yet (like a ₹590 bank charge or net-of-fee razorpay deposit), Quick-Add validates Dr == Cr using BigInt math on the frontend and calls `create_voucher(..., commit=False)` plus match insertion in a single database transaction so Trial Balance stays balanced at `0.0000` difference. Switching to the **BRS Report** view reconciles the book ledger balance against uncleared payments, uncleared deposits, direct bank credits, and direct bank debits as of any date, with vertical decimal-point alignment across `Dr`/`Cr`/parenthesized rows, accessible schedule expand/collapse buttons, formula-safe CSV export (`sanitize_csv_cell`), and Light-Mode `@media print` A4 output.

---

## Previous Milestone Reference (Milestone 3)

- **Previous Status:** Milestone 3 Verified Complete (2026-11-28 23:54 IST)

### Milestone 3 Verification Summary

- **Alembic Migrations:**
  - Base M3 schema: [b0d200d12f4c_milestone_3_gst_invoicing_and_inventory.py](file:///home/acacia/projects/ledgerprime/backend/alembic/versions/b0d200d12f4c_milestone_3_gst_invoicing_and_inventory.py)
  - Audit hardening schema & Python-only `running_value` backfill: [53829b8bceb7_milestone_3_audit_running_value_and_itc.py](file:///home/acacia/projects/ledgerprime/backend/alembic/versions/53829b8bceb7_milestone_3_audit_running_value_and_itc.py)
  - Verified full round-trip `alembic upgrade head && alembic downgrade -1 && alembic upgrade head` (`53829b8bceb7 (head)`).
- **Idempotent Synthetic Seed (`python -m app.seed.dummy_company`):** Run 1 created `m3_ledgers=4` (the 4 head-wise `Output ... (RCM Cash)` ledgers alongside existing seeded data); Run 2 reported `groups_created=0, ledgers_created=0, vouchers_created=0, m3_ledgers=0, slabs=0, hsn_sac=0, units=0, godowns=0, items=0, invoices=0`.
- **Full Backend Pytest Suite (`cd backend && source .venv/bin/activate && pytest tests/ -v`):** **`40 passed in 93.41s (0:01:33)`** (19 Milestone 2 regression tests + 13 Milestone 3 core tests in [test_gst_and_inventory.py](file:///home/acacia/projects/ledgerprime/backend/tests/test_gst_and_inventory.py) + 8 comprehensive Round-1 & Round-2 audit & fuzz tests in [test_m3_audit_edge_cases.py](file:///home/acacia/projects/ledgerprime/backend/tests/test_m3_audit_edge_cases.py), 0 failures, 0 warnings).
- **Frontend TypeScript Check:** `cd frontend && npx tsc --noEmit` -> exit code `0` (0 errors).
- **Frontend ESLint Check:** Note that `npm run lint` (`eslint .`) on Node `v18.19.1` hits an ESLint `10.15.0` default `stylish` formatter crash (`util.styleText is not a function`), whereas `cd frontend && npx eslint . -f json --max-warnings 0` exited cleanly with code `0` (`0` errors, `0` warnings across all files).
- **Frontend Vite Production Build (`cd frontend && npm run build`):** `tsc -b && vite build` exited with code `0`, `2452 modules transformed`, built in `9.08s` (`dist/index.html 1.43 kB`, `dist/assets/index-PXiyPbwx.css 43.12 kB`, `dist/assets/vendor-icons-CrG6GFpk.js 19.32 kB`, `dist/assets/vendor-zod-KpnfYWIG.js 85.59 kB`, `dist/assets/index-DNIQEzHO.js 232.62 kB`, `dist/assets/vendor-ybnFLLDo.js 354.00 kB`).
- **Frontend Design & Stack Hygiene Audits:** Zero matches for `forwardRef`, v8 `useReactTable`, or raw hex colors (`#[0-9a-fA-F]{3,8}`) across Milestone 3 frontend files.

## Milestone 3 Completed Files

### Backend
- [money.py](file:///home/acacia/projects/ledgerprime/backend/app/core/money.py) — Strict SQLite REAL rejection on `MoneyNumeric18_4` result values + PG `NUMERIC(18,4)` bounds enforced on both dialects.
- [indian_words.py](file:///home/acacia/projects/ledgerprime/backend/app/core/indian_words.py) — Exact `Decimal`-based INR Lakh/Crore Indian numbering words converter (`amount_to_indian_words`).
- [gst.py](file:///home/acacia/projects/ledgerprime/backend/app/models/gst.py) — `HsnSacType`, `GstTaxSlab`, and `HsnSacCode` ORM models with `MoneyNumeric18_4` precision constraints.
- [inventory.py](file:///home/acacia/projects/ledgerprime/backend/app/models/inventory.py) — `UnitOfMeasure`, `Godown`, `InventoryItem`, `InventoryLot`, `StockMovement` (including `running_value`), and `FifoLotAllocation` ORM models.
- [invoicing.py](file:///home/acacia/projects/ledgerprime/backend/app/models/invoicing.py) — `Invoice` and `InvoiceLine` (including Sec 17(5) `is_itc_eligible`) ORM models.
- [__init__.py](file:///home/acacia/projects/ledgerprime/backend/app/models/__init__.py) — Registers and exports all Milestone 3 ORM models and enums alongside M1/M2 models.
- [tax_india/__init__.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/tax_india/__init__.py) — Exports `tax_india_router`.
- [gst_calculator.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/tax_india/gst_calculator.py) — Stateless paise-rounded GST engine (Mod-36 GSTIN validator, strict slab/supply-context validation D4, ambiguous-discount rejection, LUT/SEZ zero-rating, RCM flags, HSN grouping).
- [tax_india/schemas.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/tax_india/schemas.py) — Pydantic v2 DTOs for GSTIN validation, strict equal-split tax slabs (`cgst == sgst`), and HSN/SAC endpoints.
- [tax_india/service.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/tax_india/service.py) — CRUD and validation helpers for `/api/v1/tax/india/*`.
- [tax_india/router.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/tax_india/router.py) — FastAPI routes under `/api/v1/tax/india`.
- [inventory/__init__.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/inventory/__init__.py) — Exports `inventory_router`.
- [inventory/exceptions.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/inventory/exceptions.py) — Domain errors (`InsufficientStockError` HTTP 422, `LotAlreadyConsumedError` HTTP 409).
- [inventory/schemas.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/inventory/schemas.py) — Pydantic v2 DTOs for UOMs, Godowns, Items, Lots, Stock Movements (`running_value`), and Stock Summary reports.
- [inventory/service.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/inventory/service.py) — Perpetual FIFO telescoping & Weighted Average (`running_value`, exact drain-to-zero, `exact_total_cost` return-cost override, and `prev_value` clamp) engine, valuation/ledger immutability lock once movements exist (`populate_existing` reload), FIFO Debit Note `restrict_to_source_invoice` lot isolation, chronological reversal `409` guards (`with_for_update` + effective reversal date), `MAX(id) GROUP BY` Stock Summary/Godown Stock queries, and SQLite busy/lock -> `409 ConcurrencyConflictError` wrappers.
- [inventory/router.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/inventory/router.py) — FastAPI routes under `/api/v1/inventory`.
- [invoicing/__init__.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/invoicing/__init__.py) — Exports `invoicing_router`.
- [invoicing/schemas.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/invoicing/schemas.py) — Pydantic v2 invoice create/detail/list/cancel schemas including `is_itc_eligible` and ambiguous-discount rejection.
- [invoicing/service.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/invoicing/service.py) — Hardened two-phase `DRAFT -> POSTED` voucher & COGS engine (D1 outward RCM zero output tax & `exact_total_cost` CN return cost + strict tail-prefix telescoping, D2 explicit Dr==Cr gate, D3 supplier-origin inward PoS & mandatory CN/DN mirroring, D8/R2-D4 statutory CN/DN date/value/qty caps, inward `EXPORT_*` rejection, omitted DN godown inheritance, FIFO DN lot isolation & dynamic system ledger code allocation, D9 `populate_existing` + `invoice.voucher` sync, D10 GOODS ledger lock, D11 dependent CN/DN cancel guard, D12 Rule 46(b) 16-char guard, `PINV` sequence isolation (`INVOICE_PURCHASE`), head-wise `Output ... (RCM Cash)` ledgers, and G1 Sec 17(5) blocked ITC capitalization).
- [invoicing/router.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/invoicing/router.py) — FastAPI routes under `/api/v1/invoices`.
- [main.py](file:///home/acacia/projects/ledgerprime/backend/app/main.py) — Mounts `tax_india_router`, `inventory_router`, and `invoicing_router`.
- [dummy_company.py](file:///home/acacia/projects/ledgerprime/backend/app/seed/dummy_company.py) — Extends synthetic company seed (`09AAACT0000A1ZD`, gated via `include_milestone3`) with M3 system/party/RCM-cash ledgers, GST slabs, HSN/SAC codes, UOMs, godowns, items, and sample posted GST invoices.
- [b0d200d12f4c_milestone_3_gst_invoicing_and_inventory.py](file:///home/acacia/projects/ledgerprime/backend/alembic/versions/b0d200d12f4c_milestone_3_gst_invoicing_and_inventory.py) & [53829b8bceb7_milestone_3_audit_running_value_and_itc.py](file:///home/acacia/projects/ledgerprime/backend/alembic/versions/53829b8bceb7_milestone_3_audit_running_value_and_itc.py) — Alembic schema migrations & Python `running_value` backfill.
- [test_gst_and_inventory.py](file:///home/acacia/projects/ledgerprime/backend/tests/test_gst_and_inventory.py) & [test_m3_audit_edge_cases.py](file:///home/acacia/projects/ledgerprime/backend/tests/test_m3_audit_edge_cases.py) — Full Milestone 3 and independent Round-1/Round-2 audit regression test suites (21 M3 + audit tests + 19 M2 tests = 40 passing).

### Frontend
- [index.css](file:///home/acacia/projects/ledgerprime/frontend/src/styles/index.css) — `@page { size: A4 portrait; margin: 12mm; }` and `.print-keep-together` rules for crisp A4 Tax Invoice output.
- [api.ts](file:///home/acacia/projects/ledgerprime/frontend/src/lib/api.ts) — Exports `buildQuery`, `requestJson`, and `ApiError.details` support for structured HTTP 409/422 error banners.
- [gstMath.ts](file:///home/acacia/projects/ledgerprime/frontend/src/lib/gstMath.ts) — Zero-float `BigInt` (`* 10000n`) live GST preview engine, Indian GST state code lookup, and quantity/rate formatters.
- [gstInventory.ts](file:///home/acacia/projects/ledgerprime/frontend/src/api/gstInventory.ts) — TypeScript API client & TanStack Query v5 hooks (including `is_itc_eligible` and `running_value`).
- [InvoiceBuilderPage.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/features/vouchers/InvoiceBuilderPage.tsx) — Full Sales (`F8`), Purchase (`F9`), Credit Note, and Debit Note builder using React Hook Form + Zod v4 + `BigInt` preview (with supplier-origin inward PoS defaults, inward `EXPORT_*` hiding/reset guard, mandatory Rule 53(1A) linked invoice mirroring on CN/DN, Sec 17(5) ITC eligibility toggle, RCM toggle/callout, and Draft/Post/Post & Print actions).
- [InvoiceListPage.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/features/vouchers/InvoiceListPage.tsx) — Invoice Register built with TanStack Table v9 (`useTable` + `tableFeatures` + `<table.FlexRender />`), document/status filters, Credit/Debit Note branching, A4 print launch, and non-destructive Cancel modal.
- [TaxInvoicePrintView.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/features/vouchers/TaxInvoicePrintView.tsx) — Zero-RAM `@media print` A4 Tax Invoice view (Supplier/Recipient GSTIN & POS, line item table, HSN/SAC tax summary, `amount_in_words`, and signatory block).
- [InventoryPage.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/features/inventory/InventoryPage.tsx) — 4-tab Inventory & Stock Valuation page (Stock Summary, Item Master Drawer, Godowns + Create Modal, FIFO Lots & Movement Ledger) built with semantic design tokens and `DataTable`.
- [AppShell.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/components/layout/AppShell.tsx) — Adds Invoices, New Sale (`F8`), New Purchase (`F9`), and Inventory navigation items plus `hidePrintLetterhead` support for standalone A4 printing.
- [CommandPalette.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/components/ui/CommandPalette.tsx) — Registers `Alt+G` quick commands for Invoices, New Sale, New Purchase, and Inventory.
- [App.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/App.tsx) — Wires `pushState`/`popstate` routing (`/invoices`, `/invoices/new`, `/invoices/:id/print`, `/inventory`), `F8`/`Alt+8`, `F9`/`Alt+9`, and `Ctrl+Enter` form submission.

## Plain-English Beginner Architecture Summary (Milestone 3)

- **How GST Invoices Post Both Taxes and Stock:** When you click **Post Invoice** in [InvoiceBuilderPage.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/features/vouchers/InvoiceBuilderPage.tsx) (using React Hook Form + Zod + `BigInt` preview math from [gstMath.ts](file:///home/acacia/projects/ledgerprime/frontend/src/lib/gstMath.ts)), the request travels through [gstInventory.ts](file:///home/acacia/projects/ledgerprime/frontend/src/api/gstInventory.ts) to [invoicing/router.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/invoicing/router.py) and [invoicing/service.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/invoicing/service.py). Inward Purchases compute GST using the supplier's state as origin and your state (unless explicitly overridden) as Place of Supply; lines marked **Blocked 17(5)** capitalize GST directly into inventory or expense instead of Input Tax Credit, while Reverse Charge (`RCM`) purchases post separate head-wise `Output ... (RCM Cash)` liabilities without adding tax to outward RCM sales.
- **Exact Sub-Ledger Costing & Clean Module Separation:** The core ledger ([ledger/service.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/ledger/service.py)) stays jurisdiction-agnostic. `invoicing/service.py` calls [gst_calculator.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/tax_india/gst_calculator.py) and [inventory/service.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/inventory/service.py) to track exact lot layers and exact `running_value` (using FIFO telescoping subtraction and exact WAC residual depletion so `Stock-in-Hand` matches inventory valuation with `0.0000` drift even after fractional trades), verifies `SUM(Dr) == SUM(Cr)`, and writes one balanced `DRAFT -> POSTED` voucher.
- **Safe Returns, Cancellations & Zero-RAM A4 Printing:** Credit Notes restore returned goods in reverse consumption order (newest consumed FIFO layer first, using tail-prefix telescoping `exact_total_cost` so split returns match exact original COGS with zero rounding drift), Debit Notes isolate FIFO stock reductions to the original purchase invoice's lots, and Sec 34 date/quantity/taxable-value caps apply automatically across multi-note histories; cancellations lock rows cleanly (`with_for_update` + `409` SQLite busy mapping) and block out-of-order FIFO/WAC reversals if later non-reversal movements or dependent posted notes exist. Opening any invoice in [TaxInvoicePrintView.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/features/vouchers/TaxInvoicePrintView.tsx) renders an A4 Tax Invoice via browser `@media print` CSS in [index.css](file:///home/acacia/projects/ledgerprime/frontend/src/styles/index.css).

---

## Previous Milestone Reference (Milestone 2)

- **Last Updated (M2):** 2026-11-28 01:10 IST
- **Previous Status:** Milestone 2 Verified Complete (Round-2 Audit Patch Applied & Verified on `main`)

## Completed Files (Current Milestone)
### Root & Config
- [.gitignore](file:///home/acacia/projects/ledgerprime/.gitignore) (ignores `.db`, `.db-journal`, `.db-wal`, and `.db-shm` SQLite sidecars)

### Backend
- [backend/.env.example](file:///home/acacia/projects/ledgerprime/backend/.env.example)
- [backend/app/__init__.py](file:///home/acacia/projects/ledgerprime/backend/app/__init__.py)
- [backend/app/core/__init__.py](file:///home/acacia/projects/ledgerprime/backend/app/core/__init__.py)
- [backend/app/core/config.py](file:///home/acacia/projects/ledgerprime/backend/app/core/config.py)
- [backend/app/core/money.py](file:///home/acacia/projects/ledgerprime/backend/app/core/money.py) (`MoneyNumeric18_4` with `asdecimal=True`, `process_literal_param`, `python_type`, and strict `TypeError` guard on non-integer SQLite `float` results)
- [backend/app/core/database.py](file:///home/acacia/projects/ledgerprime/backend/app/core/database.py) (`PRAGMA busy_timeout` first, `DEFERRED` default for concurrent WAL reads, plus `begin_write_transaction(db)` acquiring `BEGIN IMMEDIATE` on write paths)
- [backend/app/models/__init__.py](file:///home/acacia/projects/ledgerprime/backend/app/models/__init__.py) (exports `VoucherSequence`)
- [backend/app/models/company.py](file:///home/acacia/projects/ledgerprime/backend/app/models/company.py)
- [backend/app/models/ledger.py](file:///home/acacia/projects/ledgerprime/backend/app/models/ledger.py) (adds `VoucherSequence`, `Ledger` `opening_balance_non_negative` constraint, and `Voucher` partial unique index `uq_vouchers_one_posted_reversal`)
- [backend/alembic.ini](file:///home/acacia/projects/ledgerprime/backend/alembic.ini)
- [backend/alembic/env.py](file:///home/acacia/projects/ledgerprime/backend/alembic/env.py) (with `render_as_batch=True`, `compare_type=True`, and `_render_item` auto-importing `MoneyNumeric18_4`)
- [backend/alembic/script.py.mako](file:///home/acacia/projects/ledgerprime/backend/alembic/script.py.mako)
- [backend/alembic/versions/e0a66c115a4a_milestone_2_double_entry_core.py](file:///home/acacia/projects/ledgerprime/backend/alembic/versions/e0a66c115a4a_milestone_2_double_entry_core.py)
- [backend/alembic/versions/m2_0007_integrity.py](file:///home/acacia/projects/ledgerprime/backend/alembic/versions/m2_0007_integrity.py) (`voucher_sequences` table + backfill, `uq_vouchers_one_posted_reversal`, `opening_balance_non_negative`, and SQLite/PostgreSQL balance + immutability triggers)
- [backend/alembic/versions/m2_0008_header_immutability.py](file:///home/acacia/projects/ledgerprime/backend/alembic/versions/m2_0008_header_immutability.py) (blocks deleting `POSTED`/`CANCELLED` vouchers, mutating `CANCELLED` rows, or modifying `POSTED` header columns except `status -> CANCELLED`)
- [backend/app/modules/__init__.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/__init__.py)
- [backend/app/modules/ledger/__init__.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/ledger/__init__.py)
- [backend/app/modules/ledger/exceptions.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/ledger/exceptions.py) (`headers` support on `AccountingError` + `ConcurrencyConflictError` HTTP `409` with `Retry-After: 1`)
- [backend/app/modules/ledger/schemas.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/ledger/schemas.py) (`BalanceSheetReportRead.retained_earnings_brought_forward`, `opening_balance_difference`, `VoucherCancelRequest.reversal_date`, and `LedgerCreate.opening_balance >= 0`)
- [backend/app/modules/ledger/service.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/ledger/service.py) (write-lock ordering before FY/ledger reads, `CANCELLED` creation guard, manual number normalization & CGST 16-char validation, FY-scoped CoA + inactive balance preservation, `to_date`-only anchor resolution, mid-year `from_date` Balance Sheet tie-out, ancestor-aware Schedule III reclassification including `Bank OD A/c`, and unique synthetic/merged `group_id`s)
- [backend/app/modules/ledger/router.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/ledger/router.py) (`as_of_date` on CoA endpoints, `from_date` on `/reports/balance-sheet`, and `reversal_date` preservation in `/vouchers/{id}/cancel`)
- [backend/app/main.py](file:///home/acacia/projects/ledgerprime/backend/app/main.py) (`AccountingError` header forwarding + global `OperationalError` HTTP `409` `Retry-After: 1` handler for `database is locked`/`database is busy`)
- [backend/app/seed/__init__.py](file:///home/acacia/projects/ledgerprime/backend/app/seed/__init__.py)
- [backend/app/seed/dummy_company.py](file:///home/acacia/projects/ledgerprime/backend/app/seed/dummy_company.py) (two-phase `DRAFT -> POSTED` voucher seeding + `VoucherSequence` sync)
- [backend/tests/__init__.py](file:///home/acacia/projects/ledgerprime/backend/tests/__init__.py)
- [backend/tests/conftest.py](file:///home/acacia/projects/ledgerprime/backend/tests/conftest.py)
- [backend/tests/test_double_entry.py](file:///home/acacia/projects/ledgerprime/backend/tests/test_double_entry.py)
- [backend/tests/test_m2_review_edge_cases.py](file:///home/acacia/projects/ledgerprime/backend/tests/test_m2_review_edge_cases.py)
- [backend/tests/test_audit_edge_cases.py](file:///home/acacia/projects/ledgerprime/backend/tests/test_audit_edge_cases.py)

### Frontend
- [frontend/src/lib/api.ts](file:///home/acacia/projects/ledgerprime/frontend/src/lib/api.ts)
- [frontend/src/hooks/useAccounting.ts](file:///home/acacia/projects/ledgerprime/frontend/src/hooks/useAccounting.ts)
- [frontend/src/components/layout/AppShell.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/components/layout/AppShell.tsx)
- [frontend/src/components/ui/CommandPalette.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/components/ui/CommandPalette.tsx)
- [frontend/src/features/dashboard/QuickVoucherDrawer.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/features/dashboard/QuickVoucherDrawer.tsx)
- [frontend/src/features/dashboard/FinancialCommandPage.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/features/dashboard/FinancialCommandPage.tsx)
- [frontend/src/features/accounting/ChartOfAccountsView.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/features/accounting/ChartOfAccountsView.tsx)
- [frontend/src/features/accounting/DayBookView.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/features/accounting/DayBookView.tsx)
- [frontend/src/features/accounting/LedgerStatementView.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/features/accounting/LedgerStatementView.tsx)
- [frontend/src/features/accounting/TrialBalanceView.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/features/accounting/TrialBalanceView.tsx)
- [frontend/src/features/accounting/ProfitLossView.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/features/accounting/ProfitLossView.tsx)
- [frontend/src/features/accounting/BalanceSheetView.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/features/accounting/BalanceSheetView.tsx)
- [frontend/src/App.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/App.tsx)

## Last Verification & Test Result
- **Alembic Migration (`cd backend && source .venv/bin/activate && alembic upgrade head && alembic current`):** Passed (`Running upgrade m2_0007_integrity -> m2_0008_header_immutability`; current head: `m2_0008_header_immutability (head)`).
- **Backend Async Pytest Suite (`pytest -v` after Round-2 Audit Patch):** **`19 passed in 19.39s`** (0 errors, 0 failures, 0 warnings):
  - `tests/test_audit_edge_cases.py` (3 passed):
    1. `test_q1_contra_accounts_and_ancestor_reclassification`
    2. `test_q2_midyear_tieout_to_date_only_and_coa_fy_scoping`
    3. `test_q3_wal_concurrency_validation_and_header_immutability`
  - `tests/test_double_entry.py` (8 passed):
    1. `test_1_balanced_f4_f5_f6_f7_posting_and_auto_numbering`
    2. `test_2_unbalanced_single_line_and_zero_amount_rejections`
    3. `test_3_exact_fixed_point_decimal_zero_float_drift`
    4. `test_4_mutually_exclusive_dr_cr_line_rejection`
    5. `test_5_cancellation_and_mirror_reversal_preserve_equilibrium`
    6. `test_6_seed_idempotency_and_trial_balance_equilibrium`
    7. `test_7_profit_loss_and_balance_sheet_exact_math`
    8. `test_8_ledger_statement_chronological_running_balance`
  - `tests/test_m2_review_edge_cases.py` (8 passed):
    1. `test_fy2_pl_and_bs_split_retained_earnings_vs_current_period`
    2. `test_deactivated_ledger_with_history_keeps_reports_balanced`
    3. `test_concurrent_auto_numbering_is_unique_and_gapless`
    4. `test_reversal_of_locked_prior_year_voucher_lands_in_open_period`
    5. `test_money_type_dialect_parity[dialect0]` (SQLite) & `test_money_type_dialect_parity[dialect1]` (PostgreSQL)
    6. `test_sqlite_triggers_block_direct_posted_and_unbalanced_post`
    7. `test_http_409_retry_after_on_database_is_locked`
- **Seeded Report Equilibrium Check (post-patch against `backend/ledgerprime.db`):**
  - Trial Balance: `Dr=7073700.0000`, `Cr=7073700.0000`, `diff=0.0000`, `balanced=True`, `rows=20`
  - Profit & Loss: `Gross=345000.0000`, `Net=233500.0000`
  - Balance Sheet: `Assets=5850600.0000`, `Liab+Eq=5850600.0000`, `diff=0.0000`, `balanced=True`
- **Frontend Verification (`cd frontend && npx tsc --noEmit && npm run lint && npm run build`):**
  - `npx tsc --noEmit`: Passed (exit 0)
  - `npm run lint`: Passed (`eslint .` exited 0)
  - `npm run build`: Passed (`tsc -b && vite build` transformed 2446 modules and built cleanly in `13.94s`; `dist/index.html` `1.43 kB`, `dist/assets/index-CivyrZZs.css` `40.01 kB`, `dist/assets/vendor-icons-B6nuUULw.js` `16.59 kB`, `dist/assets/vendor-zod-DKUtTCk1.js` `85.09 kB`, `dist/assets/index-kSWPVq6G.js` `130.03 kB`, `dist/assets/vendor-C5FgB-8T.js` `347.94 kB`).

## Known Issues or Blockers
- None blocking Milestone 2. Round-2 audit patch changes (`database.py`, `service.py`, `router.py`, `m2_0008_header_immutability.py`, `test_audit_edge_cases.py`, `TASK_STATE.md`) are currently uncommitted in the local `main` working tree (ahead of `origin/main`).

## Exact Next Step
- **Milestone 3: Perpetual FIFO Inventory, Godowns & India GST Invoicing** (expand `CURRENT_TASK.md` for `modules/inventory/` + `modules/tax_india/` item masters, godowns, FIFO lot consumption & COGS posting hooks, GST HSN/SAC slabs, and A4 GST Tax Invoice print layout).

## Beginner Architecture Summary (Latest Milestone)
- **Exact Money, Async SQLite WAL & Migrations ([config.py](file:///home/acacia/projects/ledgerprime/backend/app/core/config.py), [money.py](file:///home/acacia/projects/ledgerprime/backend/app/core/money.py), [database.py](file:///home/acacia/projects/ledgerprime/backend/app/core/database.py), [env.py](file:///home/acacia/projects/ledgerprime/backend/alembic/env.py), [e0a66c115a4a_milestone_2_double_entry_core.py](file:///home/acacia/projects/ledgerprime/backend/alembic/versions/e0a66c115a4a_milestone_2_double_entry_core.py), [m2_0007_integrity.py](file:///home/acacia/projects/ledgerprime/backend/alembic/versions/m2_0007_integrity.py)):** Replaces binary floats across Python and SQLite with `MoneyNumeric18_4`, which scales `Decimal("0.0001")` amounts by `10,000` into 64-bit SQLite integers (while targeting native `NUMERIC(18, 4)` on PostgreSQL), fails loudly if SQLite ever returns an unscaled non-integer float, and serializes JSON values as exact 4-decimal strings. `database.py` uses `BEGIN IMMEDIATE` (with `sqlite_begin="DEFERRED"` opt-out), `PRAGMA synchronous=FULL`, and `busy_timeout=5000` so concurrent writers serialize safely without losing issued voucher numbers.
- **Double-Entry ORM, DB Triggers & Lock Handling ([company.py](file:///home/acacia/projects/ledgerprime/backend/app/models/company.py), [ledger.py](file:///home/acacia/projects/ledgerprime/backend/app/models/ledger.py), [exceptions.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/ledger/exceptions.py), [main.py](file:///home/acacia/projects/ledgerprime/backend/app/main.py)):** Defines `Company`, `FiscalYear`, `AccountGroup`, `Ledger`, `Voucher`, `VoucherLine`, and gapless `VoucherSequence` with SQL `CHECK` constraints, a partial unique index (`uq_vouchers_one_posted_reversal`) blocking duplicate reversals, SQLite/PostgreSQL triggers enforcing two-phase `DRAFT -> POSTED` balance and immutability of posted lines, and HTTP `409` + `Retry-After: 1` responses on database lock conflicts.
- **FY-Aware Ledger Engine & Synthetic Seed ([schemas.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/ledger/schemas.py), [service.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/ledger/service.py), [router.py](file:///home/acacia/projects/ledgerprime/backend/app/modules/ledger/router.py), [dummy_company.py](file:///home/acacia/projects/ledgerprime/backend/app/seed/dummy_company.py), [test_double_entry.py](file:///home/acacia/projects/ledgerprime/backend/tests/test_double_entry.py), [test_m2_review_edge_cases.py](file:///home/acacia/projects/ledgerprime/backend/tests/test_m2_review_edge_cases.py)):** Resolves fiscal years by voucher/report date, assigns race-free `VoucherSequence` numbers, posts vouchers via `DRAFT -> POSTED`, isolates current-period P&L from prior-year retained earnings on Balance Sheet and Trial Balance, reclassifies Schedule III opposite balances (e.g., Bank Overdraft) without altering totals, keeps deactivated ledgers with posted history in historical reports, and seeds `Bharat Hardware & Exports Pvt. Ltd.` cleanly through the two-phase trigger path.
- **Typed Frontend API & Live Query Cache ([api.ts](file:///home/acacia/projects/ledgerprime/frontend/src/lib/api.ts), [useAccounting.ts](file:///home/acacia/projects/ledgerprime/frontend/src/hooks/useAccounting.ts), [App.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/App.tsx), [AppShell.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/components/layout/AppShell.tsx), [CommandPalette.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/components/ui/CommandPalette.tsx)):** Calls FastAPI `/api/v1/*` via Vite's `/api` proxy using typed DTOs and TanStack Query hooks; posting a voucher or creating a ledger invalidates `ACCOUNTING_KEYS.all` so KPIs, registers, and statements update automatically.
- **Live Command Center & Accounting Workspaces ([QuickVoucherDrawer.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/features/dashboard/QuickVoucherDrawer.tsx), [FinancialCommandPage.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/features/dashboard/FinancialCommandPage.tsx), [ChartOfAccountsView.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/features/accounting/ChartOfAccountsView.tsx), [DayBookView.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/features/accounting/DayBookView.tsx), [LedgerStatementView.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/features/accounting/LedgerStatementView.tsx), [TrialBalanceView.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/features/accounting/TrialBalanceView.tsx), [ProfitLossView.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/features/accounting/ProfitLossView.tsx), [BalanceSheetView.tsx](file:///home/acacia/projects/ledgerprime/frontend/src/features/accounting/BalanceSheetView.tsx)):** `QuickVoucherDrawer` enforces scaled `BigInt` (`* 10000n`) equality before submitting to FastAPI; `FinancialCommandPage` and `DayBookView` drill down into voucher lines and trigger cancellations/reversals; `ChartOfAccountsView` adds ledgers across the 28 Tally groups; and `LedgerStatementView`, `TrialBalanceView`, `ProfitLossView`, and `BalanceSheetView` present live, print-ready statements built on `DESIGN_SYSTEM.md` tokens and TanStack Table v9 (`DataTable.tsx`).
