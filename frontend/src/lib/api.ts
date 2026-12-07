import { apiUrl, emitUnauthorized, getAuthToken } from './auth'

export type AccountNature = 'ASSET' | 'LIABILITY' | 'EQUITY' | 'INCOME' | 'EXPENSE'
export type DrCr = 'DR' | 'CR'
export type ApiVoucherType =
  | 'CONTRA'
  | 'PAYMENT'
  | 'RECEIPT'
  | 'JOURNAL'
  | 'SALES'
  | 'PURCHASE'
  | 'CREDIT_NOTE'
  | 'DEBIT_NOTE'
  | 'TAX_SETOFF'
export type ApiVoucherStatus = 'DRAFT' | 'POSTED' | 'CANCELLED'

export interface FiscalYearDTO {
  id: number
  company_id: number
  label: string
  start_date: string
  end_date: string
  is_locked: boolean
  lock_date?: string | null
  is_closed?: boolean
}

export interface CompanyContextDTO {
  id: number
  name: string
  legal_name: string
  country_code: string
  state_code: string
  gstin: string | null
  address?: string | null
  base_currency: string
  number_format: string
  fy_start_month: number
  active_fiscal_year: FiscalYearDTO
}

export interface CompanyListItemDTO {
  id: number
  name: string
  legal_name: string
  gstin: string | null
  state_code: string
  address?: string | null
  base_currency: string
  number_format: string
  active_fiscal_year: FiscalYearDTO
}

export interface CompanyCreatePayload {
  name: string
  legal_name: string
  gstin?: string | null
  state_code: string
  fy_start_year: number
  address?: string | null
}

export interface FiscalYearCarryForwardDTO {
  source_fy_id: number
  target_fy_id: number
  opening_voucher_id: number
  opening_voucher_number: string
  net_profit_transferred: string
  total_opening_dr: string
  total_opening_cr: string
  difference: string
}

export interface AccountGroupDTO {
  id: number
  company_id: number
  code: string
  name: string
  parent_id: number | null
  nature: AccountNature
  is_primary: boolean
  affects_gross_profit: boolean
  display_order: number
  ledger_count: number
  closing_balance: string
  closing_dr_cr: DrCr
}

export interface LedgerDTO {
  id: number
  company_id: number
  group_id: number
  group_name: string
  group_nature: AccountNature
  code: string
  name: string
  opening_balance: string
  opening_dr_cr: DrCr
  closing_balance: string
  closing_dr_cr: DrCr
  party_gstin: string | null
  party_state_code: string | null
  party_pan?: string | null
  party_phone?: string | null
  deductee_type?: 'INDIVIDUAL_HUF' | 'COMPANY_OTHER'
  default_tds_section_id?: number | null
  credit_days: number
  is_msme_vendor?: boolean
  msme_udyam_no?: string | null
  msme_payment_terms_days?: number | null
  is_system_ledger: boolean
  is_active: boolean
}

export interface LedgerCreatePayload {
  group_id: number
  code: string
  name: string
  opening_balance: string
  opening_dr_cr: DrCr
  party_gstin?: string | null
  party_state_code?: string | null
  party_pan?: string | null
  party_phone?: string | null
  deductee_type?: 'INDIVIDUAL_HUF' | 'COMPANY_OTHER'
  default_tds_section_id?: number | null
  credit_days?: number
  is_msme_vendor?: boolean
  msme_udyam_no?: string | null
  msme_payment_terms_days?: number | null
}

export type InvoiceTemplateLayout = 'CLASSIC_GST' | 'CLEAN_MODERN' | 'COMPACT_SERVICE'
export type InvoiceTemplateHeaderStyle = 'MONOCHROME' | 'SUBTLE_SLATE' | 'CLASSIC_BORDERED'

export interface InvoiceTemplateConfigDTO {
  layout: InvoiceTemplateLayout
  header_style: InvoiceTemplateHeaderStyle
  bank_name: string | null
  bank_ifsc: string | null
  bank_account_masked: string | null
  bank_branch: string | null
  upi_vpa: string | null
  upi_payee_name: string | null
  logo_data_url: string | null
  signatory_title: string
  terms_and_conditions: string | null
  show_hsn: boolean
  show_uqc: boolean
  show_discount: boolean
  show_upi_qr: boolean
  show_bank_details: boolean
  show_batch_expiry: boolean
}

export interface VoucherLineDTO {
  id: number
  ledger_id: number
  ledger_code: string
  ledger_name: string
  debit_amount: string
  credit_amount: string
  line_narration: string | null
}

export interface VoucherDTO {
  id: number
  company_id: number
  fiscal_year_id: number
  voucher_number: string
  voucher_type: ApiVoucherType
  voucher_date: string
  reference_no: string | null
  narration: string
  status: ApiVoucherStatus
  reversed_voucher_id: number | null
  version_seq?: number
  invoice_id?: number | null
  particulars: string
  total_debit: string
  total_credit: string
  created_at: string
  updated_at: string
  lines: VoucherLineDTO[]
}

export interface VoucherUpdatePayload {
  expected_version_seq: number
  edit_reason: string
  voucher_date: string
  reference_no?: string | null
  narration: string
  lines: Array<{
    ledger_id?: number
    account_code?: string
    debit_amount: string
    credit_amount: string
    line_narration?: string | null
  }>
}

export type AuditEntityType =
  | 'VOUCHER'
  | 'INVOICE'
  | 'LEDGER'
  | 'FISCAL_YEAR'
  | 'GST_PORTAL_SNAPSHOT'
export type AuditActionType = 'CREATE' | 'UPDATE' | 'CANCEL' | 'LOCK' | 'RECLASSIFY'

export interface AuditFieldDiffDTO {
  field: string
  label: string
  old: unknown
  new: unknown
}

export interface AuditLogEntryDTO {
  id: number
  audit_uuid: string
  company_id: number
  entity_type: AuditEntityType
  entity_id: number
  entity_ref: string
  version_seq: number
  action_type: AuditActionType
  actor_name: string
  edit_reason: string | null
  effective_date: string | null
  logged_at_utc: string
  before_snapshot: Record<string, unknown> | null
  after_snapshot: Record<string, unknown>
  field_diffs: AuditFieldDiffDTO[]
  prev_record_hash: string
  record_hash: string
}

export interface AuditLogPageDTO {
  total: number
  limit: number
  offset: number
  items: AuditLogEntryDTO[]
}

export interface AuditChainVerifyDTO {
  valid: boolean
  total_entries: number
  first_broken_id: number | null
  verified_at_utc: string
}

export interface VoucherCreatePayload {
  voucher_type: ApiVoucherType
  voucher_date: string
  voucher_number?: string | null
  reference_no?: string | null
  narration: string
  status?: ApiVoucherStatus
  lines: Array<{
    ledger_id?: number
    account_code?: string
    debit_amount: string
    credit_amount: string
    line_narration?: string | null
  }>
}

export interface VoucherCancelResponseDTO {
  original_voucher: VoucherDTO
  reversal_voucher: VoucherDTO | null
  action: 'CANCELLED' | 'REVERSED'
}

export interface DashboardKPIsDTO {
  company_name: string
  fiscal_year_label: string
  cash_and_bank_balance: string
  cash_and_bank_dr_cr: DrCr
  sundry_debtors: string
  sundry_debtors_dr_cr: DrCr
  sundry_creditors: string
  sundry_creditors_dr_cr: DrCr
  net_gst_position: string
  net_gst_dr_cr: DrCr
  total_vouchers: number
  posted_vouchers: number
  draft_vouchers: number
  cancelled_vouchers: number
  trial_balance_balanced: boolean
}

export interface DayBookReportDTO {
  from_date: string | null
  to_date: string | null
  total_count: number
  posted_count: number
  excluded_count: number
  posted_total_debit: string
  posted_total_credit: string
  vouchers: VoucherDTO[]
}

export interface LedgerStatementRowDTO {
  voucher_id: number
  voucher_date: string
  voucher_number: string
  voucher_type: ApiVoucherType
  particulars: string
  reference_no: string | null
  narration: string
  debit_amount: string
  credit_amount: string
  running_balance: string
  running_dr_cr: DrCr
}

export interface LedgerStatementDTO {
  ledger_id: number
  ledger_code: string
  ledger_name: string
  group_name: string
  group_nature: AccountNature
  from_date: string
  to_date: string
  opening_balance: string
  opening_dr_cr: DrCr
  period_debit: string
  period_credit: string
  closing_balance: string
  closing_dr_cr: DrCr
  entries: LedgerStatementRowDTO[]
}

export interface TrialBalanceRowDTO {
  ledger_id: number
  ledger_code: string
  ledger_name: string
  group_id: number
  group_name: string
  nature: AccountNature
  opening_debit: string
  opening_credit: string
  period_debit: string
  period_credit: string
  closing_debit: string
  closing_credit: string
}

export interface TrialBalanceGroupSummaryDTO {
  group_id: number
  group_name: string
  nature: AccountNature
  opening_debit: string
  opening_credit: string
  period_debit: string
  period_credit: string
  closing_debit: string
  closing_credit: string
}

export interface TrialBalanceReportDTO {
  from_date: string
  to_date: string
  rows: TrialBalanceRowDTO[]
  groups: TrialBalanceGroupSummaryDTO[]
  total_opening_debit: string
  total_opening_credit: string
  total_period_debit: string
  total_period_credit: string
  total_debit: string
  total_credit: string
  difference: string
  is_balanced: boolean
}

export interface StatementLineItemDTO {
  ledger_id: number
  ledger_code: string
  ledger_name: string
  group_name: string
  amount: string
}

export interface ProfitLossReportDTO {
  from_date: string
  to_date: string
  direct_income: StatementLineItemDTO[]
  direct_expenses: StatementLineItemDTO[]
  total_direct_income: string
  total_direct_expenses: string
  gross_profit: string
  indirect_income: StatementLineItemDTO[]
  indirect_expenses: StatementLineItemDTO[]
  total_indirect_income: string
  total_indirect_expenses: string
  net_profit: string
}

export interface BalanceSheetSectionGroupDTO {
  group_id: number
  group_name: string
  nature: AccountNature
  total: string
  ledgers: StatementLineItemDTO[]
}

export interface BalanceSheetReportDTO {
  as_of_date: string
  assets: BalanceSheetSectionGroupDTO[]
  liabilities: BalanceSheetSectionGroupDTO[]
  equity: BalanceSheetSectionGroupDTO[]
  current_period_net_profit: string
  total_assets: string
  total_liabilities: string
  total_equity: string
  total_liabilities_and_equity: string
  difference: string
  is_balanced: boolean
}

export class ApiError extends Error {
  readonly status: number
  readonly errorCode?: string
  readonly details?: Record<string, unknown>

  constructor(
    message: string,
    status: number,
    errorCode?: string,
    details?: Record<string, unknown>,
  ) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.errorCode = errorCode
    this.details = details
  }
}

const API_BASE = '/api/v1'
export const ACTIVE_COMPANY_STORAGE_KEY = 'lp_active_company_id'

export function getActiveCompanyId(): number | null {
  try {
    const raw = window.localStorage.getItem(ACTIVE_COMPANY_STORAGE_KEY)
    if (!raw) return null
    const parsed = Number.parseInt(raw, 10)
    return Number.isFinite(parsed) && parsed > 0 ? parsed : null
  } catch {
    return null
  }
}

export function setActiveCompanyId(companyId: number | null): void {
  try {
    if (companyId === null) {
      window.localStorage.removeItem(ACTIVE_COMPANY_STORAGE_KEY)
    } else {
      window.localStorage.setItem(ACTIVE_COMPANY_STORAGE_KEY, String(companyId))
    }
  } catch {
    // Ignore storage quota/privacy mode errors
  }
}

export function withTenantHeaders(headers?: HeadersInit): Headers {
  const merged = new Headers(headers)
  const cid = getActiveCompanyId()
  if (cid !== null && !merged.has('X-Company-Id')) {
    merged.set('X-Company-Id', String(cid))
  }
  const token = getAuthToken()
  if (token && !merged.has('Authorization')) {
    merged.set('Authorization', `Bearer ${token}`)
  }
  return merged
}

export async function authorizedFetch(
  path: string,
  init?: RequestInit,
): Promise<Response> {
  const headers = withTenantHeaders(init?.headers)
  if (!headers.has('Content-Type') && init?.body && !(init.body instanceof FormData)) {
    headers.set('Content-Type', 'application/json')
  }
  const normalized =
    path.startsWith('http://') || path.startsWith('https://')
      ? path
      : apiUrl(path.startsWith(API_BASE) ? path : `${API_BASE}${path.startsWith('/') ? path : `/${path}`}`)
  const res = await fetch(normalized, {
    ...init,
    headers,
  })
  if (res.status === 401 && headers.has('Authorization')) {
    emitUnauthorized()
  }
  return res
}

export function buildQuery(
  params: Record<string, string | number | boolean | undefined | null>,
): string {
  const qs = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== '') {
      qs.set(k, String(v))
    }
  }
  const encoded = qs.toString()
  return encoded ? `?${encoded}` : ''
}

export async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await authorizedFetch(path, init)

  if (!res.ok) {
    let message = `Request failed (${res.status})`
    let errorCode: string | undefined
    let details: Record<string, unknown> | undefined
    try {
      const payload = (await res.json()) as {
        message?: string
        error_code?: string
        details?: Record<string, unknown>
        detail?:
          | string
          | { message?: string; error_code?: string }
          | Array<{ msg?: string; loc?: Array<string | number> }>
      }
      if (payload.message) {
        message = payload.message
        errorCode = payload.error_code
        details = payload.details
      } else if (typeof payload.detail === 'object' && payload.detail !== null && !Array.isArray(payload.detail)) {
        message = payload.detail.message ?? message
        errorCode = payload.detail.error_code
      } else if (typeof payload.detail === 'string') {
        message = payload.detail
      } else if (Array.isArray(payload.detail) && payload.detail.length > 0) {
        message = payload.detail.map((d) => d.msg ?? 'Validation error').join('; ')
      }
    } catch {
      // Fall back to HTTP status text
    }
    throw new ApiError(message, res.status, errorCode, details)
  }

  return (await res.json()) as T
}

export const accountingApi = {
  getCompanyContext: () => requestJson<CompanyContextDTO>('/company'),

  getDashboardKPIs: () => requestJson<DashboardKPIsDTO>('/reports/dashboard-kpis'),

  getAccountGroups: () => requestJson<AccountGroupDTO[]>('/account-groups'),

  getLedgers: (params?: { group_id?: number; nature?: AccountNature; search?: string }) =>
    requestJson<LedgerDTO[]>(`/ledgers${buildQuery(params ?? {})}`),

  createLedger: (payload: LedgerCreatePayload) =>
    requestJson<LedgerDTO>('/ledgers', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  getDayBook: (params?: {
    from_date?: string
    to_date?: string
    voucher_type?: ApiVoucherType
    status?: ApiVoucherStatus
    search?: string
  }) => requestJson<DayBookReportDTO>(`/reports/day-book${buildQuery(params ?? {})}`),

  createVoucher: (payload: VoucherCreatePayload) =>
    requestJson<VoucherDTO>('/vouchers', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  updateVoucher: (voucherId: number, payload: VoucherUpdatePayload) =>
    requestJson<VoucherDTO>(`/vouchers/${voucherId}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),

  cancelVoucher: (
    voucherId: number,
    options: { create_reversal?: boolean; reason?: string } = {},
  ) =>
    requestJson<VoucherCancelResponseDTO>(`/vouchers/${voucherId}/cancel`, {
      method: 'POST',
      body: JSON.stringify({
        create_reversal: options.create_reversal ?? false,
        reason: options.reason ?? null,
      }),
    }),

  getLedgerStatement: (
    ledgerId: number,
    params?: { from_date?: string; to_date?: string },
  ) =>
    requestJson<LedgerStatementDTO>(
      `/reports/ledger/${ledgerId}${buildQuery(params ?? {})}`,
    ),

  getTrialBalance: (params?: {
    from_date?: string
    to_date?: string
    include_zero?: boolean
  }) =>
    requestJson<TrialBalanceReportDTO>(
      `/reports/trial-balance${buildQuery(params ?? {})}`,
    ),

  getProfitLoss: (params?: { from_date?: string; to_date?: string }) =>
    requestJson<ProfitLossReportDTO>(
      `/reports/profit-loss${buildQuery(params ?? {})}`,
    ),

  getBalanceSheet: (params?: { as_of_date?: string }) =>
    requestJson<BalanceSheetReportDTO>(
      `/reports/balance-sheet${buildQuery(params ?? {})}`,
    ),
}

export const auditApi = {
  listAuditLogs: (params?: {
    entity_type?: AuditEntityType
    action_type?: AuditActionType
    from_date?: string
    to_date?: string
    search?: string
    limit?: number
    offset?: number
  }) => requestJson<AuditLogPageDTO>(`/audit-logs${buildQuery(params ?? {})}`),

  getEntityAuditLog: (entityType: AuditEntityType, entityId: number) =>
    requestJson<AuditLogEntryDTO[]>(`/audit-logs/${entityType}/${entityId}`),

  verifyChain: () => requestJson<AuditChainVerifyDTO>('/audit-logs/verify-chain'),

  downloadCsv: async (params?: {
    entity_type?: AuditEntityType
    action_type?: AuditActionType
    from_date?: string
    to_date?: string
    search?: string
  }) => {
    const res = await authorizedFetch(
      `/audit-logs/export-csv${buildQuery(params ?? {})}`,
    )
    if (!res.ok) {
      throw new ApiError(`Export failed (${res.status})`, res.status)
    }
    const blob = await res.blob()
    const url = window.URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = 'mca-audit-log.csv'
    document.body.appendChild(link)
    link.click()
    link.remove()
    window.URL.revokeObjectURL(url)
  },
}

export const coreApi = {
  listCompanies: () => requestJson<CompanyListItemDTO[]>('/companies'),

  createCompany: (payload: CompanyCreatePayload) =>
    requestJson<CompanyListItemDTO>('/companies', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  listFiscalYears: () => requestJson<FiscalYearDTO[]>('/fiscal-years'),

  createFiscalYear: (fyStartYear: number) =>
    requestJson<FiscalYearDTO>('/fiscal-years', {
      method: 'POST',
      body: JSON.stringify({ fy_start_year: fyStartYear }),
    }),

  lockFiscalYear: (
    fyId: number,
    payload: { lock_date?: string | null; is_closed?: boolean | null; reason?: string | null },
  ) =>
    requestJson<FiscalYearDTO>(`/fiscal-years/${fyId}/lock`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  carryForwardFiscalYear: (fyId: number, targetFiscalYearId?: number | null) =>
    requestJson<FiscalYearCarryForwardDTO>(`/fiscal-years/${fyId}/carry-forward`, {
      method: 'POST',
      body: JSON.stringify({
        target_fiscal_year_id: targetFiscalYearId ?? null,
      }),
    }),

  getInvoiceTemplate: () =>
    requestJson<InvoiceTemplateConfigDTO>('/companies/current/invoice-template'),

  updateInvoiceTemplate: (payload: InvoiceTemplateConfigDTO) =>
    requestJson<InvoiceTemplateConfigDTO>('/companies/current/invoice-template', {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
}
