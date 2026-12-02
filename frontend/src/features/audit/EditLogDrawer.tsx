import { useState } from 'react'
import {
  AlertCircle,
  ArrowRight,
  CheckCircle2,
  Clock,
  FileCode2,
  History,
  Lock,
  RefreshCw,
  ShieldCheck,
  XCircle,
} from 'lucide-react'
import { cn } from '../../lib/cn'
import type { AuditActionType, AuditEntityType, AuditLogEntryDTO } from '../../lib/api'
import { useEntityEditLog } from '../../hooks/useAudit'
import { Badge, type BadgeVariant } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Drawer } from '../../components/ui/Drawer'
import { Kbd } from '../../components/ui/Kbd'

export interface EditLogDrawerProps {
  open: boolean
  entityType: AuditEntityType | null
  entityId: number | null
  entityRef?: string | null
  onClose: () => void
}

function formatAuditTimestamps(utcIso: string): { istLabel: string; utcLabel: string } {
  const dt = new Date(utcIso)
  if (Number.isNaN(dt.getTime())) {
    return { istLabel: utcIso, utcLabel: utcIso }
  }
  const istLabel = new Intl.DateTimeFormat('en-IN', {
    timeZone: 'Asia/Kolkata',
    day: '2-digit',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  }).format(dt)
  const utcLabel = dt.toISOString().replace('T', ' ').slice(0, 19) + ' UTC'
  return { istLabel: `${istLabel} IST`, utcLabel }
}

function getActionMeta(action: AuditActionType): { variant: BadgeVariant; label: string } {
  switch (action) {
    case 'CREATE':
      return { variant: 'success', label: 'CREATE' }
    case 'UPDATE':
      return { variant: 'warning', label: 'UPDATE' }
    case 'CANCEL':
      return { variant: 'danger', label: 'CANCEL' }
    case 'RECLASSIFY':
      return { variant: 'warning', label: 'RECLASSIFY' }
    case 'LOCK':
      return { variant: 'neutral', label: 'LOCK' }
  }
}

function formatDiffValue(val: unknown): string {
  if (val === null || val === undefined || val === '') return '—'
  if (typeof val === 'boolean') return val ? 'Yes' : 'No'
  return String(val)
}

function isNumericLike(val: unknown): boolean {
  if (typeof val !== 'string' && typeof val !== 'number') return false
  return /^-?\d+(?:\.\d+)?$/.test(String(val).trim())
}

function VersionCard({ entry }: { entry: AuditLogEntryDTO }) {
  const [showJson, setShowJson] = useState(false)
  const { istLabel, utcLabel } = formatAuditTimestamps(entry.logged_at_utc)
  const actionMeta = getActionMeta(entry.action_type)

  return (
    <div className="rounded-md border border-border-subtle bg-surface p-4 space-y-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant="accent" icon={<History className="h-3.5 w-3.5" strokeWidth={1.75} />}>
            v{entry.version_seq}
          </Badge>
          <Badge
            variant={actionMeta.variant}
            icon={
              entry.action_type === 'CREATE' ? (
                <CheckCircle2 className="h-3.5 w-3.5" strokeWidth={1.75} />
              ) : entry.action_type === 'CANCEL' ? (
                <XCircle className="h-3.5 w-3.5" strokeWidth={1.75} />
              ) : entry.action_type === 'LOCK' ? (
                <Lock className="h-3.5 w-3.5" strokeWidth={1.75} />
              ) : (
                <Clock className="h-3.5 w-3.5" strokeWidth={1.75} />
              )
            }
          >
            {actionMeta.label}
          </Badge>
          <span className="text-[13px] font-medium text-primary-text">{entry.actor_name}</span>
        </div>

        <div className="text-right">
          <p className="code-mono text-[12px] font-medium text-primary-text">{istLabel}</p>
          <p className="code-mono text-[11px] text-muted-text">{utcLabel}</p>
        </div>
      </div>

      {entry.edit_reason ? (
        <div className="rounded-sm border border-[var(--status-warning-border)] bg-warning-bg px-3 py-2 text-[12.5px] text-primary-text">
          <span className="font-semibold text-warning">Edit Reason: </span>
          <span>{entry.edit_reason}</span>
        </div>
      ) : null}

      {entry.field_diffs.length > 0 ? (
        <div className="table-scroll rounded-sm border border-border-subtle">
          <table className="w-full border-collapse text-left text-[12.5px]">
            <thead className="bg-table-header">
              <tr className="h-8 border-b border-border-row text-[11px] font-semibold uppercase tracking-[0.04em] text-muted-text">
                <th className="px-3 py-1.5">Field</th>
                <th className="px-3 py-1.5">Previous</th>
                <th className="w-7 px-1 py-1.5 text-center" aria-hidden="true" />
                <th className="px-3 py-1.5">Updated</th>
              </tr>
            </thead>
            <tbody>
              {entry.field_diffs.map((diff, idx) => {
                const oldStr = formatDiffValue(diff.old)
                const newStr = formatDiffValue(diff.new)
                const monoOld = isNumericLike(diff.old) || diff.field.includes('date')
                const monoNew = isNumericLike(diff.new) || diff.field.includes('date')
                return (
                  <tr
                    key={`${entry.id}-${diff.field}-${idx}`}
                    className="border-b border-border-row last:border-b-0"
                  >
                    <td className="px-3 py-2 font-medium text-primary-text">{diff.label}</td>
                    <td className="px-3 py-2">
                      <span
                        className={cn(
                          'inline-block rounded-sm bg-danger-bg px-2 py-0.5 text-danger line-through',
                          monoOld && 'code-mono',
                        )}
                      >
                        {oldStr}
                      </span>
                    </td>
                    <td className="px-1 py-2 text-center text-muted-text">
                      <ArrowRight className="inline h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
                    </td>
                    <td className="px-3 py-2">
                      <span
                        className={cn(
                          'inline-block rounded-sm bg-success-bg px-2 py-0.5 font-medium text-success',
                          monoNew && 'code-mono',
                        )}
                      >
                        {newStr}
                      </span>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="rounded-sm border border-border-subtle bg-canvas px-3 py-2.5 text-[12.5px] text-muted-text">
          Initial version recorded in tamper-evident MCA Rule 3(1) log.
          {typeof entry.after_snapshot.grand_total === 'string' ||
          typeof entry.after_snapshot.total_debit === 'string' ? (
            <span className="ml-2 code-mono font-semibold text-primary-text">
              Total: ₹
              {String(
                entry.after_snapshot.grand_total ?? entry.after_snapshot.total_debit ?? '0.0000',
              )}
            </span>
          ) : null}
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border-row pt-2 text-[11px] text-muted-text">
        <span className="inline-flex items-center gap-1 code-mono">
          <ShieldCheck className="h-3.5 w-3.5 text-success" strokeWidth={1.75} aria-hidden="true" />
          SHA-256: {entry.record_hash.slice(0, 16)}…
        </span>
        <button
          type="button"
          onClick={() => setShowJson((prev) => !prev)}
          className="inline-flex items-center gap-1 font-medium text-accent hover:underline cursor-pointer"
        >
          <FileCode2 className="h-3.5 w-3.5" strokeWidth={1.75} />
          <span>{showJson ? 'Hide Snapshot JSON' : 'Inspect Canonical Snapshot'}</span>
        </button>
      </div>

      {showJson ? (
        <pre className="max-h-56 overflow-auto rounded-sm border border-border-subtle bg-canvas p-3 code-mono text-[11px] text-primary-text">
          {JSON.stringify(entry.after_snapshot, null, 2)}
        </pre>
      ) : null}
    </div>
  )
}

export function EditLogDrawer({
  open,
  entityType,
  entityId,
  entityRef,
  onClose,
}: EditLogDrawerProps) {
  const logQuery = useEntityEditLog(entityType, entityId, open)
  const entries = logQuery.data ?? []
  const latestVer = entries[0]?.version_seq ?? 1
  const editCount = Math.max(0, entries.filter((e) => e.action_type === 'UPDATE').length)

  return (
    <Drawer
      open={open}
      onClose={onClose}
      title={`MCA Edit Log · ${entityRef ?? `${entityType ?? ''} #${entityId ?? ''}`}`}
      subtitle={`MCA Companies (Accounts) Amendment Rules, 2021 · Tamper-Evident Audit Trail · v${latestVer} (${editCount} ${editCount === 1 ? 'Edit' : 'Edits'})`}
      widthClassName="w-full sm:max-w-[740px]"
      headerExtra={
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Badge variant="accent" icon={false}>
              v{latestVer} · {editCount} {editCount === 1 ? 'Edit' : 'Edits'}
            </Badge>
            {entityType ? (
              <Badge variant="neutral" icon={false}>
                {entityType}
              </Badge>
            ) : null}
          </div>
          <span className="inline-flex items-center gap-1.5 text-[12px] text-muted-text">
            <span>Shortcut</span>
            <Kbd>Alt+Q</Kbd>
          </span>
        </div>
      }
      footer={
        <div className="flex items-center justify-between gap-3">
          <span className="text-[12px] text-muted-text">
            Strictly append-only · SHA-256 hash-chained
          </span>
          <Button variant="secondary" onClick={onClose}>
            Close
          </Button>
        </div>
      }
    >
      {logQuery.isLoading ? (
        <div className="space-y-3">
          {Array.from({ length: 3 }).map((_, idx) => (
            <div key={idx} className="h-32 rounded-md border border-border-subtle bg-muted animate-pulse" />
          ))}
        </div>
      ) : logQuery.isError ? (
        <div
          role="alert"
          className="flex items-center justify-between gap-3 rounded-md border border-[var(--status-danger-border)] bg-danger-bg px-4 py-3 text-[13px] text-danger"
        >
          <span className="flex items-center gap-2 font-medium">
            <AlertCircle className="h-4 w-4 shrink-0" strokeWidth={1.75} />
            {logQuery.error.message}
          </span>
          <Button
            variant="secondary"
            size="sm"
            onClick={() => logQuery.refetch()}
            leftIcon={<RefreshCw className="h-3.5 w-3.5" strokeWidth={1.75} />}
          >
            Retry
          </Button>
        </div>
      ) : entries.length === 0 ? (
        <div className="rounded-md border border-border-subtle bg-canvas px-4 py-8 text-center">
          <History className="mx-auto h-6 w-6 text-muted-text" strokeWidth={1.75} />
          <p className="mt-2 text-[14px] font-semibold text-primary-text">
            No audit log entries recorded yet
          </p>
          <p className="mt-1 text-[12.5px] text-muted-text">
            Any edit or cancellation to this pre-existing record will capture its full before/after snapshot starting at v2.
          </p>
        </div>
      ) : (
        <div className="space-y-4">
          {entries.map((entry) => (
            <VersionCard key={entry.id} entry={entry} />
          ))}
        </div>
      )}
    </Drawer>
  )
}
