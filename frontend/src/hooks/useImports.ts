import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  importsApi,
  type BatchRecategorizeRequestDTO,
  type ImportTarget,
} from '../api/imports'
import { ACCOUNTING_KEYS } from './useAccounting'

export const IMPORT_KEYS = {
  all: ['imports'] as const,
  presets: (companyId: number | null, target?: ImportTarget) =>
    [...IMPORT_KEYS.all, 'presets', companyId, target ?? 'all'] as const,
}

export function useImportPresets(target?: ImportTarget) {
  const companyId = importsApi.getActiveCompanyId()
  return useQuery({
    queryKey: IMPORT_KEYS.presets(companyId, target),
    queryFn: () => importsApi.listPresets(target),
  })
}

export function useSaveImportPreset() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (payload: {
      name: string
      import_target: ImportTarget
      column_map: Record<string, string>
    }) => importsApi.createPreset(payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: IMPORT_KEYS.all })
    },
  })
}

export function useDeleteImportPreset() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (presetId: number) => importsApi.deletePreset(presetId),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: IMPORT_KEYS.all })
    },
  })
}

export function useDryRunImport() {
  return useMutation({
    mutationFn: importsApi.dryRunImport,
  })
}

export function useCommitImport() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: importsApi.commitImport,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ACCOUNTING_KEYS.all })
      void qc.invalidateQueries({ queryKey: ['gst-inventory'] })
      void qc.invalidateQueries({ queryKey: ['audit-logs'] })
      void qc.invalidateQueries({ queryKey: ['reporting'] })
    },
  })
}

export function useBatchRecategorize() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (payload: BatchRecategorizeRequestDTO) =>
      importsApi.batchRecategorize(payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ACCOUNTING_KEYS.all })
      void qc.invalidateQueries({ queryKey: ['audit-logs'] })
      void qc.invalidateQueries({ queryKey: ['reporting'] })
    },
  })
}
