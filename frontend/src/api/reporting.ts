import { buildQuery, getActiveCompanyId, withTenantHeaders } from '../lib/api'

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? '/api/v1'

export type ColumnarRegisterType = 'SALES' | 'PURCHASE' | 'CREDIT_NOTE' | 'DEBIT_NOTE' | 'LEDGER'

export type ExportReportType =
  | 'COLUMNAR'
  | 'LEDGER_STATEMENT'
  | 'DAY_BOOK'
  | 'TRIAL_BALANCE'
  | 'PROFIT_LOSS'
  | 'BALANCE_SHEET'
  | 'YTD_GST_RECON'

export type ExportFormatType = 'XLSX' | 'CSV'

export type ExportPresetType =
  | 'GST_COLUMNAR'
  | 'CA_AUDIT_DETAILED'
  | 'PARTY_CONFIRMATION'
  | 'CUSTOM'

export type ExportDetailMode = 'CONDENSED' | 'DETAILED'

export interface ColumnarDynamicColumnDTO {
  key: string
  ledger_id: number | null
  ledger_code: string | null
  label: string
  category: 'INCOME_EXPENSE' | 'TAX' | 'ROUNDING' | 'OTHER'
}

export interface ColumnarRegisterRowDTO {
  voucher_id: number
  voucher_date: string
  voucher_number: string
  voucher_type: string
  party_ledger_id: number | null
  party_name: string
  party_gstin: string | null
  party_pan: string | null
  ref_no: string | null
  place_of_supply: string | null
  quantity_summary: string | null
  total_quantity: string
  narration: string | null
  gstr2b_status: string | null
  taxable_value: string
  dynamic_values: Record<string, string>
  gross_total: string
}

export interface ColumnarRegisterTotalsDTO {
  taxable_value: string
  dynamic_totals: Record<string, string>
  gross_total: string
  row_count: number
}

export interface ColumnarRegisterResponseDTO {
  company_id: number
  register_type: ColumnarRegisterType
  ledger_id: number | null
  ledger_name: string | null
  from_date: string | null
  to_date: string | null
  dynamic_columns: ColumnarDynamicColumnDTO[]
  rows: ColumnarRegisterRowDTO[]
  totals: ColumnarRegisterTotalsDTO
}

export interface ColumnarRegisterQueryParams {
  register_type: ColumnarRegisterType
  ledger_id?: number | null
  from_date?: string
  to_date?: string
  include_gstin?: boolean
  include_pan?: boolean
  include_ref_no?: boolean
  include_pos?: boolean
  include_qty?: boolean
  include_narration?: boolean
  include_gstr2b_status?: boolean
}

export interface ReportExportRequestDTO {
  report_type: ExportReportType
  format: ExportFormatType
  preset: ExportPresetType
  from_date?: string | null
  to_date?: string | null
  fiscal_year_id?: number | null
  register_type?: ColumnarRegisterType | null
  ledger_id?: number | null
  voucher_type?: string | null
  status?: string | null
  search?: string | null
  condensed_vs_detailed: ExportDetailMode
  show_narration: boolean
  show_voucher_no: boolean
  show_running_balance: boolean
  show_opening_balance: boolean
  show_party_gstin: boolean
  show_party_pan: boolean
  show_qty: boolean
  show_gstr2b_status: boolean
  include_zero_balances: boolean
}

export interface AuditPackExportRequestDTO {
  group_id?: number | null
  ledger_ids?: number[] | null
  from_date?: string | null
  to_date?: string | null
  include_narration: boolean
  include_zero_ledgers: boolean
}

export function triggerBinaryDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

function parseFilenameFromHeader(headerValue: string | null, fallbackName: string): string {
  if (!headerValue) return fallbackName
  const utfMatch = /filename\*=UTF-8''([^;]+)/i.exec(headerValue)
  if (utfMatch?.[1]) {
    try {
      return decodeURIComponent(utfMatch[1].trim())
    } catch {
      return utfMatch[1].trim()
    }
  }
  const plainMatch = /filename="?([^";]+)"?/i.exec(headerValue)
  return plainMatch?.[1]?.trim() || fallbackName
}

async function fetchJsonWithTenant<T>(path: string): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    headers: withTenantHeaders({ Accept: 'application/json' }),
  })
  if (!response.ok) {
    let message = `Request failed (${response.status})`
    try {
      const data = (await response.json()) as { detail?: string }
      if (data.detail) message = data.detail
    } catch {
      // ignore non-JSON errors
    }
    throw new Error(message)
  }
  return (await response.json()) as T
}

async function postBinaryDownload(
  path: string,
  payload: unknown,
  fallbackFilename: string,
): Promise<string> {
  const response = await fetch(`${API_BASE}${path}`, {
    method: 'POST',
    headers: withTenantHeaders({
      'Content-Type': 'application/json',
      Accept: 'application/octet-stream',
    }),
    body: JSON.stringify(payload),
  })
  if (!response.ok) {
    let message = `Export failed (${response.status})`
    try {
      const data = (await response.json()) as { detail?: string }
      if (data.detail) message = data.detail
    } catch {
      // ignore non-JSON errors
    }
    throw new Error(message)
  }
  const blob = await response.blob()
  const filename = parseFilenameFromHeader(
    response.headers.get('Content-Disposition'),
    fallbackFilename,
  )
  triggerBinaryDownload(blob, filename)
  return filename
}

export const reportingApi = {
  getActiveCompanyId,

  getColumnarRegister(params: ColumnarRegisterQueryParams): Promise<ColumnarRegisterResponseDTO> {
    const query = buildQuery({
      register_type: params.register_type,
      ledger_id: params.ledger_id ?? undefined,
      from_date: params.from_date,
      to_date: params.to_date,
      include_gstin: params.include_gstin ?? true,
      include_pan: params.include_pan ?? false,
      include_ref_no: params.include_ref_no ?? true,
      include_pos: params.include_pos ?? true,
      include_qty: params.include_qty ?? false,
      include_narration: params.include_narration ?? false,
      include_gstr2b_status: params.include_gstr2b_status ?? false,
    })
    return fetchJsonWithTenant<ColumnarRegisterResponseDTO>(`/reports/columnar-register${query}`)
  },

  exportReport(payload: ReportExportRequestDTO): Promise<string> {
    const ext = payload.format === 'CSV' ? 'csv' : 'xlsx'
    const fallback = `ledgerprime-${payload.report_type.toLowerCase()}.${ext}`
    return postBinaryDownload('/reports/export', payload, fallback)
  },

  exportAuditPack(payload: AuditPackExportRequestDTO): Promise<string> {
    return postBinaryDownload('/reports/audit-pack-xlsx', payload, 'ledgerprime-audit-pack.xlsx')
  },
}
