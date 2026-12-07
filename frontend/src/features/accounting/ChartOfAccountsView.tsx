import { useMemo, useState } from 'react'
import { FileSpreadsheet, Plus, Search } from 'lucide-react'
import { cn } from '../../lib/cn'
import { toScaledInt } from '../../lib/decimal'
import { formatCurrency } from '../../lib/format'
import type { AccountNature, LedgerDTO } from '../../lib/api'
import { useAccountGroups, useLedgers } from '../../hooks/useAccounting'
import { useAuditPackExport } from '../../hooks/useReporting'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Card, CardHeader } from '../../components/ui/Card'
import {
  DataTable,
  type DataTableColumnDef,
  type LedgerColumnMeta,
} from '../../components/ui/DataTable'
import { CreateLedgerDrawer } from './CreateLedgerDrawer'

const NATURE_TABS: Array<{ id: 'ALL' | AccountNature; label: string }> = [
  { id: 'ALL', label: 'All' },
  { id: 'ASSET', label: 'Assets' },
  { id: 'LIABILITY', label: 'Liabilities' },
  { id: 'EQUITY', label: 'Equity' },
  { id: 'INCOME', label: 'Income' },
  { id: 'EXPENSE', label: 'Expenses' },
]

export interface ChartOfAccountsViewProps {
  onOpenLedgerStatement: (ledgerId: number) => void
  onNotify: (message: string) => void
}

export function ChartOfAccountsView({
  onOpenLedgerStatement,
  onNotify,
}: ChartOfAccountsViewProps) {
  const [natureFilter, setNatureFilter] = useState<'ALL' | AccountNature>('ALL')
  const [groupFilter, setGroupFilter] = useState<string>('')
  const [searchText, setSearchText] = useState('')
  const [drawerOpen, setDrawerOpen] = useState(false)

  const groupsQuery = useAccountGroups()
  const ledgersQuery = useLedgers({
    nature: natureFilter === 'ALL' ? undefined : natureFilter,
    group_id: groupFilter ? Number(groupFilter) : undefined,
    search: searchText.trim() || undefined,
  })
  const auditPackMutation = useAuditPackExport()

  const handleExportAuditPack = async () => {
    try {
      const filename = await auditPackMutation.mutateAsync({
        group_id: groupFilter ? Number(groupFilter) : undefined,
        include_narration: true,
        include_zero_ledgers: false,
      })
      onNotify(`Exported ${filename}`)
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Unable to export Audit Pack workbook.')
    }
  }

  const groups = useMemo(() => groupsQuery.data ?? [], [groupsQuery.data])
  const ledgers = useMemo(() => ledgersQuery.data ?? [], [ledgersQuery.data])

  const openNewLedgerDrawer = () => {
    setDrawerOpen(true)
  }

  const columns = useMemo<DataTableColumnDef<LedgerDTO>[]>(
    () => [
      {
        accessorKey: 'code',
        header: 'Code',
        meta: { align: 'left', mono: true, minWidth: '96px' } satisfies LedgerColumnMeta,
        cell: ({ row }) => (
          <span className="code-mono text-[13px] font-medium text-muted-text">
            {row.original.code}
          </span>
        ),
      },
      {
        accessorKey: 'name',
        header: 'Ledger Name',
        meta: { align: 'left', minWidth: '220px' } satisfies LedgerColumnMeta,
        cell: ({ row }) => (
          <div className="min-w-0 max-w-[240px]">
            <p
              title={row.original.name}
              className="block max-w-[240px] truncate overflow-hidden text-[14px] font-medium text-accent"
            >
              {row.original.name}
            </p>
            {row.original.party_gstin ? (
              <p className="mt-0.5 code-mono text-[11.5px] text-muted-text whitespace-nowrap">
                GSTIN: {row.original.party_gstin}
              </p>
            ) : null}
          </div>
        ),
      },
      {
        accessorKey: 'group_name',
        header: 'Account Group',
        meta: { align: 'left', minWidth: '180px' } satisfies LedgerColumnMeta,
        cell: ({ row }) => (
          <span className="text-[13px] text-primary-text">{row.original.group_name}</span>
        ),
      },
      {
        accessorKey: 'group_nature',
        header: 'Nature',
        meta: { align: 'left', minWidth: '112px' } satisfies LedgerColumnMeta,
        cell: ({ row }) => (
          <Badge variant="neutral" icon={false}>
            {row.original.group_nature}
          </Badge>
        ),
      },
      {
        accessorKey: 'opening_balance',
        header: 'Opening (₹)',
        meta: { align: 'right', mono: true, minWidth: '148px' } satisfies LedgerColumnMeta,
        cell: ({ row }) => {
          const isZero = toScaledInt(row.original.opening_balance) === 0n
          return isZero ? (
            <span className="code-mono text-disabled-text">—</span>
          ) : (
            <span className="code-mono text-[13.5px] text-primary-text">
              {formatCurrency(row.original.opening_balance, { showSymbol: false })}
              <span className="ml-1 text-[11px] text-muted-text">
                {row.original.opening_dr_cr === 'DR' ? 'Dr' : 'Cr'}
              </span>
            </span>
          )
        },
      },
      {
        accessorKey: 'closing_balance',
        header: 'Closing (₹)',
        meta: {
          align: 'right',
          mono: true,
          width: '156px',
          dividerLeft: true,
        } satisfies LedgerColumnMeta,
        cell: ({ row }) => {
          const isZero = toScaledInt(row.original.closing_balance) === 0n
          return isZero ? (
            <span className="code-mono text-disabled-text">0.00</span>
          ) : (
            <span className="code-mono text-[14px] font-semibold text-primary-text">
              {formatCurrency(row.original.closing_balance, { showSymbol: false })}
              <span className="ml-1 text-[11px] font-medium text-muted-text">
                {row.original.closing_dr_cr === 'DR' ? 'Dr' : 'Cr'}
              </span>
            </span>
          )
        },
      },
    ],
    [],
  )

  return (
    <div className="space-y-4 md:space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <p className="type-xs uppercase text-muted-text">
            {groups.length} Tally Account Groups · {ledgers.length} Active Ledgers
          </p>
          <h1 className="mt-1 type-h1">Chart of Accounts</h1>
        </div>

        <Button
          variant="primary"
          leftIcon={<Plus className="h-4 w-4" strokeWidth={2} />}
          onClick={openNewLedgerDrawer}
        >
          New Ledger
        </Button>
      </div>

      <Card padding="none">
        <CardHeader>
          <div className="flex flex-wrap items-center gap-2">
            <div className="inline-flex items-center gap-1 rounded-md border border-border-input bg-muted p-[3px]">
              {NATURE_TABS.map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  aria-pressed={natureFilter === tab.id}
                  onClick={() => setNatureFilter(tab.id)}
                  className={cn(
                    'h-8 rounded-sm px-2.5 text-[12px] transition-colors duration-[var(--dur-fast)] cursor-pointer',
                    natureFilter === tab.id
                      ? 'bg-surface font-semibold text-primary-text shadow-sm'
                      : 'font-medium text-muted-text hover:text-primary-text',
                  )}
                >
                  {tab.label}
                </button>
              ))}
            </div>

            <select
              aria-label="Filter by account group"
              value={groupFilter}
              onChange={(e) => setGroupFilter(e.target.value)}
              className="h-9 rounded-sm border border-border-input bg-surface px-2.5 text-[13px] text-primary-text"
            >
              <option value="">All 28 Account Groups</option>
              {groups.map((grp) => (
                <option key={grp.id} value={grp.id}>
                  {grp.name} ({grp.ledger_count})
                </option>
              ))}
            </select>

            <Button
              variant="secondary"
              size="sm"
              loading={auditPackMutation.isPending}
              leftIcon={<FileSpreadsheet className="h-4 w-4" strokeWidth={1.75} />}
              onClick={() => void handleExportAuditPack()}
            >
              Export Audit Pack (.xlsx)
            </Button>
          </div>

          <div className="relative w-full sm:w-64">
            <Search
              className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-text"
              strokeWidth={1.75}
            />
            <input
              type="text"
              value={searchText}
              onChange={(e) => setSearchText(e.target.value)}
              placeholder="Search code, ledger, group..."
              aria-label="Search ledgers"
              className="h-9 w-full rounded-sm border border-border-input bg-surface pl-9 pr-3 text-[13px] text-primary-text placeholder:text-disabled-text"
            />
          </div>
        </CardHeader>

        <DataTable
          ariaLabel="Chart of Accounts Ledgers"
          data={ledgers}
          columns={columns}
          loading={ledgersQuery.isLoading}
          error={ledgersQuery.isError ? ledgersQuery.error.message : null}
          onRetry={() => ledgersQuery.refetch()}
          getRowId={(r) => String(r.id)}
          onRowActivate={(r) => onOpenLedgerStatement(r.id)}
          emptyTitle="No matching ledgers"
          emptyDescription="Adjust your group/nature filter or add a new ledger account."
          emptyAction={
            <Button variant="primary" onClick={openNewLedgerDrawer}>
              New Ledger
            </Button>
          }
        />
      </Card>

      <CreateLedgerDrawer
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        preset="ALL"
        onCreated={() => {}}
        onNotify={onNotify}
      />
    </div>
  )
}
