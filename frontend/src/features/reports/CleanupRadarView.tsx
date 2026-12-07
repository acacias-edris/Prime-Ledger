import { useState } from 'react'
import {
  AlertOctagon,
  AlertTriangle,
  Building2,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Copy,
  ExternalLink,
  MessageCircle,
  RefreshCw,
  ShieldAlert,
} from 'lucide-react'
import type { HealthCheckItemDTO, HealthDrilldownRecordDTO } from '../../api/reporting'
import { Badge, type BadgeVariant } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Card } from '../../components/ui/Card'
import { useCompanyContext } from '../../hooks/useAccounting'
import { useCleanupRadar } from '../../hooks/useReporting'
import { buildWhatsAppChaserUrl } from '../../lib/chaser'
import { formatCurrency, formatDisplayDate } from '../../lib/format'

export interface CleanupRadarViewProps {
  onOpenVoucherXRay?: (voucherId: number) => void
  onOpenLedgerStatement?: (ledgerId: number) => void
  onOpenBanking?: () => void
  onNotify?: (message: string) => void
}

function severityMeta(item: HealthCheckItemDTO): {
  label: string
  variant: BadgeVariant
  borderColor: string
} {
  if (item.status === 'PASS') {
    return {
      label: 'Pass',
      variant: 'success',
      borderColor: 'border-l-[var(--status-success-fg)]',
    }
  }
  if (item.severity === 'CRITICAL') {
    return {
      label: 'Critical',
      variant: 'danger',
      borderColor: 'border-l-[var(--status-danger-fg)]',
    }
  }
  if (item.severity === 'WARNING') {
    return {
      label: 'Warning',
      variant: 'warning',
      borderColor: 'border-l-[var(--status-warning-fg)]',
    }
  }
  return {
    label: 'Notice',
    variant: 'accent',
    borderColor: 'border-l-[var(--accent-primary)]',
  }
}

export function CleanupRadarView({
  onOpenVoucherXRay,
  onOpenLedgerStatement,
  onOpenBanking,
  onNotify,
}: CleanupRadarViewProps) {
  const { data: company } = useCompanyContext()
  const [asOfDate, setAsOfDate] = useState<string>('')
  const [expandedCodes, setExpandedCodes] = useState<Record<string, boolean>>({})

  const radarQuery = useCleanupRadar(
    asOfDate ? { as_of_date: asOfDate } : undefined,
  )

  const toggleExpand = (code: string, defaultOpen: boolean) => {
    setExpandedCodes((prev) => ({
      ...prev,
      [code]: !(prev[code] ?? defaultOpen),
    }))
  }

  const handleCopyRecordMessage = async (
    check: HealthCheckItemDTO,
    rec: HealthDrilldownRecordDTO,
  ) => {
    const compName = company?.name ?? 'Our Accounts Team'
    const text =
      check.code === 'MSME_43BH_45_DAY_CLIFF'
        ? `MSME Sec 43B(h) Priority Notice from ${compName}: ${rec.title} (${rec.subtitle}) has unpaid exposure ${formatCurrency(rec.amount)}. Kindly confirm NEFT/RTGS settlement status before the 45-day deadline.`
        : `Account Review from ${compName}: ${rec.title} — ${rec.subtitle} (Amount: ${formatCurrency(rec.amount)}).`
    try {
      await navigator.clipboard.writeText(text)
      onNotify?.('Reminder message copied to clipboard.')
    } catch {
      onNotify?.('Could not copy message to clipboard.')
    }
  }

  const data = radarQuery.data
  const checksSorted = data
    ? [...data.checks].sort((a, b) => {
        const rank = (x: HealthCheckItemDTO) =>
          x.status === 'PASS' ? 3 : x.severity === 'CRITICAL' ? 0 : x.severity === 'WARNING' ? 1 : 2
        return rank(a) - rank(b)
      })
    : []

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-[20px] font-semibold tracking-tight text-[var(--text-primary)]">
            Pre-Close Cleanup Radar
          </h1>
          <p className="mt-0.5 text-[13px] text-[var(--text-secondary)]">
            7 automated month-end & year-end hygiene checks across cash, suspense, duplicate bills, 3x outliers, Rule 37 (180d), MSME Sec 43B(h), and BRS.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <label className="flex items-center gap-2 rounded-[var(--radius-sm)] border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-[12px] text-[var(--text-secondary)]">
            <span>As of</span>
            <input
              type="date"
              value={asOfDate}
              onChange={(e) => setAsOfDate(e.target.value)}
              className="bg-transparent text-[12px] text-[var(--text-primary)] outline-none"
            />
          </label>
          <Button
            size="sm"
            variant="secondary"
            leftIcon={<RefreshCw className="h-3.5 w-3.5" />}
            loading={radarQuery.isFetching}
            onClick={() => void radarQuery.refetch()}
          >
            Re-Scan Books
          </Button>
        </div>
      </div>

      {data && (
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <Card padding="sm">
            <div className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
              Clean Passed
            </div>
            <div className="mt-1 flex items-center gap-2 text-[22px] font-semibold tabular-nums text-[var(--status-success-fg)]">
              <CheckCircle2 className="h-5 w-5" />
              <span>
                {data.summary.passed_checks} / {data.summary.total_checks}
              </span>
            </div>
            <div className="mt-1 text-[11px] text-[var(--text-secondary)]">
              FY window {formatDisplayDate(data.from_date)} – {formatDisplayDate(data.to_date)}
            </div>
          </Card>

          <Card padding="sm">
            <div className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
              Critical Flags
            </div>
            <div className="mt-1 flex items-center gap-2 text-[22px] font-semibold tabular-nums text-[var(--status-danger-fg)]">
              <AlertOctagon className="h-5 w-5" />
              <span>{data.summary.critical_count}</span>
            </div>
            <div className="mt-1 text-[11px] text-[var(--text-secondary)]">
              Requires fix before return / close
            </div>
          </Card>

          <Card padding="sm">
            <div className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
              Warnings
            </div>
            <div className="mt-1 flex items-center gap-2 text-[22px] font-semibold tabular-nums text-[var(--status-warning-fg)]">
              <AlertTriangle className="h-5 w-5" />
              <span>{data.summary.warning_count}</span>
            </div>
            <div className="mt-1 text-[11px] text-[var(--text-secondary)]">
              Review before GST / tax lock
            </div>
          </Card>

          <Card padding="sm">
            <div className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
              Total Flagged Exposure
            </div>
            <div className="mt-1 flex items-center gap-2 text-[22px] font-semibold tabular-nums text-[var(--text-primary)]">
              <ShieldAlert className="h-5 w-5 text-[var(--accent-primary)]" />
              <span>
                {formatCurrency(
                  data.checks
                    .reduce((acc, c) => acc + Number(c.impact_amount || 0), 0)
                    .toFixed(2),
                )}
              </span>
            </div>
            <div className="mt-1 text-[11px] text-[var(--text-secondary)]">
              As of {formatDisplayDate(data.as_of_date)}
            </div>
          </Card>
        </div>
      )}

      {radarQuery.isLoading ? (
        <Card padding="md">
          <div className="py-8 text-center text-[13px] text-[var(--text-secondary)]">
            Running 7 accounting diagnostics across General Ledger, GSTR-2B, MSME, and BRS...
          </div>
        </Card>
      ) : radarQuery.isError ? (
        <Card padding="md">
          <div className="text-[13px] text-[var(--status-danger-fg)]">
            {radarQuery.error instanceof Error
              ? radarQuery.error.message
              : 'Failed to load Pre-Close Cleanup Radar.'}
          </div>
        </Card>
      ) : (
        <div className="space-y-3">
          {checksSorted.map((check) => {
            const meta = severityMeta(check)
            const defaultOpen = check.status === 'FLAGGED' && check.drilldown_records.length > 0
            const isOpen = expandedCodes[check.code] ?? defaultOpen

            return (
              <Card
                key={check.code}
                padding="none"
                className={`overflow-hidden border-l-4 ${meta.borderColor}`}
              >
                <button
                  type="button"
                  onClick={() => toggleExpand(check.code, defaultOpen)}
                  className="flex w-full items-center justify-between gap-3 px-4 py-3 text-left transition hover:bg-[var(--bg-surface-hover)]"
                >
                  <div className="flex min-w-0 items-start gap-2.5">
                    {isOpen ? (
                      <ChevronDown className="mt-0.5 h-4 w-4 shrink-0 text-[var(--text-muted)]" />
                    ) : (
                      <ChevronRight className="mt-0.5 h-4 w-4 shrink-0 text-[var(--text-muted)]" />
                    )}
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-[14px] font-semibold text-[var(--text-primary)]">
                          {check.title}
                        </span>
                        <Badge variant={meta.variant}>
                          {meta.label}
                        </Badge>
                        {check.count > 0 && (
                          <span className="rounded-full bg-[var(--bg-surface-muted)] px-2 py-0.5 text-[11px] font-medium tabular-nums text-[var(--text-secondary)]">
                            {check.count} {check.count === 1 ? 'item' : 'items'}
                          </span>
                        )}
                      </div>
                      <p className="mt-0.5 text-[12px] text-[var(--text-secondary)]">
                        {check.description}
                      </p>
                    </div>
                  </div>

                  <div className="shrink-0 text-right">
                    <div className="text-[11px] uppercase tracking-wider text-[var(--text-muted)]">
                      Exposure
                    </div>
                    <div className="text-[14px] font-semibold tabular-nums text-[var(--text-primary)]">
                      {formatCurrency(check.impact_amount)}
                    </div>
                  </div>
                </button>

                {isOpen && check.drilldown_records.length > 0 && (
                  <div className="border-t border-[var(--border-subtle)] bg-[var(--bg-canvas)]/50">
                    <div className="divide-y divide-[var(--border-subtle)]">
                      {check.drilldown_records.map((rec) => (
                        <div
                          key={`${check.code}-${rec.entity_type}-${rec.entity_id}-${rec.reference_no ?? ''}`}
                          className="flex flex-col gap-2 px-4 py-2.5 sm:flex-row sm:items-center sm:justify-between"
                        >
                          <div className="min-w-0 space-y-0.5">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="text-[13px] font-medium text-[var(--text-primary)]">
                                {rec.title}
                              </span>
                              {rec.msme_udyam_no && (
                                <Badge variant="warning">
                                  <Building2 className="h-3 w-3" />
                                  {rec.msme_udyam_no}
                                </Badge>
                              )}
                              {typeof rec.days_aged === 'number' && (
                                <Badge
                                  variant={
                                    typeof rec.limit_days === 'number' &&
                                    rec.days_aged > rec.limit_days
                                      ? 'danger'
                                      : 'warning'
                                  }
                                >
                                  {rec.days_aged}d aged
                                  {typeof rec.limit_days === 'number'
                                    ? ` / ${rec.limit_days}d cap`
                                    : ''}
                                </Badge>
                              )}
                            </div>
                            <div className="text-[12px] text-[var(--text-secondary)]">
                              {rec.subtitle}
                              {rec.record_date ? ` · ${formatDisplayDate(rec.record_date)}` : ''}
                              {rec.reference_no ? ` · Ref ${rec.reference_no}` : ''}
                            </div>
                          </div>

                          <div className="flex shrink-0 flex-wrap items-center gap-2">
                            <span className="mr-1 text-[13px] font-semibold tabular-nums text-[var(--text-primary)]">
                              {formatCurrency(rec.amount)}
                            </span>

                            {rec.voucher_id && onOpenVoucherXRay && (
                              <Button
                                size="sm"
                                variant="secondary"
                                leftIcon={<ExternalLink className="h-3 w-3" />}
                                onClick={() => onOpenVoucherXRay(rec.voucher_id!)}
                              >
                                Voucher X-Ray
                              </Button>
                            )}

                            {!rec.voucher_id && rec.ledger_id && onOpenLedgerStatement && (
                              <Button
                                size="sm"
                                variant="secondary"
                                leftIcon={<ExternalLink className="h-3 w-3" />}
                                onClick={() => onOpenLedgerStatement(rec.ledger_id!)}
                              >
                                Ledger Statement
                              </Button>
                            )}

                            {rec.entity_type === 'BANK_LINE' && onOpenBanking && (
                              <Button
                                size="sm"
                                variant="secondary"
                                leftIcon={<ExternalLink className="h-3 w-3" />}
                                onClick={onOpenBanking}
                              >
                                Open BRS
                              </Button>
                            )}

                            {(check.code === 'RULE_37_180_DAY_CLIFF' ||
                              check.code === 'MSME_43BH_45_DAY_CLIFF') && (
                              <>
                                <a
                                  href={buildWhatsAppChaserUrl(
                                    rec.party_phone,
                                    `${company?.name ?? 'Accounts'}: Reminder on ${rec.title} (${rec.subtitle}) — ${formatCurrency(rec.amount)}.`,
                                  )}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="inline-flex h-8 items-center gap-1 rounded-[var(--radius-sm)] border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2.5 text-[12px] font-medium text-[var(--text-primary)] hover:bg-[var(--bg-surface-hover)]"
                                >
                                  <MessageCircle className="h-3.5 w-3.5 text-[var(--status-success-fg)]" />
                                  WhatsApp
                                </a>
                                <Button
                                  size="sm"
                                  variant="ghost"
                                  leftIcon={<Copy className="h-3.5 w-3.5" />}
                                  onClick={() => void handleCopyRecordMessage(check, rec)}
                                >
                                  Copy
                                </Button>
                              </>
                            )}
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </Card>
            )
          })}
        </div>
      )}
    </div>
  )
}
