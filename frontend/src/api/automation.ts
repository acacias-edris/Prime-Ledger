import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ApiError,
  buildQuery,
  coreApi,
  requestJson,
  withTenantHeaders,
  type ApiVoucherType,
  type AuditLogEntryDTO,
  type CompanyCreatePayload,
  type VoucherDTO,
} from '../lib/api'
import { ACCOUNTING_KEYS } from '../hooks/useAccounting'

export type RuleDirection = 'DEBIT' | 'CREDIT' | 'ANY'
export type RuleMatchField = 'NARRATION' | 'REFERENCE' | 'ANY'
export type RuleMatchOperator = 'CONTAINS' | 'STARTS_WITH' | 'EXACT' | 'REGEX'
export type RecurringFrequency = 'DAILY' | 'WEEKLY' | 'MONTHLY' | 'QUARTERLY' | 'ANNUAL'
export type OcrDocumentStatus =
  | 'UPLOADED'
  | 'NEEDS_REVIEW'
  | 'CONVERTED'
  | 'FAILED'
  | 'ARCHIVED'

export const MANUAL_ONLY_RULES_KEY = 'lp_manual_only_rules'

export function isManualOnlyRulesMode(): boolean {
  try {
    return window.localStorage.getItem(MANUAL_ONLY_RULES_KEY) === '1'
  } catch {
    return false
  }
}

export function setManualOnlyRulesMode(enabled: boolean): void {
  try {
    window.localStorage.setItem(MANUAL_ONLY_RULES_KEY, enabled ? '1' : '0')
  } catch {
    // ignore storage errors
  }
}

export interface CategorizationRuleDTO {
  id: number
  company_id: number
  name: string
  priority: number
  direction: RuleDirection
  match_field: RuleMatchField
  match_operator: RuleMatchOperator
  match_pattern: string
  min_amount: string | null
  max_amount: string | null
  target_ledger_id: number
  target_ledger_name: string
  target_ledger_code: string
  default_gst_rate: string | null
  is_reverse_charge: boolean
  narration_template: string | null
  hit_count: number
  is_active: boolean
  created_at: string
}

export interface CategorizationRulePayload {
  name: string
  priority: number
  direction: RuleDirection
  match_field: RuleMatchField
  match_operator: RuleMatchOperator
  match_pattern: string
  min_amount?: string | null
  max_amount?: string | null
  target_ledger_id: number
  default_gst_rate?: string | null
  is_reverse_charge?: boolean
  narration_template?: string | null
  is_active?: boolean
}

export interface RuleDryRunPreviewDTO {
  statement_line_id: number
  bank_account_id: number
  txn_date: string
  narration: string
  amount: string
  direction: string
  rule_id: number | null
  rule_name: string
  target_ledger_id: number
  target_ledger_name: string
  explanation: string
}

export interface RuleDryRunResponseDTO {
  matched_count: number
  previews: RuleDryRunPreviewDTO[]
}

export interface RuleApplyBatchResponseDTO {
  applied_count: number
  voucher_ids: number[]
  statement_line_ids: number[]
}

export interface RecurringTemplateDTO {
  id: number
  company_id: number
  name: string
  voucher_type: ApiVoucherType
  frequency: RecurringFrequency
  interval_count: number
  day_of_month: number | null
  start_date: string
  end_date: string | null
  next_run_date: string
  last_run_date: string | null
  auto_post: boolean
  narration: string
  reference_no: string | null
  lines: Array<{
    ledger_id: number
    ledger_code?: string
    ledger_name?: string
    debit_amount: string
    credit_amount: string
    line_narration?: string | null
  }>
  total_amount: string
  is_active: boolean
  created_at: string
}

export interface RecurringTemplateCreatePayload {
  name: string
  voucher_type: 'JOURNAL' | 'PAYMENT' | 'RECEIPT' | 'SALES' | 'PURCHASE'
  frequency: RecurringFrequency
  interval_count: number
  day_of_month?: number | null
  start_date: string
  end_date?: string | null
  auto_post: boolean
  reference_no?: string | null
  narration: string
  lines: Array<{
    ledger_id: number
    debit_amount: string
    credit_amount: string
    line_narration?: string | null
  }>
}

export interface RunDueResponseDTO {
  as_of_date: string
  processed_templates: number
  created_vouchers: number
  skipped_existing: number
  voucher_ids: number[]
}

export interface ExtractedGstBillLineDTO {
  description: string
  hsn_sac_code: string
  uqc_code: string
  quantity: string
  unit_price: string
  taxable_value: string
  gst_rate: string
}

export interface ExtractedGstBillDTO {
  supplier_name: string
  supplier_gstin: string | null
  invoice_number: string
  invoice_date: string
  place_of_supply: string
  is_inter_state: boolean
  taxable_value: string
  cgst_amount: string
  sgst_amount: string
  igst_amount: string
  grand_total: string
  lines: ExtractedGstBillLineDTO[]
}

export interface OcrDocumentDTO {
  id: number
  company_id: number
  file_name: string
  mime_type: string
  file_size_bytes: number
  file_sha256: string
  status: OcrDocumentStatus
  ocr_provider: 'MOCK' | 'EXTERNAL_VISION'
  confidence_score: string | null
  error_message: string | null
  linked_voucher_id: number | null
  linked_invoice_id: number | null
  preview_url: string
  extracted: ExtractedGstBillDTO | null
  created_at: string
}

export interface OcrCreateDraftPayload {
  vendor_ledger_id: number
  expense_ledger_id: number
  voucher_date?: string | null
  narration?: string | null
}

export interface OcrCreateDraftResponseDTO {
  document: OcrDocumentDTO
  voucher: VoucherDTO
}

export interface IntegrationsStatusDTO {
  integrations: Array<{
    key: string
    label: string
    mode: string
    configured: boolean
    description: string
  }>
}

export interface SetuSyncResponseDTO {
  bank_account_id: number
  source_type: string
  inserted_rows: number
  skipped_duplicates: number
  mode: string
}

export interface GspGstinLookupDTO {
  gstin: string
  legal_name: string
  trade_name: string
  state_code: string
  status: string
  taxpayer_type: string
  registration_date: string
  mode: string
}

export interface VoucherXRayDTO {
  voucher: VoucherDTO
  ocr_document: {
    id: number
    file_name: string
    mime_type: string
    status: OcrDocumentStatus
    confidence_score: string | null
    preview_url: string
    extracted: ExtractedGstBillDTO | null
  } | null
  audit_history: AuditLogEntryDTO[]
  gstr2b_status: {
    record_id: number
    return_period: string
    match_status: string
    supplier_gstin: string
    invoice_no: string
    portal_taxable_value: string
    books_taxable_value: string
    ims_action: string
  } | null
  recurring_template: {
    id: number
    name: string
    frequency: RecurringFrequency
    next_run_date: string
  } | null
}

export const AUTOMATION_KEYS = {
  companies: ['core-companies'] as const,
  fiscalYears: ['core-fiscal-years'] as const,
  rules: ['automation-rules'] as const,
  recurring: ['automation-recurring'] as const,
  ocrDocs: (status?: OcrDocumentStatus) =>
    ['automation-ocr-docs', status ?? 'ALL'] as const,
  integrationsStatus: ['automation-integrations-status'] as const,
  xray: (voucherId: number | null) => ['voucher-xray', voucherId] as const,
}

export const automationApi = {
  listRules: () => requestJson<CategorizationRuleDTO[]>('/automation/rules'),
  createRule: (payload: CategorizationRulePayload) =>
    requestJson<CategorizationRuleDTO>('/automation/rules', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateRule: (ruleId: number, payload: Partial<CategorizationRulePayload>) =>
    requestJson<CategorizationRuleDTO>(`/automation/rules/${ruleId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  deleteRule: (ruleId: number) =>
    requestJson<{ id: number; is_active: boolean }>(`/automation/rules/${ruleId}`, {
      method: 'DELETE',
    }),
  dryRunRules: (payload: {
    rule_id?: number | null
    bank_account_id?: number | null
    draft_rule?: CategorizationRulePayload | null
  }) =>
    requestJson<RuleDryRunResponseDTO>('/automation/rules/dry-run', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  applyRuleBatch: (items: Array<{ statement_line_id: number; rule_id: number }>) =>
    requestJson<RuleApplyBatchResponseDTO>('/automation/rules/apply-batch', {
      method: 'POST',
      body: JSON.stringify({ items }),
    }),

  listRecurring: () => requestJson<RecurringTemplateDTO[]>('/automation/recurring'),
  createRecurring: (payload: RecurringTemplateCreatePayload) =>
    requestJson<RecurringTemplateDTO>('/automation/recurring', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  deleteRecurring: (templateId: number) =>
    requestJson<{ id: number; is_active: boolean }>(
      `/automation/recurring/${templateId}`,
      { method: 'DELETE' },
    ),
  runDueRecurring: (asOfDate?: string) =>
    requestJson<RunDueResponseDTO>('/automation/recurring/run-due', {
      method: 'POST',
      body: JSON.stringify({ as_of_date: asOfDate || null }),
    }),

  listOcrDocuments: (status?: OcrDocumentStatus) =>
    requestJson<OcrDocumentDTO[]>(
      `/automation/ocr/documents${buildQuery({ status })}`,
    ),
  uploadOcrDocument: async (file: File): Promise<OcrDocumentDTO> => {
    const fd = new FormData()
    fd.append('file', file)
    const res = await fetch('/api/v1/automation/ocr/upload', {
      method: 'POST',
      headers: withTenantHeaders(),
      body: fd,
    })
    if (!res.ok) {
      let msg = `Upload failed (${res.status})`
      try {
        const errBody = (await res.json()) as { message?: string; detail?: string }
        msg = errBody.message ?? errBody.detail ?? msg
      } catch {
        // ignore parse errors
      }
      throw new ApiError(msg, res.status)
    }
    return (await res.json()) as OcrDocumentDTO
  },
  updateOcrDocument: (
    docId: number,
    payload: { status?: OcrDocumentStatus; extracted?: ExtractedGstBillDTO },
  ) =>
    requestJson<OcrDocumentDTO>(`/automation/ocr/documents/${docId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  createDraftFromOcr: (docId: number, payload: OcrCreateDraftPayload) =>
    requestJson<OcrCreateDraftResponseDTO>(
      `/automation/ocr/documents/${docId}/create-draft`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      },
    ),

  getIntegrationsStatus: () =>
    requestJson<IntegrationsStatusDTO>('/automation/integrations/status'),
  syncSetuSandbox: (bankAccountId: number) =>
    requestJson<SetuSyncResponseDTO>(
      `/automation/integrations/setu/sync-sandbox/${bankAccountId}`,
      { method: 'POST' },
    ),
  lookupGspGstin: (gstin: string) =>
    requestJson<GspGstinLookupDTO>(
      `/automation/integrations/gsp/gstin-lookup/${encodeURIComponent(gstin)}`,
      { method: 'POST' },
    ),

  getVoucherXRay: (voucherId: number) =>
    requestJson<VoucherXRayDTO>(`/vouchers/${voucherId}/xray`),
}

export function useCompanies() {
  return useQuery({
    queryKey: AUTOMATION_KEYS.companies,
    queryFn: coreApi.listCompanies,
  })
}

export function useCreateCompany() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (payload: CompanyCreatePayload) => coreApi.createCompany(payload),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: AUTOMATION_KEYS.companies })
    },
  })
}

export function useFiscalYears(enabled = true) {
  return useQuery({
    queryKey: AUTOMATION_KEYS.fiscalYears,
    queryFn: coreApi.listFiscalYears,
    enabled,
  })
}

export function useCreateFiscalYear() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (fyStartYear: number) => coreApi.createFiscalYear(fyStartYear),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: AUTOMATION_KEYS.fiscalYears })
      qc.invalidateQueries({ queryKey: ACCOUNTING_KEYS.all })
    },
  })
}

export function useLockFiscalYear() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({
      fyId,
      payload,
    }: {
      fyId: number
      payload: { lock_date?: string | null; is_closed?: boolean | null; reason?: string | null }
    }) => coreApi.lockFiscalYear(fyId, payload),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: AUTOMATION_KEYS.fiscalYears })
      qc.invalidateQueries({ queryKey: AUTOMATION_KEYS.companies })
      qc.invalidateQueries({ queryKey: ACCOUNTING_KEYS.all })
      qc.invalidateQueries({ queryKey: ['audit-logs'] })
    },
  })
}

export function useCarryForwardFiscalYear() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({
      fyId,
      targetFiscalYearId,
    }: {
      fyId: number
      targetFiscalYearId?: number | null
    }) => coreApi.carryForwardFiscalYear(fyId, targetFiscalYearId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: AUTOMATION_KEYS.fiscalYears })
      qc.invalidateQueries({ queryKey: ACCOUNTING_KEYS.all })
      qc.invalidateQueries({ queryKey: ['audit-logs'] })
    },
  })
}

export function useCategorizationRules() {
  return useQuery({
    queryKey: AUTOMATION_KEYS.rules,
    queryFn: automationApi.listRules,
  })
}

export function useCreateRule() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: automationApi.createRule,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: AUTOMATION_KEYS.rules })
      qc.invalidateQueries({ queryKey: ['banking'] })
    },
  })
}

export function useDeleteRule() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: automationApi.deleteRule,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: AUTOMATION_KEYS.rules })
      qc.invalidateQueries({ queryKey: ['banking'] })
    },
  })
}

export function useDryRunRules() {
  return useMutation({
    mutationFn: automationApi.dryRunRules,
  })
}

export function useApplyRuleBatch() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: automationApi.applyRuleBatch,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: AUTOMATION_KEYS.rules })
      qc.invalidateQueries({ queryKey: ['banking'] })
      qc.invalidateQueries({ queryKey: ACCOUNTING_KEYS.all })
      qc.invalidateQueries({ queryKey: ['audit-logs'] })
    },
  })
}

export function useRecurringTemplates() {
  return useQuery({
    queryKey: AUTOMATION_KEYS.recurring,
    queryFn: automationApi.listRecurring,
  })
}

export function useCreateRecurringTemplate() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: automationApi.createRecurring,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: AUTOMATION_KEYS.recurring })
    },
  })
}

export function useDeleteRecurringTemplate() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: automationApi.deleteRecurring,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: AUTOMATION_KEYS.recurring })
    },
  })
}

export function useRunDueRecurring() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (asOfDate?: string) => automationApi.runDueRecurring(asOfDate),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: AUTOMATION_KEYS.recurring })
      qc.invalidateQueries({ queryKey: ACCOUNTING_KEYS.all })
      qc.invalidateQueries({ queryKey: ['audit-logs'] })
    },
  })
}

export function useOcrDocuments(status?: OcrDocumentStatus) {
  return useQuery({
    queryKey: AUTOMATION_KEYS.ocrDocs(status),
    queryFn: () => automationApi.listOcrDocuments(status),
  })
}

export function useUploadOcrDocument() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: automationApi.uploadOcrDocument,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['automation-ocr-docs'] })
    },
  })
}

export function useUpdateOcrDocument() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({
      docId,
      payload,
    }: {
      docId: number
      payload: { status?: OcrDocumentStatus; extracted?: ExtractedGstBillDTO }
    }) => automationApi.updateOcrDocument(docId, payload),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['automation-ocr-docs'] })
    },
  })
}

export function useCreateDraftFromOcr() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({
      docId,
      payload,
    }: {
      docId: number
      payload: OcrCreateDraftPayload
    }) => automationApi.createDraftFromOcr(docId, payload),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['automation-ocr-docs'] })
      qc.invalidateQueries({ queryKey: ACCOUNTING_KEYS.all })
      qc.invalidateQueries({ queryKey: ['audit-logs'] })
    },
  })
}

export function useIntegrationsStatus() {
  return useQuery({
    queryKey: AUTOMATION_KEYS.integrationsStatus,
    queryFn: automationApi.getIntegrationsStatus,
  })
}

export function useSyncSetuSandbox() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: automationApi.syncSetuSandbox,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['banking'] })
    },
  })
}

export function useLookupGspGstin() {
  return useMutation({
    mutationFn: automationApi.lookupGspGstin,
  })
}

export function useVoucherXRay(voucherId: number | null, enabled: boolean) {
  return useQuery({
    queryKey: AUTOMATION_KEYS.xray(voucherId),
    queryFn: () => automationApi.getVoucherXRay(voucherId!),
    enabled: enabled && voucherId !== null,
  })
}

export function useTenantBlobUrl(url: string | null | undefined, enabled: boolean) {
  const [result, setResult] = useState<{ sourceUrl: string; blobUrl: string | null } | null>(
    null,
  )

  useEffect(() => {
    if (!enabled || !url) {
      return
    }
    let cancelled = false
    let createdUrl: string | null = null

    fetch(url, { headers: withTenantHeaders() })
      .then(async (res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`)
        return res.blob()
      })
      .then((blob) => {
        if (cancelled) return
        createdUrl = URL.createObjectURL(blob)
        setResult({ sourceUrl: url, blobUrl: createdUrl })
      })
      .catch(() => {
        if (!cancelled) setResult({ sourceUrl: url, blobUrl: null })
      })

    return () => {
      cancelled = true
      if (createdUrl) URL.revokeObjectURL(createdUrl)
    }
  }, [url, enabled])

  const active = Boolean(enabled && url)
  const settled = active && result?.sourceUrl === url
  return {
    blobUrl: settled ? (result?.blobUrl ?? null) : null,
    loading: active && !settled,
  }
}
