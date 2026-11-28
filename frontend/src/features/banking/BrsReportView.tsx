import { useState } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Download,
  Printer,
  RefreshCw,
} from 'lucide-react'
import { cn } from '../../lib/cn'
import { toScaledInt } from '../../lib/decimal'
import { formatCurrency, formatDisplayDate } from '../../lib/format'
import {
  bankingApi,
  type BankAccountDTO,
  type BrsBookItemDTO,
  type BrsStatementItemDTO,
} from '../../lib/bankingApi'
import { useCompanyContext } from '../../hooks/useAccounting'
import { useBrsReport } from '../../hooks/useBanking'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Card } from '../../components/ui/Card'

export interface BrsReportViewProps {
  account: BankAccountDTO
  onNotify: (message: string) => void
}

function getTodayIso(): string {
  const now = new Date()
  const year = now.getFullYear()
  const month = String(now.getMonth() + 1).padStart(2, '0')
  const day = String(now.getDate()).padStart(2, '0')
  return `${year}-${month}-${day}`
}

/**
 * Aligns BRS tabular numeric figures vertically by decimal point:
 * numbers sit in a right-aligned core span while any trailing `)`, `Dr`,
 * or `Cr` occupies a fixed-width trailing slot (or invisible spacer).
 */
function renderAlignedAmount(formatted: string, suffix?: 'Dr' | 'Cr' | ')') {
  let core = formatted
  let resolvedSuffix = suffix

  if (!resolvedSuffix && formatted.startsWith('(') && formatted.endsWith(')')) {
    core = formatted.slice(0, -1)
    resolvedSuffix = ')'
  }

  return (
    <span className="inline-flex items-baseline justify-end">
      <span>{core}</span>
      <span
        aria-hidden={resolvedSuffix ? undefined : true}
        className={cn(
          'inline-block w-[2.75ch] text-left',
          resolvedSuffix === 'Dr' || resolvedSuffix === 'Cr'
            ? 'pl-1 text-[11.5px] font-medium text-muted-text'
            : '',
        )}
      >
        {resolvedSuffix ?? ''}
      </span>
    </span>
  )
}

export function BrsReportView({ account, onNotify }: BrsReportViewProps) {
  const [asOfDate, setAsOfDate] = useState<string>(getTodayIso)
  const [expanded, setExpanded] = useState<Record<string, boolean>>({
    uncleared_payments: true,
    uncleared_deposits: true,
    direct_credits: true,
    direct_debits: true,
  })
  const [downloading, setDownloading] = useState(false)

  const companyQuery = useCompanyContext()
  const brsQuery = useBrsReport(account.id, asOfDate || undefined)
  const brs = brsQuery.data

  const allExpanded = Object.values(expanded).every(Boolean)

  const toggleSection = (key: string) => {
    setExpanded((prev) => ({ ...prev, [key]: !prev[key] }))
  }

  const toggleAllSections = () => {
    const next = !allExpanded
    setExpanded({
      uncleared_payments: next,
      uncleared_deposits: next,
      direct_credits: next,
      direct_debits: next,
    })
  }

  const handleDownloadCsv = async () => {
    setDownloading(true)
    try {
      await bankingApi.downloadBrsCsv(account.id, asOfDate || undefined)
      onNotify('Exported Bank Reconciliation Statement CSV')
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Failed to export BRS CSV.')
    } finally {
      setDownloading(false)
    }
  }

  const renderBookRows = (
    sectionKey: string,
    items: BrsBookItemDTO[],
    prefix: '+' | '−',
  ) => {
    const isOpen = expanded[sectionKey]
    if (items.length === 0) return null
    return items.map((item) => (
      <tr
        key={`book-${sectionKey}-${item.voucher_line_id}`}
        className={cn(
          'border-b border-border-row text-[12.5px] text-primary-text',
          !isOpen && 'hidden print:table-row',
        )}
      >
        <td className="px-4 py-1.5 pl-9 code-mono text-muted-text">
          {formatDisplayDate(item.voucher_date)}
        </td>
        <td className="px-3 py-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <span className="code-mono font-medium text-primary-text">
              {item.voucher_number}
            </span>
            <span className="text-primary-text">{item.particulars}</span>
            {item.reference_no ? (
              <span className="code-mono text-[11px] text-muted-text">
                Ref: {item.reference_no}
              </span>
            ) : null}
          </div>
          {item.narration ? (
            <p className="text-[11.5px] text-muted-text">{item.narration}</p>
          ) : null}
        </td>
        <td className="px-4 py-1.5 text-right code-mono text-primary-text">
          {prefix === '−'
            ? renderAlignedAmount(
                `(${formatCurrency(item.amount, { showSymbol: false })}`,
                ')',
              )
            : renderAlignedAmount(formatCurrency(item.amount, { showSymbol: false }))}
        </td>
      </tr>
    ))
  }

  const renderStmtRows = (
    sectionKey: string,
    items: BrsStatementItemDTO[],
    prefix: '+' | '−',
  ) => {
    const isOpen = expanded[sectionKey]
    if (items.length === 0) return null
    return items.map((item) => (
      <tr
        key={`stmt-${sectionKey}-${item.statement_line_id}`}
        className={cn(
          'border-b border-border-row text-[12.5px] text-primary-text',
          !isOpen && 'hidden print:table-row',
        )}
      >
        <td className="px-4 py-1.5 pl-9 code-mono text-muted-text">
          {formatDisplayDate(item.txn_date)}
        </td>
        <td className="px-3 py-1.5">
          <div className="flex flex-wrap items-center gap-2">
            {item.payment_mode ? (
              <span className="rounded-sm border border-border-subtle bg-muted px-1.5 py-0.5 code-mono text-[10.5px] font-semibold text-muted-text">
                {item.payment_mode}
              </span>
            ) : null}
            <span className="text-primary-text">{item.narration}</span>
            {item.extracted_ref ? (
              <span className="code-mono text-[11px] text-muted-text">
                Ref: {item.extracted_ref}
              </span>
            ) : null}
          </div>
        </td>
        <td className="px-4 py-1.5 text-right code-mono text-primary-text">
          {prefix === '−'
            ? renderAlignedAmount(
                `(${formatCurrency(item.amount, { showSymbol: false })}`,
                ')',
              )
            : renderAlignedAmount(formatCurrency(item.amount, { showSymbol: false }))}
        </td>
      </tr>
    ))
  }

  const varianceScaled = brs?.reconciliation_variance
    ? toScaledInt(brs.reconciliation_variance)
    : null

  return (
    <div className="space-y-4">
      {/* Screen-Only Controls Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-border-subtle bg-surface px-4 py-3 print:hidden">
        <div className="flex flex-wrap items-center gap-2.5">
          <label
            htmlFor="brs-as-of-date"
            className="text-[13px] font-medium text-muted-text"
          >
            As of Date
          </label>
          <input
            id="brs-as-of-date"
            type="date"
            value={asOfDate}
            onChange={(e) => setAsOfDate(e.target.value)}
            className="h-[var(--control-h)] rounded-sm border border-border-input bg-surface px-2.5 code-mono text-[13px] text-primary-text"
          />
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button variant="ghost" onClick={toggleAllSections}>
            {allExpanded ? 'Collapse schedules' : 'Expand all'}
          </Button>
          <Button
            variant="secondary"
            loading={downloading}
            leftIcon={<Download className="h-4 w-4" strokeWidth={1.75} />}
            onClick={handleDownloadCsv}
          >
            Export CSV
          </Button>
          <Button
            variant="primary"
            leftIcon={<Printer className="h-4 w-4" strokeWidth={1.75} />}
            onClick={() => window.print()}
          >
            Print A4
          </Button>
        </div>
      </div>

      {brsQuery.isError ? (
        <div
          role="alert"
          className="flex items-center justify-between gap-3 rounded-md border border-[var(--status-danger-border)] bg-danger-bg px-4 py-3 text-[13px] text-danger"
        >
          <span className="flex items-center gap-2 font-medium">
            <AlertTriangle className="h-4 w-4 shrink-0" strokeWidth={1.75} />
            {brsQuery.error.message}
          </span>
          <Button
            variant="secondary"
            size="sm"
            onClick={() => brsQuery.refetch()}
            leftIcon={<RefreshCw className="h-3.5 w-3.5" strokeWidth={1.75} />}
          >
            Retry
          </Button>
        </div>
      ) : null}

      {brsQuery.isLoading ? (
        <Card loading />
      ) : brs ? (
        <article className="rounded-md border border-border-subtle bg-surface text-primary-text print:border-border-strong print:rounded-none">
          {/* Formal Statement Header */}
          <div className="border-b border-border-strong px-5 py-4 print-keep-together">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <p className="type-xs uppercase text-muted-text">
                  {companyQuery.data?.legal_name ?? account.account_holder_name}
                  {companyQuery.data?.gstin ? ` · GSTIN ${companyQuery.data.gstin}` : ''}
                </p>
                <h2 className="mt-1 type-h2">
                  Bank Reconciliation Statement as on {formatDisplayDate(brs.as_of_date)}
                </h2>
                <p className="mt-1 text-[13px] text-muted-text">
                  {brs.bank_name} ·{' '}
                  <span className="code-mono text-primary-text">
                    {brs.account_number_masked}
                  </span>
                  {brs.ifsc_or_routing_code ? (
                    <span className="code-mono"> · IFSC {brs.ifsc_or_routing_code}</span>
                  ) : null}
                  {' · '}Ledger {brs.ledger_code} ({brs.ledger_name})
                </p>
              </div>

              <div className="print:hidden">
                {brs.statement_closing_balance === null ? (
                  <Badge variant="neutral">No Statement Uploaded</Badge>
                ) : brs.is_reconciled ? (
                  <Badge
                    variant="success"
                    icon={<CheckCircle2 className="h-3.5 w-3.5" strokeWidth={2} />}
                  >
                    Reconciled · Variance ₹0.00
                  </Badge>
                ) : (
                  <Badge
                    variant="warning"
                    icon={<AlertTriangle className="h-3.5 w-3.5" strokeWidth={2} />}
                  >
                    Variance {formatCurrency(brs.reconciliation_variance ?? '0')}
                  </Badge>
                )}
              </div>
            </div>
          </div>

          {/* Structured Reconciliation Table */}
          <div className="table-scroll">
            <table className="w-full min-w-[600px] border-collapse text-[13.5px]">
              <thead className="bg-table-header">
                <tr className="h-9 border-b border-border-row text-[11px] font-semibold uppercase tracking-[0.05em] text-muted-text">
                  <th className="w-36 px-4 py-2 text-left">Date / Ref</th>
                  <th className="px-3 py-2 text-left">Particulars &amp; Timing Schedule</th>
                  <th className="w-44 px-4 py-2 text-right">Amount (₹)</th>
                </tr>
              </thead>

              <tbody>
                {/* 1. Balance as per Books */}
                <tr className="border-b border-border-row bg-row-group font-semibold">
                  <td className="px-4 py-2.5 code-mono text-[12.5px] text-muted-text">
                    {formatDisplayDate(brs.as_of_date)}
                  </td>
                  <td className="px-3 py-2.5 text-primary-text">
                    Balance as per Books ({brs.ledger_name})
                  </td>
                  <td className="px-4 py-2.5 text-right code-mono font-bold text-primary-text">
                    {renderAlignedAmount(
                      formatCurrency(brs.books_balance, { showSymbol: false }),
                      brs.books_balance_dr_cr === 'DR' ? 'Dr' : 'Cr',
                    )}
                  </td>
                </tr>

                {/* 2. Add: Uncleared Payments */}
                <tr className="border-b border-border-row bg-surface hover:bg-row-hover">
                  <td className="px-4 py-2.5 text-[12px] font-semibold text-muted-text">
                    <button
                      type="button"
                      aria-expanded={expanded.uncleared_payments}
                      onClick={() => toggleSection('uncleared_payments')}
                      className="inline-flex items-center gap-1 rounded-sm text-left font-semibold text-muted-text hover:text-primary-text focus-visible:outline-2 focus-visible:outline-ring-focus cursor-pointer"
                    >
                      {expanded.uncleared_payments ? (
                        <ChevronDown className="h-4 w-4 print:hidden" strokeWidth={1.75} />
                      ) : (
                        <ChevronRight className="h-4 w-4 print:hidden" strokeWidth={1.75} />
                      )}
                      <span>ADD (+)</span>
                    </button>
                  </td>
                  <td className="px-3 py-2.5 font-semibold text-primary-text">
                    Cheques / Payments Issued but Not Yet Cleared by Bank (
                    {brs.uncleared_payments.length})
                  </td>
                  <td className="subtotal-num-cell px-4 py-2.5 text-right code-mono font-semibold text-primary-text">
                    {renderAlignedAmount(
                      formatCurrency(brs.total_uncleared_payments, { showSymbol: false }),
                    )}
                  </td>
                </tr>
                {renderBookRows('uncleared_payments', brs.uncleared_payments, '+')}

                {/* 3. Less: Uncleared Deposits */}
                <tr className="border-b border-border-row bg-surface hover:bg-row-hover">
                  <td className="px-4 py-2.5 text-[12px] font-semibold text-muted-text">
                    <button
                      type="button"
                      aria-expanded={expanded.uncleared_deposits}
                      onClick={() => toggleSection('uncleared_deposits')}
                      className="inline-flex items-center gap-1 rounded-sm text-left font-semibold text-muted-text hover:text-primary-text focus-visible:outline-2 focus-visible:outline-ring-focus cursor-pointer"
                    >
                      {expanded.uncleared_deposits ? (
                        <ChevronDown className="h-4 w-4 print:hidden" strokeWidth={1.75} />
                      ) : (
                        <ChevronRight className="h-4 w-4 print:hidden" strokeWidth={1.75} />
                      )}
                      <span>LESS (−)</span>
                    </button>
                  </td>
                  <td className="px-3 py-2.5 font-semibold text-primary-text">
                    Cheques / Receipts Deposited but Not Yet Credited by Bank (
                    {brs.uncleared_deposits.length})
                  </td>
                  <td className="subtotal-num-cell px-4 py-2.5 text-right code-mono font-semibold text-primary-text">
                    {renderAlignedAmount(
                      `(${formatCurrency(brs.total_uncleared_deposits, { showSymbol: false })}`,
                      ')',
                    )}
                  </td>
                </tr>
                {renderBookRows('uncleared_deposits', brs.uncleared_deposits, '−')}

                {/* 4. Add: Direct Bank Credits */}
                <tr className="border-b border-border-row bg-surface hover:bg-row-hover">
                  <td className="px-4 py-2.5 text-[12px] font-semibold text-muted-text">
                    <button
                      type="button"
                      aria-expanded={expanded.direct_credits}
                      onClick={() => toggleSection('direct_credits')}
                      className="inline-flex items-center gap-1 rounded-sm text-left font-semibold text-muted-text hover:text-primary-text focus-visible:outline-2 focus-visible:outline-ring-focus cursor-pointer"
                    >
                      {expanded.direct_credits ? (
                        <ChevronDown className="h-4 w-4 print:hidden" strokeWidth={1.75} />
                      ) : (
                        <ChevronRight className="h-4 w-4 print:hidden" strokeWidth={1.75} />
                      )}
                      <span>ADD (+)</span>
                    </button>
                  </td>
                  <td className="px-3 py-2.5 font-semibold text-primary-text">
                    Direct Bank Credits Not Yet Recorded in Books (
                    {brs.direct_bank_credits.length})
                  </td>
                  <td className="subtotal-num-cell px-4 py-2.5 text-right code-mono font-semibold text-primary-text">
                    {renderAlignedAmount(
                      formatCurrency(brs.total_direct_bank_credits, { showSymbol: false }),
                    )}
                  </td>
                </tr>
                {renderStmtRows('direct_credits', brs.direct_bank_credits, '+')}

                {/* 5. Less: Direct Bank Debits */}
                <tr className="border-b border-border-row bg-surface hover:bg-row-hover">
                  <td className="px-4 py-2.5 text-[12px] font-semibold text-muted-text">
                    <button
                      type="button"
                      aria-expanded={expanded.direct_debits}
                      onClick={() => toggleSection('direct_debits')}
                      className="inline-flex items-center gap-1 rounded-sm text-left font-semibold text-muted-text hover:text-primary-text focus-visible:outline-2 focus-visible:outline-ring-focus cursor-pointer"
                    >
                      {expanded.direct_debits ? (
                        <ChevronDown className="h-4 w-4 print:hidden" strokeWidth={1.75} />
                      ) : (
                        <ChevronRight className="h-4 w-4 print:hidden" strokeWidth={1.75} />
                      )}
                      <span>LESS (−)</span>
                    </button>
                  </td>
                  <td className="px-3 py-2.5 font-semibold text-primary-text">
                    Direct Bank Debits / Charges Not Yet Recorded in Books (
                    {brs.direct_bank_debits.length})
                  </td>
                  <td className="subtotal-num-cell px-4 py-2.5 text-right code-mono font-semibold text-primary-text">
                    {renderAlignedAmount(
                      `(${formatCurrency(brs.total_direct_bank_debits, { showSymbol: false })}`,
                      ')',
                    )}
                  </td>
                </tr>
                {renderStmtRows('direct_debits', brs.direct_bank_debits, '−')}

                {/* 6. Computed Balance as per Bank Statement */}
                <tr className="border-b border-border-row bg-row-group font-bold">
                  <td className="px-4 py-3 text-[12px] uppercase text-muted-text">
                    Computed
                  </td>
                  <td className="px-3 py-3 text-primary-text">
                    Computed Balance as per Bank Statement
                  </td>
                  <td className="subtotal-num-cell px-4 py-3 text-right code-mono text-[14px] font-bold text-primary-text">
                    {renderAlignedAmount(
                      formatCurrency(brs.computed_bank_balance, {
                        showSymbol: false,
                        negativeStyle: 'parens',
                      }),
                    )}
                  </td>
                </tr>

                {/* 7. Balance as per Bank Statement */}
                <tr className="border-b border-border-row bg-surface">
                  <td className="px-4 py-2.5 code-mono text-[12.5px] text-muted-text">
                    {brs.latest_statement_date
                      ? formatDisplayDate(brs.latest_statement_date)
                      : '—'}
                  </td>
                  <td className="px-3 py-2.5 font-medium text-primary-text">
                    Balance as per Imported Bank Statement
                    {brs.ignored_lines_count > 0 ? (
                      <span className="ml-2 text-[12px] text-muted-text">
                        ({brs.ignored_lines_count} ignored line
                        {brs.ignored_lines_count > 1 ? 's' : ''} excluded)
                      </span>
                    ) : null}
                  </td>
                  <td className="px-4 py-2.5 text-right code-mono font-semibold text-primary-text">
                    {renderAlignedAmount(
                      brs.statement_closing_balance !== null
                        ? formatCurrency(brs.statement_closing_balance, {
                            showSymbol: false,
                            negativeStyle: 'parens',
                          })
                        : '—',
                    )}
                  </td>
                </tr>
              </tbody>

              <tfoot className="bg-row-group">
                <tr>
                  <td className="border-t-2 border-border-strong px-4 py-3 text-[12px] font-semibold uppercase text-muted-text">
                    Result
                  </td>
                  <td className="border-t-2 border-border-strong px-3 py-3">
                    <div className="flex flex-wrap items-center gap-2.5">
                      <span className="text-[14px] font-bold text-primary-text">
                        Reconciliation Variance
                      </span>
                      {varianceScaled === null ? (
                        <Badge variant="neutral">Pending Statement</Badge>
                      ) : varianceScaled === 0n ? (
                        <Badge
                          variant="success"
                          icon={<CheckCircle2 className="h-3.5 w-3.5" strokeWidth={2} />}
                        >
                          Reconciled ₹0.00
                        </Badge>
                      ) : (
                        <Badge
                          variant="warning"
                          icon={<AlertTriangle className="h-3.5 w-3.5" strokeWidth={2} />}
                        >
                          Variance {formatCurrency(brs.reconciliation_variance ?? '0')}
                        </Badge>
                      )}
                    </div>
                  </td>
                  <td className="grand-total-num-cell px-4 py-3 text-right code-mono text-[14.5px] font-bold text-primary-text">
                    {renderAlignedAmount(
                      brs.reconciliation_variance !== null
                        ? formatCurrency(brs.reconciliation_variance, {
                            showSymbol: false,
                            negativeStyle: 'parens',
                          })
                        : '—',
                    )}
                  </td>
                </tr>
              </tfoot>
            </table>
          </div>
        </article>
      ) : null}
    </div>
  )
}
