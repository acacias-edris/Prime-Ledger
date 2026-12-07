import { useState } from 'react'
import { AlertTriangle, CheckCircle2, Download, FileSpreadsheet, Printer } from 'lucide-react'
import {
  type ColumnarRegisterType,
  type ExportDetailMode,
  type ExportFormatType,
  type ExportPresetType,
  type ExportReportType,
  type ReportExportRequestDTO,
} from '../../api/reporting'
import { useExportReport } from '../../hooks/useReporting'
import { cn } from '../../lib/cn'
import { Button } from '../ui/Button'
import { Drawer } from '../ui/Drawer'
import { Kbd } from '../ui/Kbd'

const STORAGE_KEY = 'lp_export_prefs_v1'

type UiFormatChoice = ExportFormatType | 'PRINT'

interface StoredExportPrefs {
  format: UiFormatChoice
  preset: ExportPresetType
  condensed_vs_detailed: ExportDetailMode
  show_narration: boolean
  show_voucher_no: boolean
  show_running_balance: boolean
  show_opening_balance: boolean
  show_party_gstin: boolean
  show_party_pan: boolean
  show_qty: boolean
  show_gstr2b_status: boolean
  include_zero_balances: boolean
}

const DEFAULT_PREFS: StoredExportPrefs = {
  format: 'XLSX',
  preset: 'CA_AUDIT_DETAILED',
  condensed_vs_detailed: 'DETAILED',
  show_narration: true,
  show_voucher_no: true,
  show_running_balance: true,
  show_opening_balance: true,
  show_party_gstin: true,
  show_party_pan: false,
  show_qty: false,
  show_gstr2b_status: false,
  include_zero_balances: false,
}

const PRESETS: Array<{
  id: Exclude<ExportPresetType, 'CUSTOM'>
  label: string
  hint: string
  apply: Partial<StoredExportPrefs>
}> = [
  {
    id: 'GST_COLUMNAR',
    label: 'Tally / CompuGST Columnar',
    hint: 'Party GSTIN + Qty + 2B Match + Tax split',
    apply: {
      preset: 'GST_COLUMNAR',
      condensed_vs_detailed: 'DETAILED',
      show_narration: false,
      show_voucher_no: true,
      show_running_balance: true,
      show_opening_balance: true,
      show_party_gstin: true,
      show_party_pan: true,
      show_qty: true,
      show_gstr2b_status: true,
      include_zero_balances: false,
    },
  },
  {
    id: 'CA_AUDIT_DETAILED',
    label: 'CA Statutory Audit (Detailed)',
    hint: 'Narration + Voucher # + GSTIN + Running Balance',
    apply: {
      preset: 'CA_AUDIT_DETAILED',
      condensed_vs_detailed: 'DETAILED',
      show_narration: true,
      show_voucher_no: true,
      show_running_balance: true,
      show_opening_balance: true,
      show_party_gstin: true,
      show_party_pan: true,
      show_qty: false,
      show_gstr2b_status: false,
      include_zero_balances: true,
    },
  },
  {
    id: 'PARTY_CONFIRMATION',
    label: 'Party Confirmation Statement',
    hint: 'Clean condensed ledger with Opening & Running Balance',
    apply: {
      preset: 'PARTY_CONFIRMATION',
      condensed_vs_detailed: 'CONDENSED',
      show_narration: false,
      show_voucher_no: true,
      show_running_balance: true,
      show_opening_balance: true,
      show_party_gstin: true,
      show_party_pan: false,
      show_qty: false,
      show_gstr2b_status: false,
      include_zero_balances: false,
    },
  },
]

function loadStoredPrefs(defaultPreset?: ExportPresetType): StoredExportPrefs {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY)
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<StoredExportPrefs>
      return { ...DEFAULT_PREFS, ...parsed }
    }
  } catch {
    // Ignore storage read failures
  }
  if (defaultPreset && defaultPreset !== 'CUSTOM') {
    const found = PRESETS.find((p) => p.id === defaultPreset)
    if (found) return { ...DEFAULT_PREFS, ...found.apply }
  }
  return DEFAULT_PREFS
}

export interface ExportConfigDrawerProps {
  open: boolean
  onClose: () => void
  reportType: ExportReportType
  reportTitle: string
  defaultPreset?: ExportPresetType
  context?: {
    from_date?: string | null
    to_date?: string | null
    fiscal_year_id?: number | null
    register_type?: ColumnarRegisterType | null
    ledger_id?: number | null
    voucher_type?: string | null
    status?: string | null
    search?: string | null
  }
  onSuccess?: (filename: string) => void
}

export function ExportConfigDrawer({
  open,
  onClose,
  reportType,
  reportTitle,
  defaultPreset,
  context,
  onSuccess,
}: ExportConfigDrawerProps) {
  const [prefs, setPrefs] = useState<StoredExportPrefs>(() => loadStoredPrefs(defaultPreset))
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const exportMutation = useExportReport()

  const handleClose = () => {
    setErrorMessage(null)
    onClose()
  }

  const persistPrefs = (next: StoredExportPrefs) => {
    setPrefs(next)
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(next))
    } catch {
      // Ignore storage quota errors
    }
  }

  const applyPreset = (presetId: Exclude<ExportPresetType, 'CUSTOM'>) => {
    const match = PRESETS.find((p) => p.id === presetId)
    if (!match) return
    persistPrefs({ ...prefs, ...match.apply, preset: presetId })
  }

  const toggleFlag = (
    key: keyof Pick<
      StoredExportPrefs,
      | 'show_narration'
      | 'show_voucher_no'
      | 'show_running_balance'
      | 'show_opening_balance'
      | 'show_party_gstin'
      | 'show_party_pan'
      | 'show_qty'
      | 'show_gstr2b_status'
      | 'include_zero_balances'
    >,
  ) => {
    persistPrefs({
      ...prefs,
      preset: 'CUSTOM',
      [key]: !prefs[key],
    })
  }

  const handleExport = async () => {
    setErrorMessage(null)
    if (prefs.format === 'PRINT') {
      onClose()
      window.setTimeout(() => window.print(), 120)
      return
    }
    const payload: ReportExportRequestDTO = {
      report_type: reportType,
      format: prefs.format,
      preset: prefs.preset,
      from_date: context?.from_date ?? null,
      to_date: context?.to_date ?? null,
      fiscal_year_id: context?.fiscal_year_id ?? null,
      register_type: context?.register_type ?? null,
      ledger_id: context?.ledger_id ?? null,
      voucher_type: context?.voucher_type ?? null,
      status: context?.status ?? null,
      search: context?.search ?? null,
      condensed_vs_detailed: prefs.condensed_vs_detailed,
      show_narration: prefs.show_narration,
      show_voucher_no: prefs.show_voucher_no,
      show_running_balance: prefs.show_running_balance,
      show_opening_balance: prefs.show_opening_balance,
      show_party_gstin: prefs.show_party_gstin,
      show_party_pan: prefs.show_party_pan,
      show_qty: prefs.show_qty,
      show_gstr2b_status: prefs.show_gstr2b_status,
      include_zero_balances: prefs.include_zero_balances,
    }

    try {
      const filename = await exportMutation.mutateAsync(payload)
      onSuccess?.(`Exported ${filename}`)
      onClose()
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : 'Unable to export report.')
    }
  }

  const toggleOptions: Array<{
    key: Parameters<typeof toggleFlag>[0]
    label: string
    hint: string
  }> = [
    { key: 'show_narration', label: 'Show Narration', hint: 'Voucher / ledger memo lines' },
    { key: 'show_voucher_no', label: 'Show Voucher Number', hint: 'Exact FY sequence reference' },
    { key: 'show_opening_balance', label: 'Show Opening Balance', hint: 'Opening Dr/Cr row' },
    { key: 'show_running_balance', label: 'Show Running Balance', hint: 'Progressive ledger balance' },
    { key: 'show_party_gstin', label: 'Include Party GSTIN', hint: '15-char GSTIN & state column' },
    { key: 'show_party_pan', label: 'Include Party PAN', hint: '10-char PAN for TDS/26Q audit' },
    { key: 'show_qty', label: 'Show HSN / Quantity Summary', hint: 'Stock unit totals per line' },
    { key: 'show_gstr2b_status', label: 'Show GSTR-2B Match Status', hint: 'IMS / 2B reconciliation tag' },
    { key: 'include_zero_balances', label: 'Include Zero-Balance Ledgers', hint: 'Full statutory schedule' },
  ]

  return (
    <Drawer
      open={open}
      onClose={handleClose}
      title="Export Report (Ctrl+E)"
      subtitle={reportTitle}
      headerExtra={<Kbd>Ctrl+E</Kbd>}
      widthClassName="max-w-lg"
      footer={
        <div className="flex w-full items-center justify-between gap-3">
          <span className="text-[11px] text-muted-text">
            {prefs.format === 'XLSX'
              ? 'Native Excel workbook with formula totals'
              : prefs.format === 'CSV'
                ? 'UTF-8 CSV with CSV-injection guard'
                : 'Uses A4 statutory print stylesheet'}
          </span>
          <div className="flex items-center gap-2">
            <Button variant="ghost" onClick={handleClose}>
              Cancel
            </Button>
            <Button
              variant="primary"
              loading={exportMutation.isPending}
              leftIcon={
                prefs.format === 'PRINT' ? (
                  <Printer className="h-4 w-4" strokeWidth={1.75} />
                ) : (
                  <Download className="h-4 w-4" strokeWidth={1.75} />
                )
              }
              onClick={() => void handleExport()}
            >
              {prefs.format === 'PRINT' ? 'Print A4' : `Download ${prefs.format}`}
            </Button>
          </div>
        </div>
      }
    >
      <div className="space-y-5">
        {errorMessage ? (
          <div
            role="alert"
            className="flex items-start gap-2 rounded-md border border-danger-border bg-danger-bg px-3 py-2 text-[12px] text-danger"
          >
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" strokeWidth={2} />
            <span>{errorMessage}</span>
          </div>
        ) : null}

        {/* Active Scope Summary */}
        <div className="rounded-md border border-border-subtle bg-muted px-3 py-2.5 text-[12px]">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="font-medium text-primary-text">Report Target: {reportTitle}</span>
            <span className="code-mono text-[11px] text-muted-text">
              {context?.from_date && context?.to_date
                ? `${context.from_date} to ${context.to_date}`
                : context?.fiscal_year_id
                  ? `FY #${context.fiscal_year_id}`
                  : 'Active Period'}
            </span>
          </div>
          {context?.register_type ? (
            <p className="mt-1 text-[11px] text-secondary-text">
              Register mode: <span className="code-mono font-medium">{context.register_type}</span>
            </p>
          ) : null}
        </div>

        {/* Format Segmented Control */}
        <div>
          <label className="mb-1.5 block text-[12px] font-medium text-primary-text">
            Output Format
          </label>
          <div className="grid grid-cols-3 gap-1.5 rounded-md border border-border-subtle bg-muted p-1">
            {(
              [
                { id: 'XLSX', label: 'Excel (.xlsx)', icon: FileSpreadsheet },
                { id: 'CSV', label: 'CSV (.csv)', icon: Download },
                { id: 'PRINT', label: 'Print / PDF', icon: Printer },
              ] as const
            ).map((opt) => {
              const Icon = opt.icon
              const active = prefs.format === opt.id
              return (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => persistPrefs({ ...prefs, format: opt.id })}
                  className={cn(
                    'flex h-8 items-center justify-center gap-1.5 rounded-sm text-[12px] font-medium transition-colors',
                    active
                      ? 'bg-surface text-accent shadow-xs ring-1 ring-border-subtle'
                      : 'text-secondary-text hover:text-primary-text',
                  )}
                >
                  <Icon className="h-3.5 w-3.5" strokeWidth={1.75} />
                  {opt.label}
                </button>
              )
            })}
          </div>
        </div>

        {/* One-Click Presets */}
        <div>
          <div className="mb-1.5 flex items-center justify-between">
            <label className="text-[12px] font-medium text-primary-text">
              Configuration Preset
            </label>
            {prefs.preset === 'CUSTOM' ? (
              <span className="text-[11px] font-medium text-accent">Custom Selection</span>
            ) : null}
          </div>
          <div className="space-y-1.5">
            {PRESETS.map((preset) => {
              const selected = prefs.preset === preset.id
              return (
                <button
                  key={preset.id}
                  type="button"
                  onClick={() => applyPreset(preset.id)}
                  className={cn(
                    'flex w-full items-center justify-between rounded-md border px-3 py-2 text-left transition-colors',
                    selected
                      ? 'border-accent bg-row-selected'
                      : 'border-border-subtle bg-surface hover:bg-muted',
                  )}
                >
                  <div>
                    <div className="text-[12px] font-medium text-primary-text">{preset.label}</div>
                    <div className="text-[11px] text-muted-text">{preset.hint}</div>
                  </div>
                  {selected ? (
                    <CheckCircle2 className="h-4 w-4 shrink-0 text-accent" strokeWidth={2} />
                  ) : null}
                </button>
              )
            })}
          </div>
        </div>

        {/* Detail Mode (Tally Alt+F1) */}
        <div className="flex items-center justify-between rounded-md border border-border-subtle bg-surface px-3 py-2.5">
          <div>
            <div className="text-[12px] font-medium text-primary-text">
              Detail Level (Tally Alt+F1)
            </div>
            <div className="text-[11px] text-muted-text">
              Detailed includes line-level breakups and expanded schedules
            </div>
          </div>
          <div className="inline-flex rounded-sm border border-border-subtle bg-muted p-0.5">
            {(['CONDENSED', 'DETAILED'] as const).map((mode) => (
              <button
                key={mode}
                type="button"
                onClick={() =>
                  persistPrefs({ ...prefs, preset: 'CUSTOM', condensed_vs_detailed: mode })
                }
                className={cn(
                  'rounded-xs px-2.5 py-1 text-[11px] font-medium transition-colors',
                  prefs.condensed_vs_detailed === mode
                    ? 'bg-surface text-primary-text shadow-xs'
                    : 'text-muted-text hover:text-primary-text',
                )}
              >
                {mode === 'CONDENSED' ? 'Condensed' : 'Detailed'}
              </button>
            ))}
          </div>
        </div>

        {/* Display & Audit Checkboxes */}
        <div>
          <h3 className="mb-2 text-[12px] font-semibold uppercase tracking-wide text-muted-text">
            Display & Statutory Columns (Domestic India)
          </h3>
          <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
            {toggleOptions.map((item) => (
              <label
                key={item.key}
                className="flex cursor-pointer items-start gap-2 rounded-sm border border-border-subtle bg-surface px-2.5 py-2 hover:bg-muted"
              >
                <input
                  type="checkbox"
                  checked={prefs[item.key]}
                  onChange={() => toggleFlag(item.key)}
                  className="mt-0.5 h-3.5 w-3.5 rounded border-border-input accent-accent"
                />
                <div className="min-w-0">
                  <div className="text-[12px] font-medium leading-tight text-primary-text">
                    {item.label}
                  </div>
                  <div className="mt-0.5 text-[10px] leading-tight text-muted-text">{item.hint}</div>
                </div>
              </label>
            ))}
          </div>
        </div>
      </div>
    </Drawer>
  )
}
