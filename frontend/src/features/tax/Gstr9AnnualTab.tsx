import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import {
  AlertTriangle,
  CheckCircle2,
  Download,
  FileSpreadsheet,
  RefreshCw,
} from 'lucide-react'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Card, CardHeader, CardTitle } from '../../components/ui/Card'
import { useExportGstr9Xlsx, useGstr9Report } from '../../hooks/useIndiaTax'
import { coreApi } from '../../lib/api'
import { cn } from '../../lib/cn'
import { formatCurrency } from '../../lib/format'

export interface Gstr9AnnualTabProps {
  onNotify: (message: string) => void
}

export function Gstr9AnnualTab({ onNotify }: Gstr9AnnualTabProps) {
  const [selectedFyId, setSelectedFyId] = useState<number | undefined>(undefined)

  const fyQuery = useQuery({
    queryKey: ['core', 'fiscal-years'],
    queryFn: coreApi.listFiscalYears,
  })
  const gstr9Query = useGstr9Report(selectedFyId)
  const exportMutation = useExportGstr9Xlsx()

  const data = gstr9Query.data

  const handleDownloadPack = async () => {
    try {
      await exportMutation.mutateAsync(selectedFyId ?? data?.fiscal_year_id)
      onNotify('Downloaded GSTR-9 & GSTR-9C 3-sheet Audit Pack (.xlsx).')
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Unable to export GSTR-9 pack.')
    }
  }

  const turnoverDiffZero = data ? Number(data.gstr9c.table_5.unreconciled_turnover) === 0 : false
  const itcDiffZero = data ? Number(data.gstr9c.table_12.unreconciled_itc) === 0 : false

  return (
    <div className="space-y-4">
      {/* Header Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <label className="flex items-center gap-1.5 text-[12px] font-medium text-secondary-text">
            <span>Fiscal Year</span>
            <select
              aria-label="Select fiscal year for GSTR-9"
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
          {data?.company_gstin ? <Badge variant="neutral">GSTIN {data.company_gstin}</Badge> : null}
        </div>

        <Button
          variant="primary"
          size="sm"
          loading={exportMutation.isPending}
          leftIcon={<Download className="h-3.5 w-3.5" strokeWidth={1.75} />}
          onClick={() => void handleDownloadPack()}
        >
          Download GSTR-9 / 9C Pack (.xlsx)
        </Button>
      </div>

      {gstr9Query.isLoading ? (
        <Card padding="md">
          <div className="py-8 text-center text-[13px] text-secondary-text">
            Computing GSTR-9 Tables 4–9, Table 17 HSN &amp; GSTR-9C Reconciliation...
          </div>
        </Card>
      ) : gstr9Query.error ? (
        <Card padding="md">
          <div className="flex items-center justify-between gap-3 text-[13px] text-danger">
            <span>
              {gstr9Query.error instanceof Error
                ? gstr9Query.error.message
                : 'Failed to load GSTR-9 report.'}
            </span>
            <Button
              variant="secondary"
              size="sm"
              leftIcon={<RefreshCw className="h-3.5 w-3.5" />}
              onClick={() => void gstr9Query.refetch()}
            >
              Retry
            </Button>
          </div>
        </Card>
      ) : data ? (
        <>
          {/* GSTR-9C Executive Tie-Out Cards */}
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            <Card padding="md">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <div className="text-[11px] font-semibold uppercase tracking-wide text-muted-text">
                    GSTR-9C Table 5 — Turnover Tie-Out
                  </div>
                  <div className="mt-1 code-mono num-tabular text-[18px] font-semibold text-primary-text">
                    {formatCurrency(data.gstr9c.table_5.unreconciled_turnover)}
                  </div>
                </div>
                {turnoverDiffZero ? (
                  <Badge variant="success" icon={<CheckCircle2 className="h-3 w-3" />}>
                    Books == GSTR-9
                  </Badge>
                ) : (
                  <Badge variant="warning" icon={<AlertTriangle className="h-3 w-3" />}>
                    Variance Exists
                  </Badge>
                )}
              </div>
              <dl className="mt-3 grid grid-cols-2 gap-2 border-t border-border-subtle pt-2.5 text-[12px]">
                <div>
                  <dt className="text-muted-text">Audited Turnover (P&amp;L)</dt>
                  <dd className="code-mono num-tabular font-medium text-primary-text">
                    {formatCurrency(data.gstr9c.table_5.audited_turnover_pnl)}
                  </dd>
                </div>
                <div>
                  <dt className="text-muted-text">GSTR-9 Turnover (5N)</dt>
                  <dd className="code-mono num-tabular font-medium text-primary-text">
                    {formatCurrency(data.gstr9c.table_5.gstr9_turnover)}
                  </dd>
                </div>
              </dl>
            </Card>

            <Card padding="md">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <div className="text-[11px] font-semibold uppercase tracking-wide text-muted-text">
                    GSTR-9C Table 12 — ITC Tie-Out
                  </div>
                  <div className="mt-1 code-mono num-tabular text-[18px] font-semibold text-primary-text">
                    {formatCurrency(data.gstr9c.table_12.unreconciled_itc)}
                  </div>
                </div>
                {itcDiffZero ? (
                  <Badge variant="success" icon={<CheckCircle2 className="h-3 w-3" />}>
                    Books == GSTR-9 7J
                  </Badge>
                ) : (
                  <Badge variant="warning" icon={<AlertTriangle className="h-3 w-3" />}>
                    Variance Exists
                  </Badge>
                )}
              </div>
              <dl className="mt-3 grid grid-cols-2 gap-2 border-t border-border-subtle pt-2.5 text-[12px]">
                <div>
                  <dt className="text-muted-text">ITC Availed per Books</dt>
                  <dd className="code-mono num-tabular font-medium text-primary-text">
                    {formatCurrency(data.gstr9c.table_12.itc_per_books)}
                  </dd>
                </div>
                <div>
                  <dt className="text-muted-text">Net ITC GSTR-9 (7J)</dt>
                  <dd className="code-mono num-tabular font-medium text-primary-text">
                    {formatCurrency(data.gstr9c.table_12.itc_per_gstr9)}
                  </dd>
                </div>
              </dl>
            </Card>
          </div>

          {/* GSTR-9 Tables 4 & 5 */}
          <Card padding="none">
            <CardHeader>
              <div>
                <CardTitle>GSTR-9 Tables 4 &amp; 5 — Outward &amp; Inward RCM Supplies</CardTitle>
                <p className="mt-0.5 text-[12px] text-secondary-text">
                  Auto-computed from posted invoices &amp; credit/debit notes across the fiscal year
                </p>
              </div>
            </CardHeader>
            <div className="table-scroll">
              <table className="w-max min-w-full table-auto border-separate border-spacing-0 text-[12px]">
                <thead className="sticky top-0 z-10 bg-table-header">
                  <tr className="bg-table-header text-left text-[11px] font-semibold uppercase tracking-wide text-muted-text">
                    <th className="px-3.5 py-2">Sec</th>
                    <th className="px-3.5 py-2">Description</th>
                    <th className="px-3.5 py-2 pr-4 text-right">Taxable Value</th>
                    <th className="px-3.5 py-2 pr-4 text-right">IGST</th>
                    <th className="px-3.5 py-2 pr-4 text-right">CGST</th>
                    <th className="px-3.5 py-2 pr-4 text-right">SGST</th>
                    <th className="px-3.5 py-2 pr-4 text-right">Cess</th>
                    <th className="px-3.5 py-2 pr-4 text-right">Total Tax</th>
                  </tr>
                </thead>
                <tbody>
                  {[
                    ...data.gstr9.table_4.rows,
                    data.gstr9.table_4.subtotal_4n,
                    ...data.gstr9.table_5.rows,
                  ].map((row) => {
                    const isSub = row.section === '4N'
                    return (
                      <tr
                        key={row.section}
                        className={cn(
                          'border-b border-border-row',
                          isSub ? 'bg-row-group font-semibold' : 'bg-surface',
                        )}
                      >
                        <td className="code-mono px-3 py-2 font-medium text-primary-text">
                          {row.section}
                        </td>
                        <td className="px-3 py-2 text-primary-text">{row.description}</td>
                        <td className="code-mono num-tabular px-3 py-2 text-right">
                          {formatCurrency(row.taxable_value)}
                        </td>
                        <td className="code-mono num-tabular px-3 py-2 text-right">
                          {formatCurrency(row.igst)}
                        </td>
                        <td className="code-mono num-tabular px-3 py-2 text-right">
                          {formatCurrency(row.cgst)}
                        </td>
                        <td className="code-mono num-tabular px-3 py-2 text-right">
                          {formatCurrency(row.sgst)}
                        </td>
                        <td className="code-mono num-tabular px-3 py-2 text-right">
                          {formatCurrency(row.cess)}
                        </td>
                        <td className="code-mono num-tabular px-3 py-2 text-right font-medium">
                          {formatCurrency(row.total_tax)}
                        </td>
                      </tr>
                    )
                  })}
                  <tr className="grand-total-row border-t-2 border-border-strong bg-row-group font-semibold">
                    <td className="code-mono px-3 py-2">5N</td>
                    <td className="px-3 py-2">Annual Aggregate Turnover (4N - 4G RCM + Table 5)</td>
                    <td className="grand-total-num-cell px-3 py-2 text-right">
                      {formatCurrency(data.gstr9.table_5.annual_turnover_5n)}
                    </td>
                    <td colSpan={5} />
                  </tr>
                </tbody>
              </table>
            </div>
          </Card>

          {/* GSTR-9 Tables 6, 7 & 8 */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <Card padding="none">
              <CardHeader>
                <CardTitle>GSTR-9 Tables 6 &amp; 7 — ITC Availed &amp; Reversals</CardTitle>
                <Badge variant="neutral">{data.gstr9.table_6.table_6_source}</Badge>
              </CardHeader>
              <div className="table-scroll">
                <table className="w-max min-w-full table-auto border-separate border-spacing-0 text-[12px]">
                  <thead className="sticky top-0 z-10 bg-table-header">
                    <tr className="bg-table-header text-left text-[11px] font-semibold uppercase tracking-wide text-muted-text">
                      <th className="px-3.5 py-2">Line Item</th>
                      <th className="px-3.5 py-2 pr-4 text-right">IGST</th>
                      <th className="px-3.5 py-2 pr-4 text-right">CGST</th>
                      <th className="px-3.5 py-2 pr-4 text-right">SGST</th>
                      <th className="px-3.5 py-2 pr-4 text-right">Total</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(
                      [
                        ['6A. Total ITC via GSTR-3B', data.gstr9.table_6.row_6a_gstr3b_itc, false],
                        ['6B. Inward Non-RCM Supplies', data.gstr9.table_6.row_6b_inward_non_rcm, false],
                        ['6C/6D. Inward RCM Supplies', data.gstr9.table_6.row_6c_6d_inward_rcm, false],
                        ['6O. Total Gross ITC (6B + 6C/6D)', data.gstr9.table_6.row_6o_total_itc_availed, true],
                        ['7E. Blocked Credit Sec 17(5)', data.gstr9.table_7.sec_17_5_blocked, false],
                        ['7H. Purchase Debit Note Reversals', data.gstr9.table_7.purchase_dn_reversals, false],
                        ['7I. Total Reversals', data.gstr9.table_7.total_reversals_7i, false],
                        ['7J. Net ITC Available (6O - 7I)', data.gstr9.table_7.net_itc_available_7j, true],
                      ] as const
                    ).map(([label, heads, bold]) => (
                      <tr
                        key={label}
                        className={cn(
                          'border-b border-border-row',
                          bold ? 'bg-row-group font-semibold' : 'bg-surface',
                        )}
                      >
                        <td className="px-3 py-2 text-primary-text">{label}</td>
                        <td className="code-mono num-tabular px-3 py-2 text-right">
                          {formatCurrency(heads.igst)}
                        </td>
                        <td className="code-mono num-tabular px-3 py-2 text-right">
                          {formatCurrency(heads.cgst)}
                        </td>
                        <td className="code-mono num-tabular px-3 py-2 text-right">
                          {formatCurrency(heads.sgst)}
                        </td>
                        <td className="code-mono num-tabular px-3 py-2 text-right">
                          {formatCurrency(heads.total)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Card>

            <div className="space-y-4">
              <Card padding="none">
                <CardHeader>
                  <CardTitle>GSTR-9 Table 8 — GSTR-2B &amp; 2A ITC Comparison</CardTitle>
                </CardHeader>
                <dl className="space-y-2 p-4 text-[12px]">
                  <div className="flex justify-between">
                    <dt className="text-secondary-text">8A. ITC as per GSTR-2B</dt>
                    <dd className="code-mono num-tabular font-medium text-primary-text">
                      {formatCurrency(data.gstr9.table_8.gstr2b_itc_8a)}
                    </dd>
                  </div>
                  <div className="flex justify-between">
                    <dt className="text-secondary-text">Reference: GSTR-2A Dynamic Total</dt>
                    <dd className="code-mono num-tabular text-secondary-text">
                      {formatCurrency(data.gstr9.table_8.gstr2a_total_itc)}
                    </dd>
                  </div>
                  <div className="flex justify-between">
                    <dt className="text-secondary-text">8B. ITC as per Table 6B</dt>
                    <dd className="code-mono num-tabular font-medium text-primary-text">
                      {formatCurrency(data.gstr9.table_8.table_6b_itc_8b)}
                    </dd>
                  </div>
                  <div className="flex justify-between border-t border-border-subtle pt-2">
                    <dt className="font-semibold text-primary-text">8D. Difference (8A - 8B)</dt>
                    <dd className="code-mono num-tabular font-semibold text-primary-text">
                      {formatCurrency(data.gstr9.table_8.difference_8d)}
                    </dd>
                  </div>
                </dl>
              </Card>

              <Card padding="none">
                <CardHeader>
                  <CardTitle>GSTR-9 Table 9 — Tax Payable vs Paid</CardTitle>
                </CardHeader>
                <div className="table-scroll">
                  <table className="w-max min-w-full table-auto border-separate border-spacing-0 text-[12px]">
                    <thead className="sticky top-0 z-10 bg-table-header">
                      <tr className="bg-table-header text-left text-[11px] font-semibold uppercase tracking-wide text-muted-text">
                        <th className="px-3.5 py-2">Head</th>
                        <th className="px-3.5 py-2 pr-4 text-right">Tax Payable</th>
                        <th className="px-3.5 py-2 pr-4 text-right">Paid via ITC</th>
                        <th className="px-3.5 py-2 pr-4 text-right">Paid in Cash</th>
                      </tr>
                    </thead>
                    <tbody>
                      {data.gstr9.table_9.map((row) => (
                        <tr key={row.head} className="border-b border-border-row bg-surface">
                          <td className="code-mono px-3 py-2 font-medium text-primary-text">
                            {row.head}
                          </td>
                          <td className="code-mono num-tabular px-3 py-2 text-right">
                            {formatCurrency(row.tax_payable)}
                          </td>
                          <td className="code-mono num-tabular px-3 py-2 text-right">
                            {formatCurrency(row.paid_through_itc)}
                          </td>
                          <td className="code-mono num-tabular px-3 py-2 text-right">
                            {formatCurrency(row.paid_in_cash)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </Card>
            </div>
          </div>

          {/* GSTR-9C Table 9 & GSTR-9 Table 17 */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <Card padding="none">
              <CardHeader>
                <CardTitle>GSTR-9C Table 9 — Rate-Wise Tax Reconciliation</CardTitle>
              </CardHeader>
              <div className="table-scroll">
                <table className="w-max min-w-full table-auto border-separate border-spacing-0 text-[12px]">
                  <thead className="sticky top-0 z-10 bg-table-header">
                    <tr className="bg-table-header text-left text-[11px] font-semibold uppercase tracking-wide text-muted-text">
                      <th className="px-3.5 py-2">GST Rate Slab</th>
                      <th className="px-3.5 py-2 pr-4 text-right">Books Payable</th>
                      <th className="px-3.5 py-2 pr-4 text-right">GSTR-9 Tax</th>
                      <th className="px-3.5 py-2 pr-4 text-right">Variance</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.gstr9c.table_9.map((r) => (
                      <tr key={r.rate_label} className="border-b border-border-row bg-surface">
                        <td className="code-mono px-3 py-2 font-medium">{r.rate_label}</td>
                        <td className="code-mono num-tabular px-3 py-2 text-right">
                          {formatCurrency(r.books_tax_payable)}
                        </td>
                        <td className="code-mono num-tabular px-3 py-2 text-right">
                          {formatCurrency(r.gstr9_tax_paid)}
                        </td>
                        <td className="code-mono num-tabular px-3 py-2 text-right">
                          {formatCurrency(r.unreconciled_tax)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Card>

            <Card padding="none">
              <CardHeader>
                <CardTitle>GSTR-9 Table 17 — Outward HSN Summary</CardTitle>
                <Badge variant="neutral" icon={<FileSpreadsheet className="h-3 w-3" />}>
                  {data.gstr9.table_17_hsn.length} HSN rows
                </Badge>
              </CardHeader>
              <div className="table-scroll">
                <table className="w-max min-w-full table-auto border-separate border-spacing-0 text-[12px]">
                  <thead className="sticky top-0 z-10 bg-table-header">
                    <tr className="bg-table-header text-left text-[11px] font-semibold uppercase tracking-wide text-muted-text">
                      <th className="px-3.5 py-2">HSN</th>
                      <th className="px-3.5 py-2">UQC</th>
                      <th className="px-3.5 py-2 pr-4 text-right">Rate %</th>
                      <th className="px-3.5 py-2 pr-4 text-right">Qty</th>
                      <th className="px-3.5 py-2 pr-4 text-right">Taxable</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.gstr9.table_17_hsn.length === 0 ? (
                      <tr>
                        <td colSpan={5} className="px-3 py-6 text-center text-muted-text">
                          No outward HSN lines in this fiscal year.
                        </td>
                      </tr>
                    ) : (
                      data.gstr9.table_17_hsn.map((h) => (
                        <tr
                          key={`${h.hsn_code}-${h.uqc}-${h.gst_rate}`}
                          className="border-b border-border-row bg-surface"
                        >
                          <td className="code-mono px-3 py-2 font-medium">{h.hsn_code}</td>
                          <td className="code-mono px-3 py-2">{h.uqc}</td>
                          <td className="code-mono num-tabular px-3 py-2 text-right">
                            {h.gst_rate}%
                          </td>
                          <td className="code-mono num-tabular px-3 py-2 text-right">
                            {h.total_quantity}
                          </td>
                          <td className="code-mono num-tabular px-3 py-2 text-right font-medium">
                            {formatCurrency(h.taxable_value)}
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </Card>
          </div>
        </>
      ) : null}
    </div>
  )
}
