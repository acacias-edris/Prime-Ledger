import { useMemo } from 'react'
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Copy,
  FileText,
  Landmark,
  MessageCircle,
  Package,
  Plus,
  ScanText,
  ShieldAlert,
  TrendingUp,
} from 'lucide-react'
import { useOcrDocuments } from '../../api/automation'
import { useInvoices, useStockSummary } from '../../api/gstInventory'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Card } from '../../components/ui/Card'
import { useDashboardKPIs, useLedgers } from '../../hooks/useAccounting'
import { useCleanupRadar, useInvoiceTemplate } from '../../hooks/useReporting'
import {
  buildOverdueReceivableChaserText,
  buildUpiDeepLink,
  buildWhatsAppChaserUrl,
} from '../../lib/chaser'
import { formatCurrency, formatDisplayDate } from '../../lib/format'

export interface OwnerPocketBriefProps {
  onOpenCleanupRadar?: () => void
  onOpenNewInvoice?: () => void
  onOpenNewVoucher?: () => void
  onOpenAutomation?: () => void
  onOpenInventory?: () => void
  onSwitchAccountant?: () => void
  onNotify?: (message: string) => void
}

export function OwnerPocketBrief({
  onOpenCleanupRadar,
  onOpenNewInvoice,
  onOpenNewVoucher,
  onOpenAutomation,
  onOpenInventory,
  onSwitchAccountant,
  onNotify,
}: OwnerPocketBriefProps) {
  const kpisQuery = useDashboardKPIs()
  const salesQuery = useInvoices({ invoice_type: 'SALES', status: 'POSTED' })
  const ledgersQuery = useLedgers()
  const radarQuery = useCleanupRadar()
  const ocrQuery = useOcrDocuments('NEEDS_REVIEW')
  const stockQuery = useStockSummary(true)
  const templateQuery = useInvoiceTemplate()

  const ledgersById = useMemo(
    () => new Map((ledgersQuery.data ?? []).map((l) => [l.id, l])),
    [ledgersQuery.data],
  )

  const kpis = kpisQuery.data
  const topSales = useMemo(
    () => (salesQuery.data ?? []).slice(0, 4),
    [salesQuery.data],
  )
  const pendingOcrCount = ocrQuery.data?.length ?? 0
  const lowStockItems = useMemo(
    () => (stockQuery.data?.items ?? []).slice(0, 4),
    [stockQuery.data?.items],
  )
  const flaggedChecks = useMemo(
    () => (radarQuery.data?.checks ?? []).filter((c) => c.status === 'FLAGGED'),
    [radarQuery.data?.checks],
  )

  const handleCopyReminder = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text)
      onNotify?.('Payment reminder copied to clipboard.')
    } catch {
      onNotify?.('Could not copy reminder.')
    }
  }

  return (
    <div className="mx-auto w-full max-w-[430px] space-y-3 overflow-x-hidden pb-6">
      {/* Header Banner */}
      <Card padding="sm" className="bg-[var(--bg-surface)]">
        <div className="flex items-center justify-between gap-2">
          <div className="min-w-0">
            <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--accent-primary)]">
              Owner Pocket Brief
            </div>
            <h1 className="truncate text-[17px] font-semibold text-[var(--text-primary)]">
              {kpis?.company_name ?? 'Business Snapshot'}
            </h1>
            <div className="text-[11px] text-[var(--text-secondary)]">
              FY {kpis?.fiscal_year_label ?? 'Active'} ·{' '}
              {kpis?.trial_balance_balanced ? 'Books Balanced' : 'Check Trial Balance'}
            </div>
          </div>
          {onSwitchAccountant && (
            <button
              type="button"
              onClick={onSwitchAccountant}
              className="inline-flex min-h-[44px] shrink-0 items-center rounded-[var(--radius-md)] border border-[var(--border-subtle)] bg-[var(--bg-surface-muted)] px-3 text-[12px] font-medium text-[var(--text-primary)]"
            >
              Accountant Mode
            </button>
          )}
        </div>
      </Card>

      {/* 1. Cash, Receivables, Payables & GST Snapshot */}
      <Card padding="sm" className="space-y-2.5">
        <div className="flex items-center gap-2 text-[13px] font-semibold text-[var(--text-primary)]">
          <Landmark className="h-4 w-4 text-[var(--accent-primary)]" />
          Today&apos;s Position
        </div>
        <div className="grid grid-cols-2 gap-2">
          <div className="rounded-[var(--radius-sm)] border border-[var(--border-subtle)] bg-[var(--bg-canvas)]/60 p-2.5">
            <div className="text-[11px] text-[var(--text-muted)]">Cash & Bank</div>
            <div className="mt-0.5 text-[15px] font-semibold tabular-nums text-[var(--text-primary)]">
              {formatCurrency(kpis?.cash_and_bank_balance ?? '0.00')}
            </div>
            <div className="text-[10px] text-[var(--text-secondary)]">
              {kpis?.cash_and_bank_dr_cr ?? 'DR'} Balance
            </div>
          </div>

          <div className="rounded-[var(--radius-sm)] border border-[var(--border-subtle)] bg-[var(--bg-canvas)]/60 p-2.5">
            <div className="text-[11px] text-[var(--text-muted)]">Receivables</div>
            <div className="mt-0.5 text-[15px] font-semibold tabular-nums text-[var(--status-success-fg)]">
              {formatCurrency(kpis?.sundry_debtors ?? '0.00')}
            </div>
            <div className="text-[10px] text-[var(--text-secondary)]">Due from Customers</div>
          </div>

          <div className="rounded-[var(--radius-sm)] border border-[var(--border-subtle)] bg-[var(--bg-canvas)]/60 p-2.5">
            <div className="text-[11px] text-[var(--text-muted)]">Payables</div>
            <div className="mt-0.5 text-[15px] font-semibold tabular-nums text-[var(--text-primary)]">
              {formatCurrency(kpis?.sundry_creditors ?? '0.00')}
            </div>
            <div className="text-[10px] text-[var(--text-secondary)]">Due to Suppliers</div>
          </div>

          <div className="rounded-[var(--radius-sm)] border border-[var(--border-subtle)] bg-[var(--bg-canvas)]/60 p-2.5">
            <div className="text-[11px] text-[var(--text-muted)]">Net GST Position</div>
            <div className="mt-0.5 text-[15px] font-semibold tabular-nums text-[var(--text-primary)]">
              {formatCurrency(kpis?.net_gst_position ?? '0.00')}
            </div>
            <div className="text-[10px] text-[var(--text-secondary)]">
              {kpis?.net_gst_dr_cr === 'CR' ? 'Payable' : 'ITC Credit'}
            </div>
          </div>
        </div>
      </Card>

      {/* 2. Quick Actions (44px+ tap targets) */}
      <div className="grid grid-cols-2 gap-2">
        {onOpenNewInvoice && (
          <Button
            size="md"
            variant="primary"
            className="min-h-[44px] w-full justify-center"
            leftIcon={<FileText className="h-4 w-4" />}
            onClick={onOpenNewInvoice}
          >
            New GST Bill
          </Button>
        )}
        {onOpenNewVoucher && (
          <Button
            size="md"
            variant="secondary"
            className="min-h-[44px] w-full justify-center"
            leftIcon={<Plus className="h-4 w-4" />}
            onClick={onOpenNewVoucher}
          >
            Record Payment
          </Button>
        )}
      </div>

      {/* 3. Receivables Due + 1-Tap UPI WhatsApp Chaser */}
      <Card padding="sm" className="space-y-2.5">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2 text-[13px] font-semibold text-[var(--text-primary)]">
            <TrendingUp className="h-4 w-4 text-[var(--status-success-fg)]" />
            Collections & UPI Chasers
          </div>
          <Badge variant="neutral">{topSales.length} Recent</Badge>
        </div>

        {topSales.length === 0 ? (
          <div className="text-[12px] text-[var(--text-secondary)]">
            No posted sales invoices pending follow-up.
          </div>
        ) : (
          <div className="space-y-2">
            {topSales.map((inv) => {
              const partyLdg = ledgersById.get(inv.party_ledger_id)
              const tpl = templateQuery.data
              const amount2dp = Number(inv.grand_total || 0).toFixed(2)
              const upiUri =
                tpl?.upi_vpa
                  ? buildUpiDeepLink({
                      vpa: tpl.upi_vpa,
                      payeeName:
                        tpl.upi_payee_name || kpis?.company_name || 'Merchant',
                      amount2dp,
                      invoiceNumber: inv.invoice_number,
                    })
                  : undefined
              const msg = buildOverdueReceivableChaserText({
                companyName: kpis?.company_name ?? 'Our Team',
                partyName: inv.party_name_snapshot,
                overdueInvoices: [
                  {
                    invoiceNumber: inv.invoice_number,
                    invoiceDate: inv.invoice_date,
                    amountDue: inv.grand_total,
                  },
                ],
                totalDue: inv.grand_total,
                upiUri,
              })
              const waUrl = buildWhatsAppChaserUrl(partyLdg?.party_phone, msg)

              return (
                <div
                  key={inv.id}
                  className="rounded-[var(--radius-sm)] border border-[var(--border-subtle)] p-2.5"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="truncate text-[13px] font-medium text-[var(--text-primary)]">
                        {inv.party_name_snapshot}
                      </div>
                      <div className="text-[11px] text-[var(--text-secondary)]">
                        {inv.invoice_number} · {formatDisplayDate(inv.invoice_date)}
                      </div>
                    </div>
                    <div className="shrink-0 text-[13px] font-semibold tabular-nums text-[var(--text-primary)]">
                      {formatCurrency(inv.grand_total)}
                    </div>
                  </div>
                  <div className="mt-2 flex items-center gap-2">
                    <a
                      href={waUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex min-h-[44px] flex-1 items-center justify-center gap-1.5 rounded-[var(--radius-md)] border border-[var(--status-success-fg)]/30 bg-[var(--status-success-bg)] px-3 text-[12px] font-medium text-[var(--status-success-fg)]"
                    >
                      <MessageCircle className="h-4 w-4" />
                      Send UPI Link
                    </a>
                    <button
                      type="button"
                      onClick={() => void handleCopyReminder(msg)}
                      className="inline-flex min-h-[44px] items-center justify-center gap-1 rounded-[var(--radius-md)] border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3 text-[12px] font-medium text-[var(--text-primary)]"
                    >
                      <Copy className="h-3.5 w-3.5" />
                      Copy
                    </button>
                  </div>
                </div>
              )
            })}
          </div>
        )}
      </Card>

      {/* 4. Tax, MSME 43B(h) & Pre-Close Deadlines */}
      <Card padding="sm" className="space-y-2">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2 text-[13px] font-semibold text-[var(--text-primary)]">
            <ShieldAlert className="h-4 w-4 text-[var(--status-warning-fg)]" />
            Tax & MSME Radar
          </div>
          {flaggedChecks.length === 0 ? (
            <Badge variant="success">
              All Clean
            </Badge>
          ) : (
            <Badge variant="warning">
              {flaggedChecks.length} Flagged
            </Badge>
          )}
        </div>

        {flaggedChecks.length === 0 ? (
          <div className="flex items-center gap-2 text-[12px] text-[var(--status-success-fg)]">
            <CheckCircle2 className="h-4 w-4 shrink-0" />
            All 7 compliance and cash hygiene checks passed.
          </div>
        ) : (
          <div className="space-y-1.5">
            {flaggedChecks.slice(0, 4).map((chk) => (
              <div
                key={chk.code}
                className="flex items-center justify-between gap-2 rounded-[var(--radius-sm)] border border-[var(--border-subtle)] px-2.5 py-2"
              >
                <div className="min-w-0">
                  <div className="truncate text-[12px] font-medium text-[var(--text-primary)]">
                    {chk.title}
                  </div>
                  <div className="text-[11px] text-[var(--text-secondary)]">
                    {chk.count} item(s) · {chk.severity}
                  </div>
                </div>
                <div className="shrink-0 text-[12px] font-semibold tabular-nums text-[var(--text-primary)]">
                  {formatCurrency(chk.impact_amount)}
                </div>
              </div>
            ))}
          </div>
        )}

        {onOpenCleanupRadar && (
          <button
            type="button"
            onClick={onOpenCleanupRadar}
            className="flex min-h-[44px] w-full items-center justify-between rounded-[var(--radius-md)] border border-[var(--border-subtle)] bg-[var(--bg-surface-muted)] px-3 text-[12px] font-medium text-[var(--text-primary)]"
          >
            <span>Open Full Pre-Close Radar</span>
            <ArrowRight className="h-4 w-4" />
          </button>
        )}
      </Card>

      {/* 5. Pending OCR Bills & Low Stock Alerts */}
      <div className="grid grid-cols-1 gap-3">
        <Card padding="sm" className="space-y-2">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 text-[13px] font-semibold text-[var(--text-primary)]">
              <ScanText className="h-4 w-4 text-[var(--accent-primary)]" />
              Pending Bill Approvals
            </div>
            <Badge variant={pendingOcrCount > 0 ? 'warning' : 'neutral'}>
              {pendingOcrCount} Waiting
            </Badge>
          </div>
          <div className="text-[12px] text-[var(--text-secondary)]">
            {pendingOcrCount > 0
              ? `${pendingOcrCount} scanned supplier bill(s) extracted and waiting for voucher posting.`
              : 'All scanned bills have been reviewed.'}
          </div>
          {onOpenAutomation && (
            <button
              type="button"
              onClick={onOpenAutomation}
              className="flex min-h-[44px] w-full items-center justify-between rounded-[var(--radius-md)] border border-[var(--border-subtle)] px-3 text-[12px] font-medium text-[var(--text-primary)]"
            >
              <span>Review Bill Queue</span>
              <ArrowRight className="h-4 w-4" />
            </button>
          )}
        </Card>

        <Card padding="sm" className="space-y-2">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 text-[13px] font-semibold text-[var(--text-primary)]">
              <Package className="h-4 w-4 text-[var(--status-warning-fg)]" />
              Low Stock Alerts
            </div>
            <Badge variant={lowStockItems.length > 0 ? 'danger' : 'success'}>
              {lowStockItems.length} Alerts
            </Badge>
          </div>

          {lowStockItems.length === 0 ? (
            <div className="text-[12px] text-[var(--text-secondary)]">
              All tracked inventory items are above reorder levels.
            </div>
          ) : (
            <div className="space-y-1.5">
              {lowStockItems.map((item) => (
                <div
                  key={item.item_id}
                  className="flex items-center justify-between gap-2 rounded-[var(--radius-sm)] border border-[var(--border-subtle)] px-2.5 py-2"
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-1.5 text-[12px] font-medium text-[var(--text-primary)]">
                      <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-[var(--status-warning-fg)]" />
                      <span className="truncate">{item.name}</span>
                    </div>
                    <div className="code-mono text-[10px] text-[var(--text-muted)]">
                      {item.sku} · Reorder at {item.reorder_level} {item.unit_symbol}
                    </div>
                  </div>
                  <div className="shrink-0 text-[12px] font-semibold tabular-nums text-[var(--status-danger-fg)]">
                    {item.total_qty} {item.unit_symbol}
                  </div>
                </div>
              ))}
            </div>
          )}

          {onOpenInventory && (
            <button
              type="button"
              onClick={onOpenInventory}
              className="flex min-h-[44px] w-full items-center justify-between rounded-[var(--radius-md)] border border-[var(--border-subtle)] px-3 text-[12px] font-medium text-[var(--text-primary)]"
            >
              <span>Inspect Stock Godowns</span>
              <ArrowRight className="h-4 w-4" />
            </button>
          )}
        </Card>
      </div>
    </div>
  )
}
