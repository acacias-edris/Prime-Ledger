import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react'
import { useForm, useWatch } from 'react-hook-form'
import { zodResolver } from '@hookform/resolvers/zod'
import { z } from 'zod'
import { AlertCircle, CheckCircle2 } from 'lucide-react'
import { cn } from '../../lib/cn'
import { DECIMAL_INPUT_REGEX, fromScaledInt, toScaledInt } from '../../lib/decimal'
import {
  INDIA_GST_STATE_CODES,
  PAN_REGEX,
  validateAndParseGstin,
} from '../../lib/gstin'
import type {
  AccountGroupDTO,
  DrCr,
  LedgerCreatePayload,
  LedgerDTO,
} from '../../lib/api'
import {
  useAccountGroups,
  useCreateLedger,
  useLedgers,
} from '../../hooks/useAccounting'
import { useTdsSections } from '../../hooks/useIndiaTax'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Drawer } from '../../components/ui/Drawer'
import { Input } from '../../components/ui/Input'

export type CreateLedgerPreset = 'ALL' | 'CUSTOMER' | 'VENDOR'

export interface CreateLedgerDrawerProps {
  open: boolean
  onClose: () => void
  preset?: CreateLedgerPreset
  initialName?: string
  onCreated: (ledger: LedgerDTO) => void
  onNotify?: (msg: string) => void
  zIndexClassName?: string
}

const GROUP_CODE_PREFIX_FALLBACK: Record<string, number> = {
  'GRP-CASH': 1001,
  'GRP-BANK': 1010,
  'GRP-DEBT': 1101,
  'GRP-STCK': 1201,
  'GRP-FA': 1301,
  'GRP-INV': 1401,
  'GRP-DEP': 1501,
  'GRP-LADV': 1601,
  'GRP-CASS': 1701,
  'GRP-BRCH': 1801,
  'GRP-MISC': 1851,
  'GRP-CRED': 2001,
  'GRP-DUTY': 2101,
  'GRP-PROV': 2201,
  'GRP-LOAN': 2301,
  'GRP-BOD': 2401,
  'GRP-SLON': 2501,
  'GRP-ULON': 2601,
  'GRP-CLIA': 2701,
  'GRP-SUSP': 2801,
  'GRP-CAP': 3001,
  'GRP-RES': 3101,
  'GRP-SALE': 4001,
  'GRP-IINC': 4101,
  'GRP-DINC': 4201,
  'GRP-PURC': 5001,
  'GRP-DEXP': 5101,
  'GRP-IEXP': 5201,
}

const NATURE_CODE_FALLBACK: Record<AccountGroupDTO['nature'], number> = {
  ASSET: 1901,
  LIABILITY: 2901,
  EQUITY: 3901,
  INCOME: 4901,
  EXPENSE: 5901,
}

function suggestNextLedgerCode(
  groupId: number,
  groups: AccountGroupDTO[],
  ledgers: LedgerDTO[],
): string {
  const usedCodes = new Set(ledgers.map((l) => l.code.trim().toUpperCase()))
  const groupNumericCodes = ledgers
    .filter((l) => l.group_id === groupId)
    .map((l) => l.code.trim())
    .filter((code) => /^\d+$/.test(code))
    .map((code) => Number.parseInt(code, 10))
    .filter((num) => Number.isFinite(num))

  let candidate: number
  if (groupNumericCodes.length > 0) {
    candidate = Math.max(...groupNumericCodes) + 1
  } else {
    const grp = groups.find((g) => g.id === groupId)
    candidate = grp
      ? (GROUP_CODE_PREFIX_FALLBACK[grp.code] ?? NATURE_CODE_FALLBACK[grp.nature])
      : 1001
  }

  while (usedCodes.has(String(candidate))) {
    candidate += 1
  }
  return String(candidate)
}

function findPresetGroup(
  groups: AccountGroupDTO[],
  preset: CreateLedgerPreset,
): AccountGroupDTO | undefined {
  if (preset === 'CUSTOMER') {
    return (
      groups.find((g) => g.name.trim().toLowerCase() === 'sundry debtors') ??
      groups.find((g) => g.code === 'GRP-DEBT')
    )
  }
  if (preset === 'VENDOR') {
    return (
      groups.find((g) => g.name.trim().toLowerCase() === 'sundry creditors') ??
      groups.find((g) => g.code === 'GRP-CRED')
    )
  }
  return undefined
}

const STATE_CODE_ENTRIES = Object.entries(INDIA_GST_STATE_CODES).sort(([a], [b]) =>
  a.localeCompare(b),
)
const UDYAM_REGEX = /^UDYAM-[A-Z]{2}-\d{2}-\d{7}$/

const createLedgerSchema = z.object({
  group_id: z.string().min(1, 'Select an account group'),
  code: z.string().trim().min(1, 'Ledger code is required').max(32),
  name: z.string().trim().min(1, 'Ledger name is required').max(160),
  opening_balance: z
    .string()
    .trim()
    .refine(
      (v) => v === '' || DECIMAL_INPUT_REGEX.test(v),
      'Enter valid non-negative amount (max 4 decimals)',
    ),
  opening_dr_cr: z.enum(['DR', 'CR']),
  party_gstin: z
    .string()
    .trim()
    .max(32)
    .refine((v) => v === '' || validateAndParseGstin(v).isValid, {
      message: 'Enter a valid 15-character GSTIN or leave blank',
    }),
  party_state_code: z.string().trim().max(8),
  party_pan: z
    .string()
    .trim()
    .max(10)
    .refine((v) => v === '' || PAN_REGEX.test(v.toUpperCase()), {
      message: 'PAN must be 10 characters (e.g. AAACM3333C)',
    }),
  party_phone: z.string().trim().max(24),
  deductee_type: z.enum(['INDIVIDUAL_HUF', 'COMPANY_OTHER']),
  default_tds_section_id: z.string(),
  credit_days: z.string().trim(),
  is_msme_vendor: z.boolean(),
  msme_udyam_no: z
    .string()
    .trim()
    .max(24)
    .refine((v) => v === '' || UDYAM_REGEX.test(v.toUpperCase()), {
      message: 'Expected UDYAM-XX-00-0000000 format (e.g. UDYAM-MH-19-0012345)',
    }),
  msme_payment_terms_days: z.string().trim(),
})

type CreateLedgerFormInput = z.input<typeof createLedgerSchema>
type CreateLedgerFormOutput = z.output<typeof createLedgerSchema>

export function CreateLedgerDrawer(props: CreateLedgerDrawerProps) {
  if (!props.open) return null
  return <CreateLedgerDrawerDialog {...props} />
}

function CreateLedgerDrawerDialog({
  onClose,
  preset = 'ALL',
  initialName = '',
  onCreated,
  onNotify,
  zIndexClassName,
}: Omit<CreateLedgerDrawerProps, 'open'>) {
  const formId = useId()
  const formRef = useRef<HTMLFormElement>(null)
  const nameInputRef = useRef<HTMLInputElement>(null)
  const groupSelectRef = useRef<HTMLSelectElement>(null)

  const codeManuallyEditedRef = useRef(false)
  const drCrManuallyEditedRef = useRef(false)
  const panManuallyEditedRef = useRef(false)
  const deducteeManuallyEditedRef = useRef(false)

  const [serverError, setServerError] = useState<string | null>(null)

  const groupsQuery = useAccountGroups()
  const ledgersQuery = useLedgers()
  const tdsSectionsQuery = useTdsSections(true)
  const createLedger = useCreateLedger()

  const groups = useMemo(() => groupsQuery.data ?? [], [groupsQuery.data])
  const ledgers = useMemo(() => ledgersQuery.data ?? [], [ledgersQuery.data])
  const tdsSections = useMemo(() => tdsSectionsQuery.data ?? [], [tdsSectionsQuery.data])

  const presetGroup = useMemo(() => findPresetGroup(groups, preset), [groups, preset])
  const initialGroupId = presetGroup ? String(presetGroup.id) : ''
  const initialCode = presetGroup
    ? suggestNextLedgerCode(presetGroup.id, groups, ledgers)
    : ''

  const {
    register,
    control,
    handleSubmit,
    reset,
    setValue,
    clearErrors,
    formState: { errors },
  } = useForm<CreateLedgerFormInput, unknown, CreateLedgerFormOutput>({
    resolver: zodResolver(createLedgerSchema),
    mode: 'onChange',
    defaultValues: {
      group_id: initialGroupId,
      code: initialCode,
      name: initialName,
      opening_balance: '0.00',
      opening_dr_cr: preset === 'VENDOR' ? 'CR' : 'DR',
      party_gstin: '',
      party_state_code: '',
      party_pan: '',
      party_phone: '',
      deductee_type: 'COMPANY_OTHER',
      default_tds_section_id: '',
      credit_days: '0',
      is_msme_vendor: false,
      msme_udyam_no: '',
      msme_payment_terms_days: '45',
    },
  })

  const watchedGroupId = useWatch({ control, name: 'group_id' }) ?? ''
  const watchedCode = useWatch({ control, name: 'code' }) ?? ''
  const watchedName = useWatch({ control, name: 'name' }) ?? ''
  const watchedDrCr = useWatch({ control, name: 'opening_dr_cr' }) ?? 'DR'
  const watchedGstin = useWatch({ control, name: 'party_gstin' }) ?? ''
  const watchedPan = useWatch({ control, name: 'party_pan' }) ?? ''
  const watchedDeductee = useWatch({ control, name: 'deductee_type' }) ?? 'COMPANY_OTHER'
  const watchedMsmeVendor = Boolean(useWatch({ control, name: 'is_msme_vendor' }))
  const watchedUdyam = useWatch({ control, name: 'msme_udyam_no' }) ?? ''

  const handleClose = useCallback(() => {
    setServerError(null)
    onClose()
  }, [onClose])

  // If groups finished loading after drawer opened with CUSTOMER/VENDOR preset, apply group_id
  useEffect(() => {
    if (preset === 'ALL' || !presetGroup) return
    if (!watchedGroupId) {
      setValue('group_id', String(presetGroup.id), { shouldValidate: true })
    }
  }, [preset, presetGroup, watchedGroupId, setValue])

  // Auto-suggest next numeric code when group_id changes (or ledgers finish loading)
  useEffect(() => {
    if (codeManuallyEditedRef.current || !watchedGroupId) return
    const groupNum = Number(watchedGroupId)
    if (!Number.isFinite(groupNum) || groupNum <= 0) return
    const suggested = suggestNextLedgerCode(groupNum, groups, ledgers)
    setValue('code', suggested, { shouldValidate: false })
  }, [watchedGroupId, groups, ledgers, setValue])

  // Intercept Escape (closing ONLY this drawer) and Ctrl+Enter / Cmd+Enter (submitting ONLY this form)
  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      // Allow CommandPalette / ShortcutSheetModal (top global overlays) to close first on Escape
      const topGlobalOverlay = document.querySelector(
        '[aria-label="Go-To Command Palette"], [aria-labelledby="shortcut-sheet-title"]',
      )
      if (topGlobalOverlay) return

      if (event.key === 'Escape') {
        event.preventDefault()
        event.stopPropagation()
        handleClose()
        return
      }

      if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') {
        event.preventDefault()
        event.stopPropagation()
        formRef.current?.requestSubmit()
      }
    }

    document.addEventListener('keydown', handleKeyDown, { capture: true })
    return () => document.removeEventListener('keydown', handleKeyDown, { capture: true })
  }, [handleClose])

  const normalizedGstin = watchedGstin.trim().toUpperCase()
  const gstinParse = useMemo(
    () => (normalizedGstin.length === 15 ? validateAndParseGstin(normalizedGstin) : null),
    [normalizedGstin],
  )

  const liveGstinError =
    errors.party_gstin?.message ??
    (gstinParse && !gstinParse.isValid ? gstinParse.error : undefined)

  const title =
    preset === 'CUSTOMER'
      ? 'New Customer (Sundry Debtor)'
      : preset === 'VENDOR'
        ? 'New Vendor (Sundry Creditor)'
        : 'Create Ledger Account'

  const subtitle =
    preset === 'CUSTOMER'
      ? 'Assigned to Sundry Debtors · GSTIN & Place of Supply auto-sync'
      : preset === 'VENDOR'
        ? 'Assigned to Sundry Creditors · GSTIN, PAN & TDS defaults'
        : 'Assign to one of the 28 standard Tally Account Groups'

  const handleGroupChange = (nextVal: string) => {
    setValue('group_id', nextVal, { shouldValidate: true })
    const nextGroupId = Number(nextVal)
    if (!drCrManuallyEditedRef.current && Number.isFinite(nextGroupId)) {
      const grp = groups.find((g) => g.id === nextGroupId)
      if (grp) {
        const defaultSide: DrCr =
          grp.nature === 'LIABILITY' || grp.nature === 'EQUITY' || grp.nature === 'INCOME'
            ? 'CR'
            : 'DR'
        setValue('opening_dr_cr', defaultSide)
      }
    }
  }

  const handleGstinChange = (rawVal: string) => {
    const upper = rawVal.toUpperCase()
    const trimmed = upper.trim()
    setValue('party_gstin', upper, { shouldValidate: trimmed.length >= 15 })

    if (trimmed.length < 15) {
      clearErrors('party_gstin')
      return
    }

    if (trimmed.length === 15) {
      const parsed = validateAndParseGstin(trimmed)
      if (parsed.isValid) {
        if (parsed.stateCode) {
          setValue('party_state_code', parsed.stateCode, { shouldValidate: true })
        }
        if (parsed.pan && !panManuallyEditedRef.current) {
          setValue('party_pan', parsed.pan, { shouldValidate: true })
        }
        if (parsed.pan && !deducteeManuallyEditedRef.current) {
          const panTypeChar = parsed.pan[3]
          setValue(
            'deductee_type',
            panTypeChar === 'P' || panTypeChar === 'H' ? 'INDIVIDUAL_HUF' : 'COMPANY_OTHER',
          )
        }
      }
    }
  }

  const onSubmit = async (data: CreateLedgerFormOutput) => {
    setServerError(null)
    const gstinNorm = data.party_gstin.trim().toUpperCase()
    const parsedGstin = gstinNorm ? validateAndParseGstin(gstinNorm) : null
    if (gstinNorm && (!parsedGstin || !parsedGstin.isValid)) {
      setServerError(parsedGstin?.error ?? 'Enter a valid 15-character GSTIN.')
      return
    }

    const explicitPan = data.party_pan.trim().toUpperCase()
    const effectivePan = explicitPan || parsedGstin?.pan || null
    const parsedMsmeDays = Math.min(
      45,
      Math.max(1, Number.parseInt(data.msme_payment_terms_days || '45', 10) || 45),
    )

    const payload: LedgerCreatePayload = {
      group_id: Number(data.group_id),
      code: data.code.trim().toUpperCase(),
      name: data.name.trim(),
      opening_balance: fromScaledInt(toScaledInt(data.opening_balance), 4),
      opening_dr_cr: data.opening_dr_cr as DrCr,
      party_gstin: gstinNorm || null,
      party_state_code: data.party_state_code.trim() || null,
      party_pan: effectivePan,
      party_phone: data.party_phone.trim() || null,
      credit_days: Math.max(0, Number.parseInt(data.credit_days || '0', 10) || 0),
      is_msme_vendor: data.is_msme_vendor,
      msme_udyam_no: data.is_msme_vendor
        ? data.msme_udyam_no.trim().toUpperCase() || null
        : null,
      msme_payment_terms_days: data.is_msme_vendor ? parsedMsmeDays : null,
    }

    if (preset === 'VENDOR') {
      payload.deductee_type = data.deductee_type
      payload.default_tds_section_id = data.default_tds_section_id
        ? Number(data.default_tds_section_id)
        : null
    }

    try {
      const created = await createLedger.mutateAsync(payload)
      onCreated(created)
      onNotify?.(`Created ledger ${created.code} · ${created.name}`)
      reset()
      onClose()
    } catch (err) {
      setServerError(err instanceof Error ? err.message : 'Failed to create ledger.')
    }
  }

  const initialFocusRef =
    preset === 'CUSTOMER' || preset === 'VENDOR' ? nameInputRef : groupSelectRef

  return (
    <Drawer
      open
      onClose={handleClose}
      title={title}
      subtitle={subtitle}
      widthClassName="w-full sm:max-w-[560px]"
      zIndexClassName={zIndexClassName}
      initialFocusRef={initialFocusRef}
      footer={
        <div className="flex flex-wrap items-center justify-between gap-2">
          <Button variant="secondary" onClick={handleClose}>
            Cancel
          </Button>
          <Button
            type="submit"
            form={formId}
            variant="primary"
            loading={createLedger.isPending}
            shortcut="Ctrl+Enter"
          >
            {preset === 'CUSTOMER'
              ? 'Create Customer'
              : preset === 'VENDOR'
                ? 'Create Vendor'
                : 'Create Ledger'}
          </Button>
        </div>
      }
    >
      <form
        ref={formRef}
        id={formId}
        onSubmit={handleSubmit(onSubmit)}
        className="space-y-4"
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

        {/* Account Group */}
        <div className="flex flex-col gap-1.5">
          <div className="flex items-center justify-between gap-2">
            <label
              htmlFor={`${formId}-group`}
              className="text-[13px] font-medium text-primary-text"
            >
              Under Account Group
            </label>
            {preset !== 'ALL' && presetGroup ? (
              <Badge variant="accent" icon={false}>
                {presetGroup.name}
              </Badge>
            ) : null}
          </div>

          <select
            id={`${formId}-group`}
            ref={groupSelectRef}
            value={watchedGroupId}
            onChange={(e) => handleGroupChange(e.target.value)}
            disabled={preset !== 'ALL'}
            aria-invalid={errors.group_id ? true : undefined}
            className={cn(
              'h-[var(--control-h)] w-full rounded-sm border bg-surface px-3 text-[14px] text-primary-text',
              'disabled:cursor-not-allowed disabled:bg-muted disabled:text-muted-text',
              errors.group_id ? 'border-danger' : 'border-border-input',
            )}
          >
            <option value="">Select Account Group...</option>
            {groups.map((grp) => (
              <option key={grp.id} value={grp.id}>
                {grp.name} ({grp.nature})
              </option>
            ))}
          </select>
          {errors.group_id ? (
            <p role="alert" className="text-[12px] font-medium text-danger">
              {errors.group_id.message}
            </p>
          ) : null}
        </div>

        {/* Code + Name */}
        <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-3">
          <Input
            label="Account Code"
            placeholder="e.g. 1103"
            className="tabular-mono uppercase"
            error={errors.code?.message}
            value={watchedCode}
            onChange={(e) => {
              codeManuallyEditedRef.current = true
              setValue('code', e.target.value, { shouldValidate: true })
            }}
          />
          <Input
            ref={nameInputRef}
            wrapperClassName="sm:col-span-2"
            label={
              preset === 'CUSTOMER'
                ? 'Customer Name'
                : preset === 'VENDOR'
                  ? 'Vendor / Supplier Name'
                  : 'Ledger Name'
            }
            placeholder={
              preset === 'CUSTOMER'
                ? 'e.g. Bharat Precision Works Pvt. Ltd.'
                : preset === 'VENDOR'
                  ? 'e.g. Shree Balaji Metals LLP'
                  : 'e.g. Travelling & Conveyance'
            }
            error={errors.name?.message}
            value={watchedName}
            onChange={(e) => setValue('name', e.target.value, { shouldValidate: true })}
          />
        </div>

        {/* Opening Balance + Dr/Cr */}
        <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-3">
          <Input
            wrapperClassName="sm:col-span-2"
            label="Opening Balance (₹)"
            placeholder="0.00"
            inputMode="decimal"
            numeric
            error={errors.opening_balance?.message}
            {...register('opening_balance')}
          />
          <div className="flex flex-col gap-1.5">
            <label
              htmlFor={`${formId}-drcr`}
              className="text-[13px] font-medium text-primary-text"
            >
              Dr / Cr
            </label>
            <select
              id={`${formId}-drcr`}
              value={watchedDrCr}
              onChange={(e) => {
                drCrManuallyEditedRef.current = true
                setValue('opening_dr_cr', e.target.value as DrCr, { shouldValidate: true })
              }}
              className="h-[var(--control-h)] w-full rounded-sm border border-border-input bg-surface px-3 text-[14px] text-primary-text"
            >
              <option value="DR">Dr (Debit)</option>
              <option value="CR">Cr (Credit)</option>
            </select>
          </div>
        </div>

        {/* GSTIN + State Code Dropdown */}
        <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-12">
          <div className="sm:col-span-7">
            <Input
              label="Party GSTIN (Optional)"
              placeholder="15-char GSTIN (e.g. 27AAPFU0939F1Z5)"
              maxLength={15}
              className="tabular-mono uppercase"
              error={liveGstinError}
              helperText={
                !liveGstinError &&
                !gstinParse?.isValid &&
                normalizedGstin.length > 0 &&
                normalizedGstin.length < 15
                  ? `${normalizedGstin.length}/15 characters · Leave blank for unregistered B2C party`
                  : undefined
              }
              value={watchedGstin}
              onChange={(e) => handleGstinChange(e.target.value)}
            />
            {!liveGstinError && gstinParse?.isValid ? (
              <p
                role="status"
                className="mt-1.5 flex items-center gap-1.5 text-[12px] font-medium text-success"
              >
                <CheckCircle2 className="h-3.5 w-3.5 shrink-0" strokeWidth={2} aria-hidden="true" />
                <span>
                  {gstinParse.stateCode} · {gstinParse.stateName} · PAN:{' '}
                  <span className="code-mono">{gstinParse.pan}</span>
                  {gstinParse.entityType ? ` (${gstinParse.entityType})` : ''}
                </span>
              </p>
            ) : null}
          </div>

          <div className="sm:col-span-5 flex flex-col gap-1.5">
            <label
              htmlFor={`${formId}-state`}
              className="text-[13px] font-medium text-primary-text"
            >
              State / Place of Supply
            </label>
            <select
              id={`${formId}-state`}
              {...register('party_state_code')}
              className="h-[var(--control-h)] w-full rounded-sm border border-border-input bg-surface px-3 text-[13.5px] text-primary-text"
            >
              <option value="">Unregistered / Not Set</option>
              {STATE_CODE_ENTRIES.map(([code, stateName]) => (
                <option key={code} value={code}>
                  {code} · {stateName}
                </option>
              ))}
            </select>
          </div>
        </div>

        {/* Vendor PAN & TDS Defaults (exposed cleanly when preset === 'VENDOR') */}
        {preset === 'VENDOR' ? (
          <div className="rounded-md border border-border-subtle bg-canvas p-3.5 space-y-3">
            <p className="type-xs uppercase text-muted-text">
              Vendor PAN &amp; TDS Profile (Optional)
            </p>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <Input
                label="Vendor PAN"
                placeholder="10-char PAN (e.g. AAACM3333C)"
                maxLength={10}
                className="tabular-mono uppercase"
                error={errors.party_pan?.message}
                value={watchedPan}
                onChange={(e) => {
                  panManuallyEditedRef.current = true
                  const upper = String(e.target.value ?? '').toUpperCase()
                  setValue('party_pan', upper, { shouldValidate: upper.length >= 10 })
                }}
              />
              <div className="flex flex-col gap-1.5">
                <label
                  htmlFor={`${formId}-deductee`}
                  className="text-[13px] font-medium text-primary-text"
                >
                  TDS Deductee Type
                </label>
                <select
                  id={`${formId}-deductee`}
                  value={watchedDeductee}
                  onChange={(e) => {
                    deducteeManuallyEditedRef.current = true
                    setValue(
                      'deductee_type',
                      e.target.value as 'INDIVIDUAL_HUF' | 'COMPANY_OTHER',
                      { shouldValidate: true },
                    )
                  }}
                  className="h-[var(--control-h)] w-full rounded-sm border border-border-input bg-surface px-3 text-[13.5px] text-primary-text"
                >
                  <option value="COMPANY_OTHER">Company / Firm / Other</option>
                  <option value="INDIVIDUAL_HUF">Individual / HUF</option>
                </select>
              </div>
            </div>

            <div className="flex flex-col gap-1.5">
              <label
                htmlFor={`${formId}-tds-section`}
                className="text-[13px] font-medium text-primary-text"
              >
                Default TDS Section
              </label>
              <select
                id={`${formId}-tds-section`}
                {...register('default_tds_section_id')}
                className="h-[var(--control-h)] w-full rounded-sm border border-border-input bg-surface px-3 text-[13.5px] text-primary-text"
              >
                <option value="">None (Choose per Purchase Bill)</option>
                {tdsSections.map((sec) => (
                  <option key={sec.id} value={sec.id}>
                    {sec.section_code} · {sec.description} (
                    {Number(sec.rate_company_other).toFixed(1)}%)
                  </option>
                ))}
              </select>
            </div>
          </div>
        ) : null}

        <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
          <Input
            label="WhatsApp / Contact Phone (Optional)"
            placeholder="e.g. 9820112233"
            className="tabular-mono"
            {...register('party_phone')}
          />
          <Input
            label="Default Credit Days"
            type="number"
            min={0}
            className="tabular-mono"
            {...register('credit_days')}
          />
        </div>

        {/* MSME Sec 43B(h) Shield */}
        <div className="rounded-md border border-border-subtle bg-canvas p-3.5 space-y-3">
          <label className="flex cursor-pointer items-center justify-between gap-3">
            <div>
              <span className="block text-[13px] font-medium text-primary-text">
                MSME Registered Supplier (Sec 43B(h) 45-Day Shield)
              </span>
              <span className="text-[11.5px] text-muted-text">
                Tracks Micro &amp; Small Enterprise bills against the statutory 15–45 day tax deductibility cap.
              </span>
            </div>
            <input
              type="checkbox"
              checked={watchedMsmeVendor}
              onChange={(e) => setValue('is_msme_vendor', e.target.checked)}
              className="h-4 w-4 accent-[var(--accent-primary)]"
            />
          </label>

          {watchedMsmeVendor ? (
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <Input
                label="Udyam Registration No."
                placeholder="UDYAM-MH-19-0012345"
                className="tabular-mono uppercase"
                error={errors.msme_udyam_no?.message}
                value={watchedUdyam}
                onChange={(e) =>
                  setValue('msme_udyam_no', String(e.target.value ?? '').toUpperCase(), {
                    shouldValidate: true,
                  })
                }
              />
              <Input
                label="Written Payment Cap (1–45 Days)"
                type="number"
                min={1}
                max={45}
                className="tabular-mono"
                {...register('msme_payment_terms_days')}
              />
            </div>
          ) : null}
        </div>
      </form>
    </Drawer>
  )
}
