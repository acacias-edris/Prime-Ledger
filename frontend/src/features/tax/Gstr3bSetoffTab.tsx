import { useMemo, useState } from 'react'
import {
  AlertTriangle,
  ArrowRightLeft,
  CheckCircle2,
  Scale,
  Send,
} from 'lucide-react'
import { ApiError } from '../../lib/api'
import { formatCurrency } from '../../lib/format'
import { useGstr3bCompute, usePostTaxSetoff } from '../../hooks/useIndiaTax'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Card, CardHeader, CardTitle } from '../../components/ui/Card'
import {
  DataTable,
  type DataTableColumnDef,
  type LedgerColumnMeta,
} from '../../components/ui/DataTable'
import { Drawer } from '../../components/ui/Drawer'

interface SetoffGridRow {
  id: string
  liabilityHead: string
  grossLiability: string
  viaIgst: string
  viaCgst: string
  viaSgst: string
  viaCess: string
  cashPayable: string
}

export interface Gstr3bSetoffTabProps {
  period: string
  onNavigateTrialBalance: () => void
  onNotify: (message: string) => void
}

export function Gstr3bSetoffTab({
  period,
  onNavigateTrialBalance,
  onNotify,
}: Gstr3bSetoffTabProps) {
  const gstr3bQuery = useGstr3bCompute(period)
  const postSetoffMutation = usePostTaxSetoff()
  const [confirmOpen, setConfirmOpen] = useState(false)

  const data = gstr3bQuery.data
  const matrix = data?.setoff_matrix
  const alreadyPostedNo = data?.already_posted_voucher_number

  const gridRows = useMemo<SetoffGridRow[]>(() => {
    if (!data || !matrix) return []
    const t3a = data.table_3_1a
    const t3b = data.table_3_1b
    const t3d = data.table_3_1d

    const outIgst = (Number(t3a.igst) + Number(t3b.igst)).toFixed(4)
    const outCgst = Number(t3a.cgst).toFixed(4)
    const outSgst = Number(t3a.sgst).toFixed(4)
    const outCess = (Number(t3a.cess) + Number(t3b.cess)).toFixed(4)
    const rcmTotal = (
      Number(t3d.igst) +
      Number(t3d.cgst) +
      Number(t3d.sgst) +
      Number(t3d.cess)
    ).toFixed(4)

    return [
      {
        id: 'igst',
        liabilityHead: 'Output IGST',
        grossLiability: formatCurrency(outIgst),
        viaIgst: formatCurrency(matrix.igst_to_igst),
        viaCgst: formatCurrency(matrix.cgst_to_igst),
        viaSgst: formatCurrency(matrix.sgst_to_igst),
        viaCess: '—',
        cashPayable: formatCurrency(matrix.cash_normal.igst),
      },
      {
        id: 'cgst',
        liabilityHead: 'Output CGST',
        grossLiability: formatCurrency(outCgst),
        viaIgst: formatCurrency(matrix.igst_to_cgst),
        viaCgst: formatCurrency(matrix.cgst_to_cgst),
        viaSgst: '— (Barred)',
        viaCess: '—',
        cashPayable: formatCurrency(matrix.cash_normal.cgst),
      },
      {
        id: 'sgst',
        liabilityHead: 'Output SGST',
        grossLiability: formatCurrency(outSgst),
        viaIgst: formatCurrency(matrix.igst_to_sgst),
        viaCgst: '— (Barred)',
        viaSgst: formatCurrency(matrix.sgst_to_sgst),
        viaCess: '—',
        cashPayable: formatCurrency(matrix.cash_normal.sgst),
      },
      {
        id: 'cess',
        liabilityHead: 'Output Cess',
        grossLiability: formatCurrency(outCess),
        viaIgst: '—',
        viaCgst: '—',
        viaSgst: '—',
        viaCess: formatCurrency(matrix.cess_to_cess),
        cashPayable: formatCurrency(matrix.cash_normal.cess),
      },
      {
        id: 'rcm',
        liabilityHead: 'RCM 3.1(d) Cash Only',
        grossLiability: formatCurrency(rcmTotal),
        viaIgst: '—',
        viaCgst: '—',
        viaSgst: '—',
        viaCess: '—',
        cashPayable: formatCurrency(matrix.cash_rcm.total),
      },
    ]
  }, [data, matrix])

  const columns = useMemo<DataTableColumnDef<SetoffGridRow>[]>(
    () => [
      {
        accessorKey: 'liabilityHead',
        header: 'GST Liability Head',
        cell: ({ row }) => (
          <span className="font-semibold text-primary-text">
            {row.original.liabilityHead}
          </span>
        ),
      },
      {
        accessorKey: 'grossLiability',
        header: 'Gross Liability',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
      },
      {
        accessorKey: 'viaIgst',
        header: 'Paid via Input IGST',
        meta: { align: 'right', mono: true, dividerLeft: true } satisfies LedgerColumnMeta,
      },
      {
        accessorKey: 'viaCgst',
        header: 'Paid via Input CGST',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
      },
      {
        accessorKey: 'viaSgst',
        header: 'Paid via Input SGST',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
      },
      {
        accessorKey: 'viaCess',
        header: 'Paid via Input Cess',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
      },
      {
        accessorKey: 'cashPayable',
        header: 'Electronic Cash Payable',
        meta: { align: 'right', mono: true, dividerLeft: true } satisfies LedgerColumnMeta,
        cell: ({ row }) => (
          <span className="num-tabular font-bold text-primary-text">
            {row.original.cashPayable}
          </span>
        ),
      },
    ],
    [],
  )

  const handleConfirmPost = async () => {
    try {
      const posted = await postSetoffMutation.mutateAsync(period)
      setConfirmOpen(false)
      onNotify(
        `Posted TAX_SETOFF voucher ${posted.voucher_number} (Cash Payable ${formatCurrency(posted.cash_payable_total)}).`,
      )
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : 'Failed to post TAX_SETOFF voucher.'
      onNotify(msg)
    }
  }

  return (
    <div className="space-y-4">
      {/* Rule 86B Alert Banner */}
      {matrix?.rule_86b_triggered ? (
        <Card padding="sm" className="border-[var(--status-warning-border)] bg-warning-bg">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2.5">
              <AlertTriangle className="h-5 w-5 shrink-0 text-warning" strokeWidth={1.75} />
              <div className="text-[13px] text-primary-text">
                <span className="font-semibold">Rule 86B Active (99% ITC Utilization Cap):</span>{' '}
                Monthly Table 3.1(a) taxable turnover ({formatCurrency(matrix.monthly_taxable_turnover)}) exceeds ₹50,00,000. Max ITC set-off capped at{' '}
                <span className="code-mono font-semibold">{formatCurrency(matrix.max_itc_cap)}</span> (minimum 1% mandatory cash discharge enforced).
              </div>
            </div>
            <Badge variant="warning">Sec 86B</Badge>
          </div>
        </Card>
      ) : null}

      {/* Table 3.1 & Table 4 Summary Cards */}
      {data ? (
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-4">
          <Card padding="sm" className="space-y-1.5">
            <span className="text-[12px] font-semibold uppercase tracking-wide text-muted-text">
              Table 3.1(a)+(b) Outward
            </span>
            <div className="num-tabular text-[17px] font-bold text-primary-text">
              {formatCurrency(
                (
                  Number(data.table_3_1a.igst) +
                  Number(data.table_3_1a.cgst) +
                  Number(data.table_3_1a.sgst) +
                  Number(data.table_3_1b.igst)
                ).toFixed(4),
              )}
            </div>
            <div className="num-tabular text-[11.5px] text-muted-text">
              Taxable: {formatCurrency(data.table_3_1a.taxable_value)} · Zero-Rated:{' '}
              {formatCurrency(data.table_3_1b.taxable_value)} · Nil/Exempt 3.1(c):{' '}
              {formatCurrency(data.table_3_1c.taxable_value)}
            </div>
          </Card>

          <Card padding="sm" className="space-y-1.5">
            <span className="text-[12px] font-semibold uppercase tracking-wide text-muted-text">
              Table 3.1(d) RCM Cash
            </span>
            <div className="num-tabular text-[17px] font-bold text-warning">
              {formatCurrency(matrix?.cash_rcm.total ?? '0')}
            </div>
            <div className="text-[11.5px] text-muted-text">
              100% Cash Ledger u/s 49(4) — ITC offset forbidden
            </div>
          </Card>

          <Card padding="sm" className="space-y-1.5">
            <span className="text-[12px] font-semibold uppercase tracking-wide text-muted-text">
              Table 4A / 4B Eligible ITC
            </span>
            <div className="num-tabular text-[17px] font-bold text-success">
              {formatCurrency(data.table_4c.total)}
            </div>
            <div className="num-tabular text-[11.5px] text-muted-text">
              4A: {formatCurrency(data.table_4a_total.total)} − 4B Sec 17(5):{' '}
              {formatCurrency(data.table_4b.total)}
            </div>
          </Card>

          <Card padding="sm" className="space-y-1.5">
            <span className="text-[12px] font-semibold uppercase tracking-wide text-muted-text">
              Net Cash Payable (PMT-06)
            </span>
            <div className="num-tabular text-[17px] font-bold text-primary-text">
              {formatCurrency(matrix?.total_cash_payable.total ?? '0')}
            </div>
            <div className="num-tabular text-[11.5px] text-muted-text">
              Closing Credit C/F: {formatCurrency(matrix?.closing_itc.total ?? '0')}
            </div>
          </Card>
        </div>
      ) : null}

      {/* Rule 88A Interactive Offset Matrix */}
      <Card padding="none">
        <CardHeader className="px-5 pt-4 pb-3 border-b border-border-subtle">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2">
              <ArrowRightLeft className="h-4 w-4 text-accent" strokeWidth={1.75} />
              <CardTitle>Rule 88A / Sec 49 Optimal ITC Set-Off Matrix</CardTitle>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {alreadyPostedNo ? (
                <>
                  <Badge variant="success" icon={<CheckCircle2 className="h-3.5 w-3.5" />}>
                    Posted: {alreadyPostedNo}
                  </Badge>
                  <Button
                    variant="secondary"
                    size="sm"
                    leftIcon={<Scale className="h-4 w-4" strokeWidth={1.75} />}
                    onClick={onNavigateTrialBalance}
                  >
                    Verify Trial Balance
                  </Button>
                </>
              ) : (
                <Button
                  variant="primary"
                  size="sm"
                  disabled={!data || (data.journal_preview?.length ?? 0) === 0}
                  leftIcon={<Send className="h-4 w-4" strokeWidth={1.75} />}
                  onClick={() => setConfirmOpen(true)}
                >
                  Post TAX_SETOFF Voucher
                </Button>
              )}
            </div>
          </div>
        </CardHeader>
        <div className="p-4">
          <DataTable
            data={gridRows}
            columns={columns}
            density="comfortable"
            loading={gstr3bQuery.isLoading}
            ariaLabel="GSTR-3B Rule 88A ITC Set-Off Matrix"
            emptyTitle="No GST transactions in period"
            emptyDescription="Post Sales/Purchase invoices in this period to compute Rule 88A ITC set-off."
          />
        </div>
      </Card>

      {/* Atomic TAX_SETOFF Confirmation Drawer */}
      <Drawer
        open={confirmOpen}
        onClose={() => setConfirmOpen(false)}
        title={`Confirm TAX_SETOFF Voucher (${period})`}
        subtitle="Clears Output GST & RCM Cash ledgers against Rule 88A utilized ITC"
        footer={
          <div className="flex items-center justify-end gap-2">
            <Button variant="secondary" onClick={() => setConfirmOpen(false)}>
              Cancel
            </Button>
            <Button
              variant="primary"
              loading={postSetoffMutation.isPending}
              leftIcon={<Send className="h-4 w-4" strokeWidth={1.75} />}
              onClick={() => void handleConfirmPost()}
            >
              Confirm &amp; Post Voucher
            </Button>
          </div>
        }
      >
        <div className="space-y-4">
          <p className="text-[13px] text-muted-text">
            LedgerPrime will atomically create a single balanced{' '}
            <span className="code-mono font-semibold text-primary-text">TAX_SETOFF</span>{' '}
            journal entry dated <span className="code-mono">{data?.period_end}</span>{' '}
            referenced <span className="code-mono">GSTR3B-{period}</span>.
          </p>

          <div className="table-scroll rounded-md border border-border-subtle">
            <table className="w-max min-w-full table-auto border-separate border-spacing-0 text-[13px]">
              <thead className="sticky top-0 z-10 bg-table-header">
                <tr className="bg-table-header text-left text-[11.5px] uppercase text-muted-text">
                  <th className="px-3.5 py-2.5">Ledger Account</th>
                  <th className="px-3.5 py-2.5">Dr/Cr</th>
                  <th className="px-3.5 py-2.5 pr-4 text-right">Amount (₹)</th>
                </tr>
              </thead>
              <tbody>
                {(data?.journal_preview ?? []).map((ln, idx) => (
                  <tr
                    key={idx}
                    className="border-b border-border-subtle last:border-b-0"
                  >
                    <td className="px-3 py-2">
                      <div className="font-medium text-primary-text">{ln.ledger_name}</div>
                      <div className="text-[11px] text-muted-text">{ln.note}</div>
                    </td>
                    <td className="px-3 py-2">
                      <Badge variant={ln.side === 'DR' ? 'accent' : 'neutral'} icon={false}>
                        {ln.side}
                      </Badge>
                    </td>
                    <td className="px-3 py-2 text-right num-tabular font-semibold text-primary-text">
                      {formatCurrency(ln.amount)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </Drawer>
    </div>
  )
}
