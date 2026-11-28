import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  bankingApi,
  type AllocateMatchesPayload,
  type BankAccountCreatePayload,
  type CsvPreset,
  type QuickAddVoucherPayload,
  type StatementLineStatus,
} from '../lib/bankingApi'
import { ACCOUNTING_KEYS } from './useAccounting'

export const BANKING_KEYS = {
  all: ['banking'] as const,
  accounts: () => [...BANKING_KEYS.all, 'accounts'] as const,
  statementLines: (
    accountId: number | null,
    params?: {
      status?: StatementLineStatus
      from_date?: string
      to_date?: string
      search?: string
    },
  ) => [...BANKING_KEYS.all, 'statementLines', accountId, params ?? {}] as const,
  suggestions: (
    accountId: number | null,
    statementLineId: number | null,
    dateWindowDays = 3,
  ) =>
    [
      ...BANKING_KEYS.all,
      'suggestions',
      accountId,
      statementLineId,
      dateWindowDays,
    ] as const,
  brs: (accountId: number | null, asOfDate?: string) =>
    [...BANKING_KEYS.all, 'brs', accountId, asOfDate ?? 'today'] as const,
}

export function useBankAccounts() {
  return useQuery({
    queryKey: BANKING_KEYS.accounts(),
    queryFn: bankingApi.getAccounts,
  })
}

export function useStatementLines(
  accountId: number | null,
  params?: {
    status?: StatementLineStatus
    from_date?: string
    to_date?: string
    search?: string
  },
) {
  return useQuery({
    queryKey: BANKING_KEYS.statementLines(accountId, params),
    queryFn: () => bankingApi.getStatementLines(accountId!, params),
    enabled: accountId !== null,
  })
}

export function useMatchSuggestions(
  accountId: number | null,
  statementLineId: number | null,
  dateWindowDays = 3,
) {
  return useQuery({
    queryKey: BANKING_KEYS.suggestions(accountId, statementLineId, dateWindowDays),
    queryFn: async () => {
      const list = await bankingApi.getSuggestions(accountId!, {
        statement_line_id: statementLineId!,
        date_window_days: dateWindowDays,
      })
      return list[0] ?? null
    },
    enabled: accountId !== null && statementLineId !== null,
  })
}

export function useBrsReport(accountId: number | null, asOfDate?: string) {
  return useQuery({
    queryKey: BANKING_KEYS.brs(accountId, asOfDate),
    queryFn: () =>
      bankingApi.getBrsReport(accountId!, {
        as_of_date: asOfDate || undefined,
      }),
    enabled: accountId !== null,
  })
}

export function useCreateBankAccount() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: BankAccountCreatePayload) =>
      bankingApi.createAccount(payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: BANKING_KEYS.all })
    },
  })
}

export function useImportBankCsv() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({
      accountId,
      file,
      preset,
      autoReconcile,
      dateWindowDays,
    }: {
      accountId: number
      file: File
      preset?: CsvPreset
      autoReconcile?: boolean
      dateWindowDays?: number
    }) =>
      bankingApi.importCsv(accountId, {
        file,
        preset,
        autoReconcile,
        dateWindowDays,
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: BANKING_KEYS.all })
    },
  })
}

export function useAutoReconcile() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({
      accountId,
      dateWindowDays = 3,
    }: {
      accountId: number
      dateWindowDays?: number
    }) => bankingApi.autoReconcile(accountId, dateWindowDays),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: BANKING_KEYS.all })
    },
  })
}

export function useAllocateMatches() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: AllocateMatchesPayload) =>
      bankingApi.allocateMatches(payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: BANKING_KEYS.all })
    },
  })
}

export function useUnmatchAllocation() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (matchId: number) => bankingApi.unmatchAllocation(matchId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: BANKING_KEYS.all })
    },
  })
}

export function useQuickAddVoucher() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({
      statementLineId,
      payload,
    }: {
      statementLineId: number
      payload: QuickAddVoucherPayload
    }) => bankingApi.quickAddVoucher(statementLineId, payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: BANKING_KEYS.all })
      queryClient.invalidateQueries({ queryKey: ACCOUNTING_KEYS.all })
      queryClient.invalidateQueries({ queryKey: ['dashboard-kpis'] })
      queryClient.invalidateQueries({ queryKey: ['vouchers'] })
      queryClient.invalidateQueries({ queryKey: ['ledgers'] })
      queryClient.invalidateQueries({ queryKey: ['trial-balance'] })
      queryClient.invalidateQueries({ queryKey: ['profit-loss'] })
      queryClient.invalidateQueries({ queryKey: ['balance-sheet'] })
    },
  })
}

export function useToggleIgnoreLine() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({
      statementLineId,
      isIgnored,
    }: {
      statementLineId: number
      isIgnored: boolean
    }) => bankingApi.toggleIgnoreLine(statementLineId, isIgnored),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: BANKING_KEYS.all })
    },
  })
}
