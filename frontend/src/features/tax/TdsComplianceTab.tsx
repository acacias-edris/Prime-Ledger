import { useCallback, useMemo, useState } from 'react'
import { useForm } from 'react-hook-form'
import { zodResolver } from '@hookform/resolvers/zod'
import { z } from 'zod'
import {
  AlertTriangle,
  CalendarClock,
  CheckCircle2,
  Download,
  Printer,
  ReceiptText,
} from 'lucide-react'
import { ApiError } from '../../lib/api'
import { formatCurrency, formatDisplayDate } from '../../lib/format'
import { useCompanyContext } from '../../hooks/useAccounting'
import {
  indiaTaxApi,
  useChallan281,
  useForm26q,
  useRecordTdsChallan,
  useTdsSections,
  type Challan281SectionRowDTO,
  type Form26qDeductionRowDTO,
  type TdsQuarter,
  type TdsSectionDTO,
} from '../../hooks/useIndiaTax'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Card, CardHeader, CardTitle } from '../../components/ui/Card'
import {
  DataTable,
  type DataTableColumnDef,
  type LedgerColumnMeta,
} from '../../components/ui/DataTable'
import { Drawer } from '../../components/ui/Drawer'
import { Input } from '../../components/ui/Input'

const challanSchema = z.object({
  challan_no: z.string().trim().min(1, 'Challan Serial No. required').max(32),
  bsr_code: z.string().trim().min(1, '7-digit Bank BSR Code required').max(16),
  challan_date: z.string().min(1, 'Deposit Date required'),
})

type ChallanFormData = z.infer<typeof challanSchema>

export interface TdsComplianceTabProps {
  period: string
  onNotify: (message: string) => void
}

export function TdsComplianceTab({ period, onNotify }: TdsComplianceTabProps) {
  const companyQuery = useCompanyContext()
  const fyId = companyQuery.data?.active_fiscal_year?.id
  const [quarter, setQuarter] = useState<TdsQuarter>('Q3')
  const [challanTarget, setChallanTarget] = useState<Form26qDeductionRowDTO | null>(null)
  const [exportingCsv, setExportingCsv] = useState(false)

  const sectionsQuery = useTdsSections(true)
  const challan281Query = useChallan281(period)
  const form26qQuery = useForm26q(quarter, fyId)
  const recordChallanMutation = useRecordTdsChallan()

  const {
    register,
    handleSubmit,
    reset,
    formState: { errors },
  } = useForm<ChallanFormData>({
    resolver: zodResolver(challanSchema),
    defaultValues: {
      challan_no: '',
      bsr_code: '',
      challan_date: new Date().toISOString().slice(0, 10),
    },
  })

  const openChallanDrawer = useCallback(
    (row: Form26qDeductionRowDTO) => {
      setChallanTarget(row)
      reset({
        challan_no: row.challan_no ?? '',
        bsr_code: row.bsr_code ?? '',
        challan_date: row.challan_date ?? new Date().toISOString().slice(0, 10),
      })
    },
    [reset],
  )

  const handleSaveChallan = async (form: ChallanFormData) => {
    if (!challanTarget) return
    try {
      await recordChallanMutation.mutateAsync({
        deductionId: challanTarget.id,
        payload: form,
      })
      onNotify(`Recorded ITNS 281 challan ${form.challan_no} for ${challanTarget.vendor_name}.`)
      setChallanTarget(null)
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : 'Failed to record TDS challan.'
      onNotify(msg)
    }
  }

  const handleExportCsv = async () => {
    setExportingCsv(true)
    try {
      await indiaTaxApi.downloadForm26qCsv(quarter, fyId)
      onNotify(`Exported Form26Q_${quarter}.csv (formula-safe).`)
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : 'Form 26Q CSV export failed.'
      onNotify(msg)
    } finally {
      setExportingCsv(false)
    }
  }

  const sectionCols = useMemo<DataTableColumnDef<TdsSectionDTO>[]>(
    () => [
      {
        accessorKey: 'section_code',
        header: 'Section',
        cell: ({ row }) => (
          <span className="code-mono font-semibold text-primary-text">
            {row.original.section_code}
          </span>
        ),
      },
      { accessorKey: 'description', header: 'Nature of Payment' },
      {
        accessorKey: 'rate_individual_huf',
        header: 'Ind / HUF %',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
        cell: ({ row }) => `${Number(row.original.rate_individual_huf).toFixed(2)}%`,
      },
      {
        accessorKey: 'rate_company_other',
        header: 'Co / Other %',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
        cell: ({ row }) => `${Number(row.original.rate_company_other).toFixed(2)}%`,
      },
      {
        accessorKey: 'rate_no_pan',
        header: '206AA No-PAN',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
        cell: ({ row }) => (
          <Badge variant="warning" icon={false}>
            {Number(row.original.rate_no_pan).toFixed(0)}%
          </Badge>
        ),
      },
      {
        accessorKey: 'single_txn_threshold',
        header: 'Single Txn Limit',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
        cell: ({ row }) => formatCurrency(row.original.single_txn_threshold),
      },
      {
        accessorKey: 'annual_agg_threshold',
        header: 'Annual Limit',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
        cell: ({ row }) => formatCurrency(row.original.annual_agg_threshold),
      },
      {
        accessorKey: 'threshold_basis',
        header: 'Catch-Up Mode',
        cell: ({ row }) => (
          <Badge
            variant={row.original.threshold_basis === 'EXCESS_ONLY' ? 'accent' : 'neutral'}
            icon={false}
          >
            {row.original.threshold_basis === 'EXCESS_ONLY'
              ? 'Excess Only (194Q)'
              : 'Cumulative Full'}
          </Badge>
        ),
      },
    ],
    [],
  )

  const challanCols = useMemo<DataTableColumnDef<Challan281SectionRowDTO>[]>(
    () => [
      {
        accessorKey: 'section_code',
        header: 'Section',
        cell: ({ row }) => (
          <span className="code-mono font-semibold text-primary-text">
            {row.original.section_code}
          </span>
        ),
      },
      { accessorKey: 'description', header: 'Section Description' },
      {
        accessorKey: 'deduction_count',
        header: 'Count',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
      },
      {
        accessorKey: 'total_gross',
        header: 'Taxable Base',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
        cell: ({ row }) => formatCurrency(row.original.total_gross),
      },
      {
        accessorKey: 'total_tds',
        header: 'Total TDS',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
        cell: ({ row }) => formatCurrency(row.original.total_tds),
      },
      {
        accessorKey: 'deposited_tds',
        header: 'Deposited',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
        cell: ({ row }) => (
          <span className="num-tabular text-success">
            {formatCurrency(row.original.deposited_tds)}
          </span>
        ),
      },
      {
        accessorKey: 'pending_tds',
        header: 'Pending Challan',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
        cell: ({ row }) => (
          <span className="num-tabular font-semibold text-warning">
            {formatCurrency(row.original.pending_tds)}
          </span>
        ),
      },
    ],
    [],
  )

  const f26qCols = useMemo<DataTableColumnDef<Form26qDeductionRowDTO>[]>(
    () => [
      {
        accessorKey: 'deduction_date',
        header: 'Date / Section',
        cell: ({ row }) => (
          <div>
            <div className="font-medium text-primary-text">
              {formatDisplayDate(row.original.deduction_date)}
            </div>
            <div className="code-mono text-[11.5px] text-muted-text">
              u/s {row.original.section_code} · {row.original.invoice_number ?? row.original.voucher_number}
            </div>
          </div>
        ),
      },
      {
        accessorKey: 'vendor_name',
        header: 'Deductee & PAN',
        cell: ({ row }) => {
          const r = row.original
          return (
            <div>
              <div className="font-medium text-primary-text">{r.vendor_name}</div>
              <div className="mt-0.5 flex flex-wrap items-center gap-1.5">
                <span className="code-mono text-[11.5px] text-muted-text">
                  {r.pan_display}
                </span>
                {r.sec_206aa_flag ? (
                  <Badge
                    variant="warning"
                    icon={<AlertTriangle className="h-3 w-3" strokeWidth={2} />}
                  >
                    Sec 206AA (20%)
                  </Badge>
                ) : null}
              </div>
            </div>
          )
        },
      },
      {
        accessorKey: 'gross_amount',
        header: 'Taxable Base',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
        cell: ({ row }) => formatCurrency(row.original.gross_amount),
      },
      {
        accessorKey: 'tds_rate_applied',
        header: 'Rate',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
        cell: ({ row }) => `${Number(row.original.tds_rate_applied).toFixed(2)}%`,
      },
      {
        accessorKey: 'tds_amount',
        header: 'TDS Deducted',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
        cell: ({ row }) => (
          <span className="num-tabular font-semibold text-primary-text">
            {formatCurrency(row.original.tds_amount)}
          </span>
        ),
      },
      {
        id: 'challan_status',
        header: 'ITNS 281 Challan',
        cell: ({ row }) => {
          const r = row.original
          if (r.challan_no) {
            return (
              <div className="text-[11.5px]">
                <Badge variant="success" icon={<CheckCircle2 className="h-3 w-3" />}>
                  {r.challan_no}
                </Badge>
                <div className="code-mono text-muted-text">
                  BSR {r.bsr_code} · {r.challan_date ? formatDisplayDate(r.challan_date) : ''}
                </div>
              </div>
            )
          }
          return (
            <Button
              size="sm"
              variant="secondary"
              className="print:hidden"
              leftIcon={<ReceiptText className="h-3.5 w-3.5" strokeWidth={1.75} />}
              onClick={() => openChallanDrawer(r)}
            >
              Record Challan
            </Button>
          )
        },
      },
    ],
    [openChallanDrawer],
  )

  return (
    <div className="space-y-4">
      {/* A4 Print Header (shown only during window.print()) */}
      <div className="hidden print:block border-b border-border-strong pb-3 mb-4">
        <h2 className="type-h2 text-primary-text">
          {companyQuery.data?.legal_name ?? 'LedgerPrime'} — Form 26Q Quarterly TDS Deduction Schedule ({quarter})
        </h2>
        <p className="code-mono text-[12px] text-muted-text">
          FY: {form26qQuery.data?.fiscal_year_label ?? ''} · GSTIN: {companyQuery.data?.gstin ?? ''}
        </p>
      </div>

      {/* Section Master Table */}
      <Card padding="none" className="print:hidden">
        <CardHeader className="px-5 pt-4 pb-3 border-b border-border-subtle">
          <CardTitle>Statutory TDS Section Rates &amp; Cumulative Threshold Master</CardTitle>
        </CardHeader>
        <div className="p-4">
          <DataTable
            data={sectionsQuery.data ?? []}
            columns={sectionCols}
            density="compact"
            loading={sectionsQuery.isLoading}
            ariaLabel="TDS Section Master"
            emptyTitle="No active TDS sections configured"
          />
        </div>
      </Card>

      {/* Monthly Challan ITNS 281 Summary */}
      <Card padding="none" className="print:hidden">
        <CardHeader className="px-5 pt-4 pb-3 border-b border-border-subtle">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <CalendarClock className="h-4 w-4 text-accent" strokeWidth={1.75} />
              <CardTitle>Monthly Challan ITNS 281 Summary ({period})</CardTitle>
            </div>
            <div className="flex flex-wrap items-center gap-2 text-[12px]">
              {challan281Query.data ? (
                <>
                  <Badge variant="accent">
                    Due Date: {formatDisplayDate(challan281Query.data.due_date)}
                  </Badge>
                  <span className="num-tabular text-muted-text">
                    Total TDS: <strong className="text-primary-text">{formatCurrency(challan281Query.data.total_tds)}</strong> · Pending:{' '}
                    <strong className="text-warning">{formatCurrency(challan281Query.data.pending_tds)}</strong>
                  </span>
                </>
              ) : null}
            </div>
          </div>
        </CardHeader>
        <div className="p-4">
          <DataTable
            data={challan281Query.data?.rows ?? []}
            columns={challanCols}
            density="compact"
            loading={challan281Query.isLoading}
            ariaLabel="Monthly Challan ITNS 281 Summary"
            emptyTitle="No TDS deductions in period"
            emptyDescription="Select a TDS section while posting a Purchase Bill (F9) to populate ITNS 281."
          />
        </div>
      </Card>

      {/* Quarterly Form 26Q Deductee Schedule */}
      <Card padding="none">
        <CardHeader className="px-5 pt-4 pb-3 border-b border-border-subtle">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <CardTitle>
                Form 26Q Deductee Schedule · {form26qQuery.data?.fiscal_year_label ?? 'FY'} ({quarter})
              </CardTitle>
              <p className="mt-0.5 text-[12px] text-muted-text">
                {form26qQuery.data
                  ? `Gross: ${formatCurrency(form26qQuery.data.total_gross)} · Total TDS: ${formatCurrency(form26qQuery.data.total_tds)} · Sec 206AA Rows: ${form26qQuery.data.sec_206aa_count}`
                  : 'Loading quarterly deductee schedule…'}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2 print:hidden">
              <div className="flex items-center gap-1" role="tablist" aria-label="Form 26Q Quarter">
                {(['Q1', 'Q2', 'Q3', 'Q4'] as const).map((q) => (
                  <button
                    key={q}
                    type="button"
                    role="tab"
                    aria-selected={quarter === q}
                    onClick={() => setQuarter(q)}
                    className={
                      quarter === q
                        ? 'rounded-sm border border-accent bg-row-selected px-2.5 py-1 text-[12px] font-semibold text-accent'
                        : 'rounded-sm border border-border-subtle bg-surface px-2.5 py-1 text-[12px] text-muted-text hover:text-primary-text'
                    }
                  >
                    {q}
                  </button>
                ))}
              </div>
              <Button
                variant="secondary"
                size="sm"
                loading={exportingCsv}
                leftIcon={<Download className="h-4 w-4" strokeWidth={1.75} />}
                onClick={() => void handleExportCsv()}
              >
                Export 26Q CSV
              </Button>
              <Button
                variant="primary"
                size="sm"
                leftIcon={<Printer className="h-4 w-4" strokeWidth={1.75} />}
                onClick={() => window.print()}
              >
                Print A4 Schedule
              </Button>
            </div>
          </div>
        </CardHeader>
        <div className="p-4">
          <DataTable
            data={form26qQuery.data?.rows ?? []}
            columns={f26qCols}
            density="compact"
            loading={form26qQuery.isLoading}
            ariaLabel="Quarterly Form 26Q Deductee Schedule"
            emptyTitle={`No active TDS deductions in ${quarter}`}
            emptyDescription="Cancelled Purchase Bills are automatically excluded from Form 26Q."
          />
        </div>
      </Card>

      {/* Record ITNS 281 Challan Drawer */}
      <Drawer
        open={challanTarget !== null}
        onClose={() => setChallanTarget(null)}
        title={`Record ITNS 281 Challan · ${challanTarget?.vendor_name ?? ''}`}
        subtitle={`Section ${challanTarget?.section_code ?? ''} · TDS ${formatCurrency(challanTarget?.tds_amount ?? '0')}`}
        widthClassName="w-full sm:max-w-[460px]"
        footer={
          <div className="flex items-center justify-end gap-2">
            <Button variant="secondary" onClick={() => setChallanTarget(null)}>
              Cancel
            </Button>
            <Button
              variant="primary"
              loading={recordChallanMutation.isPending}
              onClick={() => void handleSubmit(handleSaveChallan)()}
            >
              Save Challan
            </Button>
          </div>
        }
      >
        <form onSubmit={(e) => void handleSubmit(handleSaveChallan)(e)} className="space-y-4">
          <Input
            label="Challan Serial Number"
            placeholder="e.g. 00412"
            className="code-mono"
            error={errors.challan_no?.message}
            {...register('challan_no')}
          />
          <Input
            label="Bank BSR Code"
            placeholder="e.g. 0510002"
            className="code-mono"
            error={errors.bsr_code?.message}
            {...register('bsr_code')}
          />
          <Input
            label="Challan Deposit Date"
            type="date"
            error={errors.challan_date?.message}
            {...register('challan_date')}
          />
        </form>
      </Drawer>
    </div>
  )
}
