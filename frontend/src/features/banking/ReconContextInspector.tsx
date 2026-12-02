import { useMemo, useState } from 'react'
import { Controller, useFieldArray, useForm, useWatch } from 'react-hook-form'
import { zodResolver } from '@hookform/resolvers/zod'
import { z } from 'zod'
import {
  AlertCircle,
  Bot,
  Check,
  CheckCircle2,
  Copy,
  Eye,
  EyeOff,
  GitFork,
  Link2,
  Plus,
  Send,
  Sparkles,
  Trash2,
  Unlink2,
} from 'lucide-react'
import { cn } from '../../lib/cn'
import {
  absBigInt,
  DECIMAL_INPUT_REGEX,
  fromScaledInt,
  toScaledInt,
} from '../../lib/decimal'
import { formatCurrency, formatDisplayDate } from '../../lib/format'
import type {
  BankAccountDTO,
  BankStatementLineDTO,
  MatchCandidateDTO,
} from '../../lib/bankingApi'
import type { LedgerDTO } from '../../lib/api'
import { useLedgers } from '../../hooks/useAccounting'
import {
  useAllocateMatches,
  useMatchSuggestions,
  useQuickAddVoucher,
  useToggleIgnoreLine,
  useUnmatchAllocation,
} from '../../hooks/useBanking'
import { isManualOnlyRulesMode, useApplyRuleBatch } from '../../api/automation'
import { Badge, type BadgeVariant } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Card } from '../../components/ui/Card'
import { Input } from '../../components/ui/Input'
import { Kbd } from '../../components/ui/Kbd'
import { LedgerCombobox } from '../../components/ui/LedgerCombobox'

export type InspectorTabId = 'suggested' | 'split' | 'quick_add'

export const QUICK_ADD_RECON_FORM_ID = 'ledgerprime-quick-add-recon-form'

export interface ReconContextInspectorProps {
  account: BankAccountDTO
  selectedLine: BankStatementLineDTO | null
  activeTab: InspectorTabId
  onChangeTab: (tab: InspectorTabId) => void
  onNotify: (message: string) => void
}

function formatEditableScaled(scaled: bigint): string {
  return fromScaledInt(scaled, scaled % 100n === 0n ? 2 : 4)
}

function getScoreBadgeVariant(score: number): BadgeVariant {
  if (score >= 100) return 'success'
  if (score >= 60) return 'warning'
  return 'neutral'
}

// ---------------------------------------------------------------------------
// Split Allocation Form (Zod v4 + Scaled BigInt * 10000n)
// ---------------------------------------------------------------------------

const splitRowSchema = z.object({
  voucher_line_id: z.number(),
  voucher_number: z.string(),
  voucher_date: z.string(),
  counterparty_name: z.string(),
  book_remaining: z.string(),
  selected: z.boolean(),
  amount: z
    .string()
    .trim()
    .refine(
      (v) => v === '' || DECIMAL_INPUT_REGEX.test(v),
      'Invalid amount (max 4 decimals)',
    ),
})

function createSplitSchema(bankRemainingScaled: bigint) {
  return z
    .object({
      rows: z.array(splitRowSchema),
    })
    .superRefine((data, ctx) => {
      let totalSelected = 0n
      let selectedCount = 0
      data.rows.forEach((row, idx) => {
        if (!row.selected) return
        selectedCount += 1
        const amt = toScaledInt(row.amount)
        const maxBook = toScaledInt(row.book_remaining)
        if (amt <= 0n) {
          ctx.addIssue({
            code: 'custom',
            message: 'Allocation must exceed ₹0.00',
            path: ['rows', idx, 'amount'],
          })
        } else if (amt > maxBook) {
          ctx.addIssue({
            code: 'custom',
            message: `Exceeds open book amount (${formatCurrency(maxBook)})`,
            path: ['rows', idx, 'amount'],
          })
        }
        totalSelected += amt
      })

      if (selectedCount === 0) {
        ctx.addIssue({
          code: 'custom',
          message: 'Select at least one book voucher line to allocate.',
          path: ['rows'],
        })
      } else if (totalSelected > bankRemainingScaled) {
        ctx.addIssue({
          code: 'custom',
          message: `Allocated total (${formatCurrency(totalSelected)}) exceeds bank remaining (${formatCurrency(bankRemainingScaled)}).`,
          path: ['rows'],
        })
      }
    })
}

function SplitAllocationForm({
  statementLine,
  candidates,
  onNotify,
}: {
  statementLine: BankStatementLineDTO
  candidates: MatchCandidateDTO[]
  onNotify: (message: string) => void
}) {
  const allocateMatches = useAllocateMatches()
  const [serverError, setServerError] = useState<string | null>(null)
  const bankRemaining = toScaledInt(statementLine.remaining_amount)

  const splitSchema = useMemo(
    () => createSplitSchema(bankRemaining),
    [bankRemaining],
  )
  type SplitInput = z.input<typeof splitSchema>
  type SplitOutput = z.output<typeof splitSchema>

  const {
    register,
    control,
    handleSubmit,
    setValue,
    formState: { errors },
  } = useForm<SplitInput, unknown, SplitOutput>({
    resolver: zodResolver(splitSchema),
    mode: 'onChange',
    defaultValues: {
      rows: candidates.map((c) => {
        const bookRem = toScaledInt(c.remaining_amount)
        const defScaled = bankRemaining < bookRem ? bankRemaining : bookRem
        return {
          voucher_line_id: c.voucher_line_id,
          voucher_number: c.voucher_number,
          voucher_date: c.voucher_date,
          counterparty_name: c.counterparty_name,
          book_remaining: c.remaining_amount,
          selected: false,
          amount: formatEditableScaled(defScaled),
        }
      }),
    },
  })

  const { fields } = useFieldArray({ control, name: 'rows' })
  const watchedRows = useWatch({ control, name: 'rows' })

  const { allocatedNow, leftover, hasRowError, selectedCount } = useMemo(() => {
    const rows = watchedRows ?? []
    let sum = 0n
    let count = 0
    let rowInvalid = false
    for (const r of rows) {
      if (!r?.selected) continue
      count += 1
      const amt = toScaledInt(r.amount)
      const maxBook = toScaledInt(r.book_remaining)
      if (amt <= 0n || amt > maxBook) {
        rowInvalid = true
      }
      sum += amt
    }
    return {
      allocatedNow: sum,
      leftover: bankRemaining - sum,
      hasRowError: rowInvalid,
      selectedCount: count,
    }
  }, [watchedRows, bankRemaining])

  const isOverAllocated = allocatedNow > bankRemaining
  const canApply =
    selectedCount > 0 &&
    allocatedNow > 0n &&
    !isOverAllocated &&
    !hasRowError &&
    !allocateMatches.isPending

  const handleToggleRow = (idx: number, checked: boolean) => {
    setValue(`rows.${idx}.selected`, checked, { shouldValidate: true })
    if (checked) {
      const currentRows = watchedRows ?? []
      let otherSum = 0n
      currentRows.forEach((r, i) => {
        if (i !== idx && r?.selected) {
          otherSum += toScaledInt(r.amount)
        }
      })
      const availBank = bankRemaining > otherSum ? bankRemaining - otherSum : 0n
      const maxBook = toScaledInt(currentRows[idx]?.book_remaining)
      const fill = availBank > 0n ? (availBank < maxBook ? availBank : maxBook) : maxBook
      setValue(`rows.${idx}.amount`, formatEditableScaled(fill), {
        shouldValidate: true,
      })
    }
  }

  const onSubmitSplit = async (data: SplitOutput) => {
    setServerError(null)
    const allocations = data.rows
      .filter((r) => r.selected)
      .map((r) => ({
        voucher_line_id: r.voucher_line_id,
        matched_amount: fromScaledInt(toScaledInt(r.amount), 4),
      }))
    try {
      await allocateMatches.mutateAsync({
        statement_line_id: statementLine.id,
        allocations,
      })
      onNotify(
        `Applied ${allocations.length}-line split match (${formatCurrency(allocatedNow)})`,
      )
    } catch (err) {
      setServerError(
        err instanceof Error ? err.message : 'Failed to apply split allocation.',
      )
    }
  }

  if (candidates.length === 0) {
    return (
      <div className="rounded-md border border-border-subtle bg-muted px-4 py-6 text-center text-[13px] text-muted-text">
        No open mirror-polarity posted book vouchers exist for this bank ledger.
        Use <strong>Quick-Add Voucher</strong> to record and match this entry.
      </div>
    )
  }

  return (
    <form onSubmit={handleSubmit(onSubmitSplit)} className="space-y-3">
      <div className="space-y-2 max-h-[320px] overflow-y-auto pr-1">
        {fields.map((field, idx) => {
          const rowVal = watchedRows?.[idx]
          const isChecked = Boolean(rowVal?.selected)
          const rowErr = errors.rows?.[idx]?.amount?.message
          const maxBook = toScaledInt(field.book_remaining)
          const entered = toScaledInt(rowVal?.amount)
          const exceedsBook = isChecked && entered > maxBook

          return (
            <div
              key={field.id}
              className={cn(
                'rounded-md border p-3 transition-colors duration-[var(--dur-fast)]',
                isChecked
                  ? 'border-accent bg-row-selected'
                  : 'border-border-subtle bg-surface',
              )}
            >
              <div className="flex items-start gap-2.5">
                <input
                  type="checkbox"
                  aria-label={`Include ${field.voucher_number}`}
                  checked={isChecked}
                  onChange={(e) => handleToggleRow(idx, e.target.checked)}
                  className="mt-1 h-4 w-4 shrink-0 rounded-sm border border-border-input accent-[var(--accent-primary)] cursor-pointer"
                />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="code-mono text-[12.5px] font-semibold text-primary-text">
                      {field.voucher_number}
                    </span>
                    <span className="code-mono text-[12px] text-muted-text">
                      {formatDisplayDate(field.voucher_date)}
                    </span>
                  </div>
                  <p className="mt-0.5 truncate text-[12.5px] text-primary-text">
                    {field.counterparty_name}
                  </p>
                  <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
                    <span className="text-[11.5px] text-muted-text">
                      Open: <span className="code-mono font-medium text-primary-text">{formatCurrency(field.book_remaining)}</span>
                    </span>
                    <div className="w-36">
                      <input
                        type="text"
                        inputMode="decimal"
                        aria-label={`Allocation for ${field.voucher_number}`}
                        disabled={!isChecked}
                        {...register(`rows.${idx}.amount`)}
                        className={cn(
                          'h-8 w-full rounded-sm border bg-surface px-2.5 text-right code-mono text-[13px] font-medium text-primary-text disabled:bg-muted disabled:text-disabled-text',
                          rowErr || exceedsBook ? 'border-danger' : 'border-border-input',
                        )}
                      />
                    </div>
                  </div>
                  {rowErr || exceedsBook ? (
                    <p role="alert" className="mt-1 text-[11.5px] font-medium text-danger">
                      {rowErr ?? `Cannot exceed open book amount (${formatCurrency(maxBook)})`}
                    </p>
                  ) : null}
                </div>
              </div>
            </div>
          )
        })}
      </div>

      {/* Live BigInt Sticky Allocation Summary */}
      <div className="rounded-md border border-border-strong bg-row-group p-3 space-y-2">
        <div className="grid grid-cols-3 gap-2 text-[12px]">
          <div>
            <span className="block text-muted-text">Bank Remaining</span>
            <span className="code-mono font-semibold text-primary-text">
              {formatCurrency(bankRemaining)}
            </span>
          </div>
          <div>
            <span className="block text-muted-text">Allocated Now</span>
            <span
              className={cn(
                'code-mono font-semibold',
                isOverAllocated ? 'text-danger' : 'text-primary-text',
              )}
            >
              {formatCurrency(allocatedNow)}
            </span>
          </div>
          <div className="text-right">
            <span className="block text-muted-text">Leftover</span>
            <span
              className={cn(
                'code-mono font-semibold',
                leftover < 0n ? 'text-danger' : 'text-primary-text',
              )}
            >
              {formatCurrency(leftover, { negativeStyle: 'minus' })}
            </span>
          </div>
        </div>

        {isOverAllocated ? (
          <p role="alert" className="flex items-center gap-1.5 text-[12px] font-medium text-danger">
            <AlertCircle className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} aria-hidden="true" />
            <span>
              Allocated total exceeds bank remaining by {formatCurrency(absBigInt(leftover))}.
            </span>
          </p>
        ) : errors.rows?.root?.message ? (
          <p role="alert" className="text-[12px] font-medium text-danger">
            {errors.rows.root.message}
          </p>
        ) : null}

        {serverError ? (
          <p role="alert" className="text-[12px] font-medium text-danger">
            {serverError}
          </p>
        ) : null}

        <Button
          type="submit"
          variant="primary"
          disabled={!canApply}
          loading={allocateMatches.isPending}
          leftIcon={<GitFork className="h-4 w-4" strokeWidth={1.75} />}
          className="w-full"
        >
          Apply Split Match
        </Button>
      </div>
    </form>
  )
}

// ---------------------------------------------------------------------------
// Quick-Add Voucher Form (Zod v4 + Scaled BigInt * 10000n)
// ---------------------------------------------------------------------------

const decimalAmountSchema = z
  .string()
  .trim()
  .refine(
    (val) => val === '' || DECIMAL_INPUT_REGEX.test(val),
    'Enter valid amount (max 4 decimals)',
  )

function createQuickAddSchema(isDeposit: boolean, bankRemainingScaled: bigint) {
  return z
    .object({
      voucher_type: z.enum(['PAYMENT', 'RECEIPT', 'CONTRA']),
      voucher_date: z.string().min(1, 'Voucher date is required'),
      reference_no: z.string().trim().max(64),
      narration: z.string().trim().min(1, 'Narration is required').max(500),
      primary_ledger_id: z.string().min(1, 'Select an offset ledger'),
      primary_amount: decimalAmountSchema,
      include_fee: z.boolean(),
      fee_ledger_id: z.string(),
      fee_side: z.enum(['DR', 'CR']),
      fee_amount: decimalAmountSchema,
    })
    .superRefine((data, ctx) => {
      const primAmt = toScaledInt(data.primary_amount)
      if (primAmt <= 0n) {
        ctx.addIssue({
          code: 'custom',
          message: 'Primary offset amount must exceed ₹0.00',
          path: ['primary_amount'],
        })
      }

      const feeAmt = data.include_fee ? toScaledInt(data.fee_amount) : 0n
      if (data.include_fee) {
        if (!data.fee_ledger_id) {
          ctx.addIssue({
            code: 'custom',
            message: 'Select a bank charge / fee ledger',
            path: ['fee_ledger_id'],
          })
        }
        if (feeAmt <= 0n) {
          ctx.addIssue({
            code: 'custom',
            message: 'Secondary line amount must exceed ₹0.00',
            path: ['fee_amount'],
          })
        }
      }

      const bankDr = isDeposit ? bankRemainingScaled : 0n
      const bankCr = isDeposit ? 0n : bankRemainingScaled
      const primDr = isDeposit ? 0n : primAmt
      const primCr = isDeposit ? primAmt : 0n
      const feeDr = data.include_fee && data.fee_side === 'DR' ? feeAmt : 0n
      const feeCr = data.include_fee && data.fee_side === 'CR' ? feeAmt : 0n

      const totalDr = bankDr + primDr + feeDr
      const totalCr = bankCr + primCr + feeCr
      if (totalDr <= 0n || totalDr !== totalCr) {
        const diff = absBigInt(totalDr - totalCr)
        ctx.addIssue({
          code: 'custom',
          message: `Dr and Cr must balance (out of balance by ${formatCurrency(diff)})`,
          path: ['primary_amount'],
        })
      }
    })
}

function QuickAddVoucherForm({
  account,
  statementLine,
  ledgers,
  onNotify,
}: {
  account: BankAccountDTO
  statementLine: BankStatementLineDTO
  ledgers: LedgerDTO[]
  onNotify: (message: string) => void
}) {
  const quickAdd = useQuickAddVoucher()
  const [serverError, setServerError] = useState<string | null>(null)

  const isDeposit = toScaledInt(statementLine.deposit) > 0n
  const bankRemaining = toScaledInt(statementLine.remaining_amount)

  const offsetLedgers = useMemo(
    () => ledgers.filter((l) => l.id !== account.ledger_id),
    [ledgers, account.ledger_id],
  )
  const defaultExpenseLedger = useMemo(
    () =>
      offsetLedgers.find((l) => l.code === '5201') ??
      offsetLedgers.find((l) => l.group_nature === 'EXPENSE') ??
      offsetLedgers[0],
    [offsetLedgers],
  )
  const defaultPrimaryLedger = useMemo(() => {
    if (isDeposit) {
      return (
        offsetLedgers.find((l) => l.group_name === 'Sundry Debtors') ??
        offsetLedgers[0]
      )
    }
    return defaultExpenseLedger
  }, [isDeposit, offsetLedgers, defaultExpenseLedger])

  const schema = useMemo(
    () => createQuickAddSchema(isDeposit, bankRemaining),
    [isDeposit, bankRemaining],
  )
  type QuickAddInput = z.input<typeof schema>
  type QuickAddOutput = z.output<typeof schema>

  const {
    register,
    control,
    handleSubmit,
    setValue,
    formState: { errors },
  } = useForm<QuickAddInput, unknown, QuickAddOutput>({
    resolver: zodResolver(schema),
    mode: 'onChange',
    defaultValues: {
      voucher_type: isDeposit ? 'RECEIPT' : 'PAYMENT',
      voucher_date: statementLine.txn_date,
      reference_no: statementLine.extracted_ref ?? statementLine.raw_ref_no ?? '',
      narration: statementLine.narration,
      primary_ledger_id: defaultPrimaryLedger ? String(defaultPrimaryLedger.id) : '',
      primary_amount: formatEditableScaled(bankRemaining),
      include_fee: false,
      fee_ledger_id: defaultExpenseLedger ? String(defaultExpenseLedger.id) : '',
      fee_side: 'DR',
      fee_amount: '0.00',
    },
  })

  const watchedType = useWatch({ control, name: 'voucher_type' })
  const watchedPrimAmt = useWatch({ control, name: 'primary_amount' })
  const watchedIncludeFee = useWatch({ control, name: 'include_fee' })
  const watchedFeeSide = useWatch({ control, name: 'fee_side' })
  const watchedFeeAmt = useWatch({ control, name: 'fee_amount' })

  const { totalDr, totalCr, diff, isBalanced } = useMemo(() => {
    const prim = toScaledInt(watchedPrimAmt)
    const fee = watchedIncludeFee ? toScaledInt(watchedFeeAmt) : 0n
    const bankDr = isDeposit ? bankRemaining : 0n
    const bankCr = isDeposit ? 0n : bankRemaining
    const primDr = isDeposit ? 0n : prim
    const primCr = isDeposit ? prim : 0n
    const feeDr = watchedIncludeFee && watchedFeeSide === 'DR' ? fee : 0n
    const feeCr = watchedIncludeFee && watchedFeeSide === 'CR' ? fee : 0n

    const dr = bankDr + primDr + feeDr
    const cr = bankCr + primCr + feeCr
    return {
      totalDr: dr,
      totalCr: cr,
      diff: absBigInt(dr - cr),
      isBalanced: dr > 0n && dr === cr,
    }
  }, [
    isDeposit,
    bankRemaining,
    watchedPrimAmt,
    watchedIncludeFee,
    watchedFeeSide,
    watchedFeeAmt,
  ])

  const syncPrimaryForFee = (
    includeFee: boolean,
    feeSide: 'DR' | 'CR',
    feeAmountRaw: string,
  ) => {
    const fee = includeFee ? toScaledInt(feeAmountRaw) : 0n
    const nextPrimary = isDeposit
      ? feeSide === 'DR'
        ? bankRemaining + fee
        : bankRemaining - fee
      : feeSide === 'DR'
        ? bankRemaining - fee
        : bankRemaining + fee
    if (nextPrimary > 0n) {
      setValue('primary_amount', formatEditableScaled(nextPrimary), {
        shouldValidate: true,
      })
    }
  }

  const onSubmitQuickAdd = async (data: QuickAddOutput) => {
    setServerError(null)
    const primScaled = toScaledInt(data.primary_amount)
    const offsetLines = [
      {
        ledger_id: Number(data.primary_ledger_id),
        debit_amount: isDeposit ? '0.0000' : fromScaledInt(primScaled, 4),
        credit_amount: isDeposit ? fromScaledInt(primScaled, 4) : '0.0000',
        line_narration: data.narration.slice(0, 255),
      },
    ]
    if (data.include_fee) {
      const feeScaled = toScaledInt(data.fee_amount)
      offsetLines.push({
        ledger_id: Number(data.fee_ledger_id),
        debit_amount:
          data.fee_side === 'DR' ? fromScaledInt(feeScaled, 4) : '0.0000',
        credit_amount:
          data.fee_side === 'CR' ? fromScaledInt(feeScaled, 4) : '0.0000',
        line_narration: 'Bank charge / fee adjustment',
      })
    }

    try {
      const res = await quickAdd.mutateAsync({
        statementLineId: statementLine.id,
        payload: {
          voucher_type: data.voucher_type,
          voucher_date: data.voucher_date,
          reference_no: data.reference_no || null,
          narration: data.narration,
          offset_lines: offsetLines,
        },
      })
      onNotify(
        `Posted ${res.voucher.voucher_number} and reconciled ${formatCurrency(bankRemaining)}`,
      )
    } catch (err) {
      setServerError(
        err instanceof Error ? err.message : 'Failed to post quick-add voucher.',
      )
    }
  }

  const voucherTypes: Array<'PAYMENT' | 'RECEIPT' | 'CONTRA'> = [
    'PAYMENT',
    'RECEIPT',
    'CONTRA',
  ]

  return (
    <form
      id={QUICK_ADD_RECON_FORM_ID}
      onSubmit={handleSubmit(onSubmitQuickAdd)}
      className="space-y-3"
    >
      {/* Voucher Type Segmented Pills */}
      <div className="space-y-1">
        <span className="text-[12px] font-medium text-muted-text">Voucher Type</span>
        <div className="grid grid-cols-3 gap-1 rounded-md border border-border-input bg-muted p-1">
          {voucherTypes.map((vt) => (
            <button
              key={vt}
              type="button"
              onClick={() => setValue('voucher_type', vt, { shouldValidate: true })}
              className={cn(
                'h-8 rounded-sm text-[12px] font-semibold transition-colors duration-[var(--dur-fast)] cursor-pointer',
                watchedType === vt
                  ? 'bg-accent text-accent-foreground'
                  : 'text-muted-text hover:text-primary-text',
              )}
            >
              {vt}
            </button>
          ))}
        </div>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
        <Input
          type="date"
          label="Voucher Date"
          error={errors.voucher_date?.message}
          {...register('voucher_date')}
        />
        <Input
          type="text"
          label="Reference / UTR"
          placeholder="UTR / Cheque No."
          error={errors.reference_no?.message}
          {...register('reference_no')}
        />
      </div>

      <div className="space-y-1.5">
        <label
          htmlFor="qa-primary-ledger"
          className="text-[13px] font-medium text-primary-text"
        >
          Offset Ledger ({isDeposit ? 'Credit' : 'Debit'})
        </label>
        <Controller
          control={control}
          name="primary_ledger_id"
          render={({ field }) => (
            <LedgerCombobox
              id="qa-primary-ledger"
              ariaLabel={`Offset Ledger (${isDeposit ? 'Credit' : 'Debit'})`}
              ledgers={offsetLedgers}
              valueField="id"
              value={field.value ? Number(field.value) : null}
              error={errors.primary_ledger_id?.message}
              placeholder="Search offset ledger..."
              onChange={(nextVal) => field.onChange(nextVal ? String(nextVal) : '')}
            />
          )}
        />
        {errors.primary_ledger_id ? (
          <p role="alert" className="text-[12px] font-medium text-danger">
            {errors.primary_ledger_id.message}
          </p>
        ) : null}
      </div>

      <Input
        type="text"
        inputMode="decimal"
        numeric
        label={`Offset Amount (${isDeposit ? 'Credit' : 'Debit'} ₹)`}
        error={errors.primary_amount?.message}
        {...register('primary_amount')}
      />

      {/* Collapsible Secondary Bank Charge / Fee Line */}
      <div className="rounded-md border border-border-subtle bg-muted p-3 space-y-2.5">
        <div className="flex items-center justify-between gap-2">
          <button
            type="button"
            onClick={() => {
              const next = !watchedIncludeFee
              setValue('include_fee', next, { shouldValidate: true })
              if (!next) {
                setValue('fee_amount', '0.00', { shouldValidate: true })
                syncPrimaryForFee(false, watchedFeeSide ?? 'DR', '0.00')
              } else {
                syncPrimaryForFee(true, watchedFeeSide ?? 'DR', watchedFeeAmt ?? '0.00')
              }
            }}
            className="inline-flex items-center gap-1.5 text-[12.5px] font-semibold text-accent hover:underline cursor-pointer"
          >
            {watchedIncludeFee ? (
              <Trash2 className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
            ) : (
              <Plus className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
            )}
            <span>
              {watchedIncludeFee
                ? 'Remove Bank Charge / Fee Line'
                : 'Add Bank Charge / Fee Line'}
            </span>
          </button>
          <span className="text-[11px] text-muted-text">For net-of-fee settlements</span>
        </div>

        {watchedIncludeFee ? (
          <div className="space-y-2.5 border-t border-border-subtle pt-2.5">
            <div className="space-y-1">
              <label
                htmlFor="qa-fee-ledger"
                className="text-[12px] font-medium text-primary-text"
              >
                Fee / Charges Ledger
              </label>
              <Controller
                control={control}
                name="fee_ledger_id"
                render={({ field }) => (
                  <LedgerCombobox
                    id="qa-fee-ledger"
                    ariaLabel="Fee / Charges Ledger"
                    ledgers={offsetLedgers}
                    valueField="id"
                    value={field.value ? Number(field.value) : null}
                    compact
                    error={errors.fee_ledger_id?.message}
                    placeholder="Search fee ledger..."
                    onChange={(nextVal) => field.onChange(nextVal ? String(nextVal) : '')}
                  />
                )}
              />
              {errors.fee_ledger_id ? (
                <p role="alert" className="text-[11.5px] font-medium text-danger">
                  {errors.fee_ledger_id.message}
                </p>
              ) : null}
            </div>

            <div className="grid grid-cols-3 gap-2">
              <div className="space-y-1">
                <label
                  htmlFor="qa-fee-side"
                  className="text-[12px] font-medium text-primary-text"
                >
                  Side
                </label>
                <select
                  id="qa-fee-side"
                  {...register('fee_side', {
                    onChange: (e) =>
                      syncPrimaryForFee(
                        true,
                        e.target.value as 'DR' | 'CR',
                        watchedFeeAmt ?? '0.00',
                      ),
                  })}
                  className="h-9 w-full rounded-sm border border-border-input bg-surface px-2 text-[13px] text-primary-text"
                >
                  <option value="DR">Debit (Dr)</option>
                  <option value="CR">Credit (Cr)</option>
                </select>
              </div>
              <div className="col-span-2">
                <Input
                  type="text"
                  inputMode="decimal"
                  numeric
                  label="Fee Amount (₹)"
                  error={errors.fee_amount?.message}
                  {...register('fee_amount', {
                    onChange: (e) =>
                      syncPrimaryForFee(
                        true,
                        watchedFeeSide ?? 'DR',
                        e.target.value,
                      ),
                  })}
                />
              </div>
            </div>
          </div>
        ) : null}
      </div>

      <Input
        type="text"
        label="Narration"
        error={errors.narration?.message}
        {...register('narration')}
      />

      {/* Double-Entry Balance Verification Bar */}
      <div className="rounded-md border border-border-strong bg-row-group p-3 space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2 text-[12px]">
          <div className="flex items-center gap-3">
            <span className="text-muted-text">
              Dr <strong className="code-mono text-primary-text">{formatCurrency(totalDr)}</strong>
            </span>
            <span className="text-muted-text">
              Cr <strong className="code-mono text-primary-text">{formatCurrency(totalCr)}</strong>
            </span>
          </div>
          {isBalanced ? (
            <Badge variant="success">Balanced</Badge>
          ) : (
            <Badge variant="danger">Diff {formatCurrency(diff)}</Badge>
          )}
        </div>

        {serverError ? (
          <p role="alert" className="text-[12px] font-medium text-danger">
            {serverError}
          </p>
        ) : null}

        <Button
          type="submit"
          variant="primary"
          disabled={!isBalanced}
          loading={quickAdd.isPending}
          leftIcon={<Send className="h-4 w-4" strokeWidth={1.75} />}
          shortcut="Ctrl+Enter"
          className="w-full"
        >
          Post &amp; Reconcile
        </Button>
      </div>
    </form>
  )
}

// ---------------------------------------------------------------------------
// Main Right-Pane Inspector
// ---------------------------------------------------------------------------

export function ReconContextInspector({
  account,
  selectedLine,
  activeTab,
  onChangeTab,
  onNotify,
}: ReconContextInspectorProps) {
  const [copiedRef, setCopiedRef] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)

  const suggestionsQuery = useMatchSuggestions(
    account.id,
    selectedLine?.id ?? null,
    3,
  )
  const ledgersQuery = useLedgers()
  const allocateMatches = useAllocateMatches()
  const unmatchAllocation = useUnmatchAllocation()
  const toggleIgnore = useToggleIgnoreLine()
  const applyRuleBatch = useApplyRuleBatch()

  if (!selectedLine) {
    return (
      <Card className="text-center py-10">
        <div className="mx-auto flex h-11 w-11 items-center justify-center rounded-md border border-border-subtle bg-muted text-muted-text">
          <Link2 className="h-5 w-5" strokeWidth={1.75} aria-hidden="true" />
        </div>
        <p className="mt-3 text-[14.5px] font-semibold text-primary-text">
          No Bank Line Selected
        </p>
        <p className="mt-1 text-[13px] text-muted-text">
          Select a bank statement line to inspect matches, split allocations, or
          quick-add a voucher.
        </p>
      </Card>
    )
  }

  const isDeposit = toScaledInt(selectedLine.deposit) > 0n
  const totalScaled = toScaledInt(selectedLine.line_amount)
  const allocScaled = toScaledInt(selectedLine.allocated_amount)
  const remScaled = toScaledInt(selectedLine.remaining_amount)
  const isIgnored = selectedLine.status === 'IGNORED'
  const canMatchMore = !isIgnored && remScaled > 0n

  const suggestionData = suggestionsQuery.data
  const suggestions = suggestionData?.suggestions ?? []
  const openBookLines = suggestionData?.open_book_lines ?? []
  const suggestedRule = !isManualOnlyRulesMode()
    ? (suggestionData?.suggested_rule ?? null)
    : null

  const handleApplySuggestedRule = async () => {
    if (!suggestedRule) return
    setActionError(null)
    try {
      const res = await applyRuleBatch.mutateAsync([
        { statement_line_id: selectedLine.id, rule_id: suggestedRule.rule_id },
      ])
      onNotify(
        `Applied rule "${suggestedRule.rule_name}" & reconciled (${res.applied_count} voucher posted)`,
      )
    } catch (err) {
      setActionError(
        err instanceof Error ? err.message : 'Failed to apply categorization rule.',
      )
    }
  }

  const handleOneClickMatch = async (candidate: MatchCandidateDTO) => {
    setActionError(null)
    const candRem = toScaledInt(candidate.remaining_amount)
    const matchAmt = remScaled < candRem ? remScaled : candRem
    try {
      await allocateMatches.mutateAsync({
        statement_line_id: selectedLine.id,
        allocations: [
          {
            voucher_line_id: candidate.voucher_line_id,
            matched_amount: fromScaledInt(matchAmt, 4),
          },
        ],
      })
      onNotify(
        `Matched with ${candidate.voucher_number} (${formatCurrency(matchAmt)})`,
      )
    } catch (err) {
      setActionError(
        err instanceof Error ? err.message : 'Failed to allocate match.',
      )
    }
  }

  const handleUnmatch = async (matchId: number, voucherNumber: string) => {
    setActionError(null)
    try {
      await unmatchAllocation.mutateAsync(matchId)
      onNotify(`Unmatched ${voucherNumber}`)
    } catch (err) {
      setActionError(
        err instanceof Error ? err.message : 'Failed to unmatch allocation.',
      )
    }
  }

  const handleToggleIgnore = async () => {
    setActionError(null)
    try {
      await toggleIgnore.mutateAsync({
        statementLineId: selectedLine.id,
        isIgnored: !isIgnored,
      })
      onNotify(
        isIgnored
          ? 'Restored statement line to Unreconciled'
          : 'Marked statement line as Ignored',
      )
    } catch (err) {
      setActionError(
        err instanceof Error ? err.message : 'Failed to update ignore status.',
      )
    }
  }

  return (
    <div className="space-y-4">
      {/* Selected Line Header Card */}
      <Card padding="sm" className="space-y-3">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0 flex-1 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="code-mono text-[12.5px] font-semibold text-muted-text">
                {formatDisplayDate(selectedLine.txn_date)}
              </span>
              {isDeposit ? (
                <Badge variant="success" icon={false}>
                  Money In (Deposit)
                </Badge>
              ) : (
                <span className="inline-flex items-center rounded-sm border border-border-input bg-muted px-2 py-0.5 text-[11px] font-semibold leading-tight tracking-[0.03em] whitespace-nowrap text-primary-text">
                  Money Out (Withdrawal)
                </span>
              )}
              {selectedLine.payment_mode ? (
                <span className="text-[11px] font-semibold uppercase tracking-[0.04em] text-muted-text">
                  {selectedLine.payment_mode}
                </span>
              ) : null}
            </div>
            <p className="text-[13.5px] font-medium leading-snug text-primary-text break-words">
              {selectedLine.narration}
            </p>
          </div>

          <Button
            variant="ghost"
            size="sm"
            className="shrink-0"
            disabled={!isIgnored && allocScaled > 0n}
            loading={toggleIgnore.isPending}
            title={
              !isIgnored && allocScaled > 0n
                ? 'Unmatch allocations before ignoring'
                : isIgnored
                  ? 'Restore line'
                  : 'Ignore duplicate/non-accounting line'
            }
            leftIcon={
              isIgnored ? (
                <Eye className="h-3.5 w-3.5" strokeWidth={1.75} />
              ) : (
                <EyeOff className="h-3.5 w-3.5" strokeWidth={1.75} />
              )
            }
            onClick={handleToggleIgnore}
          >
            {isIgnored ? 'Restore' : 'Ignore'}
          </Button>
        </div>

        {selectedLine.extracted_ref ? (
          <div className="flex items-center gap-2">
            <span className="text-[11.5px] text-muted-text">Extracted Ref:</span>
            <button
              type="button"
              onClick={() => {
                navigator.clipboard?.writeText(selectedLine.extracted_ref ?? '')
                setCopiedRef(true)
                window.setTimeout(() => setCopiedRef(false), 1500)
              }}
              className="group inline-flex items-center gap-1.5 rounded-sm border border-border-subtle bg-muted px-2 py-0.5 code-mono text-[11.5px] font-semibold text-primary-text hover:border-border-strong cursor-pointer"
            >
              <span>{selectedLine.extracted_ref}</span>
              {copiedRef ? (
                <Check className="h-3 w-3 text-success" strokeWidth={2} />
              ) : (
                <Copy
                  className="h-3 w-3 text-muted-text group-hover:text-primary-text transition-colors duration-[var(--dur-fast)]"
                  strokeWidth={1.75}
                />
              )}
            </button>
          </div>
        ) : null}

        <div className="grid grid-cols-3 gap-2 border-t border-border-subtle pt-2.5 text-[12px]">
          <div>
            <span className="block text-muted-text">Total</span>
            <span className="code-mono text-[13.5px] font-semibold text-primary-text">
              {formatCurrency(totalScaled)}
            </span>
          </div>
          <div>
            <span className="block text-muted-text">Allocated</span>
            <span className="code-mono text-[13.5px] font-semibold text-primary-text">
              {formatCurrency(allocScaled)}
            </span>
          </div>
          <div className="text-right">
            <span className="block text-muted-text">Remaining</span>
            <span className="code-mono text-[13.5px] font-semibold text-primary-text">
              {formatCurrency(remScaled)}
            </span>
          </div>
        </div>
      </Card>

      {actionError ? (
        <div
          role="alert"
          className="flex items-start gap-2 rounded-md border border-[var(--status-danger-border)] bg-danger-bg px-3 py-2.5 text-[12.5px] text-danger"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" strokeWidth={1.75} aria-hidden="true" />
          <span>{actionError}</span>
        </div>
      ) : null}

      {/* Applied Allocations */}
      {selectedLine.matches.length > 0 ? (
        <Card padding="sm" className="space-y-2.5">
          <div className="flex items-center justify-between">
            <h3 className="type-h3">Applied Allocations</h3>
            <Badge variant={remScaled === 0n ? 'success' : 'warning'}>
              {remScaled === 0n ? 'Fully Matched' : 'Partial Match'}
            </Badge>
          </div>

          <ul className="divide-y divide-border-row border-t border-border-subtle">
            {selectedLine.matches.map((m) => (
              <li
                key={m.id}
                className="flex items-center justify-between gap-2 py-2.5 text-[12.5px]"
              >
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="code-mono font-semibold text-primary-text">
                      {m.voucher_number}
                    </span>
                    <Badge variant="neutral" icon={false}>
                      {m.match_method}
                    </Badge>
                  </div>
                  <p className="mt-0.5 truncate text-[12px] text-muted-text">
                    {formatDisplayDate(m.voucher_date)} · {m.voucher_narration}
                  </p>
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  <span className="code-mono font-semibold text-primary-text">
                    {formatCurrency(m.matched_amount)}
                  </span>
                  <Button
                    variant="ghost"
                    size="sm"
                    loading={unmatchAllocation.isPending}
                    onClick={() => handleUnmatch(m.id, m.voucher_number)}
                    aria-label={`Unmatch ${m.voucher_number}`}
                    leftIcon={<Unlink2 className="h-3.5 w-3.5 text-danger" strokeWidth={1.75} />}
                    className="px-2 text-danger hover:bg-danger-bg"
                  >
                    Unmatch
                  </Button>
                </div>
              </li>
            ))}
          </ul>
        </Card>
      ) : null}

      {/* Action Tabs */}
      {canMatchMore ? (
        <Card padding="sm" className="space-y-3.5">
          <div
            role="tablist"
            aria-label="Reconciliation actions"
            className="grid grid-cols-3 gap-1 rounded-md border border-border-input bg-canvas p-1"
          >
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === 'suggested'}
              onClick={() => onChangeTab('suggested')}
              className={cn(
                'flex h-9 items-center justify-center gap-1.5 rounded-sm border px-2 text-[12.5px] transition-colors duration-[var(--dur-fast)] cursor-pointer',
                activeTab === 'suggested'
                  ? 'bg-surface dark:bg-raised border-border-subtle dark:border-border-strong font-semibold text-primary-text shadow-sm'
                  : 'border-transparent font-medium text-muted-text hover:text-primary-text',
              )}
            >
              <span className="truncate">Suggested</span>
              <Kbd className="hidden xl:inline-flex">1</Kbd>
            </button>

            <button
              type="button"
              role="tab"
              aria-selected={activeTab === 'split'}
              onClick={() => onChangeTab('split')}
              className={cn(
                'flex h-9 items-center justify-center gap-1.5 rounded-sm border px-2 text-[12.5px] transition-colors duration-[var(--dur-fast)] cursor-pointer',
                activeTab === 'split'
                  ? 'bg-surface dark:bg-raised border-border-subtle dark:border-border-strong font-semibold text-primary-text shadow-sm'
                  : 'border-transparent font-medium text-muted-text hover:text-primary-text',
              )}
            >
              <span className="truncate">Split</span>
              <Kbd className="hidden xl:inline-flex">2</Kbd>
            </button>

            <button
              type="button"
              role="tab"
              aria-selected={activeTab === 'quick_add'}
              onClick={() => onChangeTab('quick_add')}
              className={cn(
                'flex h-9 items-center justify-center gap-1.5 rounded-sm border px-2 text-[12.5px] transition-colors duration-[var(--dur-fast)] cursor-pointer',
                activeTab === 'quick_add'
                  ? 'bg-surface dark:bg-raised border-border-subtle dark:border-border-strong font-semibold text-primary-text shadow-sm'
                  : 'border-transparent font-medium text-muted-text hover:text-primary-text',
              )}
            >
              <span className="truncate">Quick-Add</span>
              <Kbd className="hidden xl:inline-flex">3</Kbd>
            </button>
          </div>

          {activeTab === 'suggested' ? (
            suggestionsQuery.isLoading ? (
              <div className="space-y-2.5" aria-busy="true">
                <div className="h-20 rounded-md bg-muted animate-pulse" />
                <div className="h-20 rounded-md bg-muted animate-pulse" />
              </div>
            ) : (
              <div className="space-y-3">
                {suggestedRule && canMatchMore ? (
                  <div className="rounded-md border border-accent/40 bg-accent-soft/40 p-3 space-y-2">
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="min-w-0 space-y-0.5">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <Badge
                            variant="accent"
                            icon={<Bot className="h-3 w-3" strokeWidth={2} />}
                          >
                            Rule #{suggestedRule.priority}
                          </Badge>
                          <span className="text-[13px] font-semibold text-primary-text">
                            {suggestedRule.rule_name}
                          </span>
                          {suggestedRule.default_gst_rate ? (
                            <span className="code-mono rounded-sm border border-border-subtle bg-surface px-1.5 py-0.5 text-[11px] font-medium text-muted-text">
                              GST {suggestedRule.default_gst_rate}%
                            </span>
                          ) : null}
                        </div>
                        <p className="text-[12.5px] font-medium text-primary-text">
                          Target: {suggestedRule.target_ledger_name}
                        </p>
                        <p className="text-[12px] text-muted-text">
                          {suggestedRule.explanation}
                        </p>
                      </div>
                      <Button
                        variant="primary"
                        size="sm"
                        loading={applyRuleBatch.isPending}
                        onClick={handleApplySuggestedRule}
                        leftIcon={<Sparkles className="h-3.5 w-3.5" strokeWidth={2} />}
                      >
                        Apply Rule &amp; Reconcile
                      </Button>
                    </div>
                  </div>
                ) : null}

                {suggestions.length === 0 ? (
                  <div className="rounded-md border border-border-subtle bg-muted px-4 py-6 text-center space-y-3">
                    <p className="text-[13px] font-medium text-primary-text">
                      No scored book matches found within ±3 days.
                    </p>
                    <div className="flex flex-wrap items-center justify-center gap-2">
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => onChangeTab('split')}
                      >
                        Split Allocation
                      </Button>
                      <Button
                        variant="primary"
                        size="sm"
                        onClick={() => onChangeTab('quick_add')}
                      >
                        Quick-Add Voucher
                      </Button>
                    </div>
                  </div>
                ) : (
                  <div className="space-y-2.5">
                    {suggestions.map((cand) => (
                      <div
                        key={cand.voucher_line_id}
                        className="rounded-md border border-border-subtle bg-surface p-3 space-y-2 hover:border-border-strong"
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="code-mono text-[13px] font-semibold text-primary-text">
                                {cand.voucher_number}
                              </span>
                              <Badge
                                variant={getScoreBadgeVariant(cand.score)}
                                icon={<Sparkles className="h-3 w-3" strokeWidth={2} />}
                              >
                                {cand.score}% Match
                              </Badge>
                            </div>
                            <p className="mt-0.5 truncate text-[13px] font-medium text-primary-text">
                              {cand.counterparty_name}
                            </p>
                          </div>

                          <div className="text-right shrink-0">
                            <p className="code-mono text-[13.5px] font-bold text-primary-text">
                              {formatCurrency(cand.remaining_amount)}
                            </p>
                            <p className="code-mono text-[11.5px] text-muted-text">
                              {formatDisplayDate(cand.voucher_date)}
                            </p>
                          </div>
                        </div>

                        <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                          <div className="flex flex-wrap items-center gap-1">
                            {cand.match_reasons.map((r) => (
                              <span
                                key={r}
                                className="rounded-sm border border-border-subtle bg-muted px-1.5 py-0.5 text-[11px] font-medium text-muted-text"
                              >
                                {r}
                              </span>
                            ))}
                            {cand.reference_no ? (
                              <span className="code-mono text-[11px] text-muted-text">
                                · {cand.reference_no}
                              </span>
                            ) : null}
                          </div>

                          <Button
                            variant="primary"
                            size="sm"
                            loading={allocateMatches.isPending}
                            onClick={() => handleOneClickMatch(cand)}
                            leftIcon={<CheckCircle2 className="h-3.5 w-3.5" strokeWidth={2} />}
                          >
                            Match
                          </Button>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )
          ) : activeTab === 'split' ? (
            <SplitAllocationForm
              key={`${selectedLine.id}-${selectedLine.remaining_amount}-${openBookLines.length}`}
              statementLine={selectedLine}
              candidates={openBookLines}
              onNotify={onNotify}
            />
          ) : (
            <QuickAddVoucherForm
              key={`${selectedLine.id}-${selectedLine.remaining_amount}`}
              account={account}
              statementLine={selectedLine}
              ledgers={ledgersQuery.data ?? []}
              onNotify={onNotify}
            />
          )}
        </Card>
      ) : null}
    </div>
  )
}
