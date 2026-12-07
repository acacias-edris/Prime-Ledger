import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, buildQuery, requestJson, withTenantHeaders } from '../lib/api'
import { ACCOUNTING_KEYS } from './useAccounting'
import { GST_INVENTORY_KEYS } from '../api/gstInventory'

export type ImsAction = 'A' | 'R' | 'P' | 'NAT'
export type Gstr2bDocCategory =
  | 'B2B'
  | 'B2BA'
  | 'CDNR'
  | 'CDNRA'
  | 'ISD'
  | 'IMPG'
  | 'IMPGSEZ'
export type Gstr2bReconStatus =
  | 'EXACT_MATCH'
  | 'VALUE_MISMATCH'
  | 'MISSING_IN_BOOKS'
  | 'MISSING_IN_2B'
  | 'REJECTED_IMS'
  | 'PENDING_IMS'
export type TdsThresholdBasis = 'CUMULATIVE_FULL' | 'EXCESS_ONLY'
export type TdsQuarter = 'Q1' | 'Q2' | 'Q3' | 'Q4'

export interface ValidationIssueDTO {
  code: string
  severity: string
  invoice_id: number | null
  invoice_number: string | null
  field: string
  message: string
}

export interface Gstr1ValidationResultDTO {
  is_valid: boolean
  blocking_errors: ValidationIssueDTO[]
  warnings: ValidationIssueDTO[]
}

export interface Gstr1TableTotalsDTO {
  count: number
  taxable_value: string
  igst: string
  cgst: string
  sgst: string
  cess: string
  invoice_value: string
}

export interface Gstr1SummaryDTO {
  company_id: number
  company_gstin: string
  return_period: string
  validation: Gstr1ValidationResultDTO
  b2b_summary: Gstr1TableTotalsDTO
  b2cl_summary: Gstr1TableTotalsDTO
  b2cs_summary: Gstr1TableTotalsDTO
  cdnr_summary: Gstr1TableTotalsDTO
  exp_summary: Gstr1TableTotalsDTO
  hsn_b2b_count: number
  hsn_b2c_count: number
  doc_issue_total: number
  doc_issue_cancelled: number
  doc_issue_net: number
  payload: Record<string, unknown>
}

export interface DraftPurchaseLinePrefillDTO {
  description: string
  hsn_sac_code: string | null
  uqc_code: string
  quantity: string
  unit_price: string
  cgst_rate: string
  sgst_rate: string
  igst_rate: string
  cess_rate: string
  is_itc_eligible: boolean
}

export interface DraftPurchasePayloadDTO {
  supplier_gstin: string
  supplier_name: string
  supplier_invoice_no: string
  supplier_invoice_date: string
  place_of_supply: string
  is_rcm: boolean
  taxable_value: string
  igst_amount: string
  cgst_amount: string
  sgst_amount: string
  cess_amount: string
  lines: DraftPurchaseLinePrefillDTO[]
}

export interface Gstr2bRecordDTO {
  id: number
  company_id: number
  return_period: string
  doc_category: Gstr2bDocCategory
  supplier_gstin: string
  supplier_name: string
  supplier_filing_date: string | null
  invoice_no: string
  invoice_date: string
  invoice_type: string
  place_of_supply: string
  is_reverse_charge: boolean
  taxable_value: string
  igst_amount: string
  cgst_amount: string
  sgst_amount: string
  cess_amount: string
  invoice_value: string
  itc_availability: string
  itc_reason: string | null
  ims_action: ImsAction
  ims_pending_periods: number
  source_type: string | null
  irn: string | null
  matched_voucher_id: number | null
  matched_invoice_id: number | null
  recon_status: Gstr2bReconStatus
  variance_amount: string
  book_invoice_number: string | null
  book_taxable_value: string
  book_igst: string
  book_cgst: string
  book_sgst: string
  book_cess: string
  book_total_tax: string
  draft_purchase_payload: DraftPurchasePayloadDTO | null
}

export interface Gstr2bMissingIn2bItemDTO {
  invoice_id: number
  invoice_number: string
  supplier_invoice_no: string | null
  invoice_date: string
  invoice_type: string
  party_ledger_id: number
  supplier_gstin: string | null
  supplier_name: string
  place_of_supply: string
  is_rcm: boolean
  taxable_total: string
  igst_total: string
  cgst_total: string
  sgst_total: string
  cess_total: string
  tax_total: string
  grand_total: string
  recon_status: Gstr2bReconStatus
}

export interface Gstr2bReconSummaryCountsDTO {
  exact_match: number
  value_mismatch: number
  missing_in_books: number
  missing_in_2b: number
  rejected_ims: number
  pending_ims: number
  exact_match_tax: string
  value_mismatch_variance: string
  missing_in_books_tax: string
  missing_in_2b_tax: string
  eligible_itc_total: string
}

export interface Gstr2bReconResponseDTO {
  company_id: number
  return_period: string
  tolerance: string
  summary: Gstr2bReconSummaryCountsDTO
  records: Gstr2bRecordDTO[]
  missing_in_2b: Gstr2bMissingIn2bItemDTO[]
}

export interface Gstr2bImportResponseDTO {
  imported_count: number
  updated_count: number
  reconciliation: Gstr2bReconResponseDTO
}

export interface TaxHeadsDTO {
  igst: string
  cgst: string
  sgst: string
  cess: string
  total: string
}

export interface Gstr3bTable31RowDTO {
  section: string
  label: string
  taxable_value: string
  igst: string
  cgst: string
  sgst: string
  cess: string
}

export interface ItcSetoffMatrixDTO {
  igst_to_igst: string
  igst_to_cgst: string
  igst_to_sgst: string
  cgst_to_cgst: string
  cgst_to_igst: string
  cgst_to_sgst: string
  sgst_to_sgst: string
  sgst_to_igst: string
  sgst_to_cgst: string
  cess_to_cess: string
  closing_itc: TaxHeadsDTO
  cash_normal: TaxHeadsDTO
  cash_rcm: TaxHeadsDTO
  total_cash_payable: TaxHeadsDTO
  rule_86b_triggered: boolean
  monthly_taxable_turnover: string
  max_itc_cap: string
  total_itc_used: string
  min_cash_required: string
}

export interface Gstr3bJournalPreviewLineDTO {
  ledger_name: string
  side: string
  amount: string
  note: string
}

export interface Gstr3bComputationDTO {
  company_id: number
  company_gstin: string
  return_period: string
  period_start: string
  period_end: string
  table_3_1a: Gstr3bTable31RowDTO
  table_3_1b: Gstr3bTable31RowDTO
  table_3_1c: Gstr3bTable31RowDTO
  table_3_1d: Gstr3bTable31RowDTO
  table_4a_3: TaxHeadsDTO
  table_4a_5: TaxHeadsDTO
  table_4a_total: TaxHeadsDTO
  table_4b: TaxHeadsDTO
  table_4c: TaxHeadsDTO
  setoff_matrix: ItcSetoffMatrixDTO
  already_posted_voucher_id: number | null
  already_posted_voucher_number: string | null
  journal_preview: Gstr3bJournalPreviewLineDTO[]
}

export interface Gstr3bPostSetoffResponseDTO {
  voucher_id: number
  voucher_number: string
  voucher_type: string
  voucher_date: string
  reference_no: string
  total_debit: string
  total_credit: string
  cash_payable_total: string
}

export interface EinvoiceEligibleItemDTO {
  invoice_id: number
  invoice_number: string
  invoice_date: string
  invoice_type: string
  supply_type: string
  status: string
  party_name: string
  party_gstin: string | null
  place_of_supply: string
  grand_total: string
  irn: string | null
  ack_no: string | null
  ack_date: string | null
  days_since_invoice: number
  window_30_day_status: 'OK' | 'WARNING' | 'EXPIRED'
}

export interface EinvoicePayloadResponseDTO {
  invoice_id: number
  invoice_number: string
  payload: Record<string, unknown>
  is_valid: boolean
  window_30_day_status: 'OK' | 'WARNING' | 'EXPIRED'
  days_since_invoice: number
  errors: ValidationIssueDTO[]
  warnings: ValidationIssueDTO[]
}

export interface RecordIrnPayload {
  irn: string
  ack_no: string
  ack_date: string
  signed_qr_code: string
}

export interface RecordIrnResponseDTO {
  invoice_id: number
  invoice_number: string
  irn: string
  ack_no: string
  ack_date: string
}

export interface TdsSectionDTO {
  id: number
  company_id: number
  section_code: string
  description: string
  rate_individual_huf: string
  rate_company_other: string
  rate_no_pan: string
  single_txn_threshold: string
  annual_agg_threshold: string
  threshold_basis: TdsThresholdBasis
  tds_payable_ledger_id: number
  tds_payable_ledger_name: string | null
  effective_from: string
  effective_to: string | null
  is_active: boolean
}

export interface TdsPreviewPayload {
  vendor_ledger_id: number
  tds_section_id: number
  gross_amount: string
  deduction_date: string
  fiscal_year_id?: number | null
}

export interface TdsPreviewResponseDTO {
  vendor_ledger_id: number
  tds_section_id: number
  section_code: string
  deductee_type: string
  pan_valid: boolean
  sec_206aa_applied: boolean
  rate: string
  prior_gross: string
  prior_taxed_base: string
  prior_untaxed_gross: string
  cumulative_gross: string
  single_txn_threshold: string
  annual_agg_threshold: string
  threshold_basis: TdsThresholdBasis
  is_triggered: boolean
  trigger_reason: string
  tds_base: string
  tds_amount: string
}

export interface Challan281SectionRowDTO {
  tds_section_id: number
  section_code: string
  description: string
  deduction_count: number
  total_gross: string
  total_tds: string
  deposited_tds: string
  pending_tds: string
  due_date: string
}

export interface Challan281SummaryDTO {
  company_id: number
  return_period: string
  due_date: string
  rows: Challan281SectionRowDTO[]
  total_tds: string
  deposited_tds: string
  pending_tds: string
}

export interface Form26qDeductionRowDTO {
  id: number
  voucher_id: number
  voucher_number: string | null
  invoice_id: number | null
  invoice_number: string | null
  vendor_ledger_id: number
  vendor_name: string
  party_pan: string | null
  pan_display: string
  deductee_type: string
  tds_section_id: number
  section_code: string
  deduction_date: string
  quarter: TdsQuarter
  gross_amount: string
  tds_rate_applied: string
  tds_amount: string
  pan_available: boolean
  sec_206aa_flag: boolean
  challan_no: string | null
  bsr_code: string | null
  challan_date: string | null
  is_cancelled: boolean
}

export interface Form26qScheduleDTO {
  company_id: number
  fiscal_year_id: number
  fiscal_year_label: string
  quarter: TdsQuarter
  rows: Form26qDeductionRowDTO[]
  total_gross: string
  total_tds: string
  sec_206aa_count: number
}

export interface RecordTdsChallanPayload {
  challan_no: string
  challan_date: string
  bsr_code: string
}

export type GstPortalSnapshotType = 'GSTR1_FILED' | 'GSTR3B_FILED' | 'ELECTRONIC_LEDGER'
export type GstFilingStatus = 'NOT_FILED' | 'IN_PROGRESS' | 'FILED'

export interface PortalSnapshotUpsertPayload {
  snapshot_type: GstPortalSnapshotType
  filing_status?: GstFilingStatus | null
  filing_date?: string | null
  arn?: string | null
  outward_taxable?: string
  outward_igst?: string
  outward_cgst?: string
  outward_sgst?: string
  outward_cess?: string
  itc_igst?: string
  itc_cgst?: string
  itc_sgst?: string
  itc_cess?: string
  cash_ledger_balance?: string
  credit_ledger_balance?: string
  liability_ledger_balance?: string
}

export interface GstPortalSnapshotReadDTO {
  id: number
  company_id: number
  fiscal_year_id: number
  period_mmyyyy: string
  snapshot_type: GstPortalSnapshotType
  filing_status: GstFilingStatus
  filing_date: string | null
  arn: string | null
  outward_taxable: string
  outward_igst: string
  outward_cgst: string
  outward_sgst: string
  outward_cess: string
  itc_igst: string
  itc_cgst: string
  itc_sgst: string
  itc_cess: string
  cash_ledger_balance: string
  credit_ledger_balance: string
  liability_ledger_balance: string
  updated_at: string
}

export interface Gstr2aImportResponseDTO {
  period_mmyyyy: string
  imported_count: number
  updated_count: number
  total_records: number
  total_taxable: string
  total_igst: string
  total_cgst: string
  total_sgst: string
  total_cess: string
  total_tax: string
}

export interface YtdReconMonthRowDTO {
  period_mmyyyy: string
  month_label: string
  books_outward_taxable: string
  books_outward_tax: string
  gstr1_taxable: string
  gstr1_tax: string
  gstr1_status: GstFilingStatus
  gstr3b_outward_taxable: string
  gstr3b_outward_tax: string
  gstr3b_status: GstFilingStatus
  diff_books_vs_1_tax: string
  diff_1_vs_3b_tax: string
  drc_01b_risk: boolean
  books_itc_total: string
  gstr2b_itc_total: string
  gstr2a_itc_total: string
  gstr3b_itc_total: string
  diff_3b_vs_2b_itc: string
  diff_books_vs_2b_itc: string
  drc_01c_risk: boolean
  late_filer_count: number
}

export interface YtdReconTotalsRowDTO {
  books_outward_taxable: string
  books_outward_tax: string
  gstr1_taxable: string
  gstr1_tax: string
  gstr3b_outward_taxable: string
  gstr3b_outward_tax: string
  diff_books_vs_1_tax: string
  diff_1_vs_3b_tax: string
  books_itc_total: string
  gstr2b_itc_total: string
  gstr2a_itc_total: string
  gstr3b_itc_total: string
  diff_3b_vs_2b_itc: string
  diff_books_vs_2b_itc: string
}

export interface LateFiler2aItemDTO {
  period_mmyyyy: string
  supplier_gstin: string
  supplier_name: string | null
  invoice_number: string
  invoice_date: string
  taxable_value: string
  total_itc: string
  counterparty_filing_status: string
  gstr1_filing_date: string | null
  reason: string
}

export interface PortalLedgerMirrorHeadDTO {
  head: string
  portal_balance: string
  books_gl_balance: string
  variance: string
  status: 'NO_SNAPSHOT' | 'MATCHED' | 'VARIANCE'
}

export interface PortalLedgerMirrorDTO {
  snapshot_period: string | null
  cash: PortalLedgerMirrorHeadDTO
  credit: PortalLedgerMirrorHeadDTO
  liability: PortalLedgerMirrorHeadDTO
}

export interface YtdGstReconResponseDTO {
  company_id: number
  company_gstin: string | null
  fiscal_year_id: number
  fiscal_year_label: string
  months: YtdReconMonthRowDTO[]
  ytd_totals: YtdReconTotalsRowDTO
  drc_01b_risk_months: string[]
  drc_01c_risk_months: string[]
  late_filing_2a_only: LateFiler2aItemDTO[]
  portal_ledger_mirror: PortalLedgerMirrorDTO
}

export interface Gstr9SupplyRowDTO {
  section: string
  description: string
  taxable_value: string
  igst: string
  cgst: string
  sgst: string
  cess: string
  total_tax: string
}

export interface Gstr9Table4DTO {
  rows: Gstr9SupplyRowDTO[]
  subtotal_4n: Gstr9SupplyRowDTO
  net_taxable_excluding_rcm: string
}

export interface Gstr9Table5DTO {
  rows: Gstr9SupplyRowDTO[]
  subtotal_taxable: string
  annual_turnover_5n: string
}

export interface Gstr9Table6DTO {
  table_6_source: 'GSTR3B_SNAPSHOTS' | 'BOOKS_FALLBACK'
  row_6a_gstr3b_itc: TaxHeadsDTO
  row_6b_inward_non_rcm: TaxHeadsDTO
  row_6c_6d_inward_rcm: TaxHeadsDTO
  row_6o_total_itc_availed: TaxHeadsDTO
}

export interface Gstr9Table7DTO {
  sec_17_5_blocked: TaxHeadsDTO
  sec_17_5_blocked_total: string
  purchase_dn_reversals: TaxHeadsDTO
  total_reversals_7i: TaxHeadsDTO
  net_itc_available_7j: TaxHeadsDTO
}

export interface Gstr9Table8DTO {
  gstr2b_itc_8a: string
  gstr2a_total_itc: string
  table_6b_itc_8b: string
  availed_next_fy_8c: string
  difference_8d: string
}

export interface Gstr9Table9RowDTO {
  head: string
  tax_payable: string
  paid_through_itc: string
  paid_in_cash: string
}

export interface Gstr9Table17HsnRowDTO {
  hsn_code: string
  uqc: string
  gst_rate: string
  total_quantity: string
  taxable_value: string
  igst: string
  cgst: string
  sgst: string
  cess: string
}

export interface Gstr9CReconTable5DTO {
  audited_turnover_pnl: string
  adjustments_5b_to_5o: string
  adjusted_turnover: string
  gstr9_turnover: string
  unreconciled_turnover: string
}

export interface Gstr9CReconTable9RowDTO {
  rate_label: string
  books_tax_payable: string
  gstr9_tax_paid: string
  unreconciled_tax: string
}

export interface Gstr9CReconTable12DTO {
  itc_per_books: string
  itc_per_gstr9: string
  unreconciled_itc: string
}

export interface Gstr9AnnualResponseDTO {
  company_id: number
  company_name: string
  company_gstin: string | null
  fiscal_year_id: number
  fiscal_year_label: string
  from_date: string
  to_date: string
  gstr9: {
    table_4: Gstr9Table4DTO
    table_5: Gstr9Table5DTO
    table_6: Gstr9Table6DTO
    table_7: Gstr9Table7DTO
    table_8: Gstr9Table8DTO
    table_9: Gstr9Table9RowDTO[]
    table_17_hsn: Gstr9Table17HsnRowDTO[]
  }
  gstr9c: {
    table_5: Gstr9CReconTable5DTO
    table_9: Gstr9CReconTable9RowDTO[]
    table_12: Gstr9CReconTable12DTO
  }
}

export type CaCompliancePillarStatus = 'FILED' | 'IN_PROGRESS' | 'PENDING' | 'OVERDUE'

export interface CaCompliancePillarDTO {
  status: CaCompliancePillarStatus
  due_date: string
  filing_date: string | null
  arn_or_ref: string | null
  days_delta: number
  note: string | null
}

export interface TimeBarAlertDTO {
  return_type: 'GSTR1' | 'GSTR3B'
  period_mmyyyy: string
  due_date: string
  time_bar_date: string
  days_remaining: number
  severity: 'TIME_BARRED' | 'APPROACHING_3YR_BAR'
}

export interface CaCompanyComplianceRowDTO {
  company_id: number
  company_name: string
  gstin: string | null
  state_code: string
  gstr1: CaCompliancePillarDTO
  ims: CaCompliancePillarDTO
  gstr3b: CaCompliancePillarDTO
  tds_281: CaCompliancePillarDTO
  time_bar_alerts: TimeBarAlertDTO[]
}

export interface CaComplianceBoardResponseDTO {
  period_mmyyyy: string
  as_of_date: string
  summary_counts: {
    total_companies: number
    fully_filed: number
    overdue_returns: number
    time_bar_warnings: number
  }
  companies: CaCompanyComplianceRowDTO[]
}

export type VendorGradeType = 'A' | 'B' | 'C' | 'HOLD_RISK'

export interface VendorRiskInvoiceDTO {
  invoice_id: number
  invoice_number: string
  supplier_invoice_no?: string | null
  invoice_date: string
  tax_amount: string
  issue_type: 'MISSING_IN_2B' | 'VALUE_MISMATCH'
  gst_at_risk: string
}

export interface VendorGradeDTO {
  vendor_ledger_id: number
  vendor_name: string
  vendor_gstin?: string | null
  party_phone?: string | null
  is_msme_vendor: boolean
  msme_udyam_no?: string | null
  grade: VendorGradeType
  match_rate: string
  total_bills: number
  exact_matches: number
  mismatched_bills: number
  missing_in_2b_count: number
  gst_at_risk: string
  missing_invoices: VendorRiskInvoiceDTO[]
}

export interface VendorGradesResponseDTO {
  company_id: number
  total_vendors_scored: number
  total_gst_at_risk: string
  vendors: VendorGradeDTO[]
}

export const INDIA_TAX_KEYS = {
  all: ['india-tax'] as const,
  gstr1: (period: string) => [...INDIA_TAX_KEYS.all, 'gstr1', period] as const,
  gstr2bRecon: (period: string, tolerance: string) =>
    [...INDIA_TAX_KEYS.all, 'gstr2b-recon', period, tolerance] as const,
  gstr3b: (period: string) => [...INDIA_TAX_KEYS.all, 'gstr3b', period] as const,
  einvoiceEligible: (period?: string) =>
    [...INDIA_TAX_KEYS.all, 'einvoice-eligible', period ?? 'all'] as const,
  einvoicePayload: (invoiceId: number | null) =>
    [...INDIA_TAX_KEYS.all, 'einvoice-payload', invoiceId] as const,
  tdsSections: (activeOnly = true) =>
    [...INDIA_TAX_KEYS.all, 'tds-sections', activeOnly] as const,
  tdsPreview: (payload: TdsPreviewPayload | null) =>
    [...INDIA_TAX_KEYS.all, 'tds-preview', payload] as const,
  challan281: (period: string) =>
    [...INDIA_TAX_KEYS.all, 'challan-281', period] as const,
  form26q: (quarter: TdsQuarter, fiscalYearId?: number) =>
    [...INDIA_TAX_KEYS.all, 'form-26q', quarter, fiscalYearId ?? 'current'] as const,
  ytdRecon: (fiscalYearId?: number) =>
    [...INDIA_TAX_KEYS.all, 'ytd-recon', fiscalYearId ?? 'current'] as const,
  gstr9: (fiscalYearId?: number) =>
    [...INDIA_TAX_KEYS.all, 'gstr9', fiscalYearId ?? 'current'] as const,
  caBoard: (period?: string) =>
    [...INDIA_TAX_KEYS.all, 'ca-board', period ?? 'default'] as const,
  vendorGrades: (fiscalYearId?: number) =>
    [...INDIA_TAX_KEYS.all, 'vendor-grades', fiscalYearId ?? 'current'] as const,
}

async function parseFetchError(res: Response): Promise<ApiError> {
  let message = `Request failed with status ${res.status}`
  let errorCode = 'HTTP_ERROR'
  let details: Record<string, unknown> | undefined
  try {
    const payload = (await res.json()) as {
      error_code?: string
      message?: string
      details?: Record<string, unknown>
      detail?: string | Array<{ msg?: string }>
    }
    if (payload.error_code && payload.message) {
      message = payload.message
      errorCode = payload.error_code
      details = payload.details
    } else if (typeof payload.detail === 'string') {
      message = payload.detail
    } else if (Array.isArray(payload.detail) && payload.detail.length > 0) {
      message = payload.detail.map((d) => d.msg ?? 'Validation error').join('; ')
    }
  } catch {
    // Keep status fallback
  }
  return new ApiError(message, res.status, errorCode, details)
}

export function triggerBlobDownload(content: Blob | string, filename: string, mimeType: string) {
  const blob = content instanceof Blob ? content : new Blob([content], { type: mimeType })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}

export const indiaTaxApi = {
  getGstr1Summary: (period: string) =>
    requestJson<Gstr1SummaryDTO>(`/tax/india/gstr1/${encodeURIComponent(period)}/summary`),

  downloadGstr1Json: async (period: string, strict = true): Promise<void> => {
    const res = await fetch(
      `/api/v1/tax/india/gstr1/${encodeURIComponent(period)}/export-json${buildQuery({ strict })}`,
      { headers: withTenantHeaders() },
    )
    if (!res.ok) throw await parseFetchError(res)
    const blob = await res.blob()
    triggerBlobDownload(blob, `GSTR1_${period}.json`, 'application/json')
  },

  importGstr2bJson: async (
    period: string,
    file: File,
    tolerance = '1.0000',
  ): Promise<Gstr2bImportResponseDTO> => {
    const fd = new FormData()
    fd.append('file', file)
    const res = await fetch(
      `/api/v1/tax/india/gstr2b/${encodeURIComponent(period)}/import-json${buildQuery({ tolerance })}`,
      { method: 'POST', headers: withTenantHeaders(), body: fd },
    )
    if (!res.ok) throw await parseFetchError(res)
    return (await res.json()) as Gstr2bImportResponseDTO
  },

  getGstr2bRecon: (period: string, tolerance = '1.0000') =>
    requestJson<Gstr2bReconResponseDTO>(
      `/tax/india/gstr2b/${encodeURIComponent(period)}/reconciliation${buildQuery({ tolerance })}`,
    ),

  updateImsAction: (recordId: number, ims_action: ImsAction, tolerance = '1.0000') =>
    requestJson<Gstr2bRecordDTO>(
      `/tax/india/gstr2b/records/${recordId}/ims-action${buildQuery({ tolerance })}`,
      {
        method: 'PATCH',
        body: JSON.stringify({ ims_action }),
      },
    ),

  downloadGstr2bMismatchCsv: async (period: string, tolerance = '1.0000'): Promise<void> => {
    const res = await fetch(
      `/api/v1/tax/india/gstr2b/${encodeURIComponent(period)}/export-mismatch-csv${buildQuery({ tolerance })}`,
      { headers: withTenantHeaders() },
    )
    if (!res.ok) throw await parseFetchError(res)
    const text = await res.text()
    triggerBlobDownload(text, `GSTR2B_Mismatch_${period}.csv`, 'text/csv;charset=utf-8')
  },

  computeGstr3b: (period: string) =>
    requestJson<Gstr3bComputationDTO>(`/tax/india/gstr3b/${encodeURIComponent(period)}/compute`),

  postGstr3bSetoff: (period: string) =>
    requestJson<Gstr3bPostSetoffResponseDTO>(
      `/tax/india/gstr3b/${encodeURIComponent(period)}/post-setoff`,
      { method: 'POST' },
    ),

  listEinvoiceEligible: (period?: string) =>
    requestJson<EinvoiceEligibleItemDTO[]>(
      `/tax/india/einvoice/eligible${buildQuery({ period: period || undefined })}`,
    ),

  getEinvoicePayload: (invoiceId: number) =>
    requestJson<EinvoicePayloadResponseDTO>(`/tax/india/einvoice/${invoiceId}/payload`),

  recordIrn: (invoiceId: number, payload: RecordIrnPayload) =>
    requestJson<RecordIrnResponseDTO>(`/tax/india/einvoice/${invoiceId}/record-irn`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  listTdsSections: (activeOnly = true) =>
    requestJson<TdsSectionDTO[]>(
      `/tax/india/tds/sections${buildQuery({ active_only: activeOnly })}`,
    ),

  previewTds: (payload: TdsPreviewPayload) =>
    requestJson<TdsPreviewResponseDTO>('/tax/india/tds/preview', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  getChallan281: (period: string) =>
    requestJson<Challan281SummaryDTO>(
      `/tax/india/tds/challan-281/${encodeURIComponent(period)}`,
    ),

  recordTdsChallan: (deductionId: number, payload: RecordTdsChallanPayload) =>
    requestJson<Form26qDeductionRowDTO>(
      `/tax/india/tds/deductions/${deductionId}/challan`,
      {
        method: 'PATCH',
        body: JSON.stringify(payload),
      },
    ),

  getForm26q: (quarter: TdsQuarter, fiscalYearId?: number) =>
    requestJson<Form26qScheduleDTO>(
      `/tax/india/tds/form-26q${buildQuery({ quarter, fiscal_year_id: fiscalYearId })}`,
    ),

  downloadForm26qCsv: async (quarter: TdsQuarter, fiscalYearId?: number): Promise<void> => {
    const res = await fetch(
      `/api/v1/tax/india/tds/form-26q/export-csv${buildQuery({ quarter, fiscal_year_id: fiscalYearId })}`,
      { headers: withTenantHeaders() },
    )
    if (!res.ok) throw await parseFetchError(res)
    const text = await res.text()
    triggerBlobDownload(text, `Form26Q_${quarter}.csv`, 'text/csv;charset=utf-8')
  },

  upsertPortalSnapshotManual: (period: string, payload: PortalSnapshotUpsertPayload) =>
    requestJson<GstPortalSnapshotReadDTO>(
      `/tax/india/portal-snapshots/${encodeURIComponent(period)}`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      },
    ),

  upsertPortalSnapshotFile: async (
    period: string,
    snapshotType: GstPortalSnapshotType,
    file: File,
    meta?: { filingStatus?: GstFilingStatus; filingDate?: string; arn?: string },
  ): Promise<GstPortalSnapshotReadDTO> => {
    const fd = new FormData()
    fd.append('snapshot_type', snapshotType)
    if (meta?.filingStatus) fd.append('filing_status', meta.filingStatus)
    if (meta?.filingDate) fd.append('filing_date', meta.filingDate)
    if (meta?.arn) fd.append('arn', meta.arn)
    fd.append('file', file)
    const res = await fetch(`/api/v1/tax/india/portal-snapshots/${encodeURIComponent(period)}`, {
      method: 'POST',
      headers: withTenantHeaders(),
      body: fd,
    })
    if (!res.ok) throw await parseFetchError(res)
    return (await res.json()) as GstPortalSnapshotReadDTO
  },

  importGstr2aJson: async (period: string, file: File): Promise<Gstr2aImportResponseDTO> => {
    const fd = new FormData()
    fd.append('file', file)
    const res = await fetch(`/api/v1/tax/india/gstr2a/${encodeURIComponent(period)}/import-json`, {
      method: 'POST',
      headers: withTenantHeaders(),
      body: fd,
    })
    if (!res.ok) throw await parseFetchError(res)
    return (await res.json()) as Gstr2aImportResponseDTO
  },

  getYtdGstRecon: (fiscalYearId?: number) =>
    requestJson<YtdGstReconResponseDTO>(
      `/tax/india/ytd-recon${buildQuery({ fiscal_year_id: fiscalYearId })}`,
    ),

  getGstr9: (fiscalYearId?: number) =>
    requestJson<Gstr9AnnualResponseDTO>(
      `/tax/india/gstr9${buildQuery({ fiscal_year_id: fiscalYearId })}`,
    ),

  downloadGstr9Xlsx: async (fiscalYearId?: number): Promise<void> => {
    const res = await fetch(
      `/api/v1/tax/india/gstr9/export-xlsx${buildQuery({ fiscal_year_id: fiscalYearId })}`,
      { headers: withTenantHeaders() },
    )
    if (!res.ok) throw await parseFetchError(res)
    const blob = await res.blob()
    const disp = res.headers.get('Content-Disposition')
    const match = disp ? /filename="?([^";]+)"?/i.exec(disp) : null
    const filename = match?.[1]?.trim() || `GSTR9_9C_Annual_${fiscalYearId ?? 'FY'}.xlsx`
    triggerBlobDownload(
      blob,
      filename,
      'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
  },

  getCaComplianceBoard: (period?: string) =>
    requestJson<CaComplianceBoardResponseDTO>(
      `/tax/india/ca-compliance-board${buildQuery({ period_mmyyyy: period || undefined })}`,
    ),

  getVendorGrades: (fiscalYearId?: number) =>
    requestJson<VendorGradesResponseDTO>(
      `/tax/india/vendor-grades${buildQuery({ fiscal_year_id: fiscalYearId })}`,
    ),
}

export function useGstr1Summary(period: string) {
  return useQuery({
    queryKey: INDIA_TAX_KEYS.gstr1(period),
    queryFn: () => indiaTaxApi.getGstr1Summary(period),
    enabled: /^\d{6}$/.test(period),
  })
}

export function useGstr2bRecon(period: string, tolerance = '1.0000') {
  return useQuery({
    queryKey: INDIA_TAX_KEYS.gstr2bRecon(period, tolerance),
    queryFn: () => indiaTaxApi.getGstr2bRecon(period, tolerance),
    enabled: /^\d{6}$/.test(period),
  })
}

export function useImportGstr2b() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({
      period,
      file,
      tolerance = '1.0000',
    }: {
      period: string
      file: File
      tolerance?: string
    }) => indiaTaxApi.importGstr2bJson(period, file, tolerance),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: INDIA_TAX_KEYS.all })
    },
  })
}

export function useUpdateImsAction() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({
      recordId,
      ims_action,
      tolerance = '1.0000',
    }: {
      recordId: number
      ims_action: ImsAction
      tolerance?: string
    }) => indiaTaxApi.updateImsAction(recordId, ims_action, tolerance),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: INDIA_TAX_KEYS.all })
    },
  })
}

export function useGstr3bCompute(period: string) {
  return useQuery({
    queryKey: INDIA_TAX_KEYS.gstr3b(period),
    queryFn: () => indiaTaxApi.computeGstr3b(period),
    enabled: /^\d{6}$/.test(period),
  })
}

export function usePostTaxSetoff() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (period: string) => indiaTaxApi.postGstr3bSetoff(period),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: INDIA_TAX_KEYS.all })
      void qc.invalidateQueries({ queryKey: ACCOUNTING_KEYS.all })
    },
  })
}

export function useEinvoiceList(period?: string) {
  return useQuery({
    queryKey: INDIA_TAX_KEYS.einvoiceEligible(period),
    queryFn: () => indiaTaxApi.listEinvoiceEligible(period),
  })
}

export function useEinvoicePayload(invoiceId: number | null) {
  return useQuery({
    queryKey: INDIA_TAX_KEYS.einvoicePayload(invoiceId),
    queryFn: () => indiaTaxApi.getEinvoicePayload(invoiceId as number),
    enabled: invoiceId !== null,
  })
}

export function useRecordIrn() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({
      invoiceId,
      payload,
    }: {
      invoiceId: number
      payload: RecordIrnPayload
    }) => indiaTaxApi.recordIrn(invoiceId, payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: INDIA_TAX_KEYS.all })
      void qc.invalidateQueries({ queryKey: GST_INVENTORY_KEYS.all })
    },
  })
}

export function useTdsSections(activeOnly = true) {
  return useQuery({
    queryKey: INDIA_TAX_KEYS.tdsSections(activeOnly),
    queryFn: () => indiaTaxApi.listTdsSections(activeOnly),
  })
}

export function useTdsPreview(payload: TdsPreviewPayload | null) {
  return useQuery({
    queryKey: INDIA_TAX_KEYS.tdsPreview(payload),
    queryFn: () => indiaTaxApi.previewTds(payload as TdsPreviewPayload),
    enabled:
      payload !== null &&
      payload.vendor_ledger_id > 0 &&
      payload.tds_section_id > 0 &&
      Number(payload.gross_amount) > 0 &&
      Boolean(payload.deduction_date),
    retry: false,
  })
}

export function useChallan281(period: string) {
  return useQuery({
    queryKey: INDIA_TAX_KEYS.challan281(period),
    queryFn: () => indiaTaxApi.getChallan281(period),
    enabled: /^\d{6}$/.test(period),
  })
}

export function useRecordTdsChallan() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({
      deductionId,
      payload,
    }: {
      deductionId: number
      payload: RecordTdsChallanPayload
    }) => indiaTaxApi.recordTdsChallan(deductionId, payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: INDIA_TAX_KEYS.all })
      void qc.invalidateQueries({ queryKey: ACCOUNTING_KEYS.all })
    },
  })
}

export function useForm26q(quarter: TdsQuarter, fiscalYearId?: number) {
  return useQuery({
    queryKey: INDIA_TAX_KEYS.form26q(quarter, fiscalYearId),
    queryFn: () => indiaTaxApi.getForm26q(quarter, fiscalYearId),
  })
}

export function useYtdGstRecon(fiscalYearId?: number) {
  return useQuery({
    queryKey: INDIA_TAX_KEYS.ytdRecon(fiscalYearId),
    queryFn: () => indiaTaxApi.getYtdGstRecon(fiscalYearId),
  })
}

export function useUpsertPortalSnapshot() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (
      input:
        | { mode: 'manual'; period: string; payload: PortalSnapshotUpsertPayload }
        | {
            mode: 'file'
            period: string
            snapshotType: GstPortalSnapshotType
            file: File
            filingStatus?: GstFilingStatus
            filingDate?: string
            arn?: string
          },
    ) => {
      if (input.mode === 'manual') {
        return indiaTaxApi.upsertPortalSnapshotManual(input.period, input.payload)
      }
      return indiaTaxApi.upsertPortalSnapshotFile(input.period, input.snapshotType, input.file, {
        filingStatus: input.filingStatus,
        filingDate: input.filingDate,
        arn: input.arn,
      })
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: INDIA_TAX_KEYS.all })
    },
  })
}

export function useImportGstr2a() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ period, file }: { period: string; file: File }) =>
      indiaTaxApi.importGstr2aJson(period, file),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: INDIA_TAX_KEYS.all })
    },
  })
}

export function useGstr9Report(fiscalYearId?: number) {
  return useQuery({
    queryKey: INDIA_TAX_KEYS.gstr9(fiscalYearId),
    queryFn: () => indiaTaxApi.getGstr9(fiscalYearId),
  })
}

export function useExportGstr9Xlsx() {
  return useMutation({
    mutationFn: (fiscalYearId?: number) => indiaTaxApi.downloadGstr9Xlsx(fiscalYearId),
  })
}

export function useCaComplianceBoard(period?: string) {
  return useQuery({
    queryKey: INDIA_TAX_KEYS.caBoard(period),
    queryFn: () => indiaTaxApi.getCaComplianceBoard(period),
  })
}

export function useVendorGrades(fiscalYearId?: number) {
  return useQuery({
    queryKey: INDIA_TAX_KEYS.vendorGrades(fiscalYearId),
    queryFn: () => indiaTaxApi.getVendorGrades(fiscalYearId),
  })
}
