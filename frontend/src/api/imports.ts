import { buildQuery, getActiveCompanyId, requestJson, withTenantHeaders } from '../lib/api'

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? '/api/v1'

export type ImportTarget = 'LEDGERS' | 'ITEMS' | 'VOUCHERS'

export interface ImportPresetDTO {
  id: number
  company_id: number
  name: string
  import_target: ImportTarget
  column_map: Record<string, string>
  created_at: string
}

export interface CellValidationIssueDTO {
  row_number: number
  field: string
  message: string
}

export interface MissingMasterPreviewDTO {
  name: string
  suggested_group: string | null
  uqc_code: string | null
  reason: string
}

export interface BulkImportRowPreviewDTO {
  row_number: number
  status: 'VALID' | 'WARNING' | 'ERROR'
  parsed_data: Record<string, unknown>
  errors: CellValidationIssueDTO[]
  warnings: string[]
}

export interface BulkImportDryRunResponseDTO {
  import_target: ImportTarget
  headers: string[]
  suggested_column_map: Record<string, string>
  total_rows: number
  valid_count: number
  warning_count: number
  error_count: number
  can_commit: boolean
  missing_ledgers: MissingMasterPreviewDTO[]
  missing_items: MissingMasterPreviewDTO[]
  rows: BulkImportRowPreviewDTO[]
}

export interface BulkImportCommitResponseDTO {
  import_target: ImportTarget
  created_count: number
  auto_created_ledgers_count: number
  auto_created_items_count: number
  created_ids: number[]
  audit_log_id: number
}

export interface BatchRecategorizeRequestDTO {
  voucher_ids: number[]
  from_ledger_id: number
  to_ledger_id: number
  edit_reason: string
  skip_locked?: boolean
}

export interface BatchRecategorizeBlockedItemDTO {
  voucher_id: number
  voucher_number: string
  reason_code: string
  message: string
}

export interface BatchRecategorizeResponseDTO {
  updated_count: number
  updated_voucher_ids: number[]
  skipped_count: number
  skipped: BatchRecategorizeBlockedItemDTO[]
  from_ledger_name: string
  to_ledger_name: string
  audit_events_written: number
}

async function parseUploadError(res: Response): Promise<Error> {
  let msg = `Request failed (${res.status})`
  try {
    const body = (await res.json()) as { message?: string; detail?: string }
    if (body.message) msg = body.message
    else if (typeof body.detail === 'string') msg = body.detail
  } catch {
    // ignore parse failure
  }
  return new Error(msg)
}

export const importsApi = {
  getActiveCompanyId,

  listPresets: (importTarget?: ImportTarget) =>
    requestJson<ImportPresetDTO[]>(
      `/imports/presets${buildQuery({ import_target: importTarget })}`,
    ),

  createPreset: (payload: {
    name: string
    import_target: ImportTarget
    column_map: Record<string, string>
  }) =>
    requestJson<ImportPresetDTO>('/imports/presets', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  deletePreset: async (presetId: number): Promise<void> => {
    const res = await fetch(`${API_BASE}/imports/presets/${presetId}`, {
      method: 'DELETE',
      headers: withTenantHeaders(),
    })
    if (!res.ok) throw await parseUploadError(res)
  },

  dryRunImport: async ({
    file,
    importTarget,
    columnMap,
    autoCreateMasters,
  }: {
    file: File
    importTarget: ImportTarget
    columnMap: Record<string, string>
    autoCreateMasters: boolean
  }): Promise<BulkImportDryRunResponseDTO> => {
    const fd = new FormData()
    fd.append('file', file)
    fd.append('import_target', importTarget)
    fd.append('column_map_json', JSON.stringify(columnMap))
    fd.append('auto_create_masters', autoCreateMasters ? 'true' : 'false')
    const res = await fetch(`${API_BASE}/imports/dry-run`, {
      method: 'POST',
      headers: withTenantHeaders(),
      body: fd,
    })
    if (!res.ok) throw await parseUploadError(res)
    return (await res.json()) as BulkImportDryRunResponseDTO
  },

  commitImport: async ({
    file,
    importTarget,
    columnMap,
    autoCreateMasters,
  }: {
    file: File
    importTarget: ImportTarget
    columnMap: Record<string, string>
    autoCreateMasters: boolean
  }): Promise<BulkImportCommitResponseDTO> => {
    const fd = new FormData()
    fd.append('file', file)
    fd.append('import_target', importTarget)
    fd.append('column_map_json', JSON.stringify(columnMap))
    fd.append('auto_create_masters', autoCreateMasters ? 'true' : 'false')
    const res = await fetch(`${API_BASE}/imports/commit`, {
      method: 'POST',
      headers: withTenantHeaders(),
      body: fd,
    })
    if (!res.ok) throw await parseUploadError(res)
    return (await res.json()) as BulkImportCommitResponseDTO
  },

  batchRecategorize: (payload: BatchRecategorizeRequestDTO) =>
    requestJson<BatchRecategorizeResponseDTO>('/vouchers/batch-recategorize', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
}
