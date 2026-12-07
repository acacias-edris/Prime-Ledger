import { useEffect } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  coreApi,
  getActiveCompanyId,
  type InvoiceTemplateConfigDTO,
} from '../lib/api'
import {
  reportingApi,
  type AuditPackExportRequestDTO,
  type ColumnarRegisterQueryParams,
  type ReportExportRequestDTO,
} from '../api/reporting'

export const REPORTING_KEYS = {
  columnar: (companyId: number | null, params: ColumnarRegisterQueryParams) =>
    ['reporting', 'columnar', companyId, params] as const,
  cleanupRadar: (
    companyId: number | null,
    params?: { from_date?: string; to_date?: string; as_of_date?: string },
  ) => ['reporting', 'cleanup-radar', companyId, params ?? {}] as const,
  invoiceTemplate: (companyId: number | null) =>
    ['company', 'invoice-template', companyId] as const,
}

export function useColumnarRegister(
  params: ColumnarRegisterQueryParams,
  enabled = true,
) {
  const companyId = reportingApi.getActiveCompanyId()
  const needsLedger = params.register_type === 'LEDGER'
  const isReady = enabled && (!needsLedger || Boolean(params.ledger_id))

  return useQuery({
    queryKey: REPORTING_KEYS.columnar(companyId, params),
    queryFn: () => reportingApi.getColumnarRegister(params),
    enabled: isReady,
  })
}

export function useExportReport() {
  return useMutation({
    mutationFn: (payload: ReportExportRequestDTO) => reportingApi.exportReport(payload),
  })
}

export function useAuditPackExport() {
  return useMutation({
    mutationFn: (payload: AuditPackExportRequestDTO) => reportingApi.exportAuditPack(payload),
  })
}

export function useReportExportShortcut(enabled: boolean, onOpen: () => void): void {
  useEffect(() => {
    if (!enabled) return
    const handleKeyDown = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && !event.altKey && event.key.toLowerCase() === 'e') {
        event.preventDefault()
        onOpen()
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [enabled, onOpen])
}

export function useCleanupRadar(params?: {
  from_date?: string
  to_date?: string
  as_of_date?: string
}) {
  const companyId = getActiveCompanyId()
  return useQuery({
    queryKey: REPORTING_KEYS.cleanupRadar(companyId, params),
    queryFn: () => reportingApi.getCleanupRadar(params),
  })
}

export function useInvoiceTemplate() {
  const companyId = getActiveCompanyId()
  return useQuery({
    queryKey: REPORTING_KEYS.invoiceTemplate(companyId),
    queryFn: () => coreApi.getInvoiceTemplate(),
  })
}

export function useUpdateInvoiceTemplate() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (payload: InvoiceTemplateConfigDTO) =>
      coreApi.updateInvoiceTemplate(payload),
    onSuccess: (updated) => {
      const companyId = getActiveCompanyId()
      qc.setQueryData(REPORTING_KEYS.invoiceTemplate(companyId), updated)
      void qc.invalidateQueries({ queryKey: ['company', 'invoice-template'] })
    },
  })
}
