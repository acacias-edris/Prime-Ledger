
## Planned for New Milestone 7 (Reporting & Export Moat)
- [M7] Columnar Register (`F8: Columnar`) for Sales, Purchase, Credit/Debit Notes & Ledgers: live pivoted TanStack Table v9 view + native `openpyxl` `.xlsx`/`.csv` export (auto-pivoted CGST/SGST/IGST/TDS/Round Off columns, GSTIN/PAN/Ref/Qty/Narration toggles, real numeric cells with `=SUM()`).
- [M7] Universal Configurable Export Drawer (`Ctrl+E`) across Ledger Statement, Day Book, Trial Balance, P&L, Balance Sheet & GST Recon with saved presets (GST Columnar / CA Audit Detailed / Party Confirmation), Condensed vs. Detailed toggle, Running Balance, and GSTR-2B Status columns.

## Mandatory Milestone 8 Security Blockers (From AWS Quick M6 Audit)
- [M8-P0] F1 + F11: Create `users` and `company_memberships` (`UserCompanyAccess`) models + JWT authentication middleware; bind `get_active_company_id` (`X-Company-Id` -> HTTP 403 on unauthorized company) and `GET /api/v1/companies` strictly to `current_user.id`. Keep dev server bound to `127.0.0.1` only until M8 completes.
- [M8-P0] F2-Verify: Run `test_postgres_rejects_direct_audit_log_update` and `test_postgres_rejects_posted_voucher_tamper_without_version_bump` live against Neon PostgreSQL during M8 cutover.
