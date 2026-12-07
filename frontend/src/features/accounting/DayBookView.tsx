import { useCallback, useMemo, useRef, useState } from 'react'
import {
  Ban,
  Download,
  FileSpreadsheet,
  History,
  Layers,
  Pencil,
  Printer,
  RotateCcw,
  Search,
  Sparkles,
  X,
} from 'lucide-react'
import { cn } from '../../lib/cn'
import type { ApiVoucherStatus, ApiVoucherType, VoucherDTO } from '../../lib/api'
import type { VoucherType } from '../../lib/dummyData'
import {
  formatBookAmountCell,
  formatCurrency,
  formatDisplayDate,
} from '../../lib/format'
import { useCancelVoucher, useDayBook, useLedgers } from '../../hooks/useAccounting'
import { useBatchRecategorize } from '../../hooks/useImports'
import { useReportExportShortcut } from '../../hooks/useReporting'
import { ExportConfigDrawer } from '../../components/reporting/ExportConfigDrawer'
import { Button } from '../../components/ui/Button'
import { Card, CardHeader, CardTitle } from '../../components/ui/Card'
import { Drawer } from '../../components/ui/Drawer'
import { LedgerCombobox } from '../../components/ui/LedgerCombobox'
import {
  DataTable,
  type DataTableColumnDef,
  type LedgerColumnMeta,
} from '../../components/ui/DataTable'
import { Badge, StatusIndicator } from '../../components/ui/Badge'

export interface DayBookViewProps {
  selectedVoucherId?: number | null
  onSelectVoucher?: (voucher: VoucherDTO | null) => void
  onOpenVoucher: (type: VoucherType) => void
  onEditVoucher: (voucher: VoucherDTO) => void
  onOpenEditLog: (voucher: VoucherDTO) => void
  onOpenVoucherXRay?: (voucherId: number) => void
  onOpenLedgerStatement: (ledgerId: number) => void
  onNotify: (message: string) => void
}

export function DayBookView({
  selectedVoucherId,
  onSelectVoucher,
  onOpenVoucher,
  onEditVoucher,
  onOpenEditLog,
  onOpenVoucherXRay,
  onOpenLedgerStatement,
  onNotify,
}: DayBookViewProps) {
  const [fromDate, setFromDate] = useState('2026-04-01')
  const [toDate, setToDate] = useState('2027-03-31')
  const [voucherType, setVoucherType] = useState<'' | ApiVoucherType>('')
  const [statusFilter, setStatusFilter] = useState<'' | ApiVoucherStatus>('')
  const [search, setSearch] = useState('')
  const [exportOpen, setExportOpen] = useState(false)
  const [internalSelectedId, setInternalSelectedId] = useState<number | null>(null)
  const [checkedIds, setCheckedIds] = useState<number[]>([])
  const [recatOpen, setRecatOpen] = useState(false)
  const [fromLedgerId, setFromLedgerId] = useState<number | null>(null)
  const [toLedgerId, setToLedgerId] = useState<number | null>(null)
  const [recatReason, setRecatReason] = useState('')
  const [skipLocked, setSkipLocked] = useState(false)
  const [recatError, setRecatError] = useState<string | null>(null)
  const lastClickedIdxRef = useRef<number | null>(null)
  const selectedId = selectedVoucherId !== undefined ? selectedVoucherId : internalSelectedId

  useReportExportShortcut(true, () => setExportOpen(true))

  const ledgersQuery = useLedgers()
  const ledgers = useMemo(() => ledgersQuery.data ?? [], [ledgersQuery.data])
  const batchRecatMutation = useBatchRecategorize()

  const dayBookQuery = useDayBook({
    from_date: fromDate || undefined,
    to_date: toDate || undefined,
    voucher_type: voucherType || undefined,
    status: statusFilter || undefined,
    search: search.trim() || undefined,
  })
  const cancelVoucher = useCancelVoucher()

  const vouchers = useMemo(() => dayBookQuery.data?.vouchers ?? [], [dayBookQuery.data])
  const visibleVoucherIdSet = useMemo(() => new Set(vouchers.map((v) => v.id)), [vouchers])
  const activeCheckedIds = useMemo(
    () => checkedIds.filter((id) => visibleVoucherIdSet.has(id)),
    [checkedIds, visibleVoucherIdSet],
  )
  const checkedIdSet = useMemo(() => new Set(activeCheckedIds), [activeCheckedIds])
  const allVisibleChecked =
    vouchers.length > 0 && activeCheckedIds.length === vouchers.length

  const toggleRowCheck = useCallback(
    (rowIdx: number, voucherId: number, shiftKey: boolean) => {
      setCheckedIds((prev) => {
        const nextSet = new Set(prev.filter((id) => visibleVoucherIdSet.has(id)))
        const currentlyChecked = nextSet.has(voucherId)
        if (shiftKey && lastClickedIdxRef.current !== null) {
          const start = Math.min(lastClickedIdxRef.current, rowIdx)
          const end = Math.max(lastClickedIdxRef.current, rowIdx)
          for (let i = start; i <= end; i += 1) {
            const vid = vouchers[i]?.id
            if (vid !== undefined) {
              if (currentlyChecked) nextSet.delete(vid)
              else nextSet.add(vid)
            }
          }
        } else if (currentlyChecked) {
          nextSet.delete(voucherId)
        } else {
          nextSet.add(voucherId)
        }
        return Array.from(nextSet)
      })
      lastClickedIdxRef.current = rowIdx
    },
    [visibleVoucherIdSet, vouchers],
  )

  const handleOpenRecatDrawer = () => {
    setRecatError(null)
    const selectedSet = new Set(activeCheckedIds)
    const firstVoucher = vouchers.find((v) => selectedSet.has(v.id))
    setFromLedgerId(firstVoucher?.lines[0]?.ledger_id ?? null)
    setToLedgerId(null)
    setRecatReason('')
    setSkipLocked(false)
    setRecatOpen(true)
  }

  const handleConfirmBatchRecat = async () => {
    setRecatError(null)
    if (!fromLedgerId || !toLedgerId) {
      setRecatError('Select both Source Ledger and Destination Ledger.')
      return
    }
    if (fromLedgerId === toLedgerId) {
      setRecatError('Destination ledger must be different from Source ledger.')
      return
    }
    if (recatReason.trim().length < 3) {
      setRecatError('Enter an audit reason (min 3 characters) for MCA Edit Log.')
      return
    }
    try {
      const res = await batchRecatMutation.mutateAsync({
        voucher_ids: activeCheckedIds,
        from_ledger_id: fromLedgerId,
        to_ledger_id: toLedgerId,
        edit_reason: recatReason.trim(),
        skip_locked: skipLocked,
      })
      setRecatOpen(false)
      setCheckedIds([])
      onNotify(
        `Recategorized ${res.updated_count} voucher(s) · ${res.audit_events_written} MCA Edit Log entries written` +
          (res.skipped_count > 0 ? ` (${res.skipped_count} locked skipped)` : ''),
      )
    } catch (err) {
      setRecatError(err instanceof Error ? err.message : 'Batch recategorization failed.')
    }
  }
  const selectedVoucher = useMemo(
    () => vouchers.find((v) => v.id === selectedId) ?? null,
    [vouchers, selectedId],
  )

  const handleAction = async (voucher: VoucherDTO, createReversal: boolean) => {
    try {
      const res = await cancelVoucher.mutateAsync({
        voucherId: voucher.id,
        createReversal,
      })
      onNotify(
        res.action === 'REVERSED' && res.reversal_voucher
          ? `Posted reversal ${res.reversal_voucher.voucher_number}`
          : `Cancelled ${voucher.voucher_number}`,
      )
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Action failed')
    }
  }

  const columns = useMemo<DataTableColumnDef<VoucherDTO>[]>(
    () => [
      {
        id: '__select',
        header: () => (
          <input
            type="checkbox"
            aria-label="Select all vouchers"
            checked={allVisibleChecked}
            onChange={(e) => {
              if (e.target.checked) {
                setCheckedIds(vouchers.map((v) => v.id))
              } else {
                setCheckedIds([])
              }
            }}
            onClick={(e) => e.stopPropagation()}
            className="h-3.5 w-3.5 accent-[var(--accent-primary)] cursor-pointer"
          />
        ),
        meta: { align: 'left', minWidth: '48px' } satisfies LedgerColumnMeta,
        cell: ({ row }) => {
          const isChecked = checkedIdSet.has(row.original.id)
          return (
            <input
              type="checkbox"
              aria-label={`Select voucher ${row.original.voucher_number}`}
              checked={isChecked}
              onChange={() => {}}
              onClick={(e) => {
                e.stopPropagation()
                toggleRowCheck(row.index, row.original.id, e.shiftKey)
              }}
              className="h-3.5 w-3.5 accent-[var(--accent-primary)] cursor-pointer"
            />
          )
        },
      },
      {
        accessorKey: 'voucher_date',
        header: 'Date',
        meta: { align: 'left', mono: true, minWidth: '118px' } satisfies LedgerColumnMeta,
        cell: ({ row }) => (
          <span
            className={cn(
              'code-mono text-[13px] text-muted-text',
              row.original.status === 'CANCELLED' && 'line-through text-disabled-text',
            )}
          >
            {formatDisplayDate(row.original.voucher_date)}
          </span>
        ),
      },
      {
        accessorKey: 'voucher_number',
        header: 'Voucher No.',
        meta: { align: 'left', mono: true, minWidth: '200px' } satisfies LedgerColumnMeta,
        cell: ({ row }) => {
          const ver = row.original.version_seq ?? 1
          return (
            <div className="inline-flex flex-wrap items-center gap-1.5">
              <span
                className={cn(
                  'code-mono text-[13px] font-medium text-primary-text',
                  row.original.status === 'CANCELLED' && 'line-through text-disabled-text',
                )}
              >
                {row.original.voucher_number}
              </span>
              {onOpenVoucherXRay ? (
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation()
                    onOpenVoucherXRay(row.original.id)
                  }}
                  title="Inspect Glass-Box X-Ray"
                  className="inline-flex items-center gap-0.5 rounded-sm border border-border-subtle bg-surface px-1.5 py-0.5 text-[10.5px] font-medium text-muted-text hover:border-accent hover:text-accent cursor-pointer"
                >
                  <Sparkles className="h-2.5 w-2.5" strokeWidth={2} />
                  X-Ray
                </button>
              ) : null}
              {ver > 1 ? (
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation()
                    onOpenEditLog(row.original)
                  }}
                  title="Inspect MCA Rule 3(1) Edit Log (Alt+Q)"
                  className="inline-flex items-center rounded-sm border border-border-subtle bg-muted px-1.5 py-0.5 text-[10.5px] font-medium text-accent hover:border-accent cursor-pointer"
                >
                  <span className="code-mono">v{ver}</span> · Edited
                </button>
              ) : null}
            </div>
          )
        },
      },
      {
        accessorKey: 'voucher_type',
        header: 'Type',
        meta: { align: 'left', minWidth: '108px' } satisfies LedgerColumnMeta,
        cell: ({ row }) => (
          <span className="code-mono text-[12px] font-medium text-muted-text">
            {row.original.voucher_type}
          </span>
        ),
      },
      {
        accessorKey: 'particulars',
        header: 'Particulars & Narration',
        meta: { align: 'left', minWidth: '240px' } satisfies LedgerColumnMeta,
        cell: ({ row }) => {
          const cancelled = row.original.status === 'CANCELLED'
          return (
            <div className="min-w-0 max-w-[240px]">
              <div className="flex items-center justify-between gap-2">
                <p
                  title={row.original.particulars}
                  className={cn(
                    'block max-w-[240px] truncate overflow-hidden text-[14px] font-medium text-primary-text',
                    cancelled && 'line-through text-disabled-text',
                  )}
                >
                  {row.original.particulars}
                </p>
                {row.original.status !== 'POSTED' ? (
                  <StatusIndicator variant="neutral">{row.original.status}</StatusIndicator>
                ) : null}
              </div>
              <p
                title={row.original.narration}
                className="mt-0.5 block max-w-[240px] truncate overflow-hidden text-[12px] text-muted-text"
              >
                {row.original.narration}
              </p>
            </div>
          )
        },
      },
      {
        accessorKey: 'total_debit',
        header: 'Debit (₹)',
        meta: { align: 'right', mono: true, minWidth: '136px' } satisfies LedgerColumnMeta,
        cell: ({ row }) => {
          const cancelled = row.original.status === 'CANCELLED'
          return (
            <span
              className={cn(
                'code-mono text-[13.5px] font-medium text-primary-text',
                cancelled && 'line-through text-disabled-text',
              )}
            >
              {formatCurrency(row.original.total_debit, { showSymbol: false })}
            </span>
          )
        },
      },
      {
        accessorKey: 'total_credit',
        header: 'Credit (₹)',
        meta: {
          align: 'right',
          mono: true,
          minWidth: '136px',
          dividerLeft: true,
        } satisfies LedgerColumnMeta,
        cell: ({ row }) => {
          const cancelled = row.original.status === 'CANCELLED'
          return (
            <span
              className={cn(
                'code-mono text-[13.5px] font-medium text-primary-text',
                cancelled && 'line-through text-disabled-text',
              )}
            >
              {formatCurrency(row.original.total_credit, { showSymbol: false })}
            </span>
          )
        },
      },
    ],
    [allVisibleChecked, checkedIdSet, onOpenEditLog, onOpenVoucherXRay, toggleRowCheck, vouchers],
  )

  return (
    <div className="space-y-4 md:space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <p className="type-xs uppercase text-muted-text">
            Chronological Voucher Register · {dayBookQuery.data?.total_count ?? 0} Vouchers
          </p>
          <h1 className="mt-1 type-h1">Day Book</h1>
        </div>

        <div className="flex items-center gap-2 print:hidden">
          <Button variant="primary" onClick={() => onOpenVoucher('JOURNAL')} shortcut="F7">
            New Entry
          </Button>
          <Button
            variant="secondary"
            shortcut="Ctrl+E"
            leftIcon={<Download className="h-4 w-4" strokeWidth={1.75} />}
            onClick={() => setExportOpen(true)}
          >
            Export
          </Button>
          <Button
            variant="secondary"
            leftIcon={<Printer className="h-4 w-4" strokeWidth={1.75} />}
            onClick={() => window.print()}
          >
            Print
          </Button>
        </div>
      </div>

      <Card padding="none">
        <CardHeader className="print:hidden">
          <div className="flex flex-wrap items-center gap-2.5">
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
            <select
              aria-label="Filter voucher type"
              value={voucherType}
              onChange={(e) => setVoucherType(e.target.value as '' | ApiVoucherType)}
              className="h-9 rounded-sm border border-border-input bg-surface px-2.5 text-[13px] text-primary-text"
            >
              <option value="">All Types</option>
              <option value="CONTRA">Contra (F4)</option>
              <option value="PAYMENT">Payment (F5)</option>
              <option value="RECEIPT">Receipt (F6)</option>
              <option value="JOURNAL">Journal (F7)</option>
              <option value="SALES">Sales (F8)</option>
              <option value="PURCHASE">Purchase (F9)</option>
              <option value="CREDIT_NOTE">Credit Note</option>
              <option value="DEBIT_NOTE">Debit Note</option>
              <option value="TAX_SETOFF">Tax Set-Off (GSTR-3B)</option>
            </select>
            <select
              aria-label="Filter voucher status"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value as '' | ApiVoucherStatus)}
              className="h-9 rounded-sm border border-border-input bg-surface px-2.5 text-[13px] text-primary-text"
            >
              <option value="">All Statuses</option>
              <option value="POSTED">Posted</option>
              <option value="DRAFT">Draft</option>
              <option value="CANCELLED">Cancelled</option>
            </select>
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
              placeholder="Search voucher #, party, ref..."
              aria-label="Search day book"
              className="h-9 w-full rounded-sm border border-border-input bg-surface pl-9 pr-3 text-[13px] text-primary-text placeholder:text-disabled-text"
            />
          </div>
        </CardHeader>

        <DataTable
          ariaLabel="Full Day Book Register"
          data={vouchers}
          columns={columns}
          loading={dayBookQuery.isLoading}
          error={dayBookQuery.isError ? dayBookQuery.error.message : null}
          onRetry={() => dayBookQuery.refetch()}
          selectedRowId={selectedId !== null ? String(selectedId) : null}
          getRowId={(r) => String(r.id)}
          onRowActivate={(r) => {
            const nextVoucher = r.id === selectedId ? null : r
            setInternalSelectedId(nextVoucher?.id ?? null)
            onSelectVoucher?.(nextVoucher)
          }}
          emptyTitle="No vouchers in selected range"
          emptyDescription="Adjust date/type filters or post a new balanced voucher."
          footer={
            <tr>
              <td
                colSpan={5}
                className="border-t-2 border-border-strong px-3 py-2.5 text-[14px] font-semibold text-primary-text"
              >
                Posted Day Book Totals ({dayBookQuery.data?.posted_count ?? 0} posted
                {(dayBookQuery.data?.excluded_count ?? 0) > 0
                  ? ` · ${dayBookQuery.data?.excluded_count} excluded`
                  : ''}
                )
              </td>
              <td className="grand-total-num-cell px-3 py-2.5 pr-4 text-right code-mono text-[14px] font-semibold text-primary-text">
                {formatCurrency(dayBookQuery.data?.posted_total_debit ?? '0.0000', {
                  showSymbol: false,
                })}
              </td>
              <td className="grand-total-num-cell border-l border-border-row px-3 py-2.5 pr-4 text-right code-mono text-[14px] font-semibold text-primary-text">
                {formatCurrency(dayBookQuery.data?.posted_total_credit ?? '0.0000', {
                  showSymbol: false,
                })}
              </td>
            </tr>
          }
        />
      </Card>

      {selectedVoucher ? (
        <Card padding="none">
          <CardHeader className="py-3">
            <div className="flex flex-wrap items-center gap-2">
              <FileSpreadsheet className="h-4 w-4 text-accent" strokeWidth={1.75} />
              <CardTitle>
                <span className="code-mono">{selectedVoucher.voucher_number}</span>
              </CardTitle>
              {(selectedVoucher.version_seq ?? 1) > 1 ? (
                <Badge variant="accent" icon={false}>
                  <span className="code-mono">v{selectedVoucher.version_seq}</span> · Edited
                </Badge>
              ) : null}
            </div>
            <div className="flex flex-wrap items-center gap-2 print:hidden">
              {onOpenVoucherXRay ? (
                <Button
                  variant="secondary"
                  size="sm"
                  leftIcon={<Sparkles className="h-3.5 w-3.5" strokeWidth={1.75} />}
                  onClick={() => onOpenVoucherXRay(selectedVoucher.id)}
                >
                  X-Ray
                </Button>
              ) : null}
              <Button
                variant="secondary"
                size="sm"
                shortcut="Alt+Q"
                leftIcon={<History className="h-3.5 w-3.5" strokeWidth={1.75} />}
                onClick={() => onOpenEditLog(selectedVoucher)}
              >
                Edit Log
              </Button>
              {selectedVoucher.status !== 'CANCELLED' ? (
                <Button
                  variant="secondary"
                  size="sm"
                  leftIcon={<Pencil className="h-3.5 w-3.5" strokeWidth={1.75} />}
                  onClick={() => onEditVoucher(selectedVoucher)}
                >
                  {selectedVoucher.invoice_id ? 'Edit Invoice' : 'Edit Voucher'}
                </Button>
              ) : null}
              {selectedVoucher.status === 'POSTED' && !selectedVoucher.reversed_voucher_id ? (
                <>
                  <Button
                    variant="secondary"
                    size="sm"
                    loading={cancelVoucher.isPending}
                    leftIcon={<RotateCcw className="h-3.5 w-3.5" strokeWidth={1.75} />}
                    onClick={() => handleAction(selectedVoucher, true)}
                  >
                    Mirror Reversal
                  </Button>
                  <Button
                    variant="danger"
                    size="sm"
                    loading={cancelVoucher.isPending}
                    leftIcon={<Ban className="h-3.5 w-3.5" strokeWidth={1.75} />}
                    onClick={() => handleAction(selectedVoucher, false)}
                  >
                    Cancel
                  </Button>
                </>
              ) : null}
              <Button
                variant="ghost"
                size="sm"
                onClick={() => {
                  setInternalSelectedId(null)
                  onSelectVoucher?.(null)
                }}
              >
                Close
              </Button>
            </div>
          </CardHeader>

          <div className="px-4 py-3.5 md:px-5">
            <div className="table-scroll rounded-md border border-border-subtle">
              <table className="w-full min-w-[460px] border-collapse text-[13px]">
                <thead className="bg-table-header">
                  <tr className="h-9 border-b border-border-row text-[11px] font-semibold uppercase tracking-[0.05em] text-muted-text">
                    <th className="px-3 py-2 text-left">Code</th>
                    <th className="px-3 py-2 text-left">Ledger Account</th>
                    <th className="px-3 py-2 pr-4 text-right">Debit (₹)</th>
                    <th className="border-l border-border-row px-3 py-2 pr-4 text-right">
                      Credit (₹)
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {selectedVoucher.lines.map((ln) => {
                    const dr = formatBookAmountCell(ln.debit_amount)
                    const cr = formatBookAmountCell(ln.credit_amount)
                    return (
                      <tr key={ln.id} className="border-b border-border-row last:border-b-0">
                        <td className="px-3 py-2 code-mono text-muted-text">{ln.ledger_code}</td>
                        <td className="px-3 py-2">
                          <button
                            type="button"
                            onClick={() => onOpenLedgerStatement(ln.ledger_id)}
                            className="font-medium text-accent hover:underline cursor-pointer"
                          >
                            {ln.ledger_name}
                          </button>
                        </td>
                        <td className="px-3 py-2 pr-4 text-right code-mono">{dr.text}</td>
                        <td className="border-l border-border-row px-3 py-2 pr-4 text-right code-mono">
                          {cr.text}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          </div>
        </Card>
      ) : null}

      <ExportConfigDrawer
        open={exportOpen}
        onClose={() => setExportOpen(false)}
        reportType="DAY_BOOK"
        reportTitle="Day Book Register"
        defaultPreset="CA_AUDIT_DETAILED"
        context={{
          from_date: fromDate || null,
          to_date: toDate || null,
          voucher_type: voucherType || null,
          status: statusFilter || null,
          search: search.trim() || null,
        }}
        onSuccess={onNotify}
      />

      {activeCheckedIds.length > 0 ? (
        <div className="fixed bottom-4 left-1/2 z-[var(--z-sticky)] -translate-x-1/2 flex flex-wrap items-center gap-3 rounded-lg border border-border-strong bg-raised px-4 py-2.5 shadow-lg print:hidden">
          <span className="text-[13px] font-semibold tabular-nums text-primary-text">
            {activeCheckedIds.length} voucher{activeCheckedIds.length === 1 ? '' : 's'} selected
          </span>
          <Button
            size="sm"
            variant="primary"
            leftIcon={<Layers className="h-3.5 w-3.5" />}
            onClick={handleOpenRecatDrawer}
          >
            Recategorize Ledger...
          </Button>
          <Button
            size="sm"
            variant="ghost"
            leftIcon={<X className="h-3.5 w-3.5" />}
            onClick={() => setCheckedIds([])}
          >
            Clear
          </Button>
        </div>
      ) : null}

      <Drawer
        open={recatOpen}
        onClose={() => setRecatOpen(false)}
        title="Unlimited Batch Recategorize"
        subtitle={`Safely reclassify ${activeCheckedIds.length} selected voucher(s) with SHA-256 MCA Edit Log audit entries.`}
        footer={
          <div className="flex flex-wrap items-center justify-between gap-2">
            <Button variant="secondary" onClick={() => setRecatOpen(false)}>
              Cancel
            </Button>
            <Button
              variant="primary"
              loading={batchRecatMutation.isPending}
              onClick={() => void handleConfirmBatchRecat()}
            >
              Recategorize {activeCheckedIds.length} Vouchers
            </Button>
          </div>
        }
      >
        <div className="space-y-4">
          {recatError ? (
            <div className="rounded-md border border-[var(--status-danger-border)] bg-danger-bg px-3 py-2.5 text-[12.5px] font-medium text-danger">
              {recatError}
            </div>
          ) : null}

          <div className="space-y-1.5">
            <label className="block text-[13px] font-medium text-primary-text">
              Replace Source Ledger
            </label>
            <LedgerCombobox
              ledgers={ledgers}
              valueField="id"
              value={fromLedgerId}
              placeholder="Choose ledger currently inside selected vouchers..."
              onChange={(val) => setFromLedgerId(val ? Number(val) : null)}
            />
          </div>

          <div className="space-y-1.5">
            <label className="block text-[13px] font-medium text-primary-text">
              With New Destination Ledger
            </label>
            <LedgerCombobox
              ledgers={ledgers}
              valueField="id"
              value={toLedgerId}
              placeholder="Choose new target ledger..."
              onChange={(val) => setToLedgerId(val ? Number(val) : null)}
            />
          </div>

          <div className="space-y-1.5">
            <label className="block text-[13px] font-medium text-primary-text">
              MCA Audit Reason (min 3 characters)
            </label>
            <input
              type="text"
              value={recatReason}
              onChange={(e) => setRecatReason(e.target.value)}
              placeholder="e.g. Reclassify misc charges to Repairs & Maintenance"
              className="h-[var(--control-h)] w-full rounded-sm border border-border-input bg-surface px-3 text-[13.5px] text-primary-text"
            />
          </div>

          <label className="flex cursor-pointer items-start gap-2.5 rounded-md border border-border-subtle bg-canvas p-3 text-[12.5px]">
            <input
              type="checkbox"
              checked={skipLocked}
              onChange={(e) => setSkipLocked(e.target.checked)}
              className="mt-0.5 h-4 w-4 accent-[var(--accent-primary)]"
            />
            <span>
              <strong className="block text-primary-text">
                Skip BRS / Fiscal Year / Invoice-locked vouchers
              </strong>
              <span className="text-muted-text">
                When unchecked, locked vouchers fail atomically with HTTP 409 so zero partial edits occur.
              </span>
            </span>
          </label>
        </div>
      </Drawer>
    </div>
  )
}
