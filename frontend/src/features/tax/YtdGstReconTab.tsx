import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  Download,
  FileCheck2,
  FileUp,
  Landmark,
  ShieldAlert,
  Upload,
} from 'lucide-react'
import { ExportConfigDrawer } from '../../components/reporting/ExportConfigDrawer'
import { Badge, type BadgeVariant } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Card, CardHeader, CardTitle } from '../../components/ui/Card'
import { DataTable, type DataTableColumnDef } from '../../components/ui/DataTable'
import { Drawer } from '../../components/ui/Drawer'
import {
  useImportGstr2a,
  useUpsertPortalSnapshot,
  useYtdGstRecon,
  type GstFilingStatus,
  type GstPortalSnapshotType,
  type YtdReconMonthRowDTO,
} from '../../hooks/useIndiaTax'
import { useReportExportShortcut } from '../../hooks/useReporting'
import { coreApi } from '../../lib/api'
import { cn } from '../../lib/cn'
import { formatCurrency, formatDisplayDate } from '../../lib/format'

export interface YtdGstReconTabProps {
  defaultPeriod: string
  onNotify: (message: string) => void
}

function filingStatusBadge(status: GstFilingStatus): { label: string; variant: BadgeVariant } {
  switch (status) {
    case 'FILED':
      return { label: 'Filed', variant: 'success' }
    case 'IN_PROGRESS':
      return { label: 'In Progress', variant: 'warning' }
    case 'NOT_FILED':
      return { label: 'Not Filed', variant: 'neutral' }
  }
}

function mirrorBadge(status: 'NO_SNAPSHOT' | 'MATCHED' | 'VARIANCE'): {
  label: string
  variant: BadgeVariant
} {
  switch (status) {
    case 'MATCHED':
      return { label: 'Matched', variant: 'success' }
    case 'VARIANCE':
      return { label: 'Variance', variant: 'warning' }
    case 'NO_SNAPSHOT':
      return { label: 'No Snapshot', variant: 'neutral' }
  }
}

export function YtdGstReconTab({ defaultPeriod, onNotify }: YtdGstReconTabProps) {
  const [selectedFyId, setSelectedFyId] = useState<number | undefined>(undefined)
  const [snapshotDrawerOpen, setSnapshotDrawerOpen] = useState(false)
  const [import2aDrawerOpen, setImport2aDrawerOpen] = useState(false)
  const [lateFilerDrawerOpen, setLateFilerDrawerOpen] = useState(false)
  const [exportOpen, setExportOpen] = useState(false)

  // Snapshot Drawer state
  const [snapMode, setSnapMode] = useState<'MANUAL' | 'FILE'>('MANUAL')
  const [snapPeriod, setSnapPeriod] = useState(defaultPeriod)
  const [snapType, setSnapType] = useState<GstPortalSnapshotType>('GSTR1_FILED')
  const [snapStatus, setSnapStatus] = useState<GstFilingStatus>('FILED')
  const [snapDate, setSnapDate] = useState('')
  const [snapArn, setSnapArn] = useState('')
  const [outTaxable, setOutTaxable] = useState('0')
  const [outIgst, setOutIgst] = useState('0')
  const [outCgst, setOutCgst] = useState('0')
  const [outSgst, setOutSgst] = useState('0')
  const [outCess, setOutCess] = useState('0')
  const [itcIgst, setItcIgst] = useState('0')
  const [itcCgst, setItcCgst] = useState('0')
  const [itcSgst, setItcSgst] = useState('0')
  const [itcCess, setItcCess] = useState('0')
  const [cashBal, setCashBal] = useState('0')
  const [creditBal, setCreditBal] = useState('0')
  const [liabBal, setLiabBal] = useState('0')
  const [snapFile, setSnapFile] = useState<File | null>(null)
  const [snapError, setSnapError] = useState<string | null>(null)

  // GSTR-2A Import Drawer state
  const [period2a, setPeriod2a] = useState(defaultPeriod)
  const [file2a, setFile2a] = useState<File | null>(null)
  const [error2a, setError2a] = useState<string | null>(null)

  useReportExportShortcut(true, () => setExportOpen(true))

  const fyQuery = useQuery({
    queryKey: ['core', 'fiscal-years'],
    queryFn: coreApi.listFiscalYears,
  })
  const reconQuery = useYtdGstRecon(selectedFyId)
  const snapshotMutation = useUpsertPortalSnapshot()
  const import2aMutation = useImportGstr2a()

  const data = reconQuery.data
  const months = useMemo(() => data?.months ?? [], [data])

  const columns = useMemo<DataTableColumnDef<YtdReconMonthRowDTO>[]>(
    () => [
      {
        id: 'month_label',
        header: 'Month',
        accessorKey: 'month_label',
        meta: { minWidth: '128px' },
        cell: (ctx) => (
          <div>
            <div className="font-medium text-primary-text">{ctx.row.original.month_label}</div>
            <div className="code-mono text-[10px] text-muted-text">
              {ctx.row.original.period_mmyyyy}
            </div>
          </div>
        ),
      },
      {
        id: 'books_outward_tax',
        header: 'Books Tax',
        accessorKey: 'books_outward_tax',
        meta: { minWidth: '136px', align: 'right', mono: true },
        cell: (ctx) => (
          <span className="code-mono num-tabular text-primary-text">
            {formatCurrency(ctx.row.original.books_outward_tax)}
          </span>
        ),
      },
      {
        id: 'gstr1_tax',
        header: 'GSTR-1 Tax',
        accessorKey: 'gstr1_tax',
        meta: { minWidth: '148px', align: 'right', mono: true },
        cell: (ctx) => {
          const st = filingStatusBadge(ctx.row.original.gstr1_status)
          return (
            <div className="flex flex-col items-end gap-0.5">
              <span className="code-mono num-tabular text-primary-text">
                {formatCurrency(ctx.row.original.gstr1_tax)}
              </span>
              <Badge variant={st.variant}>{st.label}</Badge>
            </div>
          )
        },
      },
      {
        id: 'gstr3b_outward_tax',
        header: '3B Outward',
        accessorKey: 'gstr3b_outward_tax',
        meta: { minWidth: '136px', align: 'right', mono: true },
        cell: (ctx) => (
          <span className="code-mono num-tabular text-primary-text">
            {formatCurrency(ctx.row.original.gstr3b_outward_tax)}
          </span>
        ),
      },
      {
        id: 'diff_1_vs_3b_tax',
        header: '1 vs 3B (DRC-01B)',
        accessorKey: 'diff_1_vs_3b_tax',
        meta: { minWidth: '156px', align: 'right', mono: true, dividerLeft: true },
        cell: (ctx) => {
          const row = ctx.row.original
          return (
            <div className="flex flex-col items-end gap-0.5">
              <span
                className={cn(
                  'code-mono num-tabular font-medium',
                  row.drc_01b_risk ? 'text-danger' : 'text-primary-text',
                )}
              >
                {formatCurrency(row.diff_1_vs_3b_tax)}
              </span>
              {row.drc_01b_risk ? (
                <Badge
                  variant="danger"
                  icon={<ShieldAlert className="h-3 w-3" strokeWidth={2} />}
                >
                  DRC-01B
                </Badge>
              ) : null}
            </div>
          )
        },
      },
      {
        id: 'books_itc_total',
        header: 'Books ITC',
        accessorKey: 'books_itc_total',
        meta: { minWidth: '136px', align: 'right', mono: true, dividerLeft: true },
        cell: (ctx) => (
          <span className="code-mono num-tabular text-primary-text">
            {formatCurrency(ctx.row.original.books_itc_total)}
          </span>
        ),
      },
      {
        id: 'gstr2b_itc_total',
        header: 'GSTR-2B ITC',
        accessorKey: 'gstr2b_itc_total',
        meta: { minWidth: '136px', align: 'right', mono: true },
        cell: (ctx) => (
          <span className="code-mono num-tabular text-primary-text">
            {formatCurrency(ctx.row.original.gstr2b_itc_total)}
          </span>
        ),
      },
      {
        id: 'gstr2a_itc_total',
        header: 'GSTR-2A ITC',
        accessorKey: 'gstr2a_itc_total',
        meta: { minWidth: '136px', align: 'right', mono: true },
        cell: (ctx) => (
          <span className="code-mono num-tabular text-muted-text">
            {formatCurrency(ctx.row.original.gstr2a_itc_total)}
          </span>
        ),
      },
      {
        id: 'gstr3b_itc_total',
        header: '3B Claimed',
        accessorKey: 'gstr3b_itc_total',
        meta: { minWidth: '136px', align: 'right', mono: true },
        cell: (ctx) => (
          <span className="code-mono num-tabular text-primary-text">
            {formatCurrency(ctx.row.original.gstr3b_itc_total)}
          </span>
        ),
      },
      {
        id: 'diff_3b_vs_2b_itc',
        header: '3B vs 2B (DRC-01C)',
        accessorKey: 'diff_3b_vs_2b_itc',
        meta: { minWidth: '156px', align: 'right', mono: true, dividerLeft: true },
        cell: (ctx) => {
          const row = ctx.row.original
          return (
            <div className="flex flex-col items-end gap-0.5">
              <span
                className={cn(
                  'code-mono num-tabular font-medium',
                  row.drc_01c_risk ? 'text-danger' : 'text-primary-text',
                )}
              >
                {formatCurrency(row.diff_3b_vs_2b_itc)}
              </span>
              {row.drc_01c_risk ? (
                <Badge
                  variant="danger"
                  icon={<AlertTriangle className="h-3 w-3" strokeWidth={2} />}
                >
                  DRC-01C
                </Badge>
              ) : null}
            </div>
          )
        },
      },
      {
        id: 'late_filer_count',
        header: '2A Only',
        accessorKey: 'late_filer_count',
        meta: { minWidth: '88px', align: 'center' },
        cell: (ctx) =>
          ctx.row.original.late_filer_count > 0 ? (
            <button
              type="button"
              onClick={() => setLateFilerDrawerOpen(true)}
              className="inline-flex items-center gap-1 rounded-full bg-warning-bg px-2 py-0.5 text-[11px] font-medium text-warning hover:underline"
            >
              <Clock className="h-3 w-3" strokeWidth={2} />
              {ctx.row.original.late_filer_count}
            </button>
          ) : (
            <span className="text-[11px] text-muted-text">0</span>
          ),
      },
    ],
    [],
  )

  const handleSaveSnapshot = async () => {
    setSnapError(null)
    if (!/^\d{6}$/.test(snapPeriod)) {
      setSnapError('Return period must be MMYYYY (for example 102026).')
      return
    }
    try {
      if (snapMode === 'FILE') {
        if (!snapFile) {
          setSnapError('Choose a portal JSON file to upload.')
          return
        }
        await snapshotMutation.mutateAsync({
          mode: 'file',
          period: snapPeriod,
          snapshotType: snapType,
          file: snapFile,
          filingStatus: snapStatus,
          filingDate: snapDate || undefined,
          arn: snapArn.trim() || undefined,
        })
      } else {
        await snapshotMutation.mutateAsync({
          mode: 'manual',
          period: snapPeriod,
          payload: {
            snapshot_type: snapType,
            filing_status: snapStatus,
            filing_date: snapDate || null,
            arn: snapArn.trim() || null,
            outward_taxable: outTaxable || '0',
            outward_igst: outIgst || '0',
            outward_cgst: outCgst || '0',
            outward_sgst: outSgst || '0',
            outward_cess: outCess || '0',
            itc_igst: itcIgst || '0',
            itc_cgst: itcCgst || '0',
            itc_sgst: itcSgst || '0',
            itc_cess: itcCess || '0',
            cash_ledger_balance: cashBal || '0',
            credit_ledger_balance: creditBal || '0',
            liability_ledger_balance: liabBal || '0',
          },
        })
      }
      setSnapshotDrawerOpen(false)
      onNotify(`Saved ${snapType.replace(/_/g, ' ')} portal snapshot for ${snapPeriod}.`)
    } catch (err) {
      setSnapError(err instanceof Error ? err.message : 'Unable to save portal snapshot.')
    }
  }

  const handleImport2a = async () => {
    setError2a(null)
    if (!/^\d{6}$/.test(period2a)) {
      setError2a('Period must be MMYYYY.')
      return
    }
    if (!file2a) {
      setError2a('Select a GSTR-2A JSON file.')
      return
    }
    try {
      const res = await import2aMutation.mutateAsync({ period: period2a, file: file2a })
      setImport2aDrawerOpen(false)
      setFile2a(null)
      onNotify(`Imported ${res.imported_count} new & ${res.updated_count} updated GSTR-2A records.`)
    } catch (err) {
      setError2a(err instanceof Error ? err.message : 'GSTR-2A import failed.')
    }
  }

  const ytdTotalsRow = data ? (
    <tr className="font-semibold text-primary-text">
      <td className="sticky left-0 z-20 bg-row-group sticky-first-col border-t-2 border-border-strong px-3.5 py-2.5 text-[12px] uppercase tracking-wide text-muted-text whitespace-nowrap">
        YTD Total ({data.fiscal_year_label})
      </td>
      <td className="grand-total-num-cell px-3.5 py-2.5 text-right pr-4 whitespace-nowrap">
        {formatCurrency(data.ytd_totals.books_outward_tax)}
      </td>
      <td className="grand-total-num-cell px-3.5 py-2.5 text-right pr-4 whitespace-nowrap">
        {formatCurrency(data.ytd_totals.gstr1_tax)}
      </td>
      <td className="grand-total-num-cell px-3.5 py-2.5 text-right pr-4 whitespace-nowrap">
        {formatCurrency(data.ytd_totals.gstr3b_outward_tax)}
      </td>
      <td className="grand-total-num-cell border-l border-border-row px-3.5 py-2.5 text-right pr-4 whitespace-nowrap">
        {formatCurrency(data.ytd_totals.diff_1_vs_3b_tax)}
      </td>
      <td className="grand-total-num-cell border-l border-border-row px-3.5 py-2.5 text-right pr-4 whitespace-nowrap">
        {formatCurrency(data.ytd_totals.books_itc_total)}
      </td>
      <td className="grand-total-num-cell px-3.5 py-2.5 text-right pr-4 whitespace-nowrap">
        {formatCurrency(data.ytd_totals.gstr2b_itc_total)}
      </td>
      <td className="grand-total-num-cell px-3.5 py-2.5 text-right pr-4 whitespace-nowrap">
        {formatCurrency(data.ytd_totals.gstr2a_itc_total)}
      </td>
      <td className="grand-total-num-cell px-3.5 py-2.5 text-right pr-4 whitespace-nowrap">
        {formatCurrency(data.ytd_totals.gstr3b_itc_total)}
      </td>
      <td className="grand-total-num-cell border-l border-border-row px-3.5 py-2.5 text-right pr-4 whitespace-nowrap">
        {formatCurrency(data.ytd_totals.diff_3b_vs_2b_itc)}
      </td>
      <td className="grand-total-num-cell px-3.5 py-2.5 text-center text-[12px] whitespace-nowrap">
        {data.late_filing_2a_only.length}
      </td>
    </tr>
  ) : null

  return (
    <div className="space-y-4">
      {/* Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <label className="flex items-center gap-1.5 text-[12px] font-medium text-secondary-text">
            <span>Fiscal Year</span>
            <select
              aria-label="Select fiscal year for YTD recon"
              value={selectedFyId ?? data?.fiscal_year_id ?? ''}
              onChange={(e) => setSelectedFyId(e.target.value ? Number(e.target.value) : undefined)}
              className="h-8 rounded-sm border border-border-input bg-surface px-2.5 text-[12px] text-primary-text"
            >
              {(fyQuery.data ?? []).map((fy) => (
                <option key={fy.id} value={fy.id}>
                  {fy.label}
                </option>
              ))}
            </select>
          </label>
          {data?.company_gstin ? (
            <Badge variant="neutral">GSTIN {data.company_gstin}</Badge>
          ) : null}
        </div>

        <div className="flex flex-wrap items-center gap-2 print:hidden">
          <Button
            variant="secondary"
            size="sm"
            leftIcon={<FileCheck2 className="h-3.5 w-3.5" strokeWidth={1.75} />}
            onClick={() => {
              setSnapError(null)
              setSnapshotDrawerOpen(true)
            }}
          >
            Record Portal Snapshot
          </Button>
          <Button
            variant="secondary"
            size="sm"
            leftIcon={<Upload className="h-3.5 w-3.5" strokeWidth={1.75} />}
            onClick={() => {
              setError2a(null)
              setImport2aDrawerOpen(true)
            }}
          >
            Import GSTR-2A JSON
          </Button>
          <Button
            variant="secondary"
            size="sm"
            leftIcon={<Clock className="h-3.5 w-3.5" strokeWidth={1.75} />}
            onClick={() => setLateFilerDrawerOpen(true)}
          >
            Late-Filer 2A ({data?.late_filing_2a_only.length ?? 0})
          </Button>
          <Button
            variant="secondary"
            size="sm"
            shortcut="Ctrl+E"
            leftIcon={<Download className="h-3.5 w-3.5" strokeWidth={1.75} />}
            onClick={() => setExportOpen(true)}
          >
            Export
          </Button>
        </div>
      </div>

      {/* 4 KPI Strip */}
      {data ? (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <Card padding="sm">
            <div className="text-[11px] font-medium uppercase tracking-wide text-muted-text">
              YTD Outward Tax (Books vs 3B)
            </div>
            <div className="mt-1 flex items-baseline justify-between gap-2">
              <span className="code-mono num-tabular text-[18px] font-semibold text-primary-text">
                {formatCurrency(data.ytd_totals.books_outward_tax)}
              </span>
              <span className="code-mono text-[11px] text-secondary-text">
                3B: {formatCurrency(data.ytd_totals.gstr3b_outward_tax)}
              </span>
            </div>
          </Card>

          <Card padding="sm">
            <div className="text-[11px] font-medium uppercase tracking-wide text-muted-text">
              DRC-01B Risk Months
            </div>
            <div className="mt-1 flex items-center justify-between gap-2">
              <span className="code-mono num-tabular text-[18px] font-semibold text-primary-text">
                {data.drc_01b_risk_months.length}
              </span>
              {data.drc_01b_risk_months.length > 0 ? (
                <Badge
                  variant="danger"
                  icon={<ShieldAlert className="h-3 w-3" strokeWidth={2} />}
                >
                  R1 &gt; 3B Variance
                </Badge>
              ) : (
                <Badge
                  variant="success"
                  icon={<CheckCircle2 className="h-3 w-3" strokeWidth={2} />}
                >
                  Notice Free
                </Badge>
              )}
            </div>
          </Card>

          <Card padding="sm">
            <div className="text-[11px] font-medium uppercase tracking-wide text-muted-text">
              DRC-01C Risk Months
            </div>
            <div className="mt-1 flex items-center justify-between gap-2">
              <span className="code-mono num-tabular text-[18px] font-semibold text-primary-text">
                {data.drc_01c_risk_months.length}
              </span>
              {data.drc_01c_risk_months.length > 0 ? (
                <Badge
                  variant="danger"
                  icon={<AlertTriangle className="h-3 w-3" strokeWidth={2} />}
                >
                  3B ITC &gt; 2B
                </Badge>
              ) : (
                <Badge
                  variant="success"
                  icon={<CheckCircle2 className="h-3 w-3" strokeWidth={2} />}
                >
                  ITC Reconciled
                </Badge>
              )}
            </div>
          </Card>

          <Card padding="sm">
            <div className="text-[11px] font-medium uppercase tracking-wide text-muted-text">
              2A-Only Late Filers
            </div>
            <div className="mt-1 flex items-center justify-between gap-2">
              <span className="code-mono num-tabular text-[18px] font-semibold text-primary-text">
                {data.late_filing_2a_only.length}
              </span>
              <button
                type="button"
                onClick={() => setLateFilerDrawerOpen(true)}
                className="text-[12px] font-medium text-accent hover:underline"
              >
                Inspect Queue
              </button>
            </div>
          </Card>
        </div>
      ) : null}

      {/* 12-Month Matrix */}
      <DataTable<YtdReconMonthRowDTO>
        data={months}
        columns={columns}
        density="compact"
        loading={reconQuery.isLoading}
        error={reconQuery.error instanceof Error ? reconQuery.error.message : null}
        onRetry={() => void reconQuery.refetch()}
        getRowId={(r) => r.period_mmyyyy}
        footer={ytdTotalsRow}
        ariaLabel="12-Month Apr-Mar YTD GST Reconciliation Matrix"
      />

      {/* Portal Electronic Ledger Mirror */}
      {data ? (
        <Card padding="none">
          <CardHeader>
            <div>
              <CardTitle>GST Portal Electronic Ledger Mirror</CardTitle>
              <p className="mt-0.5 text-[12px] text-secondary-text">
                {data.portal_ledger_mirror.snapshot_period
                  ? `Latest Electronic Ledger snapshot period: ${data.portal_ledger_mirror.snapshot_period}`
                  : 'No Electronic Ledger snapshot recorded yet. Use Record Portal Snapshot to compare balances.'}
              </p>
            </div>
          </CardHeader>
          <div className="p-4 grid grid-cols-1 gap-3 md:grid-cols-3">
            {[
              data.portal_ledger_mirror.cash,
              data.portal_ledger_mirror.credit,
              data.portal_ledger_mirror.liability,
            ].map((head) => {
              const badge = mirrorBadge(head.status)
              return (
                <div
                  key={head.head}
                  className="rounded-md border border-border-subtle bg-muted p-3"
                >
                  <div className="flex items-center justify-between">
                    <span className="inline-flex items-center gap-1.5 text-[12px] font-semibold text-primary-text">
                      <Landmark className="h-3.5 w-3.5 text-accent" strokeWidth={1.75} />
                      Electronic {head.head} Ledger
                    </span>
                    <Badge variant={badge.variant}>{badge.label}</Badge>
                  </div>
                  <dl className="mt-2.5 space-y-1 text-[12px]">
                    <div className="flex justify-between">
                      <dt className="text-secondary-text">Portal Balance</dt>
                      <dd className="code-mono num-tabular font-medium text-primary-text">
                        {formatCurrency(head.portal_balance)}
                      </dd>
                    </div>
                    <div className="flex justify-between">
                      <dt className="text-secondary-text">Books GL Balance</dt>
                      <dd className="code-mono num-tabular text-primary-text">
                        {formatCurrency(head.books_gl_balance)}
                      </dd>
                    </div>
                    <div className="flex justify-between border-t border-border-subtle pt-1">
                      <dt className="font-medium text-secondary-text">Variance</dt>
                      <dd
                        className={cn(
                          'code-mono num-tabular font-semibold',
                          head.status === 'VARIANCE' ? 'text-warning' : 'text-primary-text',
                        )}
                      >
                        {formatCurrency(head.variance)}
                      </dd>
                    </div>
                  </dl>
                </div>
              )
            })}
          </div>
        </Card>
      ) : null}

      {/* Record Portal Snapshot Drawer */}
      <Drawer
        open={snapshotDrawerOpen}
        onClose={() => setSnapshotDrawerOpen(false)}
        title="Record GST Portal Snapshot"
        subtitle="Upsert GSTR-1 Filed, GSTR-3B Filed, or Electronic Ledger balances"
        widthClassName="max-w-lg"
        footer={
          <div className="flex w-full justify-end gap-2">
            <Button variant="ghost" onClick={() => setSnapshotDrawerOpen(false)}>
              Cancel
            </Button>
            <Button
              variant="primary"
              loading={snapshotMutation.isPending}
              onClick={() => void handleSaveSnapshot()}
            >
              Save Snapshot
            </Button>
          </div>
        }
      >
        <div className="space-y-4">
          {snapError ? (
            <div className="rounded-md border border-danger-border bg-danger-bg px-3 py-2 text-[12px] text-danger">
              {snapError}
            </div>
          ) : null}

          <div className="grid grid-cols-2 gap-1 rounded-md border border-border-subtle bg-muted p-1">
            {(['MANUAL', 'FILE'] as const).map((m) => (
              <button
                key={m}
                type="button"
                onClick={() => setSnapMode(m)}
                className={cn(
                  'h-8 rounded-sm text-[12px] font-medium transition-colors',
                  snapMode === m
                    ? 'bg-surface text-accent shadow-xs'
                    : 'text-secondary-text hover:text-primary-text',
                )}
              >
                {m === 'MANUAL' ? 'Manual Entry' : 'Upload GSTN JSON'}
              </button>
            ))}
          </div>

          <div className="grid grid-cols-2 gap-3">
            <label className="space-y-1 text-[12px]">
              <span className="font-medium text-primary-text">Period (MMYYYY)</span>
              <input
                type="text"
                maxLength={6}
                value={snapPeriod}
                onChange={(e) => setSnapPeriod(e.target.value)}
                className="code-mono h-9 w-full rounded-sm border border-border-input bg-surface px-2.5 text-primary-text"
              />
            </label>
            <label className="space-y-1 text-[12px]">
              <span className="font-medium text-primary-text">Snapshot Type</span>
              <select
                value={snapType}
                onChange={(e) => setSnapType(e.target.value as GstPortalSnapshotType)}
                className="h-9 w-full rounded-sm border border-border-input bg-surface px-2.5 text-primary-text"
              >
                <option value="GSTR1_FILED">GSTR-1 Filed</option>
                <option value="GSTR3B_FILED">GSTR-3B Filed</option>
                <option value="ELECTRONIC_LEDGER">Electronic Cash/Credit/Liability Ledger</option>
              </select>
            </label>
          </div>

          <div className="grid grid-cols-3 gap-3">
            <label className="space-y-1 text-[12px]">
              <span className="font-medium text-primary-text">Filing Status</span>
              <select
                value={snapStatus}
                onChange={(e) => setSnapStatus(e.target.value as GstFilingStatus)}
                className="h-9 w-full rounded-sm border border-border-input bg-surface px-2 text-primary-text"
              >
                <option value="FILED">Filed</option>
                <option value="IN_PROGRESS">In Progress</option>
                <option value="NOT_FILED">Not Filed</option>
              </select>
            </label>
            <label className="space-y-1 text-[12px]">
              <span className="font-medium text-primary-text">Filing Date</span>
              <input
                type="date"
                value={snapDate}
                onChange={(e) => setSnapDate(e.target.value)}
                className="h-9 w-full rounded-sm border border-border-input bg-surface px-2 text-primary-text"
              />
            </label>
            <label className="space-y-1 text-[12px]">
              <span className="font-medium text-primary-text">ARN</span>
              <input
                type="text"
                maxLength={32}
                placeholder="AA091026..."
                value={snapArn}
                onChange={(e) => setSnapArn(e.target.value)}
                className="code-mono h-9 w-full rounded-sm border border-border-input bg-surface px-2 text-primary-text"
              />
            </label>
          </div>

          {snapMode === 'FILE' ? (
            <label className="flex cursor-pointer flex-col items-center justify-center rounded-md border border-dashed border-border-strong bg-muted p-6 text-center hover:bg-surface">
              <FileUp className="h-6 w-6 text-accent" strokeWidth={1.75} />
              <span className="mt-2 text-[12px] font-medium text-primary-text">
                {snapFile ? snapFile.name : 'Choose GSTN Filed JSON file'}
              </span>
              <input
                type="file"
                accept=".json,application/json"
                onChange={(e) => setSnapFile(e.target.files?.[0] ?? null)}
                className="sr-only"
              />
            </label>
          ) : snapType === 'ELECTRONIC_LEDGER' ? (
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <label className="space-y-1 text-[12px]">
                <span className="font-medium text-primary-text">Cash Balance</span>
                <input
                  type="text"
                  value={cashBal}
                  onChange={(e) => setCashBal(e.target.value)}
                  className="code-mono h-9 w-full rounded-sm border border-border-input bg-surface px-2.5 text-right text-primary-text"
                />
              </label>
              <label className="space-y-1 text-[12px]">
                <span className="font-medium text-primary-text">Credit Balance</span>
                <input
                  type="text"
                  value={creditBal}
                  onChange={(e) => setCreditBal(e.target.value)}
                  className="code-mono h-9 w-full rounded-sm border border-border-input bg-surface px-2.5 text-right text-primary-text"
                />
              </label>
              <label className="space-y-1 text-[12px]">
                <span className="font-medium text-primary-text">Liability Balance</span>
                <input
                  type="text"
                  value={liabBal}
                  onChange={(e) => setLiabBal(e.target.value)}
                  className="code-mono h-9 w-full rounded-sm border border-border-input bg-surface px-2.5 text-right text-primary-text"
                />
              </label>
            </div>
          ) : (
            <div className="space-y-3">
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
                <label className="space-y-1 text-[12px]">
                  <span className="font-medium text-primary-text">Outward Taxable</span>
                  <input
                    type="text"
                    value={outTaxable}
                    onChange={(e) => setOutTaxable(e.target.value)}
                    className="code-mono h-9 w-full rounded-sm border border-border-input bg-surface px-2 text-right text-primary-text"
                  />
                </label>
                <label className="space-y-1 text-[12px]">
                  <span className="font-medium text-primary-text">Outward IGST</span>
                  <input
                    type="text"
                    value={outIgst}
                    onChange={(e) => setOutIgst(e.target.value)}
                    className="code-mono h-9 w-full rounded-sm border border-border-input bg-surface px-2 text-right text-primary-text"
                  />
                </label>
                <label className="space-y-1 text-[12px]">
                  <span className="font-medium text-primary-text">Outward CGST</span>
                  <input
                    type="text"
                    value={outCgst}
                    onChange={(e) => setOutCgst(e.target.value)}
                    className="code-mono h-9 w-full rounded-sm border border-border-input bg-surface px-2 text-right text-primary-text"
                  />
                </label>
                <label className="space-y-1 text-[12px]">
                  <span className="font-medium text-primary-text">Outward SGST</span>
                  <input
                    type="text"
                    value={outSgst}
                    onChange={(e) => setOutSgst(e.target.value)}
                    className="code-mono h-9 w-full rounded-sm border border-border-input bg-surface px-2 text-right text-primary-text"
                  />
                </label>
                <label className="space-y-1 text-[12px]">
                  <span className="font-medium text-primary-text">Outward Cess</span>
                  <input
                    type="text"
                    value={outCess}
                    onChange={(e) => setOutCess(e.target.value)}
                    className="code-mono h-9 w-full rounded-sm border border-border-input bg-surface px-2 text-right text-primary-text"
                  />
                </label>
              </div>

              {snapType === 'GSTR3B_FILED' ? (
                <div className="grid grid-cols-2 gap-3 border-t border-border-subtle pt-3 sm:grid-cols-4">
                  <label className="space-y-1 text-[12px]">
                    <span className="font-medium text-primary-text">ITC IGST</span>
                    <input
                      type="text"
                      value={itcIgst}
                      onChange={(e) => setItcIgst(e.target.value)}
                      className="code-mono h-9 w-full rounded-sm border border-border-input bg-surface px-2 text-right text-primary-text"
                    />
                  </label>
                  <label className="space-y-1 text-[12px]">
                    <span className="font-medium text-primary-text">ITC CGST</span>
                    <input
                      type="text"
                      value={itcCgst}
                      onChange={(e) => setItcCgst(e.target.value)}
                      className="code-mono h-9 w-full rounded-sm border border-border-input bg-surface px-2 text-right text-primary-text"
                    />
                  </label>
                  <label className="space-y-1 text-[12px]">
                    <span className="font-medium text-primary-text">ITC SGST</span>
                    <input
                      type="text"
                      value={itcSgst}
                      onChange={(e) => setItcSgst(e.target.value)}
                      className="code-mono h-9 w-full rounded-sm border border-border-input bg-surface px-2 text-right text-primary-text"
                    />
                  </label>
                  <label className="space-y-1 text-[12px]">
                    <span className="font-medium text-primary-text">ITC Cess</span>
                    <input
                      type="text"
                      value={itcCess}
                      onChange={(e) => setItcCess(e.target.value)}
                      className="code-mono h-9 w-full rounded-sm border border-border-input bg-surface px-2 text-right text-primary-text"
                    />
                  </label>
                </div>
              ) : null}
            </div>
          )}
        </div>
      </Drawer>

      {/* Import GSTR-2A JSON Drawer */}
      <Drawer
        open={import2aDrawerOpen}
        onClose={() => setImport2aDrawerOpen(false)}
        title="Import GSTR-2A JSON"
        subtitle="Upload dynamic GSTR-2A JSON to spot late-filing suppliers absent from GSTR-2B"
        widthClassName="max-w-md"
        footer={
          <div className="flex w-full justify-end gap-2">
            <Button variant="ghost" onClick={() => setImport2aDrawerOpen(false)}>
              Cancel
            </Button>
            <Button
              variant="primary"
              loading={import2aMutation.isPending}
              onClick={() => void handleImport2a()}
            >
              Import GSTR-2A
            </Button>
          </div>
        }
      >
        <div className="space-y-4">
          {error2a ? (
            <div className="rounded-md border border-danger-border bg-danger-bg px-3 py-2 text-[12px] text-danger">
              {error2a}
            </div>
          ) : null}

          <label className="block space-y-1 text-[12px]">
            <span className="font-medium text-primary-text">Return Period (MMYYYY)</span>
            <input
              type="text"
              maxLength={6}
              value={period2a}
              onChange={(e) => setPeriod2a(e.target.value)}
              className="code-mono h-9 w-full rounded-sm border border-border-input bg-surface px-2.5 text-primary-text"
            />
          </label>

          <label className="flex cursor-pointer flex-col items-center justify-center rounded-md border border-dashed border-border-strong bg-muted p-6 text-center hover:bg-surface">
            <Upload className="h-6 w-6 text-accent" strokeWidth={1.75} />
            <span className="mt-2 text-[12px] font-medium text-primary-text">
              {file2a ? file2a.name : 'Choose GSTN GSTR-2A JSON file'}
            </span>
            <input
              type="file"
              accept=".json,application/json"
              onChange={(e) => setFile2a(e.target.files?.[0] ?? null)}
              className="sr-only"
            />
          </label>
        </div>
      </Drawer>

      {/* Late-Filer 2A Drawer */}
      <Drawer
        open={lateFilerDrawerOpen}
        onClose={() => setLateFilerDrawerOpen(false)}
        title="2A-Only / Late-Filer Supplier Queue"
        subtitle="Suppliers present in GSTR-2A but excluded from static GSTR-2B"
        widthClassName="max-w-xl"
      >
        {data && data.late_filing_2a_only.length > 0 ? (
          <div className="space-y-2.5">
            {data.late_filing_2a_only.map((item) => (
              <div
                key={`${item.period_mmyyyy}-${item.supplier_gstin}-${item.invoice_number}`}
                className="rounded-md border border-border-subtle bg-surface p-3 text-[12px]"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="font-semibold text-primary-text">
                      {item.supplier_name || item.supplier_gstin}
                    </div>
                    <div className="code-mono text-[11px] text-secondary-text">
                      {item.supplier_gstin} · Inv {item.invoice_number} (
                      {formatDisplayDate(item.invoice_date)})
                    </div>
                  </div>
                  <Badge variant="warning" icon={<Clock className="h-3 w-3" />}>
                    {item.period_mmyyyy}
                  </Badge>
                </div>
                <div className="mt-2 flex flex-wrap items-center justify-between gap-2 border-t border-border-subtle pt-2">
                  <span className="text-[11px] text-muted-text">{item.reason}</span>
                  <span className="code-mono num-tabular font-semibold text-primary-text">
                    ITC {formatCurrency(item.total_itc)}
                  </span>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <div className="py-10 text-center text-[13px] text-secondary-text">
            No 2A-only late-filer supplier invoices found for this fiscal year.
          </div>
        )}
      </Drawer>

      <ExportConfigDrawer
        open={exportOpen}
        onClose={() => setExportOpen(false)}
        reportType="YTD_GST_RECON"
        reportTitle={`YTD GST Reconciliation (${data?.fiscal_year_label ?? 'Active FY'})`}
        defaultPreset="GST_COLUMNAR"
        context={{ fiscal_year_id: selectedFyId ?? data?.fiscal_year_id ?? null }}
        onSuccess={onNotify}
      />
    </div>
  )
}
