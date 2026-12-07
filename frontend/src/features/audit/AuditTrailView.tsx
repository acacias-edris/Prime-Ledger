import { useMemo, useState } from 'react'
import {
  rowSortingFeature,
  createSortedRowModel,
  sortFn_alphanumeric,
  tableFeatures,
  useTable,
  type ColumnDef,
} from '@tanstack/react-table'
import {
  AlertCircle,
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  CheckCircle2,
  Download,
  History,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
} from 'lucide-react'
import { cn } from '../../lib/cn'
import {
  auditApi,
  type AuditActionType,
  type AuditEntityType,
  type AuditLogEntryDTO,
} from '../../lib/api'
import { formatDisplayDate } from '../../lib/format'
import { useAuditLogs, useVerifyAuditChain } from '../../hooks/useAudit'
import { Badge, type BadgeVariant } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Card, CardHeader } from '../../components/ui/Card'
import { EmptyState } from '../../components/ui/EmptyState'
import type { LedgerColumnMeta } from '../../components/ui/DataTable'

const auditTableFeatures = tableFeatures({
  rowSortingFeature,
  sortedRowModel: createSortedRowModel(),
  sortFns: { alphanumeric: sortFn_alphanumeric },
})

type AuditColumnDef = ColumnDef<typeof auditTableFeatures, AuditLogEntryDTO>

export interface AuditTrailViewProps {
  onOpenEditLog: (entityType: AuditEntityType, entityId: number, entityRef: string) => void
  onNotify: (message: string) => void
}

function getActionBadgeVariant(action: AuditActionType): BadgeVariant {
  switch (action) {
    case 'CREATE':
      return 'success'
    case 'UPDATE':
    case 'RECLASSIFY':
      return 'warning'
    case 'CANCEL':
      return 'danger'
    case 'LOCK':
      return 'neutral'
  }
}

function formatUtcAndIst(utcIso: string): string {
  const dt = new Date(utcIso)
  if (Number.isNaN(dt.getTime())) return utcIso
  return new Intl.DateTimeFormat('en-IN', {
    timeZone: 'Asia/Kolkata',
    day: '2-digit',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(dt)
}

export function AuditTrailView({ onOpenEditLog, onNotify }: AuditTrailViewProps) {
  const [entityType, setEntityType] = useState<'' | AuditEntityType>('')
  const [actionType, setActionType] = useState<'' | AuditActionType>('')
  const [fromDate, setFromDate] = useState('')
  const [toDate, setToDate] = useState('')
  const [search, setSearch] = useState('')
  const [exporting, setExporting] = useState(false)

  const logsQuery = useAuditLogs({
    entity_type: entityType || undefined,
    action_type: actionType || undefined,
    from_date: fromDate || undefined,
    to_date: toDate || undefined,
    search: search.trim() || undefined,
    limit: 100,
    offset: 0,
  })
  const chainQuery = useVerifyAuditChain(true)

  const items = useMemo(() => logsQuery.data?.items ?? [], [logsQuery.data])

  const columns = useMemo<AuditColumnDef[]>(
    () => [
      {
        accessorKey: 'logged_at_utc',
        header: 'Timestamp (IST)',
        meta: { align: 'left', mono: true, width: '160px' } satisfies LedgerColumnMeta,
        cell: ({ row }) => (
          <span className="code-mono text-[12.5px] text-muted-text">
            {formatUtcAndIst(row.original.logged_at_utc)}
          </span>
        ),
      },
      {
        accessorKey: 'entity_ref',
        header: 'Document / Ref',
        meta: { align: 'left', mono: true, width: '164px' } satisfies LedgerColumnMeta,
        cell: ({ row }) => (
          <div className="min-w-0">
            <p className="code-mono text-[13px] font-semibold text-primary-text">
              {row.original.entity_ref}
            </p>
            <p className="text-[11px] text-muted-text">
              {row.original.entity_type} · v{row.original.version_seq}
            </p>
          </div>
        ),
      },
      {
        accessorKey: 'action_type',
        header: 'Action',
        meta: { align: 'left', width: '126px' } satisfies LedgerColumnMeta,
        cell: ({ row }) => (
          <Badge variant={getActionBadgeVariant(row.original.action_type)} icon={false}>
            {row.original.action_type}
          </Badge>
        ),
      },
      {
        accessorKey: 'effective_date',
        header: 'Voucher Date',
        meta: { align: 'left', mono: true, width: '116px' } satisfies LedgerColumnMeta,
        cell: ({ row }) => (
          <span className="code-mono text-[12.5px] text-muted-text">
            {row.original.effective_date ? formatDisplayDate(row.original.effective_date) : '—'}
          </span>
        ),
      },
      {
        accessorKey: 'actor_name',
        header: 'Actor & Reason',
        meta: { align: 'left', minWidth: '220px' } satisfies LedgerColumnMeta,
        cell: ({ row }) => (
          <div className="min-w-0 max-w-[240px]">
            <p
              title={row.original.actor_name}
              className="block max-w-[240px] truncate overflow-hidden text-[13px] font-medium text-primary-text"
            >
              {row.original.actor_name}
            </p>
            <p
              title={row.original.edit_reason ?? undefined}
              className="mt-0.5 block max-w-[240px] truncate overflow-hidden text-[12px] text-muted-text"
            >
              {row.original.edit_reason ??
                (row.original.field_diffs.length > 0
                  ? `${row.original.field_diffs.length} field change(s)`
                  : 'Initial record created')}
            </p>
          </div>
        ),
      },
      {
        id: 'changes',
        header: 'Diff Summary',
        enableSorting: false,
        meta: { align: 'left', minWidth: '220px' } satisfies LedgerColumnMeta,
        cell: ({ row }) => {
          const diffs = row.original.field_diffs
          if (diffs.length === 0) {
            return <span className="text-[12px] text-muted-text">Initial snapshot</span>
          }
          const preview = diffs
            .slice(0, 2)
            .map((d) => d.label)
            .join(', ')
          return (
            <span className="text-[12.5px] text-primary-text">
              {preview}
              {diffs.length > 2 ? ` (+${diffs.length - 2} more)` : ''}
            </span>
          )
        },
      },
      {
        accessorKey: 'record_hash',
        header: 'SHA-256 Proof',
        meta: { align: 'right', mono: true, width: '124px' } satisfies LedgerColumnMeta,
        cell: ({ row }) => (
          <span className="code-mono text-[11.5px] text-muted-text">
            {row.original.record_hash.slice(0, 12)}…
          </span>
        ),
      },
    ],
    [],
  )

  const table = useTable({
    features: auditTableFeatures,
    columns,
    data: items,
  })

  const rows = table.getRowModel().rows
  const sortingState = table.state.sorting

  const handleExportCsv = async () => {
    setExporting(true)
    try {
      await auditApi.downloadCsv({
        entity_type: entityType || undefined,
        action_type: actionType || undefined,
        from_date: fromDate || undefined,
        to_date: toDate || undefined,
        search: search.trim() || undefined,
      })
      onNotify('Exported formula-safe MCA Edit Log CSV')
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Failed to export audit log CSV')
    } finally {
      setExporting(false)
    }
  }

  return (
    <div className="space-y-4 md:space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <p className="type-xs uppercase text-muted-text">
            MCA Rule 3(1) &amp; Rule 11(g) Governance · {logsQuery.data?.total ?? 0} Append-Only Entries
          </p>
          <h1 className="mt-1 type-h1">Audit Trail (MCA Edit Log)</h1>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {chainQuery.data ? (
            chainQuery.data.valid ? (
              <Badge
                variant="success"
                icon={<ShieldCheck className="h-3.5 w-3.5" strokeWidth={2} />}
                className="h-9 px-3 text-[12.5px]"
              >
                SHA-256 Chain Intact · {chainQuery.data.total_entries} entries
              </Badge>
            ) : (
              <Badge
                variant="danger"
                icon={<ShieldAlert className="h-3.5 w-3.5" strokeWidth={2} />}
                className="h-9 px-3 text-[12.5px]"
              >
                Chain Tampered at #{chainQuery.data.first_broken_id}
              </Badge>
            )
          ) : null}

          <Button
            variant="secondary"
            loading={chainQuery.isFetching}
            onClick={async () => {
              const res = await chainQuery.refetch()
              if (res.data?.valid) {
                onNotify(`Verified SHA-256 chain integrity across ${res.data.total_entries} entries`)
              } else if (res.data) {
                onNotify(`WARNING: Audit chain mismatch at entry #${res.data.first_broken_id}`)
              }
            }}
            leftIcon={<CheckCircle2 className="h-4 w-4" strokeWidth={1.75} />}
          >
            Verify Chain Integrity
          </Button>

          <Button
            variant="primary"
            loading={exporting}
            onClick={handleExportCsv}
            leftIcon={<Download className="h-4 w-4" strokeWidth={1.75} />}
          >
            Export Auditor CSV
          </Button>
        </div>
      </div>

      {chainQuery.data && !chainQuery.data.valid ? (
        <div
          role="alert"
          className="flex items-center gap-2.5 rounded-md border border-[var(--status-danger-border)] bg-danger-bg px-4 py-3 text-[13px] font-medium text-danger"
        >
          <AlertTriangle className="h-4 w-4 shrink-0" strokeWidth={2} />
          <span>
            Tamper Alert: SHA-256 hash chain verification failed at Audit Log entry #
            {chainQuery.data.first_broken_id}.
          </span>
        </div>
      ) : null}

      <Card padding="none">
        <CardHeader>
          <div className="flex flex-wrap items-center gap-2.5">
            <select
              aria-label="Filter entity type"
              value={entityType}
              onChange={(e) => setEntityType(e.target.value as '' | AuditEntityType)}
              className="h-9 rounded-sm border border-border-input bg-surface px-2.5 text-[13px] text-primary-text"
            >
              <option value="">All Entities</option>
              <option value="VOUCHER">Vouchers</option>
              <option value="INVOICE">Invoices</option>
              <option value="LEDGER">Ledgers</option>
            </select>

            <select
              aria-label="Filter action type"
              value={actionType}
              onChange={(e) => setActionType(e.target.value as '' | AuditActionType)}
              className="h-9 rounded-sm border border-border-input bg-surface px-2.5 text-[13px] text-primary-text"
            >
              <option value="">All Actions</option>
              <option value="CREATE">CREATE</option>
              <option value="UPDATE">UPDATE</option>
              <option value="CANCEL">CANCEL</option>
              <option value="RECLASSIFY">RECLASSIFY</option>
              <option value="LOCK">LOCK</option>
            </select>

            <input
              type="date"
              aria-label="From date"
              value={fromDate}
              onChange={(e) => setFromDate(e.target.value)}
              className="h-9 rounded-sm border border-border-input bg-surface px-2.5 code-mono text-[13px] text-primary-text"
            />
            <span className="text-[12px] text-muted-text">to</span>
            <input
              type="date"
              aria-label="To date"
              value={toDate}
              onChange={(e) => setToDate(e.target.value)}
              className="h-9 rounded-sm border border-border-input bg-surface px-2.5 code-mono text-[13px] text-primary-text"
            />
          </div>

          <div className="relative w-full sm:w-64">
            <Search
              className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-text"
              strokeWidth={1.75}
            />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search ref, actor, reason..."
              aria-label="Search audit logs"
              className="h-9 w-full rounded-sm border border-border-input bg-surface pl-9 pr-3 text-[13px] text-primary-text placeholder:text-disabled-text"
            />
          </div>
        </CardHeader>

        {logsQuery.isError ? (
          <div
            role="alert"
            className="m-4 flex items-center justify-between gap-3 rounded-md border border-[var(--status-danger-border)] bg-danger-bg px-4 py-3 text-[13px] text-danger"
          >
            <span className="flex items-center gap-2 font-medium">
              <AlertCircle className="h-4 w-4 shrink-0" strokeWidth={1.75} />
              {logsQuery.error.message}
            </span>
            <Button
              variant="secondary"
              size="sm"
              onClick={() => logsQuery.refetch()}
              leftIcon={<RefreshCw className="h-3.5 w-3.5" strokeWidth={1.75} />}
            >
              Retry
            </Button>
          </div>
        ) : null}

        <div className="table-scroll max-h-[680px] border-t border-border-row">
          <table className="w-max min-w-full table-auto border-separate border-spacing-0 text-left">
            <thead className="sticky top-0 z-10 bg-table-header">
              {table.getHeaderGroups().map((hg) => (
                <tr key={hg.id} className="min-h-9">
                  {hg.headers.map((header, colIdx) => {
                    const meta = header.column.columnDef.meta as LedgerColumnMeta | undefined
                    const canSort = header.column.getCanSort()
                    const activeSort = sortingState.find((s) => s.id === header.column.id)
                    const resolvedMinWidth = meta?.minWidth ?? meta?.width
                    return (
                      <th
                        key={header.id}
                        scope="col"
                        style={resolvedMinWidth ? { minWidth: resolvedMinWidth } : undefined}
                        onClick={canSort ? header.column.getToggleSortingHandler() : undefined}
                        className={cn(
                          'group/th border-b border-border-row bg-table-header px-3.5 py-2.5 text-[11px] font-semibold uppercase leading-tight tracking-[0.05em] text-muted-text whitespace-normal select-none align-middle',
                          colIdx === 0 && 'sticky left-0 z-20 sticky-first-col bg-table-header',
                          canSort && 'cursor-pointer hover:text-primary-text',
                          meta?.align === 'right' && 'text-right pr-4',
                        )}
                      >
                        <span
                          className={cn(
                            'inline-flex max-w-[180px] items-center gap-1 whitespace-normal leading-tight',
                            meta?.align === 'right' && 'flex-row-reverse text-right',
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
                                className="h-3 w-3 shrink-0 opacity-0 group-hover/th:opacity-70"
                                strokeWidth={1.75}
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
              {logsQuery.isLoading ? (
                Array.from({ length: 6 }).map((_, idx) => (
                  <tr key={`skel-${idx}`} className="h-12">
                    {columns.map((_c, colIdx) => (
                      <td key={`skel-${idx}-${colIdx}`} className="border-b border-border-row px-3.5 py-2.5">
                        <div className="h-3.5 w-full max-w-[120px] rounded-sm bg-muted animate-pulse" />
                      </td>
                    ))}
                  </tr>
                ))
              ) : rows.length === 0 ? (
                <tr>
                  <td colSpan={columns.length} className="p-0">
                    <EmptyState
                      icon={<History className="h-5 w-5" strokeWidth={1.75} />}
                      title="No audit log entries match your filters"
                      description="Create, edit, or cancel a voucher, invoice, or ledger to generate SHA-256 hash-chained audit records."
                    />
                  </td>
                </tr>
              ) : (
                rows.map((row) => (
                  <tr
                    key={row.id}
                    onClick={() =>
                      onOpenEditLog(
                        row.original.entity_type,
                        row.original.entity_id,
                        row.original.entity_ref,
                      )
                    }
                    className="group/row h-[52px] bg-surface hover:bg-row-hover transition-colors duration-[var(--dur-fast)] cursor-pointer"
                  >
                    {row.getAllCells().map((cell, colIdx) => {
                      const meta = cell.column.columnDef.meta as LedgerColumnMeta | undefined
                      const resolvedMinWidth = meta?.minWidth ?? meta?.width
                      return (
                        <td
                          key={cell.id}
                          style={resolvedMinWidth ? { minWidth: resolvedMinWidth } : undefined}
                          className={cn(
                            'border-b border-border-row px-3.5 py-2 align-middle text-primary-text',
                            colIdx === 0 &&
                              'sticky left-0 z-10 sticky-first-col bg-surface group-hover/row:bg-row-hover',
                            (meta?.mono || meta?.align === 'right') && 'whitespace-nowrap',
                            meta?.align === 'right' && 'text-right pr-4',
                          )}
                        >
                          <table.FlexRender cell={cell} />
                        </td>
                      )
                    })}
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  )
}
