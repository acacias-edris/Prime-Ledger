import { useEffect } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import {
  reportingApi,
  type AuditPackExportRequestDTO,
  type ColumnarRegisterQueryParams,
  type ReportExportRequestDTO,
} from '../api/reporting'

export const REPORTING_KEYS = {
  columnar: (companyId: number | null, params: ColumnarRegisterQueryParams) =>
    ['reporting', 'columnar', companyId, params] as const,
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
