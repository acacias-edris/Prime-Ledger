import { useEffect, useMemo, useState } from 'react'
import {
  createSortedRowModel,
  rowSortingFeature,
  sortFn_alphanumeric,
  tableFeatures,
  useTable,
  type ColumnDef,
} from '@tanstack/react-table'
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  ChevronRight,
  Landmark,
  RefreshCw,
  Search,
  Upload,
  Wand2,
} from 'lucide-react'
import { cn } from '../../lib/cn'
import { toScaledInt } from '../../lib/decimal'
import {
  formatBookAmountCell,
  formatCurrency,
  formatDisplayDate,
} from '../../lib/format'
import type {
  BankStatementLineDTO,
  ImportStatementResponseDTO,
  StatementLineStatus,
} from '../../lib/bankingApi'
import {
  useAutoReconcile,
  useBankAccounts,
  useStatementLines,
} from '../../hooks/useBanking'
import { Badge, StatusIndicator } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Card } from '../../components/ui/Card'
import type { LedgerColumnMeta } from '../../components/ui/DataTable'
import { Drawer } from '../../components/ui/Drawer'
import { EmptyState } from '../../components/ui/EmptyState'
import { BrsReportView } from './BrsReportView'
import { CsvUploadModal } from './CsvUploadModal'
import {
  ReconContextInspector,
  type InspectorTabId,
} from './ReconContextInspector'

const statementTableFeatures = tableFeatures({
  rowSortingFeature,
  sortedRowModel: createSortedRowModel(),
  sortFns: { alphanumeric: sortFn_alphanumeric },
})

type StatementColumnDef = ColumnDef<
  typeof statementTableFeatures,
  BankStatementLineDTO
>

type StatusFilterTab = StatementLineStatus | 'ALL'

export interface BankingReconWorkbenchProps {
  viewMode: 'recon' | 'brs'
  onChangeViewMode: (mode: 'recon' | 'brs') => void
  uploadModalOpen: boolean
  onSetUploadModalOpen: (open: boolean) => void
  onNotify: (message: string) => void
}

function isEditableElement(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  const tag = target.tagName
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true
  return target.isContentEditable
}

function renderStatusBadge(line: BankStatementLineDTO) {
  if (line.status === 'RECONCILED') {
    return (
      <Badge variant="success" icon={false}>
        Reconciled
      </Badge>
    )
  }
  if (line.status === 'PARTIAL') {
    return (
      <span
        title={`Matched ${formatCurrency(line.allocated_amount)} · Pending ${formatCurrency(line.remaining_amount)}`}
      >
        <Badge variant="warning" icon={false}>
          Partial
        </Badge>
      </span>
    )
  }
  if (line.status === 'IGNORED') {
    return (
      <Badge variant="neutral" icon={false}>
        Ignored
      </Badge>
    )
  }
  if (line.best_suggestion_score === 100) {
    return (
      <span title="100% deterministic match ready">
        <Badge variant="success" icon={false}>
          Exact
        </Badge>
      </span>
    )
  }
  if (line.best_suggestion_score !== null && line.best_suggestion_score >= 60) {
    return (
      <Badge variant="warning" icon={false}>
        Suggested
      </Badge>
    )
  }
  return (
    <Badge variant="neutral" icon={false}>
      New
    </Badge>
  )
}

export function BankingReconWorkbench({
  viewMode,
  onChangeViewMode,
  uploadModalOpen,
  onSetUploadModalOpen,
  onNotify,
}: BankingReconWorkbenchProps) {
  const [selectedAccountId, setSelectedAccountId] = useState<number | null>(null)
  const [statusFilter, setStatusFilter] = useState<StatusFilterTab>('UNRECONCILED')
  const [searchInput, setSearchInput] = useState('')
  const [debouncedSearch, setDebouncedSearch] = useState('')
  const [selectedLineId, setSelectedLineId] = useState<number | null>(null)
  const [inspectorTab, setInspectorTab] = useState<InspectorTabId>('suggested')
  const [mobileDrawerOpen, setMobileDrawerOpen] = useState(false)

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedSearch(searchInput.trim())
    }, 200)
    return () => window.clearTimeout(timer)
  }, [searchInput])

  const accountsQuery = useBankAccounts()
  const accounts = useMemo(() => accountsQuery.data ?? [], [accountsQuery.data])

  const activeAccount = useMemo(
    () =>
      accounts.find((a) => a.id === selectedAccountId) ?? accounts[0] ?? null,
    [accounts, selectedAccountId],
  )

  const linesQuery = useStatementLines(activeAccount?.id ?? null, {
    status: statusFilter === 'ALL' ? undefined : statusFilter,
    search: debouncedSearch || undefined,
  })
  const autoReconcile = useAutoReconcile()

  const linesPage = linesQuery.data
  const lines = useMemo(() => linesPage?.items ?? [], [linesPage])

  const selectedLine = useMemo(() => {
    if (lines.length === 0) return null
    if (selectedLineId !== null) {
      const found = lines.find((l) => l.id === selectedLineId)
      if (found) return found
    }
    return lines[0] ?? null
  }, [lines, selectedLineId])

  const columns = useMemo<StatementColumnDef[]>(
    () => [
      {
        accessorKey: 'txn_date',
        header: 'Date',
        meta: { align: 'left', mono: true, minWidth: '112px' } satisfies LedgerColumnMeta,
        cell: ({ row }) => (
          <span className="code-mono text-[12.5px] text-muted-text">
            {formatDisplayDate(row.original.txn_date)}
          </span>
        ),
      },
      {
        accessorKey: 'narration',
        header: 'Narration & Ref',
        meta: { align: 'left', minWidth: '240px' } satisfies LedgerColumnMeta,
        cell: ({ row }) => {
          const ln = row.original
          return (
            <div className="min-w-0 max-w-[240px]">
              <p
                title={ln.narration}
                className="block max-w-[240px] truncate overflow-hidden text-[13.5px] font-medium text-primary-text"
              >
                {ln.narration}
              </p>
              {ln.payment_mode || ln.extracted_ref ? (
                <div className="mt-1 flex items-center gap-1.5 min-w-0 max-w-[240px] overflow-hidden">
                  {ln.payment_mode ? (
                    <span className="shrink-0 text-[11px] font-semibold uppercase tracking-[0.04em] text-muted-text">
                      {ln.payment_mode}
                    </span>
                  ) : null}
                  {ln.payment_mode && ln.extracted_ref ? (
                    <span className="shrink-0 text-[11px] text-disabled-text" aria-hidden="true">
                      ·
                    </span>
                  ) : null}
                  {ln.extracted_ref ? (
                    <span className="truncate code-mono text-[11px] text-muted-text">
                      {ln.extracted_ref}
                    </span>
                  ) : null}
                </div>
              ) : null}
            </div>
          )
        },
      },
      {
        accessorKey: 'withdrawal',
        header: 'Withdrawal (₹)',
        meta: { align: 'right', mono: true, minWidth: '128px' } satisfies LedgerColumnMeta,
        cell: ({ row }) => {
          const w = formatBookAmountCell(row.original.withdrawal)
          return (
            <span
              className={cn(
                'code-mono text-[13px] font-medium',
                w.isNil ? 'text-disabled-text' : 'text-primary-text',
              )}
              aria-label={w.isNil ? 'nil' : undefined}
            >
              {w.text}
            </span>
          )
        },
      },
      {
        accessorKey: 'deposit',
        header: 'Deposit (₹)',
        meta: {
          align: 'right',
          mono: true,
          minWidth: '128px',
          dividerLeft: true,
        } satisfies LedgerColumnMeta,
        cell: ({ row }) => {
          const d = formatBookAmountCell(row.original.deposit)
          return (
            <span
              className={cn(
                'code-mono text-[13px] font-medium',
                d.isNil ? 'text-disabled-text' : 'text-primary-text',
              )}
              aria-label={d.isNil ? 'nil' : undefined}
            >
              {d.text}
            </span>
          )
        },
      },
      {
        accessorKey: 'status',
        header: 'Status',
        meta: {
          align: 'center',
          width: '96px',
        } satisfies LedgerColumnMeta,
        cell: ({ row }) => renderStatusBadge(row.original),
      },
    ],
    [],
  )

  const table = useTable({
    features: statementTableFeatures,
    columns,
    data: lines,
  })
  const tableRows = table.getRowModel().rows
  const sortingState = table.state.sorting

  // Input-safe workbench keyboard bindings (↑/↓ row cursor, 1/2/3 inspector tabs, Esc)
  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        if (uploadModalOpen) {
          event.preventDefault()
          event.stopPropagation()
          onSetUploadModalOpen(false)
          return
        }
        if (mobileDrawerOpen) {
          event.preventDefault()
          event.stopPropagation()
          setMobileDrawerOpen(false)
          return
        }
      }

      if (uploadModalOpen || isEditableElement(event.target)) {
        return
      }
      if (event.ctrlKey || event.metaKey || event.altKey) {
        return
      }

      if (viewMode === 'recon') {
        if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
          if (tableRows.length === 0) return
          event.preventDefault()
          const currentIdx = tableRows.findIndex(
            (r) => r.original.id === selectedLine?.id,
          )
          const nextIdx =
            event.key === 'ArrowDown'
              ? Math.min(tableRows.length - 1, currentIdx < 0 ? 0 : currentIdx + 1)
              : Math.max(0, currentIdx <= 0 ? 0 : currentIdx - 1)
          const nextRow = tableRows[nextIdx]
          if (nextRow) {
            setSelectedLineId(nextRow.original.id)
          }
          return
        }

        if (event.key === '1') {
          event.preventDefault()
          setInspectorTab('suggested')
        } else if (event.key === '2') {
          event.preventDefault()
          setInspectorTab('split')
        } else if (event.key === '3') {
          event.preventDefault()
          setInspectorTab('quick_add')
        }
      }
    }

    window.addEventListener('keydown', handleKeyDown, { capture: true })
    return () => window.removeEventListener('keydown', handleKeyDown, { capture: true })
  }, [uploadModalOpen, onSetUploadModalOpen, mobileDrawerOpen, viewMode, tableRows, selectedLine])

  const handleAutoReconcile = async () => {
    if (!activeAccount) return
    try {
      const res = await autoReconcile.mutateAsync({
        accountId: activeAccount.id,
        dateWindowDays: 3,
      })
      onNotify(
        `Auto-reconciled ${res.matched_count} line${res.matched_count === 1 ? '' : 's'}${
          res.skipped_ambiguous > 0
            ? ` (${res.skipped_ambiguous} ambiguous skipped)`
            : ''
        }`,
      )
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Auto-reconcile failed.')
    }
  }

  const handleImported = (res: ImportStatementResponseDTO) => {
    onNotify(
      `Imported ${res.inserted_rows} row${res.inserted_rows === 1 ? '' : 's'} (${res.skipped_duplicates} duplicates skipped, ${res.auto_reconciled} auto-reconciled)`,
    )
    if (res.inserted_rows > 0 && res.auto_reconciled === res.inserted_rows) {
      setStatusFilter('ALL')
    }
    onSetUploadModalOpen(false)
  }

  if (accountsQuery.isLoading) {
    return (
      <div className="space-y-4">
        <Card loading />
        <Card loading />
      </div>
    )
  }

  if (accountsQuery.isError) {
    return (
      <div
        role="alert"
        className="flex items-center justify-between gap-3 rounded-md border border-[var(--status-danger-border)] bg-danger-bg px-4 py-3 text-[13px] text-danger"
      >
        <span className="flex items-center gap-2 font-medium">
          <AlertTriangle className="h-4 w-4 shrink-0" strokeWidth={1.75} />
          {accountsQuery.error.message}
        </span>
        <Button
          variant="secondary"
          size="sm"
          onClick={() => accountsQuery.refetch()}
          leftIcon={<RefreshCw className="h-3.5 w-3.5" strokeWidth={1.75} />}
        >
          Retry
        </Button>
      </div>
    )
  }

  if (!activeAccount) {
    return (
      <Card>
        <EmptyState
          icon={<Landmark className="h-5 w-5" strokeWidth={1.75} />}
          title="No Bank Accounts Configured"
          description="Seed the synthetic company or map a ledger under Bank Accounts / Bank OD A/c to begin reconciliation."
        />
      </Card>
    )
  }

  const varianceScaled =
    activeAccount.reconciliation_variance !== null
      ? toScaledInt(activeAccount.reconciliation_variance)
      : null

  const filterTabs: Array<{ id: StatusFilterTab; label: string; count: number }> = [
    {
      id: 'UNRECONCILED',
      label: 'Unreconciled',
      count: linesPage?.unreconciled_count ?? 0,
    },
    { id: 'PARTIAL', label: 'Partial', count: linesPage?.partial_count ?? 0 },
    {
      id: 'RECONCILED',
      label: 'Reconciled',
      count: linesPage?.reconciled_count ?? 0,
    },
    { id: 'IGNORED', label: 'Ignored', count: linesPage?.ignored_count ?? 0 },
    { id: 'ALL', label: 'All', count: linesPage?.total_count ?? 0 },
  ]

  return (
    <div className="space-y-4 md:space-y-5 pb-24 lg:pb-0">
      {/* Page Title & Primary Workspace Actions */}
      <div className="flex flex-wrap items-center justify-between gap-3 print:hidden">
        <div>
          <p className="type-xs uppercase text-muted-text">
            Phase 3 · Indian Bank Feed &amp; Reconciliation
          </p>
          <h1 className="mt-1 type-h1">Banking &amp; BRS Workbench</h1>
        </div>

        <div className="flex w-full flex-col gap-2 sm:w-auto sm:flex-row sm:flex-wrap sm:items-center">
          <div
            role="group"
            aria-label="Banking Workspace Mode"
            className="grid w-full grid-cols-2 items-center gap-1 rounded-md border border-border-input bg-canvas p-1 sm:inline-flex sm:w-auto"
          >
            <button
              type="button"
              aria-pressed={viewMode === 'recon'}
              onClick={() => onChangeViewMode('recon')}
              className={cn(
                'min-h-[44px] md:min-h-[32px] rounded-sm border px-3 text-[12.5px] cursor-pointer transition-colors duration-[var(--dur-fast)]',
                viewMode === 'recon'
                  ? 'bg-surface dark:bg-raised border-border-subtle dark:border-border-strong font-semibold text-primary-text shadow-sm'
                  : 'border-transparent font-medium text-muted-text hover:text-primary-text',
              )}
            >
              Reconciliation
            </button>
            <button
              type="button"
              aria-pressed={viewMode === 'brs'}
              onClick={() => onChangeViewMode('brs')}
              className={cn(
                'min-h-[44px] md:min-h-[32px] rounded-sm border px-3 text-[12.5px] cursor-pointer transition-colors duration-[var(--dur-fast)]',
                viewMode === 'brs'
                  ? 'bg-surface dark:bg-raised border-border-subtle dark:border-border-strong font-semibold text-primary-text shadow-sm'
                  : 'border-transparent font-medium text-muted-text hover:text-primary-text',
              )}
            >
              BRS Report
            </button>
          </div>

          <div className="grid w-full grid-cols-2 gap-2 sm:flex sm:w-auto sm:items-center">
            <Button
              variant="secondary"
              className="w-full justify-center sm:w-auto"
              loading={autoReconcile.isPending}
              leftIcon={<Wand2 className="h-4 w-4" strokeWidth={1.75} />}
              onClick={handleAutoReconcile}
            >
              Auto-Reconcile
            </Button>
            <Button
              variant="primary"
              className="w-full justify-center sm:w-auto"
              leftIcon={<Upload className="h-4 w-4" strokeWidth={1.75} />}
              onClick={() => onSetUploadModalOpen(true)}
            >
              Upload Bank CSV
            </Button>
          </div>
        </div>
      </div>

      {/* Single-Row Sticky BRS Summary Bar */}
      <section
        aria-label="Bank Reconciliation Summary Bar"
        className="rounded-md border border-border-subtle bg-surface p-3.5 md:p-4 lg:sticky lg:top-14 lg:z-[15] print:hidden"
      >
        <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
          <div className="min-w-0 lg:shrink-0">
            <select
              aria-label="Select bank account"
              value={String(activeAccount.id)}
              onChange={(e) => {
                setSelectedAccountId(Number(e.target.value))
                setSelectedLineId(null)
              }}
              className="h-[var(--control-h)] w-full rounded-sm border border-border-input bg-surface px-3 text-[13.5px] font-medium text-primary-text lg:w-auto lg:min-w-[240px] lg:max-w-[300px]"
            >
              {accounts.map((acct) => (
                <option key={acct.id} value={String(acct.id)}>
                  {acct.bank_name} · {acct.account_number_masked}
                  {acct.ifsc_or_routing_code ? ` (${acct.ifsc_or_routing_code})` : ''}
                </option>
              ))}
            </select>
          </div>

          <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 lg:gap-0 lg:divide-x lg:divide-border-subtle border-t border-border-subtle pt-3 lg:border-t-0 lg:pt-0 lg:flex-1">
            <div className="min-w-0 lg:px-4 first:lg:pl-0">
              <span className="block text-[11px] font-semibold uppercase tracking-[0.04em] text-muted-text">
                Book Balance
              </span>
              <span className="num-tabular text-[14.5px] font-bold text-primary-text">
                {formatCurrency(activeAccount.book_balance)}{' '}
                <span className="text-[11.5px] font-medium text-muted-text">
                  {activeAccount.book_dr_cr === 'DR' ? 'Dr' : 'Cr'}
                </span>
              </span>
            </div>

            <div className="min-w-0 lg:px-4">
              <span className="block text-[11px] font-semibold uppercase tracking-[0.04em] text-muted-text">
                Statement Balance
              </span>
              <span className="num-tabular text-[14.5px] font-bold text-primary-text">
                {activeAccount.latest_statement_balance !== null
                  ? formatCurrency(activeAccount.latest_statement_balance)
                  : '—'}
              </span>
            </div>

            <div className="min-w-0 lg:px-4">
              <span className="block text-[11px] font-semibold uppercase tracking-[0.04em] text-muted-text">
                Unreconciled
              </span>
              <StatusIndicator
                variant={activeAccount.unreconciled_count > 0 ? 'warning' : 'success'}
                className="num-tabular text-[14px] font-semibold"
              >
                {activeAccount.unreconciled_count} Pending
              </StatusIndicator>
            </div>

            <div className="min-w-0 lg:px-4 last:lg:pr-0">
              <span className="block text-[11px] font-semibold uppercase tracking-[0.04em] text-muted-text">
                BRS Variance
              </span>
              {varianceScaled === null ? (
                <StatusIndicator
                  variant="neutral"
                  className="num-tabular text-[14px] font-semibold"
                >
                  Awaiting CSV
                </StatusIndicator>
              ) : varianceScaled === 0n ? (
                <StatusIndicator
                  variant="success"
                  className="num-tabular text-[14px] font-semibold"
                >
                  Matched ₹0.00
                </StatusIndicator>
              ) : (
                <StatusIndicator
                  variant="warning"
                  className="num-tabular text-[14px] font-semibold"
                >
                  Variance {formatCurrency(activeAccount.reconciliation_variance ?? '0')}
                </StatusIndicator>
              )}
            </div>
          </div>
        </div>
      </section>

      {viewMode === 'brs' ? (
        <BrsReportView account={activeAccount} onNotify={onNotify} />
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-[minmax(0,1.38fr)_minmax(360px,1fr)] xl:grid-cols-[minmax(0,58fr)_440px] min-[1360px]:grid-cols-[minmax(640px,1fr)_440px] gap-4 xl:gap-5 items-start">
          {/* Left Pane: Bank Statement Lines Table */}
          <div className="min-w-0">
            <Card padding="none">
              {/* Filter Pills + Search */}
              <div className="flex flex-col gap-3 border-b border-border-subtle px-4 py-3.5">
                <div className="relative">
                  <div
                    role="tablist"
                    aria-label="Filter statement lines by status"
                    className="flex flex-nowrap items-center gap-1.5 overflow-x-auto snap-x snap-mandatory no-scrollbar pr-6 pb-0.5"
                  >
                    {filterTabs.map((tab) => {
                      const active = statusFilter === tab.id
                      return (
                        <button
                          key={tab.id}
                          type="button"
                          role="tab"
                          aria-selected={active}
                          onClick={() => setStatusFilter(tab.id)}
                          className={cn(
                            'inline-flex h-11 md:h-8 shrink-0 snap-start items-center gap-1.5 rounded-sm border px-4 text-[12.5px] font-medium transition-colors duration-[var(--dur-fast)] cursor-pointer',
                            active
                              ? 'border-accent bg-row-selected font-semibold text-primary-text'
                              : 'border-border-input bg-surface text-muted-text hover:bg-muted hover:text-primary-text',
                          )}
                        >
                          <span>{tab.label}</span>
                          <span className="code-mono text-[11px] text-muted-text">
                            {tab.count}
                          </span>
                        </button>
                      )
                    })}
                  </div>
                  <div
                    aria-hidden="true"
                    className="pointer-events-none absolute inset-y-0 right-0 w-6 bg-[linear-gradient(to_right,transparent,var(--bg-surface))] md:hidden"
                  />
                </div>

                <div className="relative">
                  <Search
                    className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-text"
                    strokeWidth={1.75}
                    aria-hidden="true"
                  />
                  <input
                    type="text"
                    value={searchInput}
                    onChange={(e) => setSearchInput(e.target.value)}
                    placeholder="Search narration, UTR, or cheque..."
                    aria-label="Search bank statement lines"
                    className="h-[var(--control-h)] w-full rounded-sm border border-border-input bg-surface pl-9 pr-3 text-[13.5px] text-primary-text placeholder:text-disabled-text"
                  />
                </div>
              </div>

              {linesQuery.isError ? (
                <div
                  role="alert"
                  className="m-4 flex items-center justify-between gap-3 rounded-md border border-[var(--status-danger-border)] bg-danger-bg px-4 py-3 text-[13px] text-danger"
                >
                  <span className="flex items-center gap-2 font-medium">
                    <AlertTriangle className="h-4 w-4 shrink-0" strokeWidth={1.75} />
                    {linesQuery.error.message}
                  </span>
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => linesQuery.refetch()}
                  >
                    Retry
                  </Button>
                </div>
              ) : null}

              {/* Mobile 2-line Stacked Cards (< md = 768px -> zero horizontal scroll at 390px) */}
              <div className="divide-y divide-border-row md:hidden">
                {linesQuery.isLoading ? (
                  <div className="p-4 space-y-2.5" aria-busy="true">
                    <div className="h-16 rounded-sm bg-muted animate-pulse" />
                    <div className="h-16 rounded-sm bg-muted animate-pulse" />
                    <div className="h-16 rounded-sm bg-muted animate-pulse" />
                  </div>
                ) : lines.length === 0 ? (
                  <EmptyState
                    icon={<Landmark className="h-5 w-5" strokeWidth={1.75} />}
                    title="No statement lines in this view"
                    description="Upload a bank CSV statement or switch status filters to inspect lines."
                    action={
                      <Button
                        variant="primary"
                        size="sm"
                        leftIcon={<Upload className="h-4 w-4" strokeWidth={1.75} />}
                        onClick={() => onSetUploadModalOpen(true)}
                      >
                        Upload Bank CSV
                      </Button>
                    }
                  />
                ) : (
                  lines.map((ln) => {
                    const isSelected = selectedLine?.id === ln.id
                    const isDep = toScaledInt(ln.deposit) > 0n
                    return (
                      <button
                        key={ln.id}
                        type="button"
                        onClick={() => {
                          setSelectedLineId(ln.id)
                          setMobileDrawerOpen(true)
                        }}
                        className={cn(
                          'flex min-h-[64px] w-full flex-col gap-1.5 px-4 py-3 text-left transition-colors duration-[var(--dur-fast)] cursor-pointer',
                          isSelected
                            ? 'bg-row-selected shadow-[inset_2px_0_0_0_var(--accent-primary)]'
                            : 'bg-surface hover:bg-row-hover',
                        )}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex min-w-0 items-center gap-1.5">
                            <span className="code-mono text-[12px] text-muted-text shrink-0">
                              {formatDisplayDate(ln.txn_date)}
                            </span>
                            {ln.payment_mode || ln.extracted_ref ? (
                              <span className="flex min-w-0 items-center gap-1 truncate">
                                {ln.payment_mode ? (
                                  <span className="shrink-0 text-[11px] font-semibold uppercase tracking-[0.04em] text-muted-text">
                                    {ln.payment_mode}
                                  </span>
                                ) : null}
                                {ln.payment_mode && ln.extracted_ref ? (
                                  <span className="text-[11px] text-disabled-text" aria-hidden="true">
                                    ·
                                  </span>
                                ) : null}
                                {ln.extracted_ref ? (
                                  <span className="truncate code-mono text-[11px] text-muted-text">
                                    {ln.extracted_ref}
                                  </span>
                                ) : null}
                              </span>
                            ) : null}
                          </div>
                          <span className="shrink-0 code-mono text-[14px] font-medium text-primary-text">
                            {isDep
                              ? `+${formatCurrency(ln.deposit)}`
                              : `−${formatCurrency(ln.withdrawal)}`}
                          </span>
                        </div>
                        <div className="flex items-center justify-between gap-2">
                          <p className="min-w-0 flex-1 truncate text-[13px] font-medium text-primary-text">
                            {ln.narration}
                          </p>
                          <div className="flex shrink-0 items-center gap-1.5">
                            {renderStatusBadge(ln)}
                            <ChevronRight
                              className="h-4 w-4 text-muted-text"
                              strokeWidth={1.75}
                              aria-hidden="true"
                            />
                          </div>
                        </div>
                      </button>
                    )
                  })
                )}
              </div>

              {/* Tablet / Desktop TanStack Table v9 */}
              <div className="hidden md:block">
                <div className="table-scroll max-h-[620px]">
                  <table
                    aria-label="Bank Statement Lines"
                    className="w-max min-w-full table-auto border-separate border-spacing-0 text-left"
                  >
                    <thead className="sticky top-0 z-10 bg-table-header">
                      {table.getHeaderGroups().map((hg) => (
                        <tr key={hg.id} className="min-h-9">
                          {hg.headers.map((header) => {
                            const meta = header.column.columnDef.meta as
                              | LedgerColumnMeta
                              | undefined
                            const canSort = header.column.getCanSort()
                            const activeSort = sortingState.find(
                              (s) => s.id === header.column.id,
                            )
                            const resolvedMinWidth = meta?.minWidth ?? meta?.width
                            return (
                              <th
                                key={header.id}
                                scope="col"
                                style={resolvedMinWidth ? { minWidth: resolvedMinWidth } : undefined}
                                onClick={
                                  canSort
                                    ? header.column.getToggleSortingHandler()
                                    : undefined
                                }
                                className={cn(
                                  'group border-b border-border-row bg-table-header px-3.5 py-2.5 text-[11px] font-semibold uppercase leading-tight tracking-[0.05em] text-muted-text whitespace-normal select-none align-middle',
                                  meta?.align === 'right'
                                    ? 'pr-4 text-right'
                                    : meta?.align === 'center'
                                      ? 'text-center'
                                      : '',
                                  canSort && 'cursor-pointer hover:text-primary-text',
                                  meta?.dividerLeft && 'border-l border-border-row',
                                )}
                              >
                                <span
                                  className={cn(
                                    'inline-flex max-w-[180px] items-center gap-1 whitespace-normal leading-tight',
                                    meta?.align === 'right' && 'flex-row-reverse text-right',
                                    meta?.align === 'center' && 'justify-center text-center',
                                  )}
                                >
                                  <table.FlexRender header={header} />
                                  {canSort ? (
                                    activeSort ? (
                                      activeSort.desc ? (
                                        <ArrowDown className="h-3 w-3 shrink-0 text-accent" strokeWidth={1.75} />
                                      ) : (
                                        <ArrowUp className="h-3 w-3 shrink-0 text-accent" strokeWidth={1.75} />
                                      )
                                    ) : (
                                      <ArrowUpDown
                                        className="h-3 w-3 shrink-0 opacity-0 transition-opacity duration-[var(--dur-fast)] group-hover:opacity-70 group-focus-visible:opacity-70"
                                        strokeWidth={1.75}
                                        aria-hidden="true"
                                      />
                                    )
                                  ) : null}
                                </span>
                              </th>
                            )
                          })}
                        </tr>
                      ))}
                    </thead>

                    <tbody>
                      {linesQuery.isLoading ? (
                        Array.from({ length: 6 }).map((_, idx) => (
                          <tr key={`sk-${idx}`} className="min-h-[44px] border-b border-border-row">
                            {columns.map((_c, cIdx) => (
                              <td key={`sk-${idx}-${cIdx}`} className="px-3 py-3">
                                <div className="h-3.5 w-full max-w-[140px] rounded-sm bg-muted animate-pulse" />
                              </td>
                            ))}
                          </tr>
                        ))
                      ) : tableRows.length === 0 ? (
                        <tr>
                          <td colSpan={columns.length} className="p-0">
                            <EmptyState
                              icon={<Landmark className="h-5 w-5" strokeWidth={1.75} />}
                              title="No statement lines in this filter"
                              description="Upload an Indian bank CSV statement or switch status pills above."
                              action={
                                <Button
                                  variant="primary"
                                  size="sm"
                                  leftIcon={<Upload className="h-4 w-4" strokeWidth={1.75} />}
                                  onClick={() => onSetUploadModalOpen(true)}
                                >
                                  Upload Bank CSV
                                </Button>
                              }
                            />
                          </td>
                        </tr>
                      ) : (
                        tableRows.map((row) => {
                          const isSelected = selectedLine?.id === row.original.id
                          return (
                            <tr
                              key={row.id}
                              onClick={() => {
                                setSelectedLineId(row.original.id)
                                if (window.innerWidth < 1024) {
                                  setMobileDrawerOpen(true)
                                }
                              }}
                              className={cn(
                                'min-h-[44px] border-b border-border-row transition-colors duration-[var(--dur-fast)] cursor-pointer',
                                isSelected
                                  ? 'bg-row-selected shadow-[inset_2px_0_0_0_var(--accent-primary)]'
                                  : 'bg-surface hover:bg-row-hover',
                              )}
                            >
                              {row.getAllCells().map((cell) => {
                                const meta = cell.column.columnDef.meta as
                                  | LedgerColumnMeta
                                  | undefined
                                const resolvedMinWidth = meta?.minWidth ?? meta?.width
                                return (
                                  <td
                                    key={cell.id}
                                    style={resolvedMinWidth ? { minWidth: resolvedMinWidth } : undefined}
                                    className={cn(
                                      'border-b border-border-row px-3.5 py-3 align-middle text-primary-text',
                                      meta?.align === 'right'
                                        ? 'num-cell pr-4 font-medium text-right whitespace-nowrap'
                                        : meta?.align === 'center'
                                          ? 'text-center'
                                          : '',
                                      meta?.mono && 'code-mono whitespace-nowrap',
                                      meta?.dividerLeft && 'border-l border-border-row',
                                    )}
                                  >
                                    <table.FlexRender cell={cell} />
                                  </td>
                                )
                              })}
                            </tr>
                          )
                        })
                      )}
                    </tbody>
                  </table>
                </div>
              </div>
            </Card>
          </div>

          {/* Right Pane: Desktop Sticky Context Inspector */}
          <aside className="hidden lg:block lg:sticky lg:top-[136px] min-w-0">
            <ReconContextInspector
              account={activeAccount}
              selectedLine={selectedLine}
              activeTab={inspectorTab}
              onChangeTab={setInspectorTab}
              onNotify={onNotify}
            />
          </aside>
        </div>
      )}

      {/* Mobile / Tablet Slide-Over Inspector Drawer */}
      <Drawer
        open={mobileDrawerOpen}
        onClose={() => setMobileDrawerOpen(false)}
        title="Reconcile Bank Line"
        subtitle={`${activeAccount.bank_name} · ${activeAccount.account_number_masked}`}
      >
        <ReconContextInspector
          account={activeAccount}
          selectedLine={selectedLine}
          activeTab={inspectorTab}
          onChangeTab={setInspectorTab}
          onNotify={onNotify}
        />
      </Drawer>

      {/* CSV Upload Modal */}
      <CsvUploadModal
        open={uploadModalOpen}
        account={activeAccount}
        onClose={() => onSetUploadModalOpen(false)}
        onImported={handleImported}
      />
    </div>
  )
}
