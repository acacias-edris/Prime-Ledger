import { useMemo, useState } from 'react'
import {
  AlertTriangle,
  ArrowRight,
  Building2,
  CheckCircle2,
  Clock,
  ShieldAlert,
  XCircle,
} from 'lucide-react'
import { Badge, type BadgeVariant } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Card } from '../../components/ui/Card'
import { DataTable, type DataTableColumnDef } from '../../components/ui/DataTable'
import {
  useCaComplianceBoard,
  type CaCompanyComplianceRowDTO,
  type CaCompliancePillarDTO,
} from '../../hooks/useIndiaTax'
import { formatDisplayDate } from '../../lib/format'

export interface CaComplianceBoardTabProps {
  defaultPeriod: string
  onSwitchCompanyAndOpenYtd: (companyId: number, companyName: string) => void
}

function pillarMeta(status: CaCompliancePillarDTO['status']): {
  label: string
  variant: BadgeVariant
  icon: typeof CheckCircle2
} {
  switch (status) {
    case 'FILED':
      return { label: 'Filed', variant: 'success', icon: CheckCircle2 }
    case 'IN_PROGRESS':
      return { label: 'In Progress', variant: 'warning', icon: Clock }
    case 'PENDING':
      return { label: 'Pending', variant: 'warning', icon: Clock }
    case 'OVERDUE':
      return { label: 'Overdue', variant: 'danger', icon: XCircle }
  }
}

function renderPillarCell(pillar: CaCompliancePillarDTO) {
  const meta = pillarMeta(pillar.status)
  const Icon = meta.icon
  return (
    <div className="space-y-0.5">
      <Badge variant={meta.variant} icon={<Icon className="h-3 w-3" strokeWidth={2} />}>
        {meta.label}
      </Badge>
      <div className="text-[11px] text-secondary-text">
        {pillar.filing_date
          ? `Filed ${formatDisplayDate(pillar.filing_date)}`
          : `Due ${formatDisplayDate(pillar.due_date)}`}
      </div>
      {pillar.arn_or_ref ? (
        <div className="code-mono text-[10px] text-muted-text">{pillar.arn_or_ref}</div>
      ) : pillar.note ? (
        <div className="text-[10px] text-muted-text">{pillar.note}</div>
      ) : null}
    </div>
  )
}

export function CaComplianceBoardTab({
  defaultPeriod,
  onSwitchCompanyAndOpenYtd,
}: CaComplianceBoardTabProps) {
  const [periodInput, setPeriodInput] = useState(defaultPeriod)
  const [activePeriod, setActivePeriod] = useState<string | undefined>(undefined)

  const boardQuery = useCaComplianceBoard(activePeriod)
  const data = boardQuery.data
  const companies = useMemo(() => data?.companies ?? [], [data])

  const columns = useMemo<DataTableColumnDef<CaCompanyComplianceRowDTO>[]>(
    () => [
      {
        id: 'company_name',
        header: 'Client Entity / GSTIN',
        accessorKey: 'company_name',
        meta: { minWidth: '220px' },
        cell: (ctx) => {
          const row = ctx.row.original
          return (
            <div>
              <div className="font-semibold text-primary-text">{row.company_name}</div>
              <div className="code-mono text-[11px] text-secondary-text">
                {row.gstin ?? `State ${row.state_code} · Unregistered`}
              </div>
            </div>
          )
        },
      },
      {
        id: 'gstr1',
        header: 'GSTR-1 (11th)',
        accessorFn: (r) => r.gstr1.status,
        meta: { minWidth: '150px' },
        cell: (ctx) => renderPillarCell(ctx.row.original.gstr1),
      },
      {
        id: 'ims',
        header: '2B / IMS Recon',
        accessorFn: (r) => r.ims.status,
        meta: { minWidth: '150px' },
        cell: (ctx) => renderPillarCell(ctx.row.original.ims),
      },
      {
        id: 'gstr3b',
        header: 'GSTR-3B (20th)',
        accessorFn: (r) => r.gstr3b.status,
        meta: { minWidth: '150px' },
        cell: (ctx) => renderPillarCell(ctx.row.original.gstr3b),
      },
      {
        id: 'tds_281',
        header: 'TDS 281 (7th)',
        accessorFn: (r) => r.tds_281.status,
        meta: { minWidth: '150px' },
        cell: (ctx) => renderPillarCell(ctx.row.original.tds_281),
      },
      {
        id: 'time_bar_alerts',
        header: '3-Yr Time-Bar Watch',
        accessorFn: (r) => r.time_bar_alerts.length,
        meta: { minWidth: '170px' },
        cell: (ctx) => {
          const alerts = ctx.row.original.time_bar_alerts
          if (alerts.length === 0) {
            return (
              <Badge variant="success" icon={<CheckCircle2 className="h-3 w-3" />}>
                Clear
              </Badge>
            )
          }
          const top = alerts[0]
          return (
            <div className="space-y-0.5">
              <Badge
                variant={top.severity === 'TIME_BARRED' ? 'danger' : 'warning'}
                icon={<ShieldAlert className="h-3 w-3" strokeWidth={2} />}
              >
                {alerts.length} {top.severity === 'TIME_BARRED' ? 'Time-Barred' : 'Near 3-Yr Bar'}
              </Badge>
              <div className="code-mono text-[10px] text-secondary-text">
                {top.return_type} {top.period_mmyyyy} ({top.days_remaining}d)
              </div>
            </div>
          )
        },
      },
      {
        id: 'actions',
        header: 'Workspace',
        meta: { minWidth: '152px', align: 'right' },
        cell: (ctx) => {
          const row = ctx.row.original
          return (
            <Button
              variant="secondary"
              size="sm"
              onClick={(e) => {
                e.stopPropagation()
                onSwitchCompanyAndOpenYtd(row.company_id, row.company_name)
              }}
            >
              <span>Switch &amp; Open</span>
              <ArrowRight className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
            </Button>
          )
        },
      },
    ],
    [onSwitchCompanyAndOpenYtd],
  )

  return (
    <div className="space-y-4">
      {/* Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <label className="flex items-center gap-1.5 text-[12px] font-medium text-secondary-text">
            <span>Return Period (MMYYYY)</span>
            <input
              type="text"
              maxLength={6}
              value={periodInput}
              onChange={(e) => {
                const next = e.target.value
                setPeriodInput(next)
                if (/^\d{6}$/.test(next)) setActivePeriod(next)
              }}
              className="code-mono h-8 w-24 rounded-sm border border-border-input bg-surface px-2.5 text-[12px] text-primary-text"
            />
          </label>
          {data ? (
            <Badge variant="neutral">
              Board Date {formatDisplayDate(data.as_of_date)} · Period {data.period_mmyyyy}
            </Badge>
          ) : null}
        </div>
      </div>

      {/* Summary KPI Strip */}
      {data ? (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <Card padding="sm">
            <div className="text-[11px] font-medium uppercase tracking-wide text-muted-text">
              Client Entities Tracked
            </div>
            <div className="mt-1 flex items-center justify-between">
              <span className="code-mono num-tabular text-[18px] font-semibold text-primary-text">
                {data.summary_counts.total_companies}
              </span>
              <Building2 className="h-4 w-4 text-accent" strokeWidth={1.75} />
            </div>
          </Card>

          <Card padding="sm">
            <div className="text-[11px] font-medium uppercase tracking-wide text-muted-text">
              Fully Filed Clients
            </div>
            <div className="mt-1 flex items-center justify-between">
              <span className="code-mono num-tabular text-[18px] font-semibold text-primary-text">
                {data.summary_counts.fully_filed}
              </span>
              <Badge variant="success" icon={<CheckCircle2 className="h-3 w-3" />}>
                Compliant
              </Badge>
            </div>
          </Card>

          <Card padding="sm">
            <div className="text-[11px] font-medium uppercase tracking-wide text-muted-text">
              Overdue Returns
            </div>
            <div className="mt-1 flex items-center justify-between">
              <span className="code-mono num-tabular text-[18px] font-semibold text-primary-text">
                {data.summary_counts.overdue_returns}
              </span>
              <Badge
                variant={data.summary_counts.overdue_returns > 0 ? 'danger' : 'success'}
                icon={
                  data.summary_counts.overdue_returns > 0 ? (
                    <XCircle className="h-3 w-3" />
                  ) : (
                    <CheckCircle2 className="h-3 w-3" />
                  )
                }
              >
                {data.summary_counts.overdue_returns > 0 ? 'Action Needed' : 'Zero Overdue'}
              </Badge>
            </div>
          </Card>

          <Card padding="sm">
            <div className="text-[11px] font-medium uppercase tracking-wide text-muted-text">
              3-Year Time-Bar Warnings
            </div>
            <div className="mt-1 flex items-center justify-between">
              <span className="code-mono num-tabular text-[18px] font-semibold text-primary-text">
                {data.summary_counts.time_bar_warnings}
              </span>
              <Badge
                variant={data.summary_counts.time_bar_warnings > 0 ? 'warning' : 'success'}
                icon={<AlertTriangle className="h-3 w-3" />}
              >
                {data.summary_counts.time_bar_warnings > 0 ? 'Watch Window' : 'All Clear'}
              </Badge>
            </div>
          </Card>
        </div>
      ) : null}

      {/* Multi-Company Matrix */}
      <DataTable<CaCompanyComplianceRowDTO>
        data={companies}
        columns={columns}
        density="compact"
        loading={boardQuery.isLoading}
        error={boardQuery.error instanceof Error ? boardQuery.error.message : null}
        onRetry={() => void boardQuery.refetch()}
        getRowId={(r) => String(r.company_id)}
        ariaLabel="CA Multi-Client GST & TDS Compliance Board"
      />
    </div>
  )
}
