import { useRef, useState, type DragEvent } from 'react'
import {
  AlertCircle,
  CheckCircle2,
  FileSpreadsheet,
  Upload,
  X,
} from 'lucide-react'
import { cn } from '../../lib/cn'
import type {
  BankAccountDTO,
  CsvPreset,
  ImportStatementResponseDTO,
} from '../../lib/bankingApi'
import { useImportBankCsv } from '../../hooks/useBanking'
import { Button } from '../../components/ui/Button'
import { Kbd } from '../../components/ui/Kbd'

const MAX_UPLOAD_BYTES = 5 * 1024 * 1024

const CSV_PRESET_OPTIONS: Array<{ value: CsvPreset; label: string }> = [
  { value: 'AUTO', label: 'Auto-Detect (HDFC / SBI / ICICI / Axis / Generic)' },
  { value: 'HDFC', label: 'HDFC Bank CSV' },
  { value: 'SBI', label: 'State Bank of India (SBI) CSV' },
  { value: 'ICICI', label: 'ICICI Bank CSV' },
  { value: 'AXIS', label: 'Axis Bank CSV' },
  { value: 'GENERIC_CSV', label: 'Generic CSV (Date / Narration / Dr-Cr)' },
]

export interface CsvUploadModalProps {
  open: boolean
  account: BankAccountDTO | null
  onClose: () => void
  onImported: (result: ImportStatementResponseDTO) => void
}

export function CsvUploadModal({
  open,
  account,
  onClose,
  onImported,
}: CsvUploadModalProps) {
  const importCsv = useImportBankCsv()
  const fileInputRef = useRef<HTMLInputElement>(null)

  const [selectedFile, setSelectedFile] = useState<File | null>(null)
  const [preset, setPreset] = useState<CsvPreset>(account?.default_csv_preset ?? 'AUTO')
  const [autoReconcile, setAutoReconcile] = useState(true)
  const [dragActive, setDragActive] = useState(false)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [lastResult, setLastResult] = useState<ImportStatementResponseDTO | null>(null)

  if (!open || !account) return null

  const handleChooseFile = (file: File | undefined | null) => {
    setErrorMsg(null)
    setLastResult(null)
    if (!file) {
      setSelectedFile(null)
      return
    }
    if (file.size > MAX_UPLOAD_BYTES) {
      setSelectedFile(null)
      setErrorMsg('File exceeds the 5 MB streaming upload limit.')
      return
    }
    if (file.size === 0) {
      setSelectedFile(null)
      setErrorMsg('Selected CSV file is empty.')
      return
    }
    setSelectedFile(file)
  }

  const handleDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault()
    event.stopPropagation()
    setDragActive(false)
    const dropped = event.dataTransfer.files?.[0]
    handleChooseFile(dropped)
  }

  const handleSubmit = async () => {
    if (!selectedFile) {
      setErrorMsg('Select a bank statement CSV file first.')
      return
    }
    setErrorMsg(null)
    try {
      const result = await importCsv.mutateAsync({
        accountId: account.id,
        file: selectedFile,
        preset,
        autoReconcile,
        dateWindowDays: 3,
      })
      setLastResult(result)
      onImported(result)
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Failed to import CSV.')
    }
  }

  const handleClose = () => {
    setSelectedFile(null)
    setErrorMsg(null)
    setLastResult(null)
    onClose()
  }

  return (
    <div
      className="fixed inset-0 z-[var(--z-modal)] flex items-center justify-center p-4 print:hidden"
      role="dialog"
      aria-modal="true"
      aria-labelledby="csv-upload-modal-title"
    >
      <div
        className="fixed inset-0 bg-backdrop"
        onClick={handleClose}
        aria-hidden="true"
      />

      <div className="relative z-10 w-full max-w-[540px] rounded-lg border border-border-strong bg-raised text-primary-text shadow-md">
        <div className="flex items-start justify-between gap-3 border-b border-border-subtle px-5 py-4">
          <div>
            <h2 id="csv-upload-modal-title" className="type-h2">
              Upload Bank Statement CSV
            </h2>
            <p className="mt-0.5 text-[12.5px] text-muted-text">
              {account.bank_name} · <span className="code-mono">{account.account_number_masked}</span>
            </p>
          </div>
          <Button
            variant="ghost"
            size="sm"
            onClick={handleClose}
            aria-label="Close upload modal"
            className="px-2"
          >
            <X className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
            <Kbd className="hidden sm:inline-flex">Esc</Kbd>
          </Button>
        </div>

        <div className="space-y-4 p-5">
          {/* Drag-and-drop file zone */}
          <div
            onDragOver={(e) => {
              e.preventDefault()
              setDragActive(true)
            }}
            onDragLeave={(e) => {
              e.preventDefault()
              setDragActive(false)
            }}
            onDrop={handleDrop}
            onClick={() => fileInputRef.current?.click()}
            role="button"
            tabIndex={0}
            onKeyDown={(e) => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault()
                fileInputRef.current?.click()
              }
            }}
            className={cn(
              'flex flex-col items-center justify-center gap-2 rounded-md border border-dashed px-4 py-7 text-center transition-colors duration-[var(--dur-fast)] cursor-pointer',
              dragActive
                ? 'border-accent bg-row-selected'
                : 'border-border-input bg-surface hover:bg-muted',
            )}
          >
            <input
              ref={fileInputRef}
              type="file"
              accept=".csv,text/csv"
              className="hidden"
              onChange={(e) => handleChooseFile(e.target.files?.[0])}
            />
            <div className="flex h-10 w-10 items-center justify-center rounded-md border border-border-subtle bg-muted text-accent">
              <Upload className="h-5 w-5" strokeWidth={1.75} aria-hidden="true" />
            </div>
            {selectedFile ? (
              <div className="space-y-0.5">
                <p className="flex items-center justify-center gap-1.5 text-[13.5px] font-semibold text-primary-text">
                  <FileSpreadsheet className="h-4 w-4 text-accent" strokeWidth={1.75} aria-hidden="true" />
                  <span>{selectedFile.name}</span>
                </p>
                <p className="code-mono text-[12px] text-muted-text">
                  {(selectedFile.size / 1024).toFixed(1)} KB · Click to replace
                </p>
              </div>
            ) : (
              <div className="space-y-1">
                <p className="text-[13.5px] font-medium text-primary-text">
                  Drop bank CSV here or click to browse
                </p>
                <p className="text-[12px] text-muted-text">
                  Supports HDFC, SBI, ICICI &amp; Axis exports · Max 5 MB · Zero duplicates
                </p>
              </div>
            )}
          </div>

          <div className="space-y-1.5">
            <label
              htmlFor="csv-preset-select"
              className="text-[13px] font-medium text-primary-text"
            >
              Statement Format Preset
            </label>
            <select
              id="csv-preset-select"
              value={preset}
              onChange={(e) => setPreset(e.target.value as CsvPreset)}
              className="h-[var(--control-h)] w-full rounded-sm border border-border-input bg-surface px-3 text-[13.5px] text-primary-text"
            >
              {CSV_PRESET_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>

          <label className="flex items-center gap-2.5 rounded-md border border-border-subtle bg-muted px-3 py-2.5 text-[13px] font-medium text-primary-text cursor-pointer">
            <input
              type="checkbox"
              checked={autoReconcile}
              onChange={(e) => setAutoReconcile(e.target.checked)}
              className="h-4 w-4 rounded-sm border border-border-input accent-[var(--accent-primary)]"
            />
            <span>Auto-reconcile unambiguous 100% UTR/amount matches on import</span>
          </label>

          {errorMsg ? (
            <div
              role="alert"
              className="flex items-start gap-2 rounded-md border border-[var(--status-danger-border)] bg-danger-bg px-3 py-2.5 text-[13px] text-danger"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" strokeWidth={1.75} aria-hidden="true" />
              <span>{errorMsg}</span>
            </div>
          ) : null}

          {lastResult ? (
            <div
              role="status"
              className="rounded-md border border-[var(--status-success-border)] bg-success-bg px-3.5 py-3 text-[13px] text-success"
            >
              <div className="flex items-center gap-2 font-semibold">
                <CheckCircle2 className="h-4 w-4 shrink-0" strokeWidth={2} aria-hidden="true" />
                <span>Statement Import Complete</span>
              </div>
              <div className="mt-2 grid grid-cols-2 sm:grid-cols-4 gap-2 text-[12px] text-primary-text">
                <div className="rounded-sm bg-surface px-2.5 py-1.5 border border-border-subtle">
                  <span className="block text-muted-text">Parsed</span>
                  <span className="code-mono font-semibold">{lastResult.total_parsed}</span>
                </div>
                <div className="rounded-sm bg-surface px-2.5 py-1.5 border border-border-subtle">
                  <span className="block text-muted-text">Inserted</span>
                  <span className="code-mono font-semibold">{lastResult.inserted_rows}</span>
                </div>
                <div className="rounded-sm bg-surface px-2.5 py-1.5 border border-border-subtle">
                  <span className="block text-muted-text">Duplicates</span>
                  <span className="code-mono font-semibold">{lastResult.skipped_duplicates}</span>
                </div>
                <div className="rounded-sm bg-surface px-2.5 py-1.5 border border-border-subtle">
                  <span className="block text-muted-text">Auto-Matched</span>
                  <span className="code-mono font-semibold">{lastResult.auto_reconciled}</span>
                </div>
              </div>
            </div>
          ) : null}
        </div>

        <div className="flex items-center justify-end gap-2 border-t border-border-subtle bg-muted px-5 py-3.5">
          <Button variant="secondary" onClick={handleClose}>
            {lastResult ? 'Done' : 'Cancel'}
          </Button>
          <Button
            variant="primary"
            loading={importCsv.isPending}
            disabled={!selectedFile}
            leftIcon={<Upload className="h-4 w-4" strokeWidth={1.75} />}
            onClick={handleSubmit}
          >
            Import Statement
          </Button>
        </div>
      </div>
    </div>
  )
}
