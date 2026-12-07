import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Controller, useFieldArray, useForm, useWatch } from 'react-hook-form'
import { zodResolver } from '@hookform/resolvers/zod'
import { z } from 'zod'
import { AlertCircle, CheckCircle2, Copy, ExternalLink, History, MessageCircle, Plus, ShieldAlert, Trash2, XCircle } from 'lucide-react'
import { cn } from '../../lib/cn'
import {
  absBigInt,
  DECIMAL_INPUT_REGEX,
  fromScaledInt,
  toScaledInt,
} from '../../lib/decimal'
import { buildGstr2bVendorChaserText, buildWhatsAppChaserUrl } from '../../lib/chaser'
import { formatCurrency } from '../../lib/format'
import type { LedgerDTO, VoucherDTO } from '../../lib/api'
import {
  VOUCHER_TYPE_META,
  VOUCHER_TYPE_ORDER,
  type VoucherType,
} from '../../lib/dummyData'
import { useCompanyContext, useCreateVoucher, useLedgers, useUpdateVoucher } from '../../hooks/useAccounting'
import { useVendorGrades } from '../../hooks/useIndiaTax'
import { Badge } from '../../components/ui/Badge'
import { VendorGradeBadge } from '../../components/ui/VendorGradeBadge'
import { Button } from '../../components/ui/Button'
import { Drawer } from '../../components/ui/Drawer'
import { Input } from '../../components/ui/Input'
import { Kbd } from '../../components/ui/Kbd'
import { LedgerCombobox } from '../../components/ui/LedgerCombobox'
import { CreateLedgerDrawer } from '../accounting/CreateLedgerDrawer'

export const QUICK_VOUCHER_FORM_ID = 'ledgerprime-quick-voucher-form'

const decimalAmountSchema = z
  .string()
  .trim()
  .refine(
    (val) => val === '' || DECIMAL_INPUT_REGEX.test(val),
    'Enter valid amount (max 4 decimals)',
  )

const voucherLineSchema = z
  .object({
    accountCode: z.string().min(1, 'Select a ledger'),
    debit: decimalAmountSchema,
    credit: decimalAmountSchema,
  })
  .refine(
    (line) => {
      const dr = toScaledInt(line.debit)
      const cr = toScaledInt(line.credit)
      return (dr > 0n && cr === 0n) || (cr > 0n && dr === 0n)
    },
    {
      message: 'Each line must have either Debit or Credit (> 0.00), not both.',
      path: ['debit'],
    },
  )

const quickVoucherSchema = z
  .object({
    voucherDate: z.string().min(1, 'Date is required'),
    voucherNo: z.string().trim().max(40).optional(),
    referenceNo: z.string().trim().max(64).optional(),
    narration: z.string().trim().min(1, 'Narration is required').max(500),
    editReason: z.string().trim().max(255).optional(),
    lines: z.array(voucherLineSchema).min(2, 'At least 2 ledger lines are required'),
  })
  .refine(
    (form) => {
      const totalDr = form.lines.reduce((acc, ln) => acc + toScaledInt(ln.debit), 0n)
      const totalCr = form.lines.reduce((acc, ln) => acc + toScaledInt(ln.credit), 0n)
      return totalDr > 0n && totalDr === totalCr
    },
    {
      message: 'Total Debit must equal Total Credit and exceed ₹0.00',
      path: ['lines'],
    },
  )

type QuickVoucherInput = z.input<typeof quickVoucherSchema>
type QuickVoucherOutput = z.output<typeof quickVoucherSchema>

export interface QuickVoucherDrawerProps {
  open: boolean
  voucherType: VoucherType
  editingVoucher?: VoucherDTO | null
  onChangeVoucherType: (type: VoucherType) => void
  onClose: () => void
  onVoucherPosted: (voucher: VoucherDTO, isEdit?: boolean) => void
  onEditInInvoiceBuilder?: (invoiceId: number) => void
  onOpenEditLog?: (voucher: VoucherDTO) => void
  onNotify?: (message: string) => void
}

export function QuickVoucherDrawer({
  open,
  voucherType,
  editingVoucher = null,
  onChangeVoucherType,
  onClose,
  onVoucherPosted,
  onEditInInvoiceBuilder,
  onOpenEditLog,
  onNotify,
}: QuickVoucherDrawerProps) {
  const isEditMode = Boolean(editingVoucher)
  const isInvoiceBacked = Boolean(editingVoucher?.invoice_id)
  const voucherVersion = editingVoucher?.version_seq ?? 1
  const meta = VOUCHER_TYPE_META[voucherType]
  const companyQuery = useCompanyContext()
  const ledgersQuery = useLedgers()
  const vendorGradesQuery = useVendorGrades()
  const createVoucher = useCreateVoucher()
  const updateVoucher = useUpdateVoucher()
  const [serverError, setServerError] = useState<string | null>(null)
  const [createLedgerOpen, setCreateLedgerOpen] = useState(false)
  const [createLedgerInitialName, setCreateLedgerInitialName] = useState('')
  const [createLedgerTargetLine, setCreateLedgerTargetLine] = useState<number | null>(null)
  const [recentlyCreatedLedgers, setRecentlyCreatedLedgers] = useState<LedgerDTO[]>([])

  const ledgers = useMemo(() => {
    const base = ledgersQuery.data ?? []
    if (recentlyCreatedLedgers.length === 0) return base
    const existingIds = new Set(base.map((l) => l.id))
    const extra = recentlyCreatedLedgers.filter((l) => !existingIds.has(l.id))
    return extra.length > 0 ? [...base, ...extra] : base
  }, [ledgersQuery.data, recentlyCreatedLedgers])

  const handleClose = useCallback(() => {
    setServerError(null)
    setCreateLedgerOpen(false)
    onClose()
  }, [onClose])

  const handleChangeVoucherType = useCallback(
    (type: VoucherType) => {
      setServerError(null)
      onChangeVoucherType(type)
    },
    [onChangeVoucherType],
  )

  const {
    register,
    control,
    handleSubmit,
    reset,
    setValue,
    setError,
    formState: { errors },
  } = useForm<QuickVoucherInput, unknown, QuickVoucherOutput>({
    resolver: zodResolver(quickVoucherSchema),
    mode: 'onChange',
    defaultValues: {
      voucherDate: '2026-11-27',
      voucherNo: '',
      referenceNo: '',
      narration: '',
      editReason: '',
      lines: [
        { accountCode: meta.defaultDebitCode, debit: '', credit: '' },
        { accountCode: meta.defaultCreditCode, debit: '', credit: '' },
      ],
    },
  })

  const { fields, append, remove } = useFieldArray({ control, name: 'lines' })
  const rawWatchedLines = useWatch({ control, name: 'lines' })
  const watchedLines = useMemo(() => rawWatchedLines ?? [], [rawWatchedLines])

  const prevOpenRef = useRef(false)
  const prevVoucherTypeRef = useRef<VoucherType>(voucherType)
  const prevEditIdRef = useRef<number | null>(null)

  useEffect(() => {
    const justOpened = open && !prevOpenRef.current
    const switchedTypeWhileOpen = open && prevVoucherTypeRef.current !== voucherType
    const switchedEditId = open && prevEditIdRef.current !== (editingVoucher?.id ?? null)
    prevOpenRef.current = open
    prevVoucherTypeRef.current = voucherType
    prevEditIdRef.current = open ? (editingVoucher?.id ?? null) : null

    if (!open) return

    if (editingVoucher && (justOpened || switchedEditId)) {
      reset({
        voucherDate: editingVoucher.voucher_date,
        voucherNo: editingVoucher.voucher_number,
        referenceNo: editingVoucher.reference_no ?? '',
        narration: editingVoucher.narration,
        editReason: '',
        lines: editingVoucher.lines.map((ln) => ({
          accountCode: ln.ledger_code,
          debit: toScaledInt(ln.debit_amount) > 0n ? ln.debit_amount : '',
          credit: toScaledInt(ln.credit_amount) > 0n ? ln.credit_amount : '',
        })),
      })
      return
    }

    if (editingVoucher) return

    const typeMeta = VOUCHER_TYPE_META[voucherType]
    const hasCode = (code: string) => ledgers.some((l) => l.code === code)
    const drCode = hasCode(typeMeta.defaultDebitCode)
      ? typeMeta.defaultDebitCode
      : ledgers[0]?.code ?? ''
    const crCode = hasCode(typeMeta.defaultCreditCode)
      ? typeMeta.defaultCreditCode
      : ledgers[1]?.code ?? ''

    const hasAnyAmounts = watchedLines.some(
      (l) => toScaledInt(l?.debit) > 0n || toScaledInt(l?.credit) > 0n,
    )
    if ((justOpened || switchedTypeWhileOpen || switchedEditId) && !hasAnyAmounts) {
      reset({
        voucherDate: '2026-11-27',
        voucherNo: '',
        referenceNo: '',
        narration: '',
        editReason: '',
        lines: [
          { accountCode: drCode, debit: '', credit: '' },
          { accountCode: crCode, debit: '', credit: '' },
        ],
      })
      return
    }

    if (
      ledgers.length > 0 &&
      watchedLines.length >= 2 &&
      !watchedLines[0]?.accountCode &&
      !watchedLines[1]?.accountCode &&
      !hasAnyAmounts
    ) {
      setValue('lines.0.accountCode', drCode)
      setValue('lines.1.accountCode', crCode)
    }
    // Intentionally triggers on drawer open, voucherType switch, or initial ledgers load
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, voucherType, editingVoucher?.id, ledgers.length])

  // Bind Alt+C inside QuickVoucherDrawer to open inline + New Ledger drawer
  useEffect(() => {
    if (!open || createLedgerOpen) return
    const handleAltC = (event: KeyboardEvent) => {
      if (
        event.altKey &&
        !event.ctrlKey &&
        !event.metaKey &&
        (event.key.toLowerCase() === 'c' || event.code === 'KeyC')
      ) {
        const topGlobalOverlay = document.querySelector(
          '[aria-label="Go-To Command Palette"], [aria-labelledby="shortcut-sheet-title"]',
        )
        if (topGlobalOverlay) return
        event.preventDefault()
        event.stopPropagation()
        setCreateLedgerInitialName('')
        setCreateLedgerTargetLine(null)
        setCreateLedgerOpen(true)
      }
    }
    document.addEventListener('keydown', handleAltC)
    return () => document.removeEventListener('keydown', handleAltC)
  }, [open, createLedgerOpen])

  const { totalDebit, totalCredit, difference, isBalanced } = useMemo(() => {
    const dr = watchedLines.reduce((sum, ln) => sum + toScaledInt(ln?.debit), 0n)
    const cr = watchedLines.reduce((sum, ln) => sum + toScaledInt(ln?.credit), 0n)
    const diff = absBigInt(dr - cr)
    return {
      totalDebit: dr,
      totalCredit: cr,
      difference: diff,
      isBalanced: dr > 0n && dr === cr,
    }
  }, [watchedLines])

  const paymentVendorRisk = useMemo(() => {
    if (voucherType !== 'PAYMENT') return null
    const gradeList = vendorGradesQuery.data?.vendors ?? []
    if (gradeList.length === 0) return null
    const gradeByLedgerId = new Map(gradeList.map((v) => [v.vendor_ledger_id, v]))
    const ledgerByCode = new Map(ledgers.map((l) => [l.code, l]))
    for (const ln of watchedLines) {
      if (!ln?.accountCode) continue
      const drAmt = toScaledInt(ln.debit)
      if (drAmt <= 0n && watchedLines.some((x) => toScaledInt(x?.debit) > 0n)) continue
      const ldg = ledgerByCode.get(ln.accountCode)
      if (!ldg) continue
      const vg = gradeByLedgerId.get(ldg.id)
      if (vg && (vg.grade === 'C' || vg.grade === 'HOLD_RISK' || Number(vg.gst_at_risk) > 0)) {
        return vg
      }
    }
    return null
  }, [ledgers, vendorGradesQuery.data?.vendors, voucherType, watchedLines])

  const onSubmit = async (data: QuickVoucherOutput) => {
    setServerError(null)
    if (editingVoucher) {
      if (editingVoucher.status === 'POSTED' && (!data.editReason || data.editReason.trim().length < 3)) {
        setError('editReason', {
          message: 'Reason for edit (min 3 characters) is required for MCA Edit Log.',
        })
        return
      }
      try {
        const updated = await updateVoucher.mutateAsync({
          voucherId: editingVoucher.id,
          payload: {
            expected_version_seq: voucherVersion,
            edit_reason: data.editReason?.trim() ?? '',
            voucher_date: data.voucherDate,
            reference_no: data.referenceNo?.trim() || null,
            narration: data.narration,
            lines: data.lines.map((ln) => ({
              account_code: ln.accountCode,
              debit_amount: fromScaledInt(toScaledInt(ln.debit), 4),
              credit_amount: fromScaledInt(toScaledInt(ln.credit), 4),
            })),
          },
        })
        onVoucherPosted(updated, true)
        handleClose()
      } catch (err) {
        setServerError(err instanceof Error ? err.message : 'Failed to update voucher.')
      }
      return
    }

    try {
      const created = await createVoucher.mutateAsync({
        voucher_type: voucherType,
        voucher_date: data.voucherDate,
        voucher_number: data.voucherNo?.trim() || null,
        reference_no: data.referenceNo?.trim() || null,
        narration: data.narration,
        status: 'POSTED',
        lines: data.lines.map((ln) => ({
          account_code: ln.accountCode,
          debit_amount: fromScaledInt(toScaledInt(ln.debit), 4),
          credit_amount: fromScaledInt(toScaledInt(ln.credit), 4),
        })),
      })
      reset({
        voucherDate: '2026-11-27',
        voucherNo: '',
        referenceNo: '',
        narration: '',
        editReason: '',
        lines: [
          { accountCode: meta.defaultDebitCode, debit: '', credit: '' },
          { accountCode: meta.defaultCreditCode, debit: '', credit: '' },
        ],
      })
      onVoucherPosted(created, false)
      handleClose()
    } catch (err) {
      setServerError(err instanceof Error ? err.message : 'Failed to post voucher.')
    }
  }

  const saveDisabledReason =
    totalDebit === 0n && totalCredit === 0n
      ? 'Enter at least one balanced Debit and Credit amount'
      : !isBalanced
        ? `Debit and Credit must balance: difference ${formatCurrency(difference)}`
        : undefined

  return (
    <>
      <Drawer
        open={open}
        onClose={handleClose}
      title={
        editingVoucher
          ? `Edit Voucher ${editingVoucher.voucher_number} (v${voucherVersion})`
          : `${meta.label} Voucher Entry`
      }
      subtitle={
        editingVoucher
          ? 'Audited in-place edit · Changes captured in tamper-evident MCA Rule 3(1) Edit Log'
          : 'Live FastAPI double-entry posting · Switch type with F4–F9 or Alt+4–9'
      }
      headerExtra={
        isEditMode && editingVoucher ? (
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Badge variant="accent" icon={false}>
                {editingVoucher.voucher_type}
              </Badge>
              <Badge variant="neutral" icon={false}>
                v{voucherVersion}
              </Badge>
            </div>
            {onOpenEditLog ? (
              <Button
                type="button"
                variant="secondary"
                size="sm"
                shortcut="Alt+Q"
                leftIcon={<History className="h-3.5 w-3.5" strokeWidth={1.75} />}
                onClick={() => onOpenEditLog(editingVoucher)}
              >
                View Edit Log
              </Button>
            ) : null}
          </div>
        ) : (
          <div
            role="tablist"
            aria-label="Voucher Type Switcher"
            className="flex flex-wrap gap-1.5"
          >
            {VOUCHER_TYPE_ORDER.map((type) => {
              const item = VOUCHER_TYPE_META[type]
              const active = type === voucherType
              return (
                <button
                  key={type}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => handleChangeVoucherType(type)}
                  className={cn(
                    'inline-flex h-9 items-center gap-1.5 rounded-md border px-2.5 text-[13px] font-medium transition-colors duration-[var(--dur-fast)] cursor-pointer',
                    active
                      ? 'border-accent bg-accent text-accent-foreground'
                      : 'border-border-input bg-surface text-primary-text hover:bg-muted',
                  )}
                >
                  <span>{item.label}</span>
                  <Kbd variant={active ? 'on-accent' : 'default'} revealOnHover>
                    {item.shortKey}
                  </Kbd>
                </button>
              )
            })}
          </div>
        )
      }
      footer={
        isInvoiceBacked && editingVoucher?.invoice_id ? (
          <div className="flex flex-wrap items-center justify-between gap-2">
            <Button variant="secondary" onClick={handleClose}>
              Close
            </Button>
            {onEditInInvoiceBuilder ? (
              <Button
                variant="primary"
                leftIcon={<ExternalLink className="h-4 w-4" strokeWidth={1.75} />}
                onClick={() => {
                  const invId = editingVoucher.invoice_id!
                  handleClose()
                  onEditInInvoiceBuilder(invId)
                }}
              >
                Edit in Invoice Builder
              </Button>
            ) : null}
          </div>
        ) : (
        <div className="space-y-3">
          {paymentVendorRisk ? (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-[var(--status-warning-border)] bg-warning-bg px-3 py-2 text-[12px]">
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                <ShieldAlert className="h-4 w-4 shrink-0 text-warning" />
                <VendorGradeBadge
                  grade={paymentVendorRisk.grade}
                  matchRate={paymentVendorRisk.match_rate}
                />
                <span className="font-medium text-primary-text">
                  {paymentVendorRisk.vendor_name}:{' '}
                  <span className="tabular-nums font-semibold">
                    {formatCurrency(paymentVendorRisk.gst_at_risk)}
                  </span>{' '}
                  ITC at risk in GSTR-2B
                </span>
              </div>
              <div className="flex items-center gap-1.5">
                {(() => {
                  const msg = buildGstr2bVendorChaserText({
                    companyName: companyQuery.data?.name ?? 'Our Team',
                    vendorName: paymentVendorRisk.vendor_name,
                    missingInvoices: paymentVendorRisk.missing_invoices.map((m) => ({
                      invoiceNumber: m.supplier_invoice_no || m.invoice_number,
                      invoiceDate: m.invoice_date,
                      gstAmount: m.gst_at_risk,
                      issueType: m.issue_type,
                    })),
                    totalGstAtRisk: paymentVendorRisk.gst_at_risk,
                  })
                  return (
                    <>
                      <a
                        href={buildWhatsAppChaserUrl(paymentVendorRisk.party_phone, msg)}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex h-6 items-center gap-1 rounded-[var(--radius-sm)] border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2 text-[11px] font-medium text-[var(--text-primary)] hover:bg-[var(--bg-surface-hover)]"
                      >
                        <MessageCircle className="h-3 w-3 text-[var(--status-success-fg)]" />
                        WhatsApp
                      </a>
                      <button
                        type="button"
                        onClick={() => {
                          void navigator.clipboard.writeText(msg)
                          onNotify?.('ITC holdback reminder copied to clipboard.')
                        }}
                        className="inline-flex h-6 items-center gap-1 rounded-[var(--radius-sm)] border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2 text-[11px] font-medium text-[var(--text-primary)] hover:bg-[var(--bg-surface-hover)] cursor-pointer"
                      >
                        <Copy className="h-3 w-3" />
                        Copy
                      </button>
                    </>
                  )
                })()}
              </div>
            </div>
          ) : null}

          <div className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-border-subtle bg-canvas px-3.5 py-2.5">
            <div className="flex flex-wrap items-center gap-4 text-[13px]">
              <div>
                <span className="text-muted-text">Total Debit: </span>
                <span className="tabular-mono font-semibold text-primary-text">
                  {formatCurrency(totalDebit)}
                </span>
              </div>
              <div>
                <span className="text-muted-text">Total Credit: </span>
                <span className="tabular-mono font-semibold text-primary-text">
                  {formatCurrency(totalCredit)}
                </span>
              </div>
            </div>

            {isBalanced ? (
              <Badge
                variant="success"
                icon={<CheckCircle2 className="h-3.5 w-3.5 shrink-0" strokeWidth={2} />}
              >
                Balanced
              </Badge>
            ) : (
              <Badge
                variant="danger"
                icon={<XCircle className="h-3.5 w-3.5 shrink-0" strokeWidth={2} />}
              >
                {totalDebit === 0n && totalCredit === 0n
                  ? 'Enter Amounts'
                  : `Out of Balance: ${formatCurrency(difference)}`}
              </Badge>
            )}
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2">
            <Button variant="secondary" onClick={handleClose}>
              Cancel
            </Button>
            <Button
              type="submit"
              form={QUICK_VOUCHER_FORM_ID}
              variant="primary"
              loading={createVoucher.isPending || updateVoucher.isPending}
              disabled={!isBalanced || ledgersQuery.isLoading}
              title={saveDisabledReason}
              shortcut="Ctrl+Enter"
              revealShortcutOnHover
            >
              {isEditMode ? 'Save Audited Edit' : 'Post Balanced Voucher'}
            </Button>
          </div>
        </div>
        )
      }
    >
      {isInvoiceBacked && editingVoucher?.invoice_id ? (
        <div className="rounded-md border border-[var(--status-warning-border)] bg-warning-bg p-4 space-y-3 text-[13px] text-primary-text">
          <div className="flex items-start gap-2.5">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-warning" strokeWidth={2} />
            <div className="space-y-1">
              <p className="font-semibold">
                Invoice-Backed Voucher ({editingVoucher.voucher_number})
              </p>
              <p className="text-muted-text">
                This journal entry is automatically synchronized with a GST Invoice, Perpetual FIFO/WAC
                Inventory lots, and TDS deductions. Direct GL line edits are locked to prevent GST or
                stock drift.
              </p>
            </div>
          </div>
          {onEditInInvoiceBuilder ? (
            <Button
              variant="primary"
              size="sm"
              leftIcon={<ExternalLink className="h-3.5 w-3.5" strokeWidth={1.75} />}
              onClick={() => {
                const invId = editingVoucher.invoice_id!
                handleClose()
                onEditInInvoiceBuilder(invId)
              }}
            >
              Edit in Invoice Builder
            </Button>
          ) : null}
        </div>
      ) : (
      <form
        id={QUICK_VOUCHER_FORM_ID}
        onSubmit={handleSubmit(onSubmit)}
        className="space-y-5"
        noValidate
      >
        {serverError ? (
          <div
            role="alert"
            className="flex items-start gap-2 rounded-md border border-[var(--status-danger-border)] bg-danger-bg px-3.5 py-2.5 text-[13px] font-medium text-danger"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" strokeWidth={1.75} aria-hidden="true" />
            <span>{serverError}</span>
          </div>
        ) : null}

        <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-3">
          <Input
            label="Voucher Date"
            type="date"
            error={errors.voucherDate?.message}
            {...register('voucherDate')}
          />
          <Input
            label={isEditMode ? 'Voucher # (Immutable)' : 'Voucher # (Optional)'}
            placeholder="Auto-generated"
            disabled={isEditMode}
            className="tabular-mono"
            error={errors.voucherNo?.message}
            {...register('voucherNo')}
          />
          <Input
            label="Ref / Cheque / UTR"
            placeholder="Optional"
            className="tabular-mono"
            error={errors.referenceNo?.message}
            {...register('referenceNo')}
          />
        </div>

        <div className="space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="type-h3">Ledger Entries (Dr / Cr)</h3>
            <div className="flex items-center gap-2">
              <Button
                type="button"
                variant="ghost"
                size="md"
                onClick={() => {
                  setCreateLedgerInitialName('')
                  setCreateLedgerTargetLine(null)
                  setCreateLedgerOpen(true)
                }}
                leftIcon={<Plus className="h-3.5 w-3.5" strokeWidth={2} />}
                shortcut="Alt+C"
                className="px-2.5 text-[13px] text-accent hover:bg-muted"
              >
                New Ledger
              </Button>
              <Button
                variant="secondary"
                size="md"
                onClick={() => append({ accountCode: '', debit: '', credit: '' })}
                leftIcon={<Plus className="h-3.5 w-3.5" strokeWidth={2} />}
              >
                Add Line
              </Button>
            </div>
          </div>

          <div className="rounded-md border border-border-subtle bg-canvas p-3 space-y-3">
            <div className="hidden sm:grid sm:grid-cols-12 sm:gap-2 px-1 text-[11px] font-semibold uppercase tracking-[0.04em] text-muted-text">
              <div className="col-span-5">Ledger Account</div>
              <div className="col-span-3 text-right">Debit (₹)</div>
              <div className="col-span-3 text-right">Credit (₹)</div>
              <div className="col-span-1 text-right">Del</div>
            </div>

            {fields.map((field, index) => {
              const lineErr = errors.lines?.[index]
              return (
                <div
                  key={field.id}
                  className="grid grid-cols-1 gap-2.5 rounded-md border border-border-subtle bg-surface p-2.5 sm:grid-cols-12 sm:items-start sm:border-0 sm:bg-transparent sm:p-0"
                >
                  <div className="sm:col-span-5">
                    <label
                      htmlFor={`line-account-${index}`}
                      className="mb-1 block text-[12px] font-medium text-muted-text sm:sr-only"
                    >
                      Ledger Account #{index + 1}
                    </label>
                    <Controller
                      control={control}
                      name={`lines.${index}.accountCode`}
                      render={({ field: lineField }) => (
                        <LedgerCombobox
                          id={`line-account-${index}`}
                          ariaLabel={`Ledger Account #${index + 1}`}
                          ledgers={ledgers}
                          valueField="code"
                          value={lineField.value || null}
                          disabled={ledgersQuery.isLoading}
                          error={lineErr?.accountCode?.message}
                          placeholder={
                            ledgersQuery.isLoading ? 'Loading ledgers...' : 'Search ledger...'
                          }
                          onChange={(nextVal) =>
                            lineField.onChange(nextVal ? String(nextVal) : '')
                          }
                          onCreateNew={(typed) => {
                            setCreateLedgerInitialName(typed)
                            setCreateLedgerTargetLine(index)
                            setCreateLedgerOpen(true)
                          }}
                          createNewLabel="New Ledger"
                        />
                      )}
                    />
                    {lineErr?.accountCode ? (
                      <p className="mt-1 text-[11px] text-danger">
                        {lineErr.accountCode.message}
                      </p>
                    ) : null}
                  </div>

                  <div className="grid grid-cols-2 gap-2 sm:col-span-6 sm:grid-cols-6">
                    <div className="sm:col-span-3">
                      <Input
                        aria-label={`Line ${index + 1} Debit`}
                        placeholder="0.00"
                        inputMode="decimal"
                        numeric
                        error={lineErr?.debit?.message}
                        {...register(`lines.${index}.debit`, {
                          onChange: (e) => {
                            if (toScaledInt(e.target.value) > 0n) {
                              setValue(`lines.${index}.credit`, '', { shouldValidate: true })
                            }
                          },
                        })}
                      />
                    </div>
                    <div className="sm:col-span-3">
                      <Input
                        aria-label={`Line ${index + 1} Credit`}
                        placeholder="0.00"
                        inputMode="decimal"
                        numeric
                        error={lineErr?.credit?.message}
                        {...register(`lines.${index}.credit`, {
                          onChange: (e) => {
                            if (toScaledInt(e.target.value) > 0n) {
                              setValue(`lines.${index}.debit`, '', { shouldValidate: true })
                            }
                          },
                        })}
                      />
                    </div>
                  </div>

                  <div className="flex justify-end sm:col-span-1">
                    <button
                      type="button"
                      disabled={fields.length <= 2}
                      onClick={() => remove(index)}
                      aria-label={`Remove line ${index + 1}`}
                      title={
                        fields.length <= 2
                          ? 'Double-entry requires at least 2 lines'
                          : 'Remove line'
                      }
                      className="flex h-[var(--control-h)] w-10 items-center justify-center rounded-sm border border-transparent text-muted-text hover:bg-danger-bg hover:text-danger disabled:cursor-not-allowed disabled:opacity-35 cursor-pointer"
                    >
                      <Trash2 className="h-4 w-4" strokeWidth={1.75} />
                    </button>
                  </div>
                </div>
              )
            })}
          </div>

          {errors.lines?.root?.message ? (
            <p
              role="alert"
              className="flex items-center gap-1.5 rounded-md border border-[var(--status-danger-border)] bg-danger-bg px-3 py-2 text-[12px] font-medium text-danger"
            >
              <AlertCircle className="h-4 w-4 shrink-0" strokeWidth={1.75} />
              <span>{errors.lines.root.message}</span>
            </p>
          ) : null}
        </div>

        <Input
          label="Narration"
          placeholder="e.g. Being payment made via NEFT against invoice #..."
          error={errors.narration?.message}
          {...register('narration')}
        />

        {isEditMode ? (
          <Input
            label="Reason for Edit (MCA Edit Log)"
            placeholder="e.g. Corrected bank ledger or updated reference number (min 3 chars)"
            error={errors.editReason?.message}
            {...register('editReason')}
          />
        ) : null}
      </form>
      )}
    </Drawer>

      <CreateLedgerDrawer
        open={createLedgerOpen}
        onClose={() => {
          setCreateLedgerOpen(false)
          setCreateLedgerTargetLine(null)
          setCreateLedgerInitialName('')
        }}
        preset="ALL"
        initialName={createLedgerInitialName}
        zIndexClassName="z-[var(--z-modal)]"
        onCreated={(ledger) => {
          setRecentlyCreatedLedgers((prev) =>
            prev.some((l) => l.id === ledger.id) ? prev : [...prev, ledger],
          )
          if (createLedgerTargetLine !== null) {
            setValue(`lines.${createLedgerTargetLine}.accountCode`, ledger.code, {
              shouldValidate: true,
            })
            return
          }
          const emptyIdx = watchedLines.findIndex((ln) => !ln?.accountCode)
          if (emptyIdx >= 0) {
            setValue(`lines.${emptyIdx}.accountCode`, ledger.code, { shouldValidate: true })
          }
        }}
        onNotify={onNotify}
      />
    </>
  )
}
