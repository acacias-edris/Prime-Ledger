import { useMemo, useRef, useState, type DragEvent } from 'react'
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Database,
  Download,
  FileSpreadsheet,
  FileUp,
  Save,
  Trash2,
  XCircle,
} from 'lucide-react'
import type { BulkImportRowPreviewDTO, ImportTarget } from '../../api/imports'
import { Badge, type BadgeVariant } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Card, CardHeader, CardTitle } from '../../components/ui/Card'
import { DataTable, type DataTableColumnDef } from '../../components/ui/DataTable'
import {
  useCommitImport,
  useDeleteImportPreset,
  useDryRunImport,
  useImportPresets,
  useSaveImportPreset,
} from '../../hooks/useImports'
import { cn } from '../../lib/cn'

export interface BulkImportPageProps {
  onNavigate: (navId: string) => void
  onNotify: (message: string) => void
}

const MAX_IMPORT_BYTES = 5 * 1024 * 1024

interface FieldSpec {
  key: string
  label: string
  required?: boolean
}

const TARGET_FIELDS: Record<ImportTarget, FieldSpec[]> = {
  LEDGERS: [
    { key: 'name', label: 'Ledger Name', required: true },
    { key: 'group_name', label: 'Account Group', required: true },
    { key: 'code', label: 'Ledger Code' },
    { key: 'opening_balance', label: 'Opening Balance' },
    { key: 'opening_dr_cr', label: 'Opening Side (DR/CR)' },
    { key: 'party_gstin', label: 'GSTIN' },
    { key: 'party_state_code', label: 'State Code' },
    { key: 'party_phone', label: 'WhatsApp / Phone' },
    { key: 'credit_days', label: 'Credit Days' },
    { key: 'is_msme_vendor', label: 'MSME Vendor (TRUE/FALSE)' },
    { key: 'msme_udyam_no', label: 'Udyam No.' },
    { key: 'msme_payment_terms_days', label: 'MSME Terms (1-45d)' },
  ],
  ITEMS: [
    { key: 'name', label: 'Item Name', required: true },
    { key: 'sku', label: 'SKU Code', required: true },
    { key: 'uqc_code', label: 'GST UQC Code', required: true },
    { key: 'item_type', label: 'Item Type (GOODS/SERVICE)' },
    { key: 'hsn_sac_code', label: 'HSN / SAC Code' },
    { key: 'gst_rate', label: 'GST Rate %' },
    { key: 'sale_price', label: 'Selling Price' },
    { key: 'purchase_price', label: 'Purchase Cost' },
    { key: 'reorder_level', label: 'Reorder Level' },
    { key: 'valuation_method', label: 'Valuation (FIFO/WEIGHTED_AVG)' },
  ],
  VOUCHERS: [
    { key: 'voucher_date', label: 'Voucher Date', required: true },
    { key: 'voucher_type', label: 'Voucher Type', required: true },
    { key: 'voucher_group', label: 'Voucher Group (Multi-line)' },
    { key: 'ledger_name', label: 'Ledger Name (Multi-line)' },
    { key: 'debit_amount', label: 'Debit Amt (Multi-line)' },
    { key: 'credit_amount', label: 'Credit Amt (Multi-line)' },
    { key: 'debit_ledger', label: 'Debit Ledger (2-Leg)' },
    { key: 'credit_ledger', label: 'Credit Ledger (2-Leg)' },
    { key: 'amount', label: 'Amount (2-Leg)' },
    { key: 'reference_no', label: 'Reference No.' },
    { key: 'narration', label: 'Narration' },
  ],
}

const SAMPLE_CSV: Record<ImportTarget, { filename: string; content: string }> = {
  LEDGERS: {
    filename: 'sample_ledgers_india.csv',
    content:
      'name,group_name,opening_balance,opening_dr_cr,party_gstin,party_phone,is_msme_vendor,msme_udyam_no,msme_payment_terms_days\n' +
      'Apex Fasteners Pvt Ltd,Sundry Creditors,0,CR,27AAACA1111A1ZY,9820012345,TRUE,UDYAM-MH-01-0000123,45\n' +
      'Metro Courier Services,Indirect Expenses,0,DR,,9811098765,FALSE,,\n',
  },
  ITEMS: {
    filename: 'sample_items_gst.csv',
    content:
      'name,sku,item_type,hsn_sac_code,uqc_code,gst_rate,sale_price,purchase_price,reorder_level,valuation_method\n' +
      'Brass Terminal Block 16A,BTB-16A,GOODS,8536,NOS,18,125.00,82.00,50,FIFO\n' +
      'Annual Calibration Service,SVC-CAL-01,SERVICE,9987,NA,18,4500.00,0,0,FIFO\n',
  },
  VOUCHERS: {
    filename: 'sample_vouchers_simple.csv',
    content:
      'voucher_date,voucher_type,debit_ledger,credit_ledger,amount,reference_no,narration\n' +
      '2026-11-25,PAYMENT,Office Expenses,Cash-in-Hand (Head Office),1450.00,PETTY-101,Stationery & courier charges\n' +
      '2026-11-26,PAYMENT,Cloud Hosting Fees,Cash-in-Hand (Head Office),2999.00,CLOUD-11,Monthly server bill\n',
  },
}

function downloadSample(target: ImportTarget): void {
  const sample = SAMPLE_CSV[target]
  const blob = new Blob([sample.content], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = sample.filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

function rowStatusMeta(status: BulkImportRowPreviewDTO['status']): {
  label: string
  variant: BadgeVariant
  Icon: typeof CheckCircle2
} {
  switch (status) {
    case 'VALID':
      return { label: 'Valid', variant: 'success', Icon: CheckCircle2 }
    case 'WARNING':
      return { label: 'Auto-Master', variant: 'warning', Icon: AlertTriangle }
    case 'ERROR':
      return { label: 'Error', variant: 'danger', Icon: XCircle }
  }
}

export function BulkImportPage({ onNavigate, onNotify }: BulkImportPageProps) {
  const fileInputRef = useRef<HTMLInputElement>(null)
  const [target, setTarget] = useState<ImportTarget>('VOUCHERS')
  const [file, setFile] = useState<File | null>(null)
  const [dragActive, setDragActive] = useState(false)
  const [columnMap, setColumnMap] = useState<Record<string, string>>({})
  const [autoCreateMasters, setAutoCreateMasters] = useState(false)
  const [statusFilter, setStatusFilter] = useState<'ALL' | 'ERROR' | 'WARNING' | 'VALID'>('ALL')
  const [presetName, setPresetName] = useState('')
  const [errorBanner, setErrorBanner] = useState<string | null>(null)
  const [commitResult, setCommitResult] = useState<{
    created_count: number
    auto_created_ledgers_count: number
    auto_created_items_count: number
    audit_log_id: number
  } | null>(null)

  const presetsQuery = useImportPresets(target)
  const savePresetMutation = useSaveImportPreset()
  const deletePresetMutation = useDeleteImportPreset()
  const dryRunMutation = useDryRunImport()
  const commitMutation = useCommitImport()

  const dryRun = dryRunMutation.data

  const runValidation = async (
    nextFile: File,
    nextTarget: ImportTarget,
    nextMap: Record<string, string>,
    nextAuto: boolean,
  ) => {
    setErrorBanner(null)
    setCommitResult(null)
    if (nextFile.size > MAX_IMPORT_BYTES) {
      setErrorBanner('File exceeds maximum 5 MB import size limit (HTTP 413 protection).')
      return
    }
    try {
      const res = await dryRunMutation.mutateAsync({
        file: nextFile,
        importTarget: nextTarget,
        columnMap: nextMap,
        autoCreateMasters: nextAuto,
      })
      if (Object.keys(nextMap).length === 0) {
        setColumnMap(res.suggested_column_map)
      }
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : 'Unable to parse import file.')
    }
  }

  const handleSelectFile = (nextFile: File) => {
    setFile(nextFile)
    const freshMap: Record<string, string> = {}
    setColumnMap(freshMap)
    void runValidation(nextFile, target, freshMap, autoCreateMasters)
  }

  const handleTargetSwitch = (nextTarget: ImportTarget) => {
    setTarget(nextTarget)
    setColumnMap({})
    setErrorBanner(null)
    setCommitResult(null)
    if (file) {
      void runValidation(file, nextTarget, {}, autoCreateMasters)
    }
  }

  const handleDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault()
    setDragActive(false)
    const dropped = e.dataTransfer.files?.[0]
    if (dropped) handleSelectFile(dropped)
  }

  const handleCommit = async () => {
    if (!file) return
    setErrorBanner(null)
    try {
      const res = await commitMutation.mutateAsync({
        file,
        importTarget: target,
        columnMap,
        autoCreateMasters,
      })
      setCommitResult(res)
      onNotify(
        `Committed ${res.created_count} ${target.toLowerCase()} atomically (Audit #${res.audit_log_id}).`,
      )
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : 'Atomic commit failed.')
    }
  }

  const handleSavePreset = async () => {
    const clean = presetName.trim()
    if (clean.length < 2) {
      setErrorBanner('Enter a preset name (at least 2 characters).')
      return
    }
    setErrorBanner(null)
    try {
      await savePresetMutation.mutateAsync({
        name: clean,
        import_target: target,
        column_map: columnMap,
      })
      setPresetName('')
      onNotify(`Saved column mapping preset "${clean}".`)
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : 'Could not save preset.')
    }
  }

  const filteredRows = useMemo(() => {
    const all = dryRun?.rows ?? []
    if (statusFilter === 'ALL') return all
    return all.filter((r) => r.status === statusFilter)
  }, [dryRun, statusFilter])

  const columns = useMemo<DataTableColumnDef<BulkImportRowPreviewDTO>[]>(
    () => [
      {
        id: 'row_number',
        header: 'Row #',
        accessorKey: 'row_number',
        meta: { minWidth: '72px', mono: true },
        cell: ({ row }) => (
          <span className="code-mono text-[12px] text-muted-text">
            {row.original.row_number}
          </span>
        ),
      },
      {
        id: 'status',
        header: 'Status',
        accessorKey: 'status',
        meta: { minWidth: '124px' },
        cell: ({ row }) => {
          const meta = rowStatusMeta(row.original.status)
          const Icon = meta.Icon
          return (
            <Badge variant={meta.variant} icon={<Icon className="h-3 w-3" strokeWidth={2} />}>
              {meta.label}
            </Badge>
          )
        },
      },
      {
        id: 'parsed_summary',
        header: 'Parsed Fields',
        accessorFn: (r) => Object.values(r.parsed_data).join(' '),
        meta: { minWidth: '280px' },
        cell: ({ row }) => {
          const entries = Object.entries(row.original.parsed_data).filter(
            ([, v]) => v !== null && v !== '',
          )
          return (
            <div className="flex flex-wrap gap-x-3 gap-y-1 text-[12px]">
              {entries.slice(0, 6).map(([k, v]) => (
                <span key={k}>
                  <span className="text-muted-text">{k}: </span>
                  <span className="font-medium text-primary-text">{String(v)}</span>
                </span>
              ))}
            </div>
          )
        },
      },
      {
        id: 'diagnostics',
        header: 'Validation Notes',
        meta: { minWidth: '260px' },
        cell: ({ row }) => {
          const r = row.original
          if (r.errors.length === 0 && r.warnings.length === 0) {
            return <span className="text-[12px] text-muted-text">Ready to commit</span>
          }
          return (
            <div className="space-y-0.5 text-[12px]">
              {r.errors.map((e, idx) => (
                <div key={`err-${idx}`} className="font-medium text-danger">
                  <span className="code-mono">[{e.field}]</span> {e.message}
                </div>
              ))}
              {r.warnings.map((w, idx) => (
                <div key={`warn-${idx}`} className="text-warning">
                  {w}
                </div>
              ))}
            </div>
          )
        },
      },
    ],
    [],
  )

  const targetDestinationNav =
    target === 'LEDGERS' ? 'coa' : target === 'ITEMS' ? 'inventory' : 'daybook'

  return (
    <div className="space-y-4 md:space-y-6">
      {/* Header + Segmented Target Selector */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <Database className="h-5 w-5 text-accent" strokeWidth={1.75} />
            <h1 className="type-h1 text-primary-text">No-Macro Bulk Import Studio</h1>
          </div>
          <p className="mt-0.5 text-[13px] text-secondary-text">
            Import `.csv` or `.xlsx` ledgers, GST inventory masters, or balanced vouchers with zero
            VBA macros and full dry-run verification.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex rounded-md border border-border-input bg-muted p-1">
            {(
              [
                { id: 'LEDGERS', label: 'Ledgers' },
                { id: 'ITEMS', label: 'Items' },
                { id: 'VOUCHERS', label: 'Vouchers' },
              ] as const
            ).map((opt) => (
              <button
                key={opt.id}
                type="button"
                onClick={() => handleTargetSwitch(opt.id)}
                className={cn(
                  'rounded-sm px-3 py-1 text-[12.5px] font-medium transition-colors cursor-pointer',
                  target === opt.id
                    ? 'bg-surface text-accent shadow-xs'
                    : 'text-secondary-text hover:text-primary-text',
                )}
              >
                {opt.label}
              </button>
            ))}
          </div>

          <Button
            variant="secondary"
            size="sm"
            leftIcon={<Download className="h-3.5 w-3.5" strokeWidth={1.75} />}
            onClick={() => downloadSample(target)}
          >
            Sample {target.toLowerCase()} CSV
          </Button>
        </div>
      </div>

      {errorBanner ? (
        <div
          role="alert"
          className="flex items-start gap-2 rounded-md border border-[var(--status-danger-border)] bg-danger-bg px-3.5 py-2.5 text-[12.5px] font-medium text-danger"
        >
          <XCircle className="mt-0.5 h-4 w-4 shrink-0" strokeWidth={2} />
          <span>{errorBanner}</span>
        </div>
      ) : null}

      {commitResult ? (
        <div
          role="status"
          className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-[var(--status-success-border)] bg-success-bg px-4 py-3 text-[13px] text-success"
        >
          <div className="flex items-center gap-2 font-semibold">
            <CheckCircle2 className="h-4 w-4 shrink-0" strokeWidth={2} />
            <span>
              Atomically committed {commitResult.created_count} {target.toLowerCase()}
              {commitResult.auto_created_ledgers_count > 0
                ? ` (+${commitResult.auto_created_ledgers_count} auto-created ledgers)`
                : ''}
              {commitResult.auto_created_items_count > 0
                ? ` (+${commitResult.auto_created_items_count} auto-created units)`
                : ''}{' '}
              · MCA Audit #{commitResult.audit_log_id}
            </span>
          </div>
          <Button
            size="sm"
            variant="secondary"
            onClick={() => onNavigate(targetDestinationNav)}
          >
            <span>Open {target === 'LEDGERS' ? 'Chart of Accounts' : target === 'ITEMS' ? 'Inventory' : 'Day Book'}</span>
            <ArrowRight className="h-3.5 w-3.5" strokeWidth={1.75} />
          </Button>
        </div>
      ) : null}

      {/* Step 1: Dropzone */}
      <Card padding="sm">
        <div
          onDragOver={(e) => {
            e.preventDefault()
            setDragActive(true)
          }}
          onDragLeave={() => setDragActive(false)}
          onDrop={handleDrop}
          className={cn(
            'flex flex-wrap items-center justify-between gap-4 rounded-md border-2 border-dashed px-5 py-4 transition-colors',
            dragActive
              ? 'border-accent bg-row-selected'
              : 'border-border-input bg-muted',
          )}
        >
          <div className="flex items-center gap-3">
            <FileSpreadsheet className="h-6 w-6 text-accent" strokeWidth={1.75} />
            <div>
              <div className="text-[13.5px] font-semibold text-primary-text">
                {file ? `${file.name} (${(file.size / 1024).toFixed(1)} KB)` : 'Drop .csv or .xlsx workbook here'}
              </div>
              <div className="text-[12px] text-muted-text">
                Up to 5 MB · Legacy macro `.xls`/`.xlsm` blocked for security · Exact Decimal validation
              </div>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <input
              ref={fileInputRef}
              type="file"
              accept=".csv,.xlsx"
              className="hidden"
              onChange={(e) => {
                const picked = e.target.files?.[0]
                if (picked) handleSelectFile(picked)
                e.target.value = ''
              }}
            />
            <Button
              variant="primary"
              size="sm"
              loading={dryRunMutation.isPending}
              leftIcon={<FileUp className="h-4 w-4" strokeWidth={1.75} />}
              onClick={() => fileInputRef.current?.click()}
            >
              {file ? 'Choose Another File' : 'Select CSV / XLSX'}
            </Button>
          </div>
        </div>
      </Card>

      {/* Step 2: Interactive Column Mapper + Presets */}
      {dryRun ? (
        <Card padding="md">
          <CardHeader className="px-0 pt-0">
            <div>
              <CardTitle>Column Mapping &amp; Saved Presets</CardTitle>
              <p className="mt-0.5 text-[12px] text-secondary-text">
                Map file columns to LedgerPrime fields. Auto-matched using column aliases.
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <label className="inline-flex cursor-pointer items-center gap-2 rounded-sm border border-border-input bg-surface px-2.5 py-1.5 text-[12px] font-medium text-primary-text">
                <input
                  type="checkbox"
                  checked={autoCreateMasters}
                  onChange={(e) => {
                    const checked = e.target.checked
                    setAutoCreateMasters(checked)
                    if (file) void runValidation(file, target, columnMap, checked)
                  }}
                  className="h-3.5 w-3.5 rounded accent-accent"
                />
                <span>Auto-Create Missing Masters</span>
              </label>

              <Button
                variant="secondary"
                size="sm"
                loading={dryRunMutation.isPending}
                onClick={() => file && void runValidation(file, target, columnMap, autoCreateMasters)}
              >
                Re-Validate Preview
              </Button>
            </div>
          </CardHeader>

          {/* Preset Bar */}
          <div className="mt-3 flex flex-wrap items-center gap-2 border-b border-border-subtle pb-3">
            <span className="text-[12px] font-medium text-secondary-text">Saved Presets:</span>
            {(presetsQuery.data ?? []).map((p) => (
              <div
                key={p.id}
                className="inline-flex items-center gap-1 rounded-sm border border-border-subtle bg-muted px-2 py-1 text-[12px]"
              >
                <button
                  type="button"
                  onClick={() => {
                    setColumnMap(p.column_map)
                    if (file) void runValidation(file, target, p.column_map, autoCreateMasters)
                  }}
                  className="font-medium text-accent hover:underline cursor-pointer"
                >
                  {p.name}
                </button>
                <button
                  type="button"
                  aria-label={`Delete preset ${p.name}`}
                  onClick={() => void deletePresetMutation.mutateAsync(p.id)}
                  className="ml-1 text-muted-text hover:text-danger cursor-pointer"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            ))}

            <div className="ml-auto flex items-center gap-1.5">
              <input
                type="text"
                placeholder="Save preset name..."
                value={presetName}
                onChange={(e) => setPresetName(e.target.value)}
                className="h-8 rounded-sm border border-border-input bg-surface px-2.5 text-[12px] text-primary-text"
              />
              <Button
                size="sm"
                variant="secondary"
                loading={savePresetMutation.isPending}
                leftIcon={<Save className="h-3.5 w-3.5" />}
                onClick={() => void handleSavePreset()}
              >
                Save Preset
              </Button>
            </div>
          </div>

          {/* Field Mapping Grid */}
          <div className="mt-3 grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
            {TARGET_FIELDS[target].map((f) => (
              <label key={f.key} className="space-y-1 text-[12px]">
                <span className="flex items-center gap-1 font-medium text-primary-text">
                  <span>{f.label}</span>
                  {f.required ? <span className="text-danger">*</span> : null}
                </span>
                <select
                  value={columnMap[f.key] ?? ''}
                  onChange={(e) => {
                    const next = { ...columnMap }
                    if (e.target.value) next[f.key] = e.target.value
                    else delete next[f.key]
                    setColumnMap(next)
                  }}
                  className="h-8 w-full rounded-sm border border-border-input bg-surface px-2 text-[12px] text-primary-text"
                >
                  <option value="">-- Unmapped --</option>
                  {dryRun.headers.map((h) => (
                    <option key={h} value={h}>
                      {h}
                    </option>
                  ))}
                </select>
              </label>
            ))}
          </div>
        </Card>
      ) : null}

      {/* Step 3 & 4: Missing Masters Banner + Dry-Run Table + Atomic Commit Bar */}
      {dryRun ? (
        <div className="space-y-3">
          {(dryRun.missing_ledgers.length > 0 || dryRun.missing_items.length > 0) ? (
            <div className="rounded-md border border-[var(--status-warning-border)] bg-warning-bg px-4 py-3 text-[12.5px] text-warning">
              <div className="font-semibold">
                Detected {dryRun.missing_ledgers.length} missing ledger(s) and{' '}
                {dryRun.missing_items.length} missing unit(s):
              </div>
              <div className="mt-1 flex flex-wrap gap-2">
                {dryRun.missing_ledgers.map((ml) => (
                  <span
                    key={ml.name}
                    className="rounded-sm border border-[var(--status-warning-border)] bg-surface px-2 py-0.5 text-[11.5px] text-primary-text"
                  >
                    {ml.name} ({ml.suggested_group})
                  </span>
                ))}
                {dryRun.missing_items.map((mi) => (
                  <span
                    key={mi.name}
                    className="rounded-sm border border-[var(--status-warning-border)] bg-surface px-2 py-0.5 text-[11.5px] text-primary-text"
                  >
                    {mi.name}
                  </span>
                ))}
              </div>
            </div>
          ) : null}

          <Card padding="none">
            <CardHeader>
              <div className="flex flex-wrap items-center gap-1.5">
                {(
                  [
                    { id: 'ALL', label: `All (${dryRun.total_rows})` },
                    { id: 'ERROR', label: `Errors (${dryRun.error_count})` },
                    { id: 'WARNING', label: `Auto-Masters (${dryRun.warning_count})` },
                    { id: 'VALID', label: `Valid (${dryRun.valid_count})` },
                  ] as const
                ).map((tab) => (
                  <button
                    key={tab.id}
                    type="button"
                    onClick={() => setStatusFilter(tab.id)}
                    className={cn(
                      'rounded-sm px-2.5 py-1 text-[12px] font-medium transition-colors cursor-pointer',
                      statusFilter === tab.id
                        ? 'bg-accent text-accent-foreground'
                        : 'bg-muted text-secondary-text hover:text-primary-text',
                    )}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>

              <Button
                variant="primary"
                disabled={!dryRun.can_commit}
                loading={commitMutation.isPending}
                onClick={() => void handleCommit()}
              >
                Commit {dryRun.total_rows} Rows Atomically
              </Button>
            </CardHeader>

            <DataTable<BulkImportRowPreviewDTO>
              data={filteredRows}
              columns={columns}
              density="compact"
              getRowId={(r) => String(r.row_number)}
              emptyTitle="No rows match this filter"
              emptyDescription="Switch filter pill above or upload a different file."
              ariaLabel="Bulk Import Dry Run Validation Preview"
            />
          </Card>
        </div>
      ) : null}
    </div>
  )
}
