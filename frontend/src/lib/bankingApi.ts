import {
  ApiError,
  buildQuery,
  requestJson,
  withTenantHeaders,
  type ApiVoucherType,
  type DrCr,
  type VoucherDTO,
} from './api'

export type CsvPreset =
  | 'AUTO'
  | 'HDFC'
  | 'SBI'
  | 'ICICI'
  | 'AXIS'
  | 'GENERIC_CSV'
  | 'OFX'

export type PaymentMode = 'UPI' | 'NEFT' | 'RTGS' | 'IMPS' | 'CHEQUE' | 'OTHER'

export type StatementLineStatus =
  | 'UNRECONCILED'
  | 'PARTIAL'
  | 'RECONCILED'
  | 'IGNORED'

export type StatementSourceType = 'CSV' | 'OFX' | 'SETU_AA'

export type MatchMethod = 'AUTO_REF' | 'MANUAL' | 'SPLIT'

export interface BankAccountDTO {
  id: number
  company_id: number
  ledger_id: number
  ledger_code: string
  ledger_name: string
  bank_name: string
  account_holder_name: string
  account_number_masked: string
  ifsc_or_routing_code: string | null
  currency_code: string
  default_csv_preset: CsvPreset
  is_active: boolean
  created_at: string
  book_balance: string
  book_dr_cr: DrCr
  latest_statement_balance: string | null
  unreconciled_count: number
  reconciliation_variance: string | null
}

export interface BankAccountCreatePayload {
  ledger_id: number
  bank_name: string
  account_holder_name: string
  account_number_masked: string
  ifsc_or_routing_code?: string | null
  currency_code?: string
  default_csv_preset?: CsvPreset
}

export interface ImportStatementResponseDTO {
  bank_account_id: number
  total_parsed: number
  inserted_rows: number
  skipped_duplicates: number
  auto_reconciled: number
}

export interface MatchAllocationDTO {
  id: number
  statement_line_id: number
  voucher_line_id: number
  voucher_id: number
  voucher_number: string
  voucher_type: ApiVoucherType
  voucher_date: string
  voucher_narration: string
  matched_amount: string
  match_method: MatchMethod
  confidence_score: number
  matched_at: string
}

export interface BankStatementLineDTO {
  id: number
  company_id: number
  bank_account_id: number
  txn_date: string
  value_date: string | null
  narration: string
  raw_ref_no: string
  extracted_ref: string | null
  payment_mode: PaymentMode | null
  withdrawal: string
  deposit: string
  closing_balance: string | null
  allocated_amount: string
  status: StatementLineStatus
  source_type: StatementSourceType
  row_hash: string
  imported_at: string
  line_amount: string
  remaining_amount: string
  best_suggestion_score: number | null
  matches: MatchAllocationDTO[]
}

export interface StatementLinesPageDTO {
  total_count: number
  unreconciled_count: number
  partial_count: number
  reconciled_count: number
  ignored_count: number
  items: BankStatementLineDTO[]
}

export interface MatchCandidateDTO {
  voucher_line_id: number
  voucher_id: number
  voucher_number: string
  voucher_type: ApiVoucherType
  voucher_date: string
  reference_no: string | null
  narration: string
  counterparty_name: string
  line_amount: string
  already_allocated: string
  remaining_amount: string
  score: number
  match_reasons: string[]
}

export interface SuggestedRuleDTO {
  rule_id: number
  rule_name: string
  priority: number
  target_ledger_id: number
  target_ledger_name: string
  explanation: string
  default_gst_rate: string | null
}

export interface LineSuggestionsDTO {
  statement_line_id: number
  suggestions: MatchCandidateDTO[]
  open_book_lines: MatchCandidateDTO[]
  suggested_rule?: SuggestedRuleDTO | null
}

export interface AutoReconcileResponseDTO {
  bank_account_id: number
  matched_count: number
  skipped_ambiguous: number
  matched_ids: number[]
}

export interface AllocateMatchesPayload {
  statement_line_id: number
  allocations: Array<{
    voucher_line_id: number
    matched_amount: string
  }>
}

export interface QuickAddOffsetLinePayload {
  ledger_id: number
  debit_amount: string
  credit_amount: string
  line_narration?: string | null
}

export interface QuickAddVoucherPayload {
  voucher_type: 'PAYMENT' | 'RECEIPT' | 'CONTRA'
  voucher_date?: string | null
  reference_no?: string | null
  narration?: string | null
  offset_lines: QuickAddOffsetLinePayload[]
}

export interface QuickAddVoucherResponseDTO {
  voucher: VoucherDTO
  statement_line: BankStatementLineDTO
}

export interface BrsBookItemDTO {
  voucher_line_id: number
  voucher_id: number
  voucher_date: string
  voucher_number: string
  voucher_type: ApiVoucherType
  particulars: string
  reference_no: string | null
  narration: string
  amount: string
}

export interface BrsStatementItemDTO {
  statement_line_id: number
  txn_date: string
  narration: string
  extracted_ref: string | null
  payment_mode: PaymentMode | null
  amount: string
}

export interface BrsReportDTO {
  bank_account_id: number
  bank_name: string
  account_number_masked: string
  ifsc_or_routing_code: string | null
  ledger_code: string
  ledger_name: string
  as_of_date: string
  books_balance: string
  books_balance_dr_cr: DrCr
  books_balance_signed: string
  uncleared_payments: BrsBookItemDTO[]
  total_uncleared_payments: string
  uncleared_deposits: BrsBookItemDTO[]
  total_uncleared_deposits: string
  direct_bank_credits: BrsStatementItemDTO[]
  total_direct_bank_credits: string
  direct_bank_debits: BrsStatementItemDTO[]
  total_direct_bank_debits: string
  computed_bank_balance: string
  statement_closing_balance: string | null
  latest_statement_date: string | null
  reconciliation_variance: string | null
  is_reconciled: boolean
  ignored_lines_count: number
}

const STRICT_NUMERIC_REGEX = /^-?\d+(?:\.\d+)?$/

/**
 * Mirrors backend spreadsheet formula-injection protection (=, +, -, @, tab, CR).
 */
export function sanitizeCsvCell(value: string, isNumeric = false): string {
  if (!value) return ''
  if (isNumeric && STRICT_NUMERIC_REGEX.test(value.trim())) {
    return value.trim()
  }
  if (/^[=+\-@\t\r]/.test(value)) {
    return `'${value}`
  }
  if (/^\s*[=+@]/.test(value)) {
    return `'${value}`
  }
  return value
}

async function parseErrorResponse(res: Response): Promise<ApiError> {
  let message = `Request failed (${res.status})`
  let errorCode: string | undefined
  let details: Record<string, unknown> | undefined
  try {
    const payload = (await res.json()) as {
      message?: string
      error_code?: string
      details?: Record<string, unknown>
      detail?: string | Array<{ msg?: string }>
    }
    if (payload.message) {
      message = payload.message
      errorCode = payload.error_code
      details = payload.details
    } else if (typeof payload.detail === 'string') {
      message = payload.detail
    } else if (Array.isArray(payload.detail) && payload.detail.length > 0) {
      message = payload.detail.map((d) => d.msg ?? 'Validation error').join('; ')
    }
  } catch {
    // Keep fallback status message
  }
  return new ApiError(message, res.status, errorCode, details)
}

export const bankingApi = {
  getAccounts: () => requestJson<BankAccountDTO[]>('/banking/accounts'),

  createAccount: (payload: BankAccountCreatePayload) =>
    requestJson<BankAccountDTO>('/banking/accounts', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  importCsv: async (
    accountId: number,
    options: {
      file: File
      preset?: CsvPreset
      autoReconcile?: boolean
      dateWindowDays?: number
    },
  ): Promise<ImportStatementResponseDTO> => {
    const formData = new FormData()
    formData.append('file', options.file)
    if (options.preset) formData.append('preset', options.preset)
    formData.append('auto_reconcile', String(options.autoReconcile ?? false))
    if (options.dateWindowDays !== undefined) {
      formData.append('date_window_days', String(options.dateWindowDays))
    }

    const res = await fetch(`/api/v1/banking/accounts/${accountId}/import-csv`, {
      method: 'POST',
      headers: withTenantHeaders(),
      body: formData,
    })
    if (!res.ok) {
      throw await parseErrorResponse(res)
    }
    return (await res.json()) as ImportStatementResponseDTO
  },

  getStatementLines: (
    accountId: number,
    params?: {
      status?: StatementLineStatus
      from_date?: string
      to_date?: string
      search?: string
    },
  ) =>
    requestJson<StatementLinesPageDTO>(
      `/banking/accounts/${accountId}/statement-lines${buildQuery(params ?? {})}`,
    ),

  getSuggestions: (
    accountId: number,
    params?: { statement_line_id?: number; date_window_days?: number },
  ) =>
    requestJson<LineSuggestionsDTO[]>(
      `/banking/accounts/${accountId}/suggestions${buildQuery(params ?? {})}`,
    ),

  autoReconcile: (accountId: number, dateWindowDays = 3) =>
    requestJson<AutoReconcileResponseDTO>(
      `/banking/accounts/${accountId}/auto-reconcile`,
      {
        method: 'POST',
        body: JSON.stringify({ date_window_days: dateWindowDays }),
      },
    ),

  allocateMatches: (payload: AllocateMatchesPayload) =>
    requestJson<BankStatementLineDTO>('/banking/matches', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  unmatchAllocation: (matchId: number) =>
    requestJson<BankStatementLineDTO>(`/banking/matches/${matchId}`, {
      method: 'DELETE',
    }),

  quickAddVoucher: (statementLineId: number, payload: QuickAddVoucherPayload) =>
    requestJson<QuickAddVoucherResponseDTO>(
      `/banking/statement-lines/${statementLineId}/quick-add`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      },
    ),

  toggleIgnoreLine: (statementLineId: number, isIgnored: boolean) =>
    requestJson<BankStatementLineDTO>(
      `/banking/statement-lines/${statementLineId}/ignore`,
      {
        method: 'PATCH',
        body: JSON.stringify({ is_ignored: isIgnored }),
      },
    ),

  getBrsReport: (accountId: number, params?: { as_of_date?: string }) =>
    requestJson<BrsReportDTO>(
      `/banking/accounts/${accountId}/brs${buildQuery(params ?? {})}`,
    ),

  downloadBrsCsv: async (accountId: number, asOfDate?: string): Promise<void> => {
    const qs = buildQuery({ as_of_date: asOfDate })
    const res = await fetch(`/api/v1/banking/accounts/${accountId}/brs/export-csv${qs}`, {
      headers: withTenantHeaders(),
    })
    if (!res.ok) {
      throw await parseErrorResponse(res)
    }
    const blob = await res.blob()
    const disposition = res.headers.get('Content-Disposition') ?? ''
    const match = disposition.match(/filename="([^"]+)"/)
    const filename = match?.[1] ?? `brs_${asOfDate ?? 'report'}.csv`

    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = filename
    document.body.appendChild(link)
    link.click()
    link.remove()
    URL.revokeObjectURL(url)
  },
}
