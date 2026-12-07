import { useMemo, useState } from 'react'
import {
  createSortedRowModel,
  rowSortingFeature,
  sortFn_alphanumeric,
  tableFeatures,
  useTable,
  type ColumnDef,
} from '@tanstack/react-table'
import {
  AlertCircle,
  Bot,
  CheckCircle2,
  Eye,
  FileText,
  Landmark,
  Play,
  Plus,
  RefreshCw,
  Repeat,
  Search,
  ShieldCheck,
  Sparkles,
  Trash2,
  Upload,
} from 'lucide-react'
import { cn } from '../../lib/cn'
import { fromScaledInt, toScaledInt } from '../../lib/decimal'
import { formatCurrency, formatDisplayDate } from '../../lib/format'
import { useLedgers } from '../../hooks/useAccounting'
import { useBankAccounts } from '../../hooks/useBanking'
import {
  isManualOnlyRulesMode,
  setManualOnlyRulesMode,
  useApplyRuleBatch,
  useCategorizationRules,
  useCreateDraftFromOcr,
  useCreateRecurringTemplate,
  useCreateRule,
  useDeleteRecurringTemplate,
  useDeleteRule,
  useDryRunRules,
  useIntegrationsStatus,
  useLookupGspGstin,
  useOcrDocuments,
  useRecurringTemplates,
  useRunDueRecurring,
  useSyncSetuSandbox,
  useTenantBlobUrl,
  useUpdateOcrDocument,
  useUploadOcrDocument,
  type CategorizationRuleDTO,
  type ExtractedGstBillDTO,
  type GspGstinLookupDTO,
  type OcrDocumentDTO,
  type OcrDocumentStatus,
  type RecurringFrequency,
  type RecurringTemplateDTO,
  type RuleDirection,
  type RuleDryRunPreviewDTO,
  type RuleMatchField,
  type RuleMatchOperator,
} from '../../api/automation'
import { Badge, StatusIndicator } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Card, CardHeader } from '../../components/ui/Card'
import { Drawer } from '../../components/ui/Drawer'
import { EmptyState } from '../../components/ui/EmptyState'
import { Input } from '../../components/ui/Input'
import { LedgerCombobox } from '../../components/ui/LedgerCombobox'

export type AutomationTab = 'ocr' | 'rules' | 'recurring' | 'feeds'

export interface AutomationPageProps {
  onOpenVoucherXRay?: (voucherId: number) => void
  onNotify: (message: string) => void
}

const automationFeatures = tableFeatures({
  rowSortingFeature,
  sortedRowModel: createSortedRowModel(),
  sortFns: { alphanumeric: sortFn_alphanumeric },
})

const TABS: Array<{ id: AutomationTab; label: string }> = [
  { id: 'ocr', label: 'OCR Bill Inbox' },
  { id: 'rules', label: 'Bank Rules' },
  { id: 'recurring', label: 'Recurring Vouchers' },
  { id: 'feeds', label: 'India Feeds & Filing' },
]

export function AutomationPage({ onOpenVoucherXRay, onNotify }: AutomationPageProps) {
  const [activeTab, setActiveTab] = useState<AutomationTab>('ocr')
  const ledgersQuery = useLedgers()
  const bankAccountsQuery = useBankAccounts()
  const ledgers = useMemo(() => ledgersQuery.data ?? [], [ledgersQuery.data])
  const bankAccounts = useMemo(() => bankAccountsQuery.data ?? [], [bankAccountsQuery.data])

  // ------------------- Tab 1: OCR Bill Inbox -------------------
  const [ocrStatusFilter, setOcrStatusFilter] = useState<OcrDocumentStatus | undefined>(undefined)
  const ocrDocsQuery = useOcrDocuments(ocrStatusFilter)
  const uploadOcr = useUploadOcrDocument()
  const updateOcr = useUpdateOcrDocument()
  const createDraftFromOcr = useCreateDraftFromOcr()

  const [ocrError, setOcrError] = useState<string | null>(null)
  const [reviewDoc, setReviewDoc] = useState<OcrDocumentDTO | null>(null)
  const [draftExtracted, setDraftExtracted] = useState<ExtractedGstBillDTO | null>(null)
  const [ocrVendorLedgerId, setOcrVendorLedgerId] = useState<number | null>(null)
  const [ocrExpenseLedgerId, setOcrExpenseLedgerId] = useState<number | null>(null)
  const [ocrVoucherDate, setOcrVoucherDate] = useState('')
  const [ocrNarration, setOcrNarration] = useState('')
  const [ocrDrawerError, setOcrDrawerError] = useState<string | null>(null)
  const { blobUrl: ocrBlobUrl, loading: ocrBlobLoading } = useTenantBlobUrl(
    reviewDoc?.preview_url,
    reviewDoc !== null,
  )

  const openOcrReview = (doc: OcrDocumentDTO) => {
    setOcrDrawerError(null)
    setReviewDoc(doc)
    setDraftExtracted(doc.extracted ? { ...doc.extracted } : null)
    const defaultVendor =
      ledgers.find((l) => l.group_name === 'Sundry Creditors') ?? null
    const defaultExpense =
      ledgers.find(
        (l) =>
          l.group_nature === 'EXPENSE' &&
          !l.name.toLowerCase().includes('round off'),
      ) ?? null
    setOcrVendorLedgerId(defaultVendor?.id ?? null)
    setOcrExpenseLedgerId(defaultExpense?.id ?? null)
    setOcrVoucherDate(doc.extracted?.invoice_date ?? '')
    setOcrNarration(
      doc.extracted
        ? `OCR Bill ${doc.extracted.invoice_number} — ${doc.extracted.supplier_name}`
        : doc.file_name,
    )
  }

  const handleUploadFiles = async (files: FileList | null) => {
    if (!files || files.length === 0) return
    setOcrError(null)
    try {
      const uploaded = await uploadOcr.mutateAsync(files[0])
      onNotify(`Extracted ${uploaded.file_name} (${uploaded.status})`)
      openOcrReview(uploaded)
    } catch (err) {
      setOcrError(err instanceof Error ? err.message : 'OCR upload failed.')
    }
  }

  const handleSaveOcrReview = async () => {
    if (!reviewDoc || !draftExtracted) return
    setOcrDrawerError(null)
    try {
      const updated = await updateOcr.mutateAsync({
        docId: reviewDoc.id,
        payload: { extracted: draftExtracted },
      })
      setReviewDoc(updated)
      onNotify('Saved OCR field edits')
    } catch (err) {
      setOcrDrawerError(err instanceof Error ? err.message : 'Failed to save edits.')
    }
  }

  const handleConvertOcrDraft = async () => {
    if (!reviewDoc || !ocrVendorLedgerId || !ocrExpenseLedgerId) {
      setOcrDrawerError('Select both Vendor Ledger and Expense Ledger.')
      return
    }
    setOcrDrawerError(null)
    try {
      if (draftExtracted) {
        await updateOcr.mutateAsync({
          docId: reviewDoc.id,
          payload: { extracted: draftExtracted },
        })
      }
      const res = await createDraftFromOcr.mutateAsync({
        docId: reviewDoc.id,
        payload: {
          vendor_ledger_id: ocrVendorLedgerId,
          expense_ledger_id: ocrExpenseLedgerId,
          voucher_date: ocrVoucherDate || null,
          narration: ocrNarration.trim() || null,
        },
      })
      setReviewDoc(null)
      onNotify(
        `Created DRAFT Purchase voucher ${res.voucher.voucher_number} from ${res.document.file_name}`,
      )
    } catch (err) {
      setOcrDrawerError(
        err instanceof Error ? err.message : 'Failed to convert OCR bill to draft voucher.',
      )
    }
  }

  // ------------------- Tab 2: Bank Rules -------------------
  const rulesQuery = useCategorizationRules()
  const createRule = useCreateRule()
  const deleteRule = useDeleteRule()
  const dryRun = useDryRunRules()
  const applyRuleBatch = useApplyRuleBatch()

  const [manualOnlyMode, setManualOnlyMode] = useState(() => isManualOnlyRulesMode())
  const [ruleDrawerOpen, setRuleDrawerOpen] = useState(false)
  const [dryRunOpen, setDryRunOpen] = useState(false)
  const [dryRunPreviews, setDryRunPreviews] = useState<RuleDryRunPreviewDTO[]>([])
  const [ruleName, setRuleName] = useState('')
  const [rulePriority, setRulePriority] = useState('10')
  const [ruleDirection, setRuleDirection] = useState<RuleDirection>('DEBIT')
  const [ruleField, setRuleField] = useState<RuleMatchField>('NARRATION')
  const [ruleOperator, setRuleOperator] = useState<RuleMatchOperator>('CONTAINS')
  const [rulePattern, setRulePattern] = useState('')
  const [ruleTargetLedgerId, setRuleTargetLedgerId] = useState<number | null>(null)
  const [ruleGstRate, setRuleGstRate] = useState('')
  const [ruleNarrationTpl, setRuleNarrationTpl] = useState('')
  const [ruleError, setRuleError] = useState<string | null>(null)

  const toggleManualMode = () => {
    const next = !manualOnlyMode
    setManualOnlyMode(next)
    setManualOnlyRulesMode(next)
    onNotify(
      next
        ? 'Manual-Only Mode ON — rule suggestion chips hidden in Banking'
        : 'Manual-Only Mode OFF — explainable rule chips active in Banking',
    )
  }

  const handleCreateRule = async (e: React.FormEvent) => {
    e.preventDefault()
    setRuleError(null)
    if (!ruleTargetLedgerId) {
      setRuleError('Select a Target Ledger.')
      return
    }
    try {
      const created = await createRule.mutateAsync({
        name: ruleName.trim(),
        priority: Number.parseInt(rulePriority, 10) || 100,
        direction: ruleDirection,
        match_field: ruleField,
        match_operator: ruleOperator,
        match_pattern: rulePattern,
        target_ledger_id: ruleTargetLedgerId,
        default_gst_rate: ruleGstRate.trim() ? ruleGstRate.trim() : null,
        narration_template: ruleNarrationTpl.trim() || null,
      })
      setRuleDrawerOpen(false)
      setRuleName('')
      setRulePattern('')
      setRuleGstRate('')
      setRuleNarrationTpl('')
      onNotify(`Created bank rule "${created.name}"`)
    } catch (err) {
      setRuleError(err instanceof Error ? err.message : 'Failed to create rule.')
    }
  }

  const handleDryRun = async (ruleId?: number) => {
    setRuleError(null)
    try {
      const res = await dryRun.mutateAsync({ rule_id: ruleId ?? null })
      setDryRunPreviews(res.previews)
      setDryRunOpen(true)
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Dry-run failed.')
    }
  }

  const handleApplyDryRunBatch = async () => {
    const actionable = dryRunPreviews.filter((p) => p.rule_id !== null)
    if (actionable.length === 0) return
    try {
      const res = await applyRuleBatch.mutateAsync(
        actionable.map((p) => ({
          statement_line_id: p.statement_line_id,
          rule_id: p.rule_id!,
        })),
      )
      setDryRunOpen(false)
      onNotify(`Applied rules and reconciled ${res.applied_count} bank statement line(s)`)
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Batch apply failed.')
    }
  }

  // ------------------- Tab 3: Recurring Vouchers -------------------
  const recurringQuery = useRecurringTemplates()
  const createRecurring = useCreateRecurringTemplate()
  const deleteRecurring = useDeleteRecurringTemplate()
  const runDueRecurring = useRunDueRecurring()

  const [recDrawerOpen, setRecDrawerOpen] = useState(false)
  const [recAsOfDate, setRecAsOfDate] = useState('2026-12-01')
  const [recName, setRecName] = useState('')
  const [recVtype, setRecVtype] = useState<'JOURNAL' | 'PAYMENT' | 'RECEIPT' | 'SALES' | 'PURCHASE'>('JOURNAL')
  const [recFreq, setRecFreq] = useState<RecurringFrequency>('MONTHLY')
  const [recDom, setRecDom] = useState('1')
  const [recStartDate, setRecStartDate] = useState('2026-12-01')
  const [recAutoPost, setRecAutoPost] = useState(false)
  const [recNarration, setRecNarration] = useState('')
  const [recLines, setRecLines] = useState<
    Array<{ ledger_id: number | null; debit: string; credit: string }>
  >([
    { ledger_id: null, debit: '5000.00', credit: '0.00' },
    { ledger_id: null, debit: '0.00', credit: '5000.00' },
  ])
  const [recError, setRecError] = useState<string | null>(null)

  const recTotals = useMemo(() => {
    let dr = 0n
    let cr = 0n
    for (const ln of recLines) {
      dr += toScaledInt(ln.debit)
      cr += toScaledInt(ln.credit)
    }
    return { dr, cr, balanced: dr > 0n && dr === cr }
  }, [recLines])

  const handleCreateRecurring = async (e: React.FormEvent) => {
    e.preventDefault()
    setRecError(null)
    if (!recTotals.balanced) {
      setRecError('Recurring lines must balance (Dr == Cr > 0).')
      return
    }
    if (recLines.some((ln) => ln.ledger_id === null)) {
      setRecError('Select a ledger for every line.')
      return
    }
    try {
      const created = await createRecurring.mutateAsync({
        name: recName.trim(),
        voucher_type: recVtype,
        frequency: recFreq,
        interval_count: 1,
        day_of_month: recDom ? Number.parseInt(recDom, 10) : null,
        start_date: recStartDate,
        auto_post: recAutoPost,
        narration: recNarration.trim() || recName.trim(),
        lines: recLines.map((ln) => ({
          ledger_id: ln.ledger_id!,
          debit_amount: fromScaledInt(toScaledInt(ln.debit), 4),
          credit_amount: fromScaledInt(toScaledInt(ln.credit), 4),
        })),
      })
      setRecDrawerOpen(false)
      setRecName('')
      setRecNarration('')
      onNotify(`Created recurring template "${created.name}"`)
    } catch (err) {
      setRecError(err instanceof Error ? err.message : 'Failed to create recurring template.')
    }
  }

  const handleRunDue = async () => {
    try {
      const res = await runDueRecurring.mutateAsync(recAsOfDate || undefined)
      onNotify(
        `Processed ${res.processed_templates} templates: created ${res.created_vouchers} voucher(s), skipped ${res.skipped_existing}`,
      )
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Failed to run due templates.')
    }
  }

  // ------------------- Tab 4: India Feeds & Filing -------------------
  const statusQuery = useIntegrationsStatus()
  const syncSetu = useSyncSetuSandbox()
  const lookupGsp = useLookupGspGstin()
  const [selectedBankId, setSelectedBankId] = useState<number | null>(null)
  const [gstinLookupInput, setGstinLookupInput] = useState('27AAACD1234F1Z7')
  const [gstinLookupRes, setGstinLookupRes] = useState<GspGstinLookupDTO | null>(null)
  const [gstinLookupErr, setGstinLookupErr] = useState<string | null>(null)

  const effectiveBankId = selectedBankId ?? bankAccounts[0]?.id ?? null

  const handleSyncSetu = async () => {
    if (!effectiveBankId) return
    try {
      const res = await syncSetu.mutateAsync(effectiveBankId)
      onNotify(
        `Setu AA Sandbox synced ${res.inserted_rows} new statement line(s) (${res.skipped_duplicates} duplicate skipped)`,
      )
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Setu sandbox sync failed.')
    }
  }

  const handleVerifyGstin = async (e: React.FormEvent) => {
    e.preventDefault()
    setGstinLookupErr(null)
    setGstinLookupRes(null)
    try {
      const res = await lookupGsp.mutateAsync(gstinLookupInput.trim().toUpperCase())
      setGstinLookupRes(res)
    } catch (err) {
      setGstinLookupErr(err instanceof Error ? err.message : 'GSTIN lookup failed.')
    }
  }

  // ------------------- TanStack Table v9 Columns -------------------
  const ocrColumns = useMemo<ColumnDef<typeof automationFeatures, OcrDocumentDTO>[]>(
    () => [
      {
        accessorKey: 'file_name',
        header: 'Bill File',
        cell: ({ row }) => (
          <div>
            <p className="font-medium text-primary-text">{row.original.file_name}</p>
            <p className="code-mono text-[11px] text-muted-text">
              {(row.original.file_size_bytes / 1024).toFixed(1)} KB · {row.original.ocr_provider}
            </p>
          </div>
        ),
      },
      {
        id: 'supplier',
        header: 'Extracted Supplier & Inv #',
        cell: ({ row }) => {
          const ex = row.original.extracted
          return ex ? (
            <div>
              <p className="font-medium text-primary-text">{ex.supplier_name}</p>
              <p className="code-mono text-[11.5px] text-muted-text">
                {ex.invoice_number} · {formatDisplayDate(ex.invoice_date)} ·{' '}
                {ex.supplier_gstin ?? 'Unregistered'}
              </p>
            </div>
          ) : (
            <span className="text-muted-text">—</span>
          )
        },
      },
      {
        id: 'grand_total',
        header: 'Total (₹)',
        cell: ({ row }) => (
          <span className="code-mono font-semibold text-primary-text">
            {row.original.extracted
              ? formatCurrency(row.original.extracted.grand_total)
              : '—'}
          </span>
        ),
      },
      {
        accessorKey: 'status',
        header: 'Status',
        cell: ({ row }) => (
          <StatusIndicator
            variant={
              row.original.status === 'CONVERTED'
                ? 'success'
                : row.original.status === 'NEEDS_REVIEW'
                  ? 'warning'
                  : 'neutral'
            }
          >
            {row.original.status}
          </StatusIndicator>
        ),
      },
      {
        id: 'actions',
        header: 'Actions',
        enableSorting: false,
        cell: ({ row }) => (
          <div className="inline-flex items-center gap-1.5">
            <Button
              type="button"
              size="sm"
              variant="secondary"
              leftIcon={<Eye className="h-3.5 w-3.5" strokeWidth={1.75} />}
              onClick={() => openOcrReview(row.original)}
            >
              {row.original.status === 'CONVERTED' ? 'Inspect' : 'Review'}
            </Button>
            {row.original.linked_voucher_id && onOpenVoucherXRay ? (
              <Button
                type="button"
                size="sm"
                variant="ghost"
                leftIcon={<Sparkles className="h-3.5 w-3.5 text-accent" strokeWidth={1.75} />}
                onClick={() => onOpenVoucherXRay(row.original.linked_voucher_id!)}
              >
                X-Ray
              </Button>
            ) : null}
          </div>
        ),
      },
    ],
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [ledgers, onOpenVoucherXRay],
  )

  const ocrTable = useTable({
    features: automationFeatures,
    columns: ocrColumns,
    data: ocrDocsQuery.data ?? [],
  })

  const ruleColumns = useMemo<ColumnDef<typeof automationFeatures, CategorizationRuleDTO>[]>(
    () => [
      {
        accessorKey: 'priority',
        header: 'Priority',
        cell: ({ row }) => (
          <span className="code-mono font-semibold text-accent">#{row.original.priority}</span>
        ),
      },
      {
        accessorKey: 'name',
        header: 'Rule & Condition',
        cell: ({ row }) => (
          <div>
            <p className="font-semibold text-primary-text">{row.original.name}</p>
            <p className="code-mono text-[11.5px] text-muted-text">
              {row.original.direction} · {row.original.match_field} {row.original.match_operator} &apos;
              {row.original.match_pattern}&apos;
            </p>
          </div>
        ),
      },
      {
        accessorKey: 'target_ledger_name',
        header: 'Target Ledger',
        cell: ({ row }) => (
          <span className="text-[13px] font-medium text-primary-text">
            <span className="code-mono text-muted-text">{row.original.target_ledger_code}</span> ·{' '}
            {row.original.target_ledger_name}
          </span>
        ),
      },
      {
        accessorKey: 'hit_count',
        header: 'Applied',
        cell: ({ row }) => (
          <span className="code-mono text-primary-text">{row.original.hit_count}x</span>
        ),
      },
      {
        id: 'actions',
        header: 'Actions',
        enableSorting: false,
        cell: ({ row }) => (
          <div className="inline-flex items-center gap-1.5">
            <Button
              type="button"
              size="sm"
              variant="secondary"
              loading={dryRun.isPending}
              leftIcon={<Play className="h-3.5 w-3.5" strokeWidth={1.75} />}
              onClick={() => void handleDryRun(row.original.id)}
            >
              Dry-Run
            </Button>
            {row.original.is_active ? (
              <Button
                type="button"
                size="sm"
                variant="ghost"
                aria-label={`Deactivate ${row.original.name}`}
                onClick={() =>
                  void deleteRule.mutateAsync(row.original.id).then(() =>
                    onNotify(`Deactivated rule "${row.original.name}"`),
                  )
                }
                className="text-danger hover:bg-danger-bg"
              >
                <Trash2 className="h-3.5 w-3.5" strokeWidth={1.75} />
              </Button>
            ) : (
              <Badge variant="neutral" icon={false}>
                Inactive
              </Badge>
            )}
          </div>
        ),
      },
    ],
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  )

  const ruleTable = useTable({
    features: automationFeatures,
    columns: ruleColumns,
    data: rulesQuery.data ?? [],
  })

  const recurringColumns = useMemo<ColumnDef<typeof automationFeatures, RecurringTemplateDTO>[]>(
    () => [
      {
        accessorKey: 'name',
        header: 'Template',
        cell: ({ row }) => (
          <div>
            <p className="font-semibold text-primary-text">{row.original.name}</p>
            <p className="text-[12px] text-muted-text">{row.original.narration}</p>
          </div>
        ),
      },
      {
        accessorKey: 'frequency',
        header: 'Schedule',
        cell: ({ row }) => (
          <div className="space-y-0.5">
            <Badge variant="accent" icon={<Repeat className="h-3 w-3" strokeWidth={1.75} />}>
              {row.original.frequency}
            </Badge>
            {row.original.day_of_month ? (
              <p className="code-mono text-[11px] text-muted-text">
                Day {row.original.day_of_month}
              </p>
            ) : null}
          </div>
        ),
      },
      {
        accessorKey: 'next_run_date',
        header: 'Next Run',
        cell: ({ row }) => (
          <span className="code-mono text-[13px] text-primary-text">
            {formatDisplayDate(row.original.next_run_date)}
          </span>
        ),
      },
      {
        accessorKey: 'total_amount',
        header: 'Amount (₹)',
        cell: ({ row }) => (
          <span className="code-mono font-semibold text-primary-text">
            {formatCurrency(row.original.total_amount)}
          </span>
        ),
      },
      {
        accessorKey: 'auto_post',
        header: 'Mode',
        cell: ({ row }) => (
          <Badge variant={row.original.auto_post ? 'warning' : 'neutral'} icon={false}>
            {row.original.auto_post ? 'Auto-Post' : 'Safe Draft'}
          </Badge>
        ),
      },
      {
        id: 'actions',
        header: 'Actions',
        enableSorting: false,
        cell: ({ row }) =>
          row.original.is_active ? (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              onClick={() =>
                void deleteRecurring.mutateAsync(row.original.id).then(() =>
                  onNotify(`Deactivated template "${row.original.name}"`),
                )
              }
              className="text-danger hover:bg-danger-bg"
            >
              <Trash2 className="h-3.5 w-3.5" strokeWidth={1.75} />
            </Button>
          ) : (
            <Badge variant="neutral" icon={false}>
              Paused
            </Badge>
          ),
      },
    ],
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  )

  const recurringTable = useTable({
    features: automationFeatures,
    columns: recurringColumns,
    data: recurringQuery.data ?? [],
  })

  return (
    <div className="space-y-4 md:space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <p className="type-xs uppercase text-muted-text">
            Human-in-the-Loop India Bookkeeping Automation
          </p>
          <h1 className="mt-1 type-h1 flex items-center gap-2">
            <Bot className="h-6 w-6 text-accent" strokeWidth={1.75} />
            <span>Automation Center</span>
          </h1>
        </div>

        <div
          role="tablist"
          aria-label="Automation workspaces"
          className="inline-flex flex-wrap items-center gap-1 rounded-md border border-border-input bg-muted p-[3px]"
        >
          {TABS.map((t) => (
            <button
              key={t.id}
              type="button"
              role="tab"
              aria-selected={activeTab === t.id}
              onClick={() => setActiveTab(t.id)}
              className={cn(
                'h-8 rounded-sm px-3 text-[12.5px] transition-colors duration-[var(--dur-fast)] cursor-pointer',
                activeTab === t.id
                  ? 'bg-surface font-semibold text-primary-text shadow-sm'
                  : 'font-medium text-muted-text hover:text-primary-text',
              )}
            >
              {t.label}
            </button>
          ))}
        </div>
      </div>

      {/* ---------------- TAB 1: OCR BILL INBOX ---------------- */}
      {activeTab === 'ocr' ? (
        <div className="space-y-4">
          <Card>
            <div
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault()
                void handleUploadFiles(e.dataTransfer.files)
              }}
              className="flex flex-col items-center justify-center rounded-md border-2 border-dashed border-border-input bg-canvas px-4 py-6 text-center"
            >
              <Upload className="h-6 w-6 text-accent" strokeWidth={1.75} />
              <p className="mt-2 text-[14px] font-semibold text-primary-text">
                Drop GST Vendor Bill (PDF, JPEG, PNG, WebP · max 10 MB)
              </p>
              <p className="mt-0.5 text-[12.5px] text-muted-text">
                Extracts supplier GSTIN, HSN, CGST/SGST/IGST into a human-reviewed{' '}
                <strong>DRAFT</strong> Purchase voucher. Never auto-posts silently.
              </p>
              <label className="mt-3 inline-flex h-9 items-center gap-2 rounded-md bg-accent px-3.5 text-[13px] font-medium text-accent-foreground hover:bg-accent-hover cursor-pointer">
                <input
                  type="file"
                  accept=".pdf,image/jpeg,image/png,image/webp"
                  className="hidden"
                  onChange={(e) => void handleUploadFiles(e.target.files)}
                />
                <span>{uploadOcr.isPending ? 'Extracting Bill…' : 'Choose Bill File'}</span>
              </label>
            </div>

            {ocrError ? (
              <div
                role="alert"
                className="mt-3 flex items-center gap-2 rounded-md border border-[var(--status-danger-border)] bg-danger-bg px-3.5 py-2.5 text-[13px] text-danger"
              >
                <AlertCircle className="h-4 w-4 shrink-0" strokeWidth={2} />
                <span>{ocrError}</span>
              </div>
            ) : null}
          </Card>

          <Card padding="none">
            <CardHeader>
              <div className="flex flex-wrap items-center gap-1.5">
                {(['ALL', 'NEEDS_REVIEW', 'CONVERTED', 'ARCHIVED'] as const).map((st) => {
                  const active = (st === 'ALL' && !ocrStatusFilter) || ocrStatusFilter === st
                  return (
                    <button
                      key={st}
                      type="button"
                      onClick={() => setOcrStatusFilter(st === 'ALL' ? undefined : st)}
                      className={cn(
                        'h-8 rounded-md px-2.5 text-[12.5px] cursor-pointer',
                        active
                          ? 'bg-accent text-accent-foreground font-semibold'
                          : 'border border-border-subtle bg-surface text-muted-text hover:text-primary-text',
                      )}
                    >
                      {st === 'ALL' ? 'All Bills' : st.replace('_', ' ')}
                    </button>
                  )
                })}
              </div>
            </CardHeader>

            <div className="table-scroll border-t border-border-row">
              <table className="w-max min-w-full table-auto border-separate border-spacing-0 text-left text-[13px]">
                <thead className="sticky top-0 z-10 bg-table-header">
                  {ocrTable.getHeaderGroups().map((hg) => (
                    <tr key={hg.id} className="min-h-9">
                      {hg.headers.map((h) => (
                        <th
                          key={h.id}
                          className="border-b border-border-row bg-table-header px-3.5 py-2.5 text-[11px] font-semibold uppercase tracking-[0.05em] text-muted-text"
                        >
                          <ocrTable.FlexRender header={h} />
                        </th>
                      ))}
                    </tr>
                  ))}
                </thead>
                <tbody>
                  {ocrTable.getRowModel().rows.length === 0 ? (
                    <tr>
                      <td colSpan={5} className="p-0">
                        <EmptyState
                          title="No OCR vendor bills queued"
                          description="Upload a vendor GST bill PDF or image above to extract fields and create a reviewable DRAFT voucher."
                        />
                      </td>
                    </tr>
                  ) : (
                    ocrTable.getRowModel().rows.map((r) => (
                      <tr key={r.id} className="h-14 hover:bg-row-hover">
                        {r.getAllCells().map((c) => (
                          <td key={c.id} className="border-b border-border-row px-3.5 py-2 align-middle">
                            <ocrTable.FlexRender cell={c} />
                          </td>
                        ))}
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </Card>
        </div>
      ) : null}

      {/* ---------------- TAB 2: BANK RULES ---------------- */}
      {activeTab === 'rules' ? (
        <Card padding="none">
          <CardHeader className="flex-wrap gap-3">
            <div className="flex flex-wrap items-center gap-3">
              <button
                type="button"
                onClick={toggleManualMode}
                className={cn(
                  'inline-flex h-9 items-center gap-2 rounded-md border px-3 text-[12.5px] font-medium cursor-pointer',
                  manualOnlyMode
                    ? 'border-[var(--status-warning-border)] bg-warning-bg text-warning'
                    : 'border-border-input bg-surface text-primary-text hover:bg-muted',
                )}
              >
                <span>Manual-Only Mode: {manualOnlyMode ? 'ON' : 'OFF'}</span>
              </button>
              <span className="text-[12px] text-muted-text">
                Rules never auto-post silently — you review every suggestion chip or dry-run batch.
              </span>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                variant="secondary"
                size="sm"
                loading={dryRun.isPending}
                leftIcon={<Play className="h-3.5 w-3.5" strokeWidth={1.75} />}
                onClick={() => void handleDryRun()}
              >
                Dry-Run All
              </Button>
              <Button
                type="button"
                variant="primary"
                size="sm"
                leftIcon={<Plus className="h-3.5 w-3.5" strokeWidth={2} />}
                onClick={() => {
                  setRuleError(null)
                  setRuleDrawerOpen(true)
                }}
              >
                New Bank Rule
              </Button>
            </div>
          </CardHeader>

          <div className="table-scroll border-t border-border-row">
            <table className="w-max min-w-full table-auto border-separate border-spacing-0 text-left text-[13px]">
              <thead className="sticky top-0 z-10 bg-table-header">
                {ruleTable.getHeaderGroups().map((hg) => (
                  <tr key={hg.id} className="min-h-9">
                    {hg.headers.map((h) => (
                      <th
                        key={h.id}
                        className="border-b border-border-row bg-table-header px-3.5 py-2.5 text-[11px] font-semibold uppercase tracking-[0.05em] text-muted-text"
                      >
                        <ruleTable.FlexRender header={h} />
                      </th>
                    ))}
                  </tr>
                ))}
              </thead>
              <tbody>
                {ruleTable.getRowModel().rows.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="p-0">
                      <EmptyState
                        title="No bank categorization rules yet"
                        description="Create rules (e.g. NARRATION CONTAINS 'NEFT CHARGES' -> Bank Charges) to speed up BRS reconciliation safely."
                      />
                    </td>
                  </tr>
                ) : (
                  ruleTable.getRowModel().rows.map((r) => (
                    <tr key={r.id} className="h-14 hover:bg-row-hover">
                      {r.getAllCells().map((c) => (
                        <td key={c.id} className="border-b border-border-row px-3.5 py-2 align-middle">
                          <ruleTable.FlexRender cell={c} />
                        </td>
                      ))}
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </Card>
      ) : null}

      {/* ---------------- TAB 3: RECURRING VOUCHERS ---------------- */}
      {activeTab === 'recurring' ? (
        <Card padding="none">
          <CardHeader className="flex-wrap gap-3">
            <div className="flex flex-wrap items-end gap-2">
              <div>
                <label className="mb-1 block text-[11.5px] font-medium text-muted-text">
                  Run Due As Of Date
                </label>
                <input
                  type="date"
                  value={recAsOfDate}
                  onChange={(e) => setRecAsOfDate(e.target.value)}
                  className="h-9 rounded-sm border border-border-input bg-surface px-2.5 code-mono text-[13px] text-primary-text"
                />
              </div>
              <Button
                type="button"
                variant="secondary"
                loading={runDueRecurring.isPending}
                leftIcon={<RefreshCw className="h-3.5 w-3.5" strokeWidth={1.75} />}
                onClick={() => void handleRunDue()}
              >
                Run Due Vouchers
              </Button>
            </div>

            <Button
              type="button"
              variant="primary"
              leftIcon={<Plus className="h-4 w-4" strokeWidth={2} />}
              onClick={() => {
                setRecError(null)
                setRecDrawerOpen(true)
              }}
            >
              New Recurring Template
            </Button>
          </CardHeader>

          <div className="table-scroll border-t border-border-row">
            <table className="w-max min-w-full table-auto border-separate border-spacing-0 text-left text-[13px]">
              <thead className="sticky top-0 z-10 bg-table-header">
                {recurringTable.getHeaderGroups().map((hg) => (
                  <tr key={hg.id} className="min-h-9">
                    {hg.headers.map((h) => (
                      <th
                        key={h.id}
                        className="border-b border-border-row bg-table-header px-3.5 py-2.5 text-[11px] font-semibold uppercase tracking-[0.05em] text-muted-text"
                      >
                        <recurringTable.FlexRender header={h} />
                      </th>
                    ))}
                  </tr>
                ))}
              </thead>
              <tbody>
                {recurringTable.getRowModel().rows.length === 0 ? (
                  <tr>
                    <td colSpan={6} className="p-0">
                      <EmptyState
                        title="No recurring voucher templates"
                        description="Schedule monthly rent, depreciation, or retainer entries with idempotent month-end date clamping."
                      />
                    </td>
                  </tr>
                ) : (
                  recurringTable.getRowModel().rows.map((r) => (
                    <tr key={r.id} className="h-14 hover:bg-row-hover">
                      {r.getAllCells().map((c) => (
                        <td key={c.id} className="border-b border-border-row px-3.5 py-2 align-middle">
                          <recurringTable.FlexRender cell={c} />
                        </td>
                      ))}
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </Card>
      ) : null}

      {/* ---------------- TAB 4: INDIA FEEDS & FILING ---------------- */}
      {activeTab === 'feeds' ? (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          {/* Setu AA Card */}
          <Card className="space-y-4">
            <div className="flex items-start justify-between gap-2">
              <div>
                <h2 className="type-h2 flex items-center gap-2">
                  <Landmark className="h-5 w-5 text-accent" strokeWidth={1.75} />
                  <span>Setu RBI Account Aggregator</span>
                </h2>
                <p className="mt-1 text-[13px] text-muted-text">
                  Fetches RBI AA v2 bank FI statement lines directly into Banking &amp; BRS without duplicates.
                </p>
              </div>
              <Badge variant="accent" icon={false}>
                {statusQuery.data?.integrations.find((i) => i.key === 'setu_aa')?.mode ?? 'SANDBOX'}
              </Badge>
            </div>

            <div className="space-y-1.5">
              <label
                htmlFor="setu-bank-acct"
                className="text-[13px] font-medium text-primary-text"
              >
                Target Bank Account
              </label>
              <select
                id="setu-bank-acct"
                value={effectiveBankId ?? ''}
                onChange={(e) => setSelectedBankId(Number(e.target.value))}
                className="h-[var(--control-h)] w-full rounded-sm border border-border-input bg-surface px-2.5 text-[13px] text-primary-text"
              >
                {bankAccounts.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.bank_name} ({b.account_number_masked}) — {b.ledger_name}
                  </option>
                ))}
              </select>
            </div>

            <Button
              type="button"
              variant="primary"
              disabled={!effectiveBankId}
              loading={syncSetu.isPending}
              leftIcon={<RefreshCw className="h-4 w-4" strokeWidth={1.75} />}
              onClick={() => void handleSyncSetu()}
            >
              Sync Sandbox Feed
            </Button>
          </Card>

          {/* India GSP GSTIN Lookup Card */}
          <Card className="space-y-4">
            <div className="flex items-start justify-between gap-2">
              <div>
                <h2 className="type-h2 flex items-center gap-2">
                  <ShieldCheck className="h-5 w-5 text-accent" strokeWidth={1.75} />
                  <span>India GSP GSTN Sandbox</span>
                </h2>
                <p className="mt-1 text-[13px] text-muted-text">
                  Verifies 15-character Indian GSTIN Mod-36 checksums and retrieves taxpayer metadata.
                </p>
              </div>
              <Badge variant="accent" icon={false}>
                {statusQuery.data?.integrations.find((i) => i.key === 'india_gsp')?.mode ?? 'SANDBOX'}
              </Badge>
            </div>

            <form onSubmit={handleVerifyGstin} className="flex flex-wrap items-end gap-2">
              <div className="min-w-[220px] flex-1">
                <Input
                  label="GSTIN to Verify"
                  value={gstinLookupInput}
                  onChange={(e) => setGstinLookupInput(e.target.value.toUpperCase())}
                  className="code-mono uppercase"
                />
              </div>
              <Button
                type="submit"
                variant="primary"
                loading={lookupGsp.isPending}
                leftIcon={<Search className="h-4 w-4" strokeWidth={1.75} />}
              >
                Verify GSTIN
              </Button>
            </form>

            {gstinLookupErr ? (
              <div
                role="alert"
                className="rounded-md border border-[var(--status-danger-border)] bg-danger-bg px-3 py-2 text-[12.5px] text-danger"
              >
                {gstinLookupErr}
              </div>
            ) : null}

            {gstinLookupRes ? (
              <div className="rounded-md border border-[var(--status-success-border)] bg-success-bg px-3.5 py-2.5 text-[12.5px] space-y-1">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-success">{gstinLookupRes.trade_name}</span>
                  <Badge variant="success" icon={<CheckCircle2 className="h-3 w-3" strokeWidth={2} />}>
                    {gstinLookupRes.status}
                  </Badge>
                </div>
                <p className="code-mono text-primary-text">
                  {gstinLookupRes.gstin} · State {gstinLookupRes.state_code} · {gstinLookupRes.taxpayer_type}
                </p>
              </div>
            ) : null}
          </Card>
        </div>
      ) : null}

      {/* ---------------- OCR SPLIT-SCREEN REVIEW DRAWER ---------------- */}
      <Drawer
        open={reviewDoc !== null}
        onClose={() => setReviewDoc(null)}
        title={reviewDoc ? `Review Vendor Bill · ${reviewDoc.file_name}` : 'Review Vendor Bill'}
        subtitle="Verify extracted Indian GST fields side-by-side before creating a DRAFT Purchase voucher."
        widthClassName="max-w-5xl"
      >
        {reviewDoc && draftExtracted ? (
          <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
            {/* Left: File Preview */}
            <div className="rounded-md border border-border-subtle bg-muted min-h-[380px] flex items-center justify-center overflow-hidden">
              {ocrBlobLoading ? (
                <span className="text-[13px] text-muted-text">Loading document preview…</span>
              ) : ocrBlobUrl ? (
                reviewDoc.mime_type === 'application/pdf' ? (
                  <iframe
                    src={ocrBlobUrl}
                    title={reviewDoc.file_name}
                    className="h-[460px] w-full border-0"
                  />
                ) : (
                  <img
                    src={ocrBlobUrl}
                    alt={reviewDoc.file_name}
                    className="max-h-[460px] w-auto object-contain"
                  />
                )
              ) : (
                <div className="p-6 text-center text-[13px] text-muted-text space-y-2">
                  <FileText className="mx-auto h-6 w-6" strokeWidth={1.75} />
                  <p>Preview unavailable for this file.</p>
                </div>
              )}
            </div>

            {/* Right: Editable Fields & Ledger Mapping */}
            <div className="space-y-3.5">
              {ocrDrawerError ? (
                <div
                  role="alert"
                  className="rounded-md border border-[var(--status-danger-border)] bg-danger-bg px-3 py-2 text-[12.5px] text-danger"
                >
                  {ocrDrawerError}
                </div>
              ) : null}

              <Input
                label="Supplier Name"
                value={draftExtracted.supplier_name}
                onChange={(e) =>
                  setDraftExtracted((prev) =>
                    prev ? { ...prev, supplier_name: e.target.value } : prev,
                  )
                }
              />

              <div className="grid grid-cols-2 gap-3">
                <Input
                  label="Supplier GSTIN"
                  value={draftExtracted.supplier_gstin ?? ''}
                  onChange={(e) =>
                    setDraftExtracted((prev) =>
                      prev ? { ...prev, supplier_gstin: e.target.value.toUpperCase() } : prev,
                    )
                  }
                  className="code-mono uppercase"
                />
                <Input
                  label="Bill / Invoice No."
                  value={draftExtracted.invoice_number}
                  onChange={(e) =>
                    setDraftExtracted((prev) =>
                      prev ? { ...prev, invoice_number: e.target.value } : prev,
                    )
                  }
                  className="code-mono"
                />
              </div>

              <div className="grid grid-cols-3 gap-2">
                <Input
                  label="Bill Date"
                  type="date"
                  value={draftExtracted.invoice_date}
                  onChange={(e) => {
                    const v = e.target.value
                    setDraftExtracted((prev) => (prev ? { ...prev, invoice_date: v } : prev))
                    setOcrVoucherDate(v)
                  }}
                />
                <Input
                  label="Taxable (₹)"
                  numeric
                  value={draftExtracted.taxable_value}
                  onChange={(e) =>
                    setDraftExtracted((prev) =>
                      prev ? { ...prev, taxable_value: e.target.value } : prev,
                    )
                  }
                />
                <Input
                  label="Grand Total (₹)"
                  numeric
                  value={draftExtracted.grand_total}
                  onChange={(e) =>
                    setDraftExtracted((prev) =>
                      prev ? { ...prev, grand_total: e.target.value } : prev,
                    )
                  }
                />
              </div>

              <div className="grid grid-cols-3 gap-2">
                <Input
                  label="CGST (₹)"
                  numeric
                  value={draftExtracted.cgst_amount}
                  onChange={(e) =>
                    setDraftExtracted((prev) =>
                      prev ? { ...prev, cgst_amount: e.target.value } : prev,
                    )
                  }
                />
                <Input
                  label="SGST (₹)"
                  numeric
                  value={draftExtracted.sgst_amount}
                  onChange={(e) =>
                    setDraftExtracted((prev) =>
                      prev ? { ...prev, sgst_amount: e.target.value } : prev,
                    )
                  }
                />
                <Input
                  label="IGST (₹)"
                  numeric
                  value={draftExtracted.igst_amount}
                  onChange={(e) =>
                    setDraftExtracted((prev) =>
                      prev ? { ...prev, igst_amount: e.target.value } : prev,
                    )
                  }
                />
              </div>

              <div className="space-y-1.5 border-t border-border-subtle pt-3">
                <label className="text-[13px] font-medium text-primary-text">
                  Vendor Creditor Ledger (Credit)
                </label>
                <LedgerCombobox
                  ledgers={ledgers}
                  valueField="id"
                  value={ocrVendorLedgerId}
                  onChange={(v) => setOcrVendorLedgerId(typeof v === 'number' ? v : null)}
                  placeholder="Select vendor ledger..."
                />
              </div>

              <div className="space-y-1.5">
                <label className="text-[13px] font-medium text-primary-text">
                  Purchase / Expense Ledger (Debit)
                </label>
                <LedgerCombobox
                  ledgers={ledgers}
                  valueField="id"
                  value={ocrExpenseLedgerId}
                  onChange={(v) => setOcrExpenseLedgerId(typeof v === 'number' ? v : null)}
                  placeholder="Select expense or purchase ledger..."
                />
              </div>

              <Input
                label="Draft Voucher Narration"
                value={ocrNarration}
                onChange={(e) => setOcrNarration(e.target.value)}
              />

              <div className="flex flex-wrap items-center justify-end gap-2 border-t border-border-subtle pt-3">
                <Button
                  type="button"
                  variant="secondary"
                  loading={updateOcr.isPending}
                  onClick={() => void handleSaveOcrReview()}
                >
                  Save OCR Edits
                </Button>
                {reviewDoc.status !== 'CONVERTED' ? (
                  <Button
                    type="button"
                    variant="primary"
                    loading={createDraftFromOcr.isPending}
                    onClick={() => void handleConvertOcrDraft()}
                  >
                    Create Draft Voucher
                  </Button>
                ) : reviewDoc.linked_voucher_id && onOpenVoucherXRay ? (
                  <Button
                    type="button"
                    variant="primary"
                    onClick={() => {
                      const vid = reviewDoc.linked_voucher_id!
                      setReviewDoc(null)
                      onOpenVoucherXRay(vid)
                    }}
                  >
                    Inspect Voucher X-Ray
                  </Button>
                ) : null}
              </div>
            </div>
          </div>
        ) : null}
      </Drawer>

      {/* ---------------- NEW BANK RULE DRAWER ---------------- */}
      <Drawer
        open={ruleDrawerOpen}
        onClose={() => setRuleDrawerOpen(false)}
        title="New Bank Categorization Rule"
        subtitle="Lower priority number runs first. Matched lines always require your explicit click to post."
      >
        <form onSubmit={handleCreateRule} className="space-y-3.5">
          {ruleError ? (
            <div
              role="alert"
              className="rounded-md border border-[var(--status-danger-border)] bg-danger-bg px-3 py-2 text-[12.5px] text-danger"
            >
              {ruleError}
            </div>
          ) : null}

          <div className="grid grid-cols-3 gap-2">
            <div className="col-span-2">
              <Input
                label="Rule Name"
                placeholder="e.g. HDFC Bank Charges"
                value={ruleName}
                onChange={(e) => setRuleName(e.target.value)}
                required
              />
            </div>
            <Input
              label="Priority"
              type="number"
              value={rulePriority}
              onChange={(e) => setRulePriority(e.target.value)}
            />
          </div>

          <div className="grid grid-cols-3 gap-2">
            <div className="space-y-1">
              <label className="text-[12.5px] font-medium text-primary-text">Direction</label>
              <select
                value={ruleDirection}
                onChange={(e) => setRuleDirection(e.target.value as RuleDirection)}
                className="h-[var(--control-h)] w-full rounded-sm border border-border-input bg-surface px-2 text-[13px]"
              >
                <option value="DEBIT">Withdrawal (Dr)</option>
                <option value="CREDIT">Deposit (Cr)</option>
                <option value="ANY">Any</option>
              </select>
            </div>
            <div className="space-y-1">
              <label className="text-[12.5px] font-medium text-primary-text">Field</label>
              <select
                value={ruleField}
                onChange={(e) => setRuleField(e.target.value as RuleMatchField)}
                className="h-[var(--control-h)] w-full rounded-sm border border-border-input bg-surface px-2 text-[13px]"
              >
                <option value="NARRATION">Narration</option>
                <option value="REFERENCE">Reference / UTR</option>
                <option value="ANY">Any</option>
              </select>
            </div>
            <div className="space-y-1">
              <label className="text-[12.5px] font-medium text-primary-text">Operator</label>
              <select
                value={ruleOperator}
                onChange={(e) => setRuleOperator(e.target.value as RuleMatchOperator)}
                className="h-[var(--control-h)] w-full rounded-sm border border-border-input bg-surface px-2 text-[13px]"
              >
                <option value="CONTAINS">Contains</option>
                <option value="STARTS_WITH">Starts With</option>
                <option value="EXACT">Exact</option>
                <option value="REGEX">Regex</option>
              </select>
            </div>
          </div>

          <Input
            label="Match Pattern"
            placeholder="e.g. NEFT CHARGES"
            value={rulePattern}
            onChange={(e) => setRulePattern(e.target.value)}
            required
          />

          <div className="space-y-1.5">
            <label className="text-[13px] font-medium text-primary-text">Target Ledger</label>
            <LedgerCombobox
              ledgers={ledgers}
              valueField="id"
              value={ruleTargetLedgerId}
              onChange={(v) => setRuleTargetLedgerId(typeof v === 'number' ? v : null)}
              placeholder="Select offset expense/income ledger..."
            />
          </div>

          <div className="grid grid-cols-2 gap-3">
            <Input
              label="Optional GST Rate (%)"
              placeholder="e.g. 18"
              value={ruleGstRate}
              onChange={(e) => setRuleGstRate(e.target.value)}
            />
            <Input
              label="Narration Template"
              placeholder="Optional override"
              value={ruleNarrationTpl}
              onChange={(e) => setRuleNarrationTpl(e.target.value)}
            />
          </div>

          <div className="flex justify-end gap-2 border-t border-border-subtle pt-3">
            <Button type="button" variant="secondary" onClick={() => setRuleDrawerOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" variant="primary" loading={createRule.isPending}>
              Save Rule
            </Button>
          </div>
        </form>
      </Drawer>

      {/* ---------------- DRY-RUN PREVIEW DRAWER ---------------- */}
      <Drawer
        open={dryRunOpen}
        onClose={() => setDryRunOpen(false)}
        title={`Dry-Run Match Preview (${dryRunPreviews.length} matched)`}
        subtitle="Review exact rule explanations before approving batch posting & reconciliation."
        widthClassName="max-w-2xl"
      >
        <div className="space-y-3">
          {dryRunPreviews.length === 0 ? (
            <EmptyState
              title="No unreconciled bank lines matched"
              description="Adjust rule patterns or import bank statement lines first."
            />
          ) : (
            <>
              <div className="space-y-2 max-h-[420px] overflow-y-auto">
                {dryRunPreviews.map((p) => (
                  <div
                    key={p.statement_line_id}
                    className="rounded-md border border-border-subtle bg-surface px-3 py-2.5 text-[12.5px] space-y-1"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-semibold text-primary-text">
                        {formatDisplayDate(p.txn_date)} · {p.narration}
                      </span>
                      <span className="code-mono font-semibold text-primary-text">
                        {formatCurrency(p.amount)}
                      </span>
                    </div>
                    <p className="text-accent font-medium">{p.explanation}</p>
                  </div>
                ))}
              </div>
              <div className="flex justify-end gap-2 border-t border-border-subtle pt-3">
                <Button type="button" variant="secondary" onClick={() => setDryRunOpen(false)}>
                  Close
                </Button>
                <Button
                  type="button"
                  variant="primary"
                  loading={applyRuleBatch.isPending}
                  onClick={() => void handleApplyDryRunBatch()}
                >
                  Approve &amp; Reconcile Batch ({dryRunPreviews.length})
                </Button>
              </div>
            </>
          )}
        </div>
      </Drawer>

      {/* ---------------- NEW RECURRING TEMPLATE DRAWER ---------------- */}
      <Drawer
        open={recDrawerOpen}
        onClose={() => setRecDrawerOpen(false)}
        title="New Recurring Voucher Template"
        subtitle="Uses exact month-end clamping and deterministic idempotency keys."
        widthClassName="max-w-2xl"
      >
        <form onSubmit={handleCreateRecurring} className="space-y-3.5">
          {recError ? (
            <div
              role="alert"
              className="rounded-md border border-[var(--status-danger-border)] bg-danger-bg px-3 py-2 text-[12.5px] text-danger"
            >
              {recError}
            </div>
          ) : null}

          <div className="grid grid-cols-2 gap-3">
            <Input
              label="Template Name"
              placeholder="e.g. Monthly Warehouse Rent"
              value={recName}
              onChange={(e) => setRecName(e.target.value)}
              required
            />
            <div className="space-y-1">
              <label className="text-[12.5px] font-medium text-primary-text">Voucher Type</label>
              <select
                value={recVtype}
                onChange={(e) =>
                  setRecVtype(
                    e.target.value as 'JOURNAL' | 'PAYMENT' | 'RECEIPT' | 'SALES' | 'PURCHASE',
                  )
                }
                className="h-[var(--control-h)] w-full rounded-sm border border-border-input bg-surface px-2 text-[13px]"
              >
                <option value="JOURNAL">Journal</option>
                <option value="PAYMENT">Payment</option>
                <option value="RECEIPT">Receipt</option>
              </select>
            </div>
          </div>

          <div className="grid grid-cols-3 gap-2">
            <div className="space-y-1">
              <label className="text-[12.5px] font-medium text-primary-text">Frequency</label>
              <select
                value={recFreq}
                onChange={(e) => setRecFreq(e.target.value as RecurringFrequency)}
                className="h-[var(--control-h)] w-full rounded-sm border border-border-input bg-surface px-2 text-[13px]"
              >
                <option value="MONTHLY">Monthly</option>
                <option value="QUARTERLY">Quarterly</option>
                <option value="ANNUAL">Annual</option>
                <option value="WEEKLY">Weekly</option>
                <option value="DAILY">Daily</option>
              </select>
            </div>
            <Input
              label="Day of Month"
              type="number"
              value={recDom}
              onChange={(e) => setRecDom(e.target.value)}
            />
            <Input
              label="Start Date"
              type="date"
              value={recStartDate}
              onChange={(e) => setRecStartDate(e.target.value)}
            />
          </div>

          <Input
            label="Narration"
            placeholder="e.g. Monthly Noida warehouse rent accrual"
            value={recNarration}
            onChange={(e) => setRecNarration(e.target.value)}
          />

          <div className="space-y-2 border-t border-border-subtle pt-3">
            <div className="flex items-center justify-between">
              <span className="text-[13px] font-semibold text-primary-text">
                Double-Entry Lines
              </span>
              <Badge
                variant={recTotals.balanced ? 'success' : 'danger'}
                icon={false}
              >
                {recTotals.balanced
                  ? `Balanced ${formatCurrency(recTotals.dr)}`
                  : `Dr ${formatCurrency(recTotals.dr)} != Cr ${formatCurrency(recTotals.cr)}`}
              </Badge>
            </div>

            {recLines.map((ln, idx) => (
              <div key={idx} className="grid grid-cols-12 gap-2 items-center">
                <div className="col-span-6">
                  <LedgerCombobox
                    ledgers={ledgers}
                    valueField="id"
                    value={ln.ledger_id}
                    compact
                    onChange={(v) =>
                      setRecLines((prev) =>
                        prev.map((row, rIdx) =>
                          rIdx === idx
                            ? { ...row, ledger_id: typeof v === 'number' ? v : null }
                            : row,
                        ),
                      )
                    }
                    placeholder="Select ledger..."
                  />
                </div>
                <div className="col-span-3">
                  <Input
                    type="text"
                    numeric
                    placeholder="Dr"
                    value={ln.debit}
                    onChange={(e) =>
                      setRecLines((prev) =>
                        prev.map((row, rIdx) =>
                          rIdx === idx ? { ...row, debit: e.target.value } : row,
                        ),
                      )
                    }
                  />
                </div>
                <div className="col-span-3">
                  <Input
                    type="text"
                    numeric
                    placeholder="Cr"
                    value={ln.credit}
                    onChange={(e) =>
                      setRecLines((prev) =>
                        prev.map((row, rIdx) =>
                          rIdx === idx ? { ...row, credit: e.target.value } : row,
                        ),
                      )
                    }
                  />
                </div>
              </div>
            ))}
          </div>

          <label className="flex items-center gap-2 text-[13px] text-primary-text cursor-pointer">
            <input
              type="checkbox"
              checked={recAutoPost}
              onChange={(e) => setRecAutoPost(e.target.checked)}
              className="h-4 w-4 accent-[var(--accent-primary)]"
            />
            <span>Auto-post generated vouchers (leave unchecked to review as DRAFT first)</span>
          </label>

          <div className="flex justify-end gap-2 border-t border-border-subtle pt-3">
            <Button type="button" variant="secondary" onClick={() => setRecDrawerOpen(false)}>
              Cancel
            </Button>
            <Button
              type="submit"
              variant="primary"
              disabled={!recTotals.balanced}
              loading={createRecurring.isPending}
            >
              Save Template
            </Button>
          </div>
        </form>
      </Drawer>
    </div>
  )
}
