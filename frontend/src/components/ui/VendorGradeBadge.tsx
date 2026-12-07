import { AlertTriangle, CheckCircle2, ShieldAlert } from 'lucide-react'
import type { VendorGradeType } from '../../hooks/useIndiaTax'
import { cn } from '../../lib/cn'
import { formatCurrency } from '../../lib/format'

export interface VendorGradeBadgeProps {
  grade: VendorGradeType
  matchRate?: string
  gstAtRisk?: string
  compact?: boolean
  className?: string
}

export function VendorGradeBadge({
  grade,
  matchRate,
  gstAtRisk,
  compact = false,
  className,
}: VendorGradeBadgeProps) {
  const meta = (() => {
    switch (grade) {
      case 'A':
        return {
          label: 'Grade A',
          cls: 'border-[var(--status-success-border)] bg-success-bg text-success',
          Icon: CheckCircle2,
        }
      case 'B':
        return {
          label: 'Grade B',
          cls: 'border-accent/40 bg-row-selected text-accent',
          Icon: CheckCircle2,
        }
      case 'C':
        return {
          label: 'Grade C',
          cls: 'border-[var(--status-warning-border)] bg-warning-bg text-warning',
          Icon: AlertTriangle,
        }
      case 'HOLD_RISK':
        return {
          label: 'Hold Risk',
          cls: 'border-[var(--status-danger-border)] bg-danger-bg text-danger',
          Icon: ShieldAlert,
        }
    }
  })()

  const Icon = meta.Icon
  const rateText =
    matchRate !== undefined ? `${Math.round(Number(matchRate))}% 2B` : null
  const riskNote =
    gstAtRisk && Number(gstAtRisk) > 0
      ? ` · Risk: ${formatCurrency(gstAtRisk)}`
      : ''

  return (
    <span
      title={`${meta.label}${rateText ? ` (${rateText})` : ''}${riskNote}`}
      className={cn(
        'inline-flex items-center gap-1 rounded-sm border px-1.5 py-0.5 text-[11px] font-semibold leading-none whitespace-nowrap',
        meta.cls,
        className,
      )}
    >
      <Icon className="h-3 w-3 shrink-0" strokeWidth={2} aria-hidden="true" />
      <span>{meta.label}</span>
      {!compact && rateText ? (
        <span className="code-mono opacity-85">({rateText})</span>
      ) : null}
    </span>
  )
}
