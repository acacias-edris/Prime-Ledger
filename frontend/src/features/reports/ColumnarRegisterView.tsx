import { useMemo, useState } from 'react'
import {
  CheckCircle2,
  Clock,
  Columns3,
  Download,
  FileSpreadsheet,
  SlidersHorizontal,
} from 'lucide-react'
import type {
  ColumnarDynamicColumnDTO,
  ColumnarRegisterRowDTO,
  ColumnarRegisterType,
} from '../../api/reporting'
import { ExportConfigDrawer } from '../../components/reporting/ExportConfigDrawer'
import { Badge, type BadgeVariant } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Card } from '../../components/ui/Card'
import { DataTable, type DataTableColumnDef } from '../../components/ui/DataTable'
import { Kbd } from '../../components/ui/Kbd'
import { LedgerCombobox } from '../../components/ui/LedgerCombobox'
import { useLedgers } from '../../hooks/useAccounting'
import { useColumnarRegister, useReportExportShortcut } from '../../hooks/useReporting'
import { cn } from '../../lib/cn'
import { formatCurrency, formatDisplayDate } from '../../lib/format'

export interface ColumnarRegisterInitialState {
  registerType?: ColumnarRegisterType
  ledgerId?: number | null
  fromDate?: string
  toDate?: string
}

export interface ColumnarRegisterViewProps {
  initialState?: ColumnarRegisterInitialState
  onOpenVoucherXRay?: (voucherId: number) => void
  onNotify?: (message: string) => void
}

const REGISTER_OPTIONS: Array<{ id: ColumnarRegisterType; label: string }> = [
  { id: 'SALES', label: 'Sales Register' },
  { id: 'PURCHASE', label: 'Purchase Register' },
  { id: 'CREDIT_NOTE', label: 'Credit Notes' },
  { id: 'DEBIT_NOTE', label: 'Debit Notes' },
  { id: 'LEDGER', label: 'Ledger Columnar' },
]

function gstr2bBadge(status: string | null): { label: string; variant: BadgeVariant } | null {
  if (!status) return null
  if (status === 'EXACT_MATCH') return { label: '2B Matched', variant: 'success' }
  if (status === 'VALUE_MISMATCH') return { label: 'Mismatch', variant: 'warning' }
  if (status === 'REJECTED_IMS') return { label: 'Rejected', variant: 'danger' }
  if (status === 'MISSING_IN_2B') return { label: 'Not in 2B', variant: 'warning' }
  return { label: status.replace(/_/g, ' '), variant: 'neutral' }
}

export function ColumnarRegisterView({
  initialState,
  onOpenVoucherXRay,
  onNotify,
}: ColumnarRegisterViewProps) {
  const [registerType, setRegisterType] = useState<ColumnarRegisterType>(
    initialState?.registerType ?? 'SALES',
  )
  const [ledgerId, setLedgerId] = useState<number | null>(initialState?.ledgerId ?? null)
  const [fromDate, setFromDate] = useState<string>(initialState?.fromDate ?? '')
  const [toDate, setToDate] = useState<string>(initialState?.toDate ?? '')

  const [includeGstin, setIncludeGstin] = useState(true)
  const [includePan, setIncludePan] = useState(false)
  const [includeRefNo, setIncludeRefNo] = useState(true)
  const [includePos, setIncludePos] = useState(true)
  const [includeQty, setIncludeQty] = useState(false)
  const [includeNarration, setIncludeNarration] = useState(false)
  const [includeGstr2bStatus, setIncludeGstr2bStatus] = useState(false)
  const [exportOpen, setExportOpen] = useState(false)

  useReportExportShortcut(true, () => setExportOpen(true))

  const ledgersQuery = useLedgers()
  const ledgers = ledgersQuery.data ?? []

  const columnarQuery = useColumnarRegister({
    register_type: registerType,
    ledger_id: registerType === 'LEDGER' ? ledgerId : undefined,
    from_date: fromDate || undefined,
    to_date: toDate || undefined,
    include_gstin: includeGstin,
    include_pan: includePan,
    include_ref_no: includeRefNo,
    include_pos: includePos,
    include_qty: includeQty,
    include_narration: includeNarration,
    include_gstr2b_status: includeGstr2bStatus,
  })

  const data = columnarQuery.data
  const rows = useMemo(() => data?.rows ?? [], [data])
  const dynamicColumns = useMemo(() => data?.dynamic_columns ?? [], [data])

  const columns = useMemo<DataTableColumnDef<ColumnarRegisterRowDTO>[]>(() => {
    const base: DataTableColumnDef<ColumnarRegisterRowDTO>[] = [
      {
        id: 'voucher_date',
        header: 'Date',
        accessorKey: 'voucher_date',
        meta: { minWidth: '108px', mono: true },
        cell: (ctx) => (
          <span className="code-mono text-[12px] text-secondary-text">
            {formatDisplayDate(ctx.row.original.voucher_date)}
          </span>
        ),
      },
      {
        id: 'voucher_number',
        header: 'Vch #',
        accessorKey: 'voucher_number',
        meta: { minWidth: '136px', mono: true },
        cell: (ctx) => (
          <span className="code-mono text-[12px] font-medium text-primary-text">
            {ctx.row.original.voucher_number}
          </span>
        ),
      },
      {
        id: 'party_name',
        header: 'Particulars / Party',
        accessorKey: 'party_name',
        meta: { minWidth: '220px' },
        cell: (ctx) => (
          <div className="min-w-0 max-w-[240px]">
            <div
              title={ctx.row.original.party_name}
              className="block max-w-[240px] truncate overflow-hidden font-medium text-primary-text"
            >
              {ctx.row.original.party_name}
            </div>
            {includeNarration && ctx.row.original.narration ? (
              <div
                title={ctx.row.original.narration}
                className="mt-0.5 block max-w-[240px] truncate overflow-hidden text-[11px] text-muted-text"
              >
                {ctx.row.original.narration}
              </div>
            ) : null}
          </div>
        ),
      },
    ]

    if (includeGstin) {
      base.push({
        id: 'party_gstin',
        header: 'GSTIN',
        accessorKey: 'party_gstin',
        meta: { minWidth: '168px', mono: true },
        cell: (ctx) => (
          <span className="code-mono text-[12px] text-secondary-text">
            {ctx.row.original.party_gstin ?? 'Unregistered'}
          </span>
        ),
      })
    }

    if (includePan) {
      base.push({
        id: 'party_pan',
        header: 'PAN',
        accessorKey: 'party_pan',
        meta: { minWidth: '112px', mono: true },
        cell: (ctx) => (
          <span className="code-mono text-[12px] text-secondary-text">
            {ctx.row.original.party_pan ?? '—'}
          </span>
        ),
      })
    }

    if (includeRefNo) {
      base.push({
        id: 'ref_no',
        header: 'Ref / Inv #',
        accessorKey: 'ref_no',
        meta: { minWidth: '120px', mono: true },
        cell: (ctx) => (
          <span className="code-mono text-[12px] text-secondary-text">
            {ctx.row.original.ref_no ?? '—'}
          </span>
        ),
      })
    }

    if (includePos) {
      base.push({
        id: 'place_of_supply',
        header: 'POS',
        accessorKey: 'place_of_supply',
        meta: { minWidth: '72px', align: 'center', mono: true },
        cell: (ctx) => (
          <span className="code-mono text-[12px] text-secondary-text">
            {ctx.row.original.place_of_supply ?? '—'}
          </span>
        ),
      })
    }

    if (includeQty) {
      base.push({
        id: 'quantity_summary',
        header: 'Qty / Units',
        accessorKey: 'quantity_summary',
        meta: { minWidth: '120px', align: 'right', mono: true },
        cell: (ctx) => (
          <span className="code-mono text-[12px] text-secondary-text">
            {ctx.row.original.quantity_summary ?? ctx.row.original.total_quantity}
          </span>
        ),
      })
    }

    if (includeGstr2bStatus) {
      base.push({
        id: 'gstr2b_status',
        header: 'GSTR-2B',
        accessorKey: 'gstr2b_status',
        meta: { minWidth: '118px', align: 'center' },
        cell: (ctx) => {
          const info = gstr2bBadge(ctx.row.original.gstr2b_status)
          if (!info) return <span className="text-[11px] text-muted-text">—</span>
          return (
            <Badge
              variant={info.variant}
              icon={
                info.variant === 'success' ? (
                  <CheckCircle2 className="h-3 w-3" strokeWidth={2} />
                ) : (
                  <Clock className="h-3 w-3" strokeWidth={2} />
                )
              }
            >
              {info.label}
            </Badge>
          )
        },
      })
    }

    base.push({
      id: 'taxable_value',
      header: 'Taxable Value',
      accessorKey: 'taxable_value',
      meta: { minWidth: '140px', align: 'right', mono: true, dividerLeft: true },
      cell: (ctx) => (
        <span className="code-mono num-tabular font-medium text-primary-text">
          {formatCurrency(ctx.row.original.taxable_value)}
        </span>
      ),
    })

    dynamicColumns.forEach((col: ColumnarDynamicColumnDTO) => {
      base.push({
        id: `dyn_${col.key}`,
        header: col.label,
        accessorFn: (row) => row.dynamic_values[col.key] ?? '0.0000',
        meta: { minWidth: '136px', align: 'right', mono: true },
        cell: (ctx) => {
          const raw = ctx.row.original.dynamic_values[col.key] ?? '0.0000'
          const isZero = Number(raw) === 0
          return (
            <span
              className={cn(
                'code-mono num-tabular',
                isZero ? 'text-muted-text' : 'text-primary-text',
              )}
            >
              {formatCurrency(raw)}
            </span>
          )
        },
      })
    })

    base.push({
      id: 'gross_total',
      header: 'Gross Total',
      accessorKey: 'gross_total',
      meta: { minWidth: '148px', align: 'right', mono: true, dividerLeft: true },
      cell: (ctx) => (
        <span className="code-mono num-tabular font-semibold text-primary-text">
          {formatCurrency(ctx.row.original.gross_total)}
        </span>
      ),
    })

    return base
  }, [
    dynamicColumns,
    includeGstin,
    includePan,
    includeRefNo,
    includePos,
    includeQty,
    includeNarration,
    includeGstr2bStatus,
  ])

  const optionalColumnCount =
    (includeGstin ? 1 : 0) +
    (includePan ? 1 : 0) +
    (includeRefNo ? 1 : 0) +
    (includePos ? 1 : 0) +
    (includeQty ? 1 : 0) +
    (includeGstr2bStatus ? 1 : 0)

  const toggleChips: Array<{ label: string; active: boolean; toggle: () => void }> = [
    { label: 'Show GSTIN', active: includeGstin, toggle: () => setIncludeGstin((v) => !v) },
    { label: 'Show PAN', active: includePan, toggle: () => setIncludePan((v) => !v) },
    { label: 'Show Ref No', active: includeRefNo, toggle: () => setIncludeRefNo((v) => !v) },
    { label: 'Show POS', active: includePos, toggle: () => setIncludePos((v) => !v) },
    { label: 'Show Qty', active: includeQty, toggle: () => setIncludeQty((v) => !v) },
    {
      label: 'Show Narration',
      active: includeNarration,
      toggle: () => setIncludeNarration((v) => !v),
    },
    {
      label: 'Show 2B Match',
      active: includeGstr2bStatus,
      toggle: () => setIncludeGstr2bStatus((v) => !v),
    },
  ]

  const footerRow = data ? (
    <tr className="font-semibold text-primary-text">
      <td
        colSpan={3 + optionalColumnCount}
        className="sticky left-0 z-20 bg-row-group sticky-first-col border-t-2 border-border-strong px-3.5 py-2.5 text-[12px] uppercase tracking-wide text-muted-text whitespace-nowrap"
      >
        Columnar Total ({data.totals.row_count} {data.totals.row_count === 1 ? 'entry' : 'entries'})
      </td>
      <td className="grand-total-num-cell border-l border-border-row px-3.5 py-2.5 text-right pr-4 whitespace-nowrap">
        {formatCurrency(data.totals.taxable_value)}
      </td>
      {dynamicColumns.map((col) => (
        <td key={`tot_${col.key}`} className="grand-total-num-cell px-3.5 py-2.5 text-right pr-4 whitespace-nowrap">
          {formatCurrency(data.totals.dynamic_totals[col.key] ?? '0.0000')}
        </td>
      ))}
      <td className="grand-total-num-cell border-l border-border-row px-3.5 py-2.5 text-right pr-4 font-bold whitespace-nowrap">
        {formatCurrency(data.totals.gross_total)}
      </td>
    </tr>
  ) : null

  const needsLedgerSelection = registerType === 'LEDGER' && !ledgerId

  return (
    <div className="space-y-4">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <Columns3 className="h-5 w-5 text-accent" strokeWidth={1.75} aria-hidden="true" />
            <h1 className="text-[18px] font-semibold tracking-tight text-primary-text">
              Columnar Register
            </h1>
            <Badge variant="neutral" icon={<FileSpreadsheet className="h-3 w-3" />}>
              Tally F8 Pivot
            </Badge>
          </div>
          <p className="mt-0.5 text-[13px] text-secondary-text">
            Multi-column GST &amp; statutory register spreading taxable value, CGST/SGST/IGST, and
            ledger heads horizontally.
          </p>
        </div>

        <div className="flex items-center gap-2 print:hidden">
          <Button
            variant="secondary"
            leftIcon={<Download className="h-4 w-4" strokeWidth={1.75} />}
            onClick={() => setExportOpen(true)}
            shortcut="Ctrl+E"
          >
            Export
          </Button>
        </div>
      </div>

      {/* Control Strip */}
      <Card padding="sm">
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <div className="flex flex-wrap gap-1 rounded-md border border-border-subtle bg-muted p-1">
              {REGISTER_OPTIONS.map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => setRegisterType(opt.id)}
                  className={cn(
                    'rounded-sm px-2.5 py-1 text-[12px] font-medium transition-colors',
                    registerType === opt.id
                      ? 'bg-surface text-accent shadow-xs'
                      : 'text-secondary-text hover:text-primary-text',
                  )}
                >
                  {opt.label}
                </button>
              ))}
            </div>

            {registerType === 'LEDGER' ? (
              <div className="w-full min-w-[260px] sm:w-[320px]">
                <LedgerCombobox
                  ledgers={ledgers}
                  value={ledgerId}
                  onChange={(val) => setLedgerId(typeof val === 'number' ? val : null)}
                  placeholder="Select target ledger for columnar pivot..."
                  ariaLabel="Target ledger for columnar register"
                />
              </div>
            ) : null}

            <div className="ml-auto flex flex-wrap items-center gap-2">
              <label className="flex items-center gap-1.5 text-[12px] text-secondary-text">
                <span>From</span>
                <input
                  type="date"
                  value={fromDate}
                  onChange={(e) => setFromDate(e.target.value)}
                  className="h-8 rounded-sm border border-border-input bg-surface px-2 text-[12px] text-primary-text"
                />
              </label>
              <label className="flex items-center gap-1.5 text-[12px] text-secondary-text">
                <span>To</span>
                <input
                  type="date"
                  value={toDate}
                  onChange={(e) => setToDate(e.target.value)}
                  className="h-8 rounded-sm border border-border-input bg-surface px-2 text-[12px] text-primary-text"
                />
              </label>
            </div>
          </div>

          {/* F8 Column Toggle Chips */}
          <div className="flex flex-wrap items-center gap-1.5 border-t border-border-subtle pt-2.5">
            <span className="mr-1 inline-flex items-center gap-1 text-[11px] font-medium uppercase tracking-wide text-muted-text">
              <SlidersHorizontal className="h-3.5 w-3.5" strokeWidth={1.75} />
              Columns
            </span>
            {toggleChips.map((chip) => (
              <button
                key={chip.label}
                type="button"
                aria-pressed={chip.active}
                onClick={chip.toggle}
                className={cn(
                  'rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition-colors',
                  chip.active
                    ? 'border-accent bg-row-selected text-accent'
                    : 'border-border-subtle bg-surface text-secondary-text hover:bg-muted',
                )}
              >
                {chip.label}
              </button>
            ))}
            <span className="ml-auto hidden items-center gap-1 text-[11px] text-muted-text md:inline-flex">
              Press <Kbd>Ctrl+E</Kbd> to export exact active columns
            </span>
          </div>
        </div>
      </Card>

      {/* Main Columnar Table */}
      {needsLedgerSelection ? (
        <Card padding="md">
          <div className="py-8 text-center">
            <Columns3 className="mx-auto h-8 w-8 text-muted-text" strokeWidth={1.5} />
            <h2 className="mt-2 text-[14px] font-semibold text-primary-text">
              Select a Ledger for Ledger Columnar Pivot
            </h2>
            <p className="mt-1 text-[12px] text-secondary-text">
              Choose any Bank, Cash, Expense, or Party ledger above to spread its opposite contra
              entries across dynamic columns.
            </p>
          </div>
        </Card>
      ) : (
        <DataTable<ColumnarRegisterRowDTO>
          data={rows}
          columns={columns}
          density="compact"
          loading={columnarQuery.isLoading}
          error={
            columnarQuery.error instanceof Error ? columnarQuery.error.message : null
          }
          onRetry={() => void columnarQuery.refetch()}
          getRowId={(r) => String(r.voucher_id)}
          onRowActivate={(r) => onOpenVoucherXRay?.(r.voucher_id)}
          footer={footerRow}
          emptyTitle="No vouchers in this columnar register"
          emptyDescription="Adjust the register type or date range above to inspect entries."
          ariaLabel="Columnar Register Table"
        />
      )}

      <ExportConfigDrawer
        open={exportOpen}
        onClose={() => setExportOpen(false)}
        reportType="COLUMNAR"
        reportTitle={`Columnar Register (${registerType.replace(/_/g, ' ')})`}
        defaultPreset="GST_COLUMNAR"
        context={{
          register_type: registerType,
          ledger_id: registerType === 'LEDGER' ? ledgerId : null,
          from_date: fromDate || null,
          to_date: toDate || null,
        }}
        onSuccess={onNotify}
      />
    </div>
  )
}
