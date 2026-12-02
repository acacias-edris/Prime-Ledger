import { useMemo, useState } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Download,
  FileCode2,
  XCircle,
} from 'lucide-react'
import { formatCurrency } from '../../lib/format'
import {
  indiaTaxApi,
  useGstr1Summary,
  type Gstr1TableTotalsDTO,
} from '../../hooks/useIndiaTax'
import { ApiError } from '../../lib/api'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Card, CardHeader, CardTitle } from '../../components/ui/Card'
import {
  DataTable,
  type DataTableColumnDef,
  type LedgerColumnMeta,
} from '../../components/ui/DataTable'

type Gstr1SubView = 'b2b' | 'b2cl_b2cs' | 'cdnr_exp' | 'hsn' | 'doc_issue'

interface B2bFlatRow {
  id: string
  ctin: string
  inum: string
  idt: string
  pos: string
  inv_typ: string
  rchrg: string
  txval: string
  tax: string
  val: string
}

interface UnregFlatRow {
  id: string
  bucket: 'B2CL' | 'B2CS'
  ref: string
  pos: string
  sply_ty: string
  rt: string
  txval: string
  tax: string
  val: string
}

interface CdnrExpFlatRow {
  id: string
  bucket: 'CDNR' | 'EXP'
  party_or_type: string
  doc_no: string
  doc_dt: string
  note_type: string
  txval: string
  val: string
}

interface HsnFlatRow {
  id: string
  segment: '12A · B2B' | '12B · B2C'
  hsn_sc: string
  desc: string
  uqc: string
  qty: string
  rt: string
  txval: string
  tax_total: string
}

interface DocIssueFlatRow {
  id: string
  doc_num: number
  label: string
  from_no: string
  to_no: string
  totnum: number
  cancel: number
  net_issue: number
}

function sumItmDetails(itms: Array<Record<string, unknown>> | undefined): {
  txval: number
  tax: number
} {
  let txval = 0
  let tax = 0
  for (const itm of itms ?? []) {
    const det = (itm.itm_det as Record<string, unknown> | undefined) ?? itm
    txval += Number(det.txval ?? 0)
    tax +=
      Number(det.iamt ?? 0) +
      Number(det.camt ?? 0) +
      Number(det.samt ?? 0) +
      Number(det.csamt ?? 0)
  }
  return { txval, tax }
}

const DOC_LABELS: Record<number, string> = {
  1: 'Invoices for Outward Supply',
  4: 'Debit Note',
  5: 'Credit Note',
}

function KpiMiniCard({
  title,
  countLabel,
  taxable,
  totalTax,
}: {
  title: string
  countLabel: string
  taxable: string
  totalTax: string
}) {
  return (
    <Card padding="sm" className="space-y-1">
      <div className="flex items-center justify-between gap-2">
        <span className="text-[12px] font-semibold uppercase tracking-wide text-muted-text">
          {title}
        </span>
        <Badge variant="neutral" icon={false}>
          {countLabel}
        </Badge>
      </div>
      <div className="num-tabular text-[16px] font-bold text-primary-text">
        {formatCurrency(taxable)}
      </div>
      <div className="num-tabular text-[11.5px] text-muted-text">
        Tax {formatCurrency(totalTax)}
      </div>
    </Card>
  )
}

function sumTotalsTax(t: Gstr1TableTotalsDTO): string {
  const sum =
    Number(t.igst) + Number(t.cgst) + Number(t.sgst) + Number(t.cess)
  return sum.toFixed(4)
}

export interface Gstr1TabProps {
  period: string
  onNotify: (message: string) => void
}

export function Gstr1Tab({ period, onNotify }: Gstr1TabProps) {
  const summaryQuery = useGstr1Summary(period)
  const [subView, setSubView] = useState<Gstr1SubView>('b2b')
  const [errorsExpanded, setErrorsExpanded] = useState(true)
  const [downloading, setDownloading] = useState(false)

  const data = summaryQuery.data
  const validation = data?.validation
  const blockingCount = validation?.blocking_errors.length ?? 0
  const warningCount = validation?.warnings.length ?? 0

  const b2bRows = useMemo<B2bFlatRow[]>(() => {
    const blocks =
      (data?.payload?.b2b as Array<{
        ctin: string
        inv: Array<Record<string, unknown>>
      }>) ?? []
    const out: B2bFlatRow[] = []
    for (const blk of blocks) {
      for (const inv of blk.inv ?? []) {
        const sums = sumItmDetails(inv.itms as Array<Record<string, unknown>>)
        out.push({
          id: `${blk.ctin}-${String(inv.inum)}`,
          ctin: blk.ctin,
          inum: String(inv.inum ?? ''),
          idt: String(inv.idt ?? ''),
          pos: String(inv.pos ?? ''),
          inv_typ: String(inv.inv_typ ?? 'R'),
          rchrg: String(inv.rchrg ?? 'N'),
          txval: sums.txval.toFixed(2),
          tax: sums.tax.toFixed(2),
          val: Number(inv.val ?? 0).toFixed(2),
        })
      }
    }
    return out
  }, [data])

  const unregRows = useMemo<UnregFlatRow[]>(() => {
    const out: UnregFlatRow[] = []
    const b2clBlocks =
      (data?.payload?.b2cl as Array<{
        pos: string
        inv: Array<Record<string, unknown>>
      }>) ?? []
    for (const blk of b2clBlocks) {
      for (const inv of blk.inv ?? []) {
        const sums = sumItmDetails(inv.itms as Array<Record<string, unknown>>)
        out.push({
          id: `b2cl-${blk.pos}-${String(inv.inum)}`,
          bucket: 'B2CL',
          ref: `${String(inv.inum ?? '')} (${String(inv.idt ?? '')})`,
          pos: blk.pos,
          sply_ty: 'INTER',
          rt: 'Mixed',
          txval: sums.txval.toFixed(2),
          tax: sums.tax.toFixed(2),
          val: Number(inv.val ?? 0).toFixed(2),
        })
      }
    }
    const b2csList =
      (data?.payload?.b2cs as Array<Record<string, unknown>>) ?? []
    b2csList.forEach((row, idx) => {
      const tx = Number(row.txval ?? 0)
      const tax =
        Number(row.iamt ?? 0) +
        Number(row.camt ?? 0) +
        Number(row.samt ?? 0) +
        Number(row.csamt ?? 0)
      out.push({
        id: `b2cs-${idx}`,
        bucket: 'B2CS',
        ref: `${String(row.typ ?? 'OE')} Consolidated`,
        pos: String(row.pos ?? ''),
        sply_ty: String(row.sply_ty ?? 'INTRA'),
        rt: `${Number(row.rt ?? 0).toFixed(0)}%`,
        txval: tx.toFixed(2),
        tax: tax.toFixed(2),
        val: (tx + tax).toFixed(2),
      })
    })
    return out
  }, [data])

  const cdnrExpRows = useMemo<CdnrExpFlatRow[]>(() => {
    const out: CdnrExpFlatRow[] = []
    const cdnrBlocks =
      (data?.payload?.cdnr as Array<{
        ctin: string
        nt: Array<Record<string, unknown>>
      }>) ?? []
    for (const blk of cdnrBlocks) {
      for (const nt of blk.nt ?? []) {
        const sums = sumItmDetails(nt.itms as Array<Record<string, unknown>>)
        out.push({
          id: `cdnr-${blk.ctin}-${String(nt.nt_num)}`,
          bucket: 'CDNR',
          party_or_type: blk.ctin,
          doc_no: String(nt.nt_num ?? ''),
          doc_dt: String(nt.nt_dt ?? ''),
          note_type: nt.ntty === 'C' ? 'Credit Note' : 'Debit Note',
          txval: sums.txval.toFixed(2),
          val: Number(nt.val ?? 0).toFixed(2),
        })
      }
    }
    const expBlocks =
      (data?.payload?.exp as Array<{
        exp_typ: string
        inv: Array<Record<string, unknown>>
      }>) ?? []
    for (const blk of expBlocks) {
      for (const inv of blk.inv ?? []) {
        const sums = sumItmDetails(inv.itms as Array<Record<string, unknown>>)
        out.push({
          id: `exp-${blk.exp_typ}-${String(inv.inum)}`,
          bucket: 'EXP',
          party_or_type: blk.exp_typ,
          doc_no: String(inv.inum ?? ''),
          doc_dt: String(inv.idt ?? ''),
          note_type: blk.exp_typ === 'WPAY' ? 'Export w/ IGST' : 'Export LUT',
          txval: sums.txval.toFixed(2),
          val: Number(inv.val ?? 0).toFixed(2),
        })
      }
    }
    return out
  }, [data])

  const hsnRows = useMemo<HsnFlatRow[]>(() => {
    const hsn = data?.payload?.hsn as
      | { hsn_b2b?: Array<Record<string, unknown>>; hsn_b2c?: Array<Record<string, unknown>> }
      | undefined
    const out: HsnFlatRow[] = []
    const pushRows = (
      segment: '12A · B2B' | '12B · B2C',
      list: Array<Record<string, unknown>> | undefined,
    ) => {
      for (const row of list ?? []) {
        const taxSum =
          Number(row.iamt ?? 0) +
          Number(row.camt ?? 0) +
          Number(row.samt ?? 0) +
          Number(row.csamt ?? 0)
        out.push({
          id: `${segment}-${String(row.num)}-${String(row.hsn_sc)}`,
          segment,
          hsn_sc: String(row.hsn_sc ?? ''),
          desc: String(row.desc ?? ''),
          uqc: String(row.uqc ?? 'NA'),
          qty: Number(row.qty ?? 0).toFixed(2),
          rt: `${Number(row.rt ?? 0).toFixed(0)}%`,
          txval: Number(row.txval ?? 0).toFixed(2),
          tax_total: taxSum.toFixed(2),
        })
      }
    }
    pushRows('12A · B2B', hsn?.hsn_b2b)
    pushRows('12B · B2C', hsn?.hsn_b2c)
    return out
  }, [data])

  const docRows = useMemo<DocIssueFlatRow[]>(() => {
    const docIssue = data?.payload?.doc_issue as
      | { doc_det?: Array<{ doc_num: number; docs: Array<Record<string, unknown>> }> }
      | undefined
    const out: DocIssueFlatRow[] = []
    for (const grp of docIssue?.doc_det ?? []) {
      for (const d of grp.docs ?? []) {
        out.push({
          id: `doc-${grp.doc_num}-${String(d.num)}`,
          doc_num: grp.doc_num,
          label: DOC_LABELS[grp.doc_num] ?? `Series ${grp.doc_num}`,
          from_no: String(d.from ?? ''),
          to_no: String(d.to ?? ''),
          totnum: Number(d.totnum ?? 0),
          cancel: Number(d.cancel ?? 0),
          net_issue: Number(d.net_issue ?? 0),
        })
      }
    }
    return out
  }, [data])

  const b2bColumns = useMemo<DataTableColumnDef<B2bFlatRow>[]>(
    () => [
      {
        accessorKey: 'ctin',
        header: 'Recipient GSTIN',
        meta: { mono: true } satisfies LedgerColumnMeta,
      },
      {
        accessorKey: 'inum',
        header: 'Invoice No',
        meta: { mono: true } satisfies LedgerColumnMeta,
      },
      { accessorKey: 'idt', header: 'Date' },
      { accessorKey: 'pos', header: 'POS' },
      { accessorKey: 'inv_typ', header: 'Type' },
      {
        accessorKey: 'txval',
        header: 'Taxable',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
        cell: ({ row }) => formatCurrency(row.original.txval),
      },
      {
        accessorKey: 'tax',
        header: 'Total Tax',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
        cell: ({ row }) => formatCurrency(row.original.tax),
      },
      {
        accessorKey: 'val',
        header: 'Invoice Value',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
        cell: ({ row }) => formatCurrency(row.original.val),
      },
    ],
    [],
  )

  const unregColumns = useMemo<DataTableColumnDef<UnregFlatRow>[]>(
    () => [
      {
        accessorKey: 'bucket',
        header: 'Table',
        cell: ({ row }) => (
          <Badge variant={row.original.bucket === 'B2CL' ? 'accent' : 'neutral'} icon={false}>
            {row.original.bucket}
          </Badge>
        ),
      },
      { accessorKey: 'ref', header: 'Invoice / Group' },
      { accessorKey: 'sply_ty', header: 'Supply' },
      { accessorKey: 'pos', header: 'POS' },
      { accessorKey: 'rt', header: 'Rate' },
      {
        accessorKey: 'txval',
        header: 'Taxable',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
        cell: ({ row }) => formatCurrency(row.original.txval),
      },
      {
        accessorKey: 'tax',
        header: 'Tax',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
        cell: ({ row }) => formatCurrency(row.original.tax),
      },
      {
        accessorKey: 'val',
        header: 'Total Value',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
        cell: ({ row }) => formatCurrency(row.original.val),
      },
    ],
    [],
  )

  const cdnrExpColumns = useMemo<DataTableColumnDef<CdnrExpFlatRow>[]>(
    () => [
      {
        accessorKey: 'bucket',
        header: 'Table',
        cell: ({ row }) => (
          <Badge variant={row.original.bucket === 'EXP' ? 'success' : 'warning'} icon={false}>
            {row.original.bucket}
          </Badge>
        ),
      },
      {
        accessorKey: 'party_or_type',
        header: 'CTIN / Export Type',
        meta: { mono: true } satisfies LedgerColumnMeta,
      },
      {
        accessorKey: 'doc_no',
        header: 'Document No',
        meta: { mono: true } satisfies LedgerColumnMeta,
      },
      { accessorKey: 'doc_dt', header: 'Date' },
      { accessorKey: 'note_type', header: 'Nature' },
      {
        accessorKey: 'txval',
        header: 'Taxable',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
        cell: ({ row }) => formatCurrency(row.original.txval),
      },
      {
        accessorKey: 'val',
        header: 'Value',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
        cell: ({ row }) => formatCurrency(row.original.val),
      },
    ],
    [],
  )

  const hsnColumns = useMemo<DataTableColumnDef<HsnFlatRow>[]>(
    () => [
      {
        accessorKey: 'segment',
        header: 'Table 12 Split',
        cell: ({ row }) => (
          <Badge
            variant={row.original.segment === '12A · B2B' ? 'accent' : 'neutral'}
            icon={false}
          >
            {row.original.segment}
          </Badge>
        ),
      },
      {
        accessorKey: 'hsn_sc',
        header: 'HSN / SAC',
        meta: { mono: true } satisfies LedgerColumnMeta,
      },
      { accessorKey: 'desc', header: 'Description' },
      {
        accessorKey: 'uqc',
        header: 'UQC',
        meta: { mono: true } satisfies LedgerColumnMeta,
      },
      {
        accessorKey: 'qty',
        header: 'Qty',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
      },
      { accessorKey: 'rt', header: 'Rate' },
      {
        accessorKey: 'txval',
        header: 'Taxable Value',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
        cell: ({ row }) => formatCurrency(row.original.txval),
      },
      {
        accessorKey: 'tax_total',
        header: 'Tax Total',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
        cell: ({ row }) => formatCurrency(row.original.tax_total),
      },
    ],
    [],
  )

  const docColumns = useMemo<DataTableColumnDef<DocIssueFlatRow>[]>(
    () => [
      { accessorKey: 'label', header: 'Document Series' },
      {
        accessorKey: 'from_no',
        header: 'From Sr. No.',
        meta: { mono: true } satisfies LedgerColumnMeta,
      },
      {
        accessorKey: 'to_no',
        header: 'To Sr. No.',
        meta: { mono: true } satisfies LedgerColumnMeta,
      },
      {
        accessorKey: 'totnum',
        header: 'Total Issued',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
      },
      {
        accessorKey: 'cancel',
        header: 'Cancelled',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
      },
      {
        accessorKey: 'net_issue',
        header: 'Net Issued',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
      },
    ],
    [],
  )

  const handleDownloadJson = async () => {
    setDownloading(true)
    try {
      await indiaTaxApi.downloadGstr1Json(period, true)
      onNotify(`Exported GSTR1_${period}.json (GSTN Offline Tool v3.2.4).`)
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : 'Failed to export GSTR-1 JSON.'
      onNotify(msg)
    } finally {
      setDownloading(false)
    }
  }

  return (
    <div className="space-y-4">
      {/* Pre-Export Statutory Validation Banner + Primary CTA */}
      <Card
        padding="sm"
        className={
          blockingCount > 0
            ? 'border-[var(--status-danger-border)] bg-danger-bg'
            : 'border-[var(--status-success-border)] bg-success-bg'
        }
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-start gap-2.5">
            {blockingCount > 0 ? (
              <XCircle className="mt-0.5 h-5 w-5 shrink-0 text-danger" strokeWidth={1.75} />
            ) : (
              <CheckCircle2 className="mt-0.5 h-5 w-5 shrink-0 text-success" strokeWidth={1.75} />
            )}
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-[13.5px] font-semibold text-primary-text">
                  {blockingCount > 0
                    ? `Pre-Export Check Blocked (${blockingCount} error${blockingCount > 1 ? 's' : ''})`
                    : 'GSTR-1 Pre-Export Validation Passed'}
                </span>
                <Badge variant={blockingCount > 0 ? 'danger' : 'success'}>
                  GSTN v3.2.4
                </Badge>
                {warningCount > 0 ? (
                  <Badge variant="warning">
                    {warningCount} Warning{warningCount > 1 ? 's' : ''}
                  </Badge>
                ) : null}
              </div>
              <p className="mt-0.5 text-[12.5px] text-muted-text">
                {blockingCount > 0
                  ? 'Resolve Mod-36 GSTIN, HSN/SAC, UQC, or Place of Supply issues before strict export.'
                  : 'All posted outward invoices, Credit Notes, Exports, Table 12 split HSN, and Table 13 serials verified.'}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            {blockingCount > 0 || warningCount > 0 ? (
              <Button
                variant="secondary"
                size="sm"
                onClick={() => setErrorsExpanded((prev) => !prev)}
                leftIcon={
                  errorsExpanded ? (
                    <ChevronUp className="h-3.5 w-3.5" />
                  ) : (
                    <ChevronDown className="h-3.5 w-3.5" />
                  )
                }
              >
                {errorsExpanded ? 'Hide Details' : 'Inspect Issues'}
              </Button>
            ) : null}
            <span
              title={
                blockingCount > 0
                  ? 'Fix blocking validation errors before downloading GSTR-1 JSON'
                  : 'Download GSTN Offline Tool v3.2.4 JSON'
              }
            >
              <Button
                variant="primary"
                loading={downloading}
                disabled={blockingCount > 0 || summaryQuery.isLoading}
                leftIcon={<Download className="h-4 w-4" strokeWidth={1.75} />}
                onClick={() => void handleDownloadJson()}
              >
                Download GSTR-1 v3.2.4 JSON
              </Button>
            </span>
          </div>
        </div>

        {errorsExpanded && (blockingCount > 0 || warningCount > 0) ? (
          <div className="mt-3 space-y-1.5 border-t border-border-subtle pt-2.5">
            {validation?.blocking_errors.map((err, idx) => (
              <div
                key={`err-${idx}`}
                className="flex flex-wrap items-center justify-between gap-2 rounded-sm bg-surface px-3 py-1.5 text-[12.5px]"
              >
                <div className="flex items-center gap-2">
                  <Badge variant="danger" icon={false}>
                    {err.code}
                  </Badge>
                  {err.invoice_number ? (
                    <span className="code-mono font-semibold text-primary-text">
                      {err.invoice_number}
                    </span>
                  ) : null}
                  <span className="code-mono text-[11.5px] text-muted-text">
                    {err.field}
                  </span>
                </div>
                <span className="text-primary-text">{err.message}</span>
              </div>
            ))}
            {validation?.warnings.map((w, idx) => (
              <div
                key={`warn-${idx}`}
                className="flex flex-wrap items-center justify-between gap-2 rounded-sm bg-surface px-3 py-1.5 text-[12.5px]"
              >
                <div className="flex items-center gap-2">
                  <AlertTriangle className="h-3.5 w-3.5 text-warning" strokeWidth={1.75} />
                  <span className="code-mono text-[11.5px] text-warning">{w.code}</span>
                  {w.invoice_number ? (
                    <span className="code-mono font-medium text-primary-text">
                      {w.invoice_number}
                    </span>
                  ) : null}
                </div>
                <span className="text-muted-text">{w.message}</span>
              </div>
            ))}
          </div>
        ) : null}
      </Card>

      {/* 6 Compact Table KPIs */}
      {data ? (
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-6">
          <KpiMiniCard
            title="Table 4A · B2B"
            countLabel={`${data.b2b_summary.count} inv`}
            taxable={data.b2b_summary.taxable_value}
            totalTax={sumTotalsTax(data.b2b_summary)}
          />
          <KpiMiniCard
            title="Table 5 · B2CL (>₹1L)"
            countLabel={`${data.b2cl_summary.count} inv`}
            taxable={data.b2cl_summary.taxable_value}
            totalTax={sumTotalsTax(data.b2cl_summary)}
          />
          <KpiMiniCard
            title="Table 7 · B2CS"
            countLabel={`${data.b2cs_summary.count} docs`}
            taxable={data.b2cs_summary.taxable_value}
            totalTax={sumTotalsTax(data.b2cs_summary)}
          />
          <KpiMiniCard
            title="Table 9B · CDNR"
            countLabel={`${data.cdnr_summary.count} notes`}
            taxable={data.cdnr_summary.taxable_value}
            totalTax={sumTotalsTax(data.cdnr_summary)}
          />
          <Card padding="sm" className="space-y-1">
            <div className="flex items-center justify-between gap-2">
              <span className="text-[12px] font-semibold uppercase tracking-wide text-muted-text">
                HSN 12A / 12B
              </span>
              <FileCode2 className="h-3.5 w-3.5 text-muted-text" strokeWidth={1.75} />
            </div>
            <div className="num-tabular text-[16px] font-bold text-primary-text">
              {data.hsn_b2b_count} B2B / {data.hsn_b2c_count} B2C
            </div>
            <div className="text-[11.5px] text-muted-text">Strict split &amp; SAC NA</div>
          </Card>
          <Card padding="sm" className="space-y-1">
            <div className="flex items-center justify-between gap-2">
              <span className="text-[12px] font-semibold uppercase tracking-wide text-muted-text">
                Table 13 · Docs
              </span>
              <Badge variant={data.doc_issue_cancelled > 0 ? 'warning' : 'neutral'} icon={false}>
                {data.doc_issue_cancelled} cancel
              </Badge>
            </div>
            <div className="num-tabular text-[16px] font-bold text-primary-text">
              {data.doc_issue_net} Net Issued
            </div>
            <div className="num-tabular text-[11.5px] text-muted-text">
              of {data.doc_issue_total} serials generated
            </div>
          </Card>
        </div>
      ) : null}

      {/* Sub-view Switcher & Preview DataTable */}
      <Card padding="none">
        <CardHeader className="px-5 pt-4 pb-3 border-b border-border-subtle">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <CardTitle>GSTR-1 Table Breakdown ({period})</CardTitle>
            <div className="flex flex-wrap items-center gap-1.5" role="tablist">
              {(
                [
                  { id: 'b2b', label: `B2B (${b2bRows.length})` },
                  { id: 'b2cl_b2cs', label: `B2CL / B2CS (${unregRows.length})` },
                  { id: 'cdnr_exp', label: `CDNR & Exports (${cdnrExpRows.length})` },
                  { id: 'hsn', label: `Split HSN (${hsnRows.length})` },
                  { id: 'doc_issue', label: `Doc Issue (${docRows.length})` },
                ] as const
              ).map((t) => (
                <button
                  key={t.id}
                  type="button"
                  role="tab"
                  aria-selected={subView === t.id}
                  onClick={() => setSubView(t.id)}
                  className={
                    subView === t.id
                      ? 'rounded-sm border border-accent bg-row-selected px-2.5 py-1 text-[12.5px] font-semibold text-accent'
                      : 'rounded-sm border border-border-subtle bg-surface px-2.5 py-1 text-[12.5px] font-medium text-muted-text hover:text-primary-text'
                  }
                >
                  {t.label}
                </button>
              ))}
            </div>
          </div>
        </CardHeader>

        <div className="p-4">
          {subView === 'b2b' ? (
            <DataTable
              data={b2bRows}
              columns={b2bColumns}
              density="compact"
              loading={summaryQuery.isLoading}
              ariaLabel="GSTR-1 B2B Invoices"
              emptyTitle="No B2B invoices in period"
              emptyDescription="Post registered B2B Sales invoices in this month to populate Table 4A."
            />
          ) : null}
          {subView === 'b2cl_b2cs' ? (
            <DataTable
              data={unregRows}
              columns={unregColumns}
              density="compact"
              loading={summaryQuery.isLoading}
              ariaLabel="GSTR-1 B2CL and B2CS Supplies"
              emptyTitle="No unregistered supplies"
              emptyDescription="Unregistered B2C invoices > ₹1L inter-state route to B2CL; others consolidate in B2CS."
            />
          ) : null}
          {subView === 'cdnr_exp' ? (
            <DataTable
              data={cdnrExpRows}
              columns={cdnrExpColumns}
              density="compact"
              loading={summaryQuery.isLoading}
              ariaLabel="GSTR-1 CDNR and Exports"
              emptyTitle="No Credit/Debit Notes or Exports"
              emptyDescription="Post Sales Credit/Debit Notes or Export LUT/WPAY invoices to populate Tables 6A & 9B."
            />
          ) : null}
          {subView === 'hsn' ? (
            <DataTable
              data={hsnRows}
              columns={hsnColumns}
              density="compact"
              loading={summaryQuery.isLoading}
              ariaLabel="GSTR-1 Split HSN Table 12A and 12B"
              emptyTitle="No HSN/SAC lines"
              emptyDescription="Table 12 strictly separates B2B/Export HSN (12A) from B2C HSN (12B)."
            />
          ) : null}
          {subView === 'doc_issue' ? (
            <DataTable
              data={docRows}
              columns={docColumns}
              density="compact"
              loading={summaryQuery.isLoading}
              ariaLabel="GSTR-1 Table 13 Documents Issued"
              emptyTitle="No documents issued"
              emptyDescription="Both posted and cancelled outward invoices appear in Table 13 serial summary."
            />
          ) : null}
        </div>
      </Card>
    </div>
  )
}
