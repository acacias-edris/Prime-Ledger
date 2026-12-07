import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useFieldArray, useForm, useWatch } from 'react-hook-form'
import { zodResolver } from '@hookform/resolvers/zod'
import { z } from 'zod'
import {
  AlertCircle,
  AlertTriangle,
  ArrowLeft,
  Building2,
  CheckCircle2,
  History,
  MessageCircle,
  Plus,
  Printer,
  Save,
  Send,
  Trash2,
} from 'lucide-react'
import { cn } from '../../lib/cn'
import { DECIMAL_INPUT_REGEX, fromScaledInt, toScaledInt } from '../../lib/decimal'
import { buildGstr2bVendorChaserText, buildWhatsAppChaserUrl } from '../../lib/chaser'
import { formatCurrency } from '../../lib/format'
import {
  calculateGstInvoiceBigInt,
  formatTaxRateLabel,
  getGstStateName,
  INDIAN_GST_STATES,
  type GstSupplyType,
} from '../../lib/gstMath'
import { ApiError, type LedgerDTO } from '../../lib/api'
import { useCompanyContext, useLedgers } from '../../hooks/useAccounting'
import { CreateLedgerDrawer } from '../accounting/CreateLedgerDrawer'
import {
  useCreateInvoice,
  useGodowns,
  useInventoryItems,
  useInvoiceDetail,
  useInvoices,
  useTaxSlabs,
  useUnits,
  useUpdateInvoice,
  type InvoiceDetailDTO,
  type InvoiceType,
} from '../../api/gstInventory'
import {
  useTdsPreview,
  useTdsSections,
  useVendorGrades,
  type DraftPurchasePayloadDTO,
  type TdsPreviewPayload,
} from '../../hooks/useIndiaTax'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Card, CardHeader, CardTitle } from '../../components/ui/Card'
import { Input } from '../../components/ui/Input'
import { Kbd } from '../../components/ui/Kbd'
import { LedgerCombobox } from '../../components/ui/LedgerCombobox'
import { UqcCombobox } from '../../components/ui/UqcCombobox'
import { VendorGradeBadge } from '../../components/ui/VendorGradeBadge'

export const INVOICE_BUILDER_FORM_ID = 'ledgerprime-invoice-builder-form'

const positiveDecimalSchema = z
  .string()
  .trim()
  .refine(
    (v) => v !== '' && DECIMAL_INPUT_REGEX.test(v) && toScaledInt(v) > 0n,
    'Must be > 0',
  )

const nonNegDecimalSchema = z
  .string()
  .trim()
  .refine(
    (v) => v === '' || DECIMAL_INPUT_REGEX.test(v),
    'Invalid decimal (max 4 decimals)',
  )

const invoiceLineFormSchema = z.object({
  item_id: z.string(),
  godown_id: z.string(),
  description: z.string().trim().min(1, 'Description is required').max(255),
  hsn_sac_code: z.string().trim().max(8),
  unit_id: z.string(),
  uqc_code: z.string().trim().max(16),
  quantity: positiveDecimalSchema,
  unit_price: nonNegDecimalSchema,
  discount_mode: z.enum(['PCT', 'AMT']),
  discount_value: nonNegDecimalSchema,
  tax_slab_id: z.string(),
  is_itc_eligible: z.boolean(),
  batch_ref: z.string().trim().max(64),
})

const invoiceBuilderSchema = z.object({
  invoice_type: z.enum(['SALES', 'PURCHASE', 'CREDIT_NOTE', 'DEBIT_NOTE']),
  supply_type: z.enum(['REGULAR', 'EXPORT_LUT', 'EXPORT_WPAY', 'SEZ_LUT', 'SEZ_WPAY']),
  invoice_date: z.string().min(1, 'Invoice date is required'),
  due_date: z.string(),
  party_ledger_id: z.string().min(1, 'Select a customer or vendor'),
  place_of_supply: z.string().min(2, 'Select Place of Supply'),
  is_rcm: z.boolean(),
  is_itc_eligible: z.boolean(),
  tds_section_id: z.string(),
  enable_round_off: z.boolean(),
  original_invoice_id: z.string(),
  supplier_invoice_no: z.string().trim().max(64),
  supplier_invoice_date: z.string(),
  narration: z.string().trim().max(500),
  edit_reason: z.string().trim().max(255),
  lines: z.array(invoiceLineFormSchema).min(1, 'Add at least one invoice line'),
})

type InvoiceBuilderFormInput = z.input<typeof invoiceBuilderSchema>
type InvoiceBuilderFormOutput = z.output<typeof invoiceBuilderSchema>

const INVOICE_TYPE_TABS: Array<{ id: InvoiceType; label: string; shortcut?: string }> = [
  { id: 'SALES', label: 'Sales Invoice', shortcut: 'F8' },
  { id: 'PURCHASE', label: 'Purchase Bill', shortcut: 'F9' },
  { id: 'CREDIT_NOTE', label: 'Credit Note' },
  { id: 'DEBIT_NOTE', label: 'Debit Note' },
]

const SUPPLY_TYPE_OPTIONS: Array<{ value: GstSupplyType; label: string }> = [
  { value: 'REGULAR', label: 'Regular Domestic (B2B / B2C)' },
  { value: 'EXPORT_LUT', label: 'Export under LUT (Zero-Rated)' },
  { value: 'EXPORT_WPAY', label: 'Export with Payment of IGST' },
  { value: 'SEZ_LUT', label: 'SEZ Supply without Payment (LUT)' },
  { value: 'SEZ_WPAY', label: 'SEZ Supply with Payment of IGST' },
]

function addDaysIso(isoDate: string, days: number): string {
  const dt = new Date(`${isoDate}T00:00:00Z`)
  if (Number.isNaN(dt.getTime())) return isoDate
  dt.setUTCDate(dt.getUTCDate() + days)
  return dt.toISOString().slice(0, 10)
}

export interface InvoiceBuilderPageProps {
  initialType: InvoiceType
  initialOriginalId?: number | null
  editingInvoiceId?: number | null
  prefillDraftPurchase?: DraftPurchasePayloadDTO | null
  onBack: () => void
  onSaved: (invoice: InvoiceDetailDTO, openPrint: boolean) => void
  onOpenEditLog?: (invoice: InvoiceDetailDTO) => void
  onNotify?: (message: string) => void
}

export function InvoiceBuilderPage({
  initialType,
  initialOriginalId = null,
  editingInvoiceId = null,
  prefillDraftPurchase = null,
  onBack,
  onSaved,
  onOpenEditLog,
  onNotify,
}: InvoiceBuilderPageProps) {
  const companyQuery = useCompanyContext()
  const ledgersQuery = useLedgers()
  const itemsQuery = useInventoryItems()
  const godownsQuery = useGodowns()
  const slabsQuery = useTaxSlabs()
  const unitsQuery = useUnits()
  const tdsSectionsQuery = useTdsSections(true)
  const vendorGradesQuery = useVendorGrades()
  const postedInvoicesQuery = useInvoices({ status: 'POSTED' })
  const [selectedOriginalId, setSelectedOriginalId] = useState<number | null>(initialOriginalId)
  const [createPartyOpen, setCreatePartyOpen] = useState(false)
  const [createPartyInitialName, setCreatePartyInitialName] = useState('')
  const [recentlyCreatedParty, setRecentlyCreatedParty] = useState<LedgerDTO | null>(null)
  const origDetailQuery = useInvoiceDetail(editingInvoiceId == null ? selectedOriginalId : null)
  const editDetailQuery = useInvoiceDetail(editingInvoiceId)
  const createInvoice = useCreateInvoice()
  const updateInvoice = useUpdateInvoice()

  const prefilledOrigRef = useRef<number | null>(null)
  const prefilledDraftKeyRef = useRef<string | null>(null)
  const prefilledEditRef = useRef<string | null>(null)
  const [debouncedTdsPayload, setDebouncedTdsPayload] = useState<TdsPreviewPayload | null>(null)
  const [activeSubmitIntent, setActiveSubmitIntent] = useState<'DRAFT' | 'POSTED' | 'POST_PRINT'>(
    'POSTED',
  )
  const [serverErrorState, setServerErrorState] = useState<{
    forType: InvoiceType
    message: string
    details?: Record<string, unknown>
  } | null>(null)
  const serverError =
    serverErrorState && serverErrorState.forType === initialType ? serverErrorState : null

  const company = companyQuery.data
  const originState = company?.state_code ?? '09'
  const ledgers = useMemo(() => {
    const base = ledgersQuery.data ?? []
    if (recentlyCreatedParty && !base.some((l) => l.id === recentlyCreatedParty.id)) {
      return [...base, recentlyCreatedParty]
    }
    return base
  }, [ledgersQuery.data, recentlyCreatedParty])
  const items = useMemo(() => itemsQuery.data ?? [], [itemsQuery.data])
  const godowns = useMemo(() => godownsQuery.data ?? [], [godownsQuery.data])
  const slabs = useMemo(() => slabsQuery.data ?? [], [slabsQuery.data])
  const units = useMemo(() => unitsQuery.data ?? [], [unitsQuery.data])
  const tdsSections = useMemo(() => tdsSectionsQuery.data ?? [], [tdsSectionsQuery.data])
  const defaultGodown = useMemo(
    () => godowns.find((g) => g.is_default) ?? godowns[0],
    [godowns],
  )

  const {
    register,
    control,
    handleSubmit,
    reset,
    setValue,
    setError,
    formState: { errors },
  } = useForm<InvoiceBuilderFormInput, unknown, InvoiceBuilderFormOutput>({
    resolver: zodResolver(invoiceBuilderSchema),
    mode: 'onChange',
    defaultValues: {
      invoice_type: initialType,
      supply_type: 'REGULAR',
      invoice_date: '2026-11-27',
      due_date: '',
      party_ledger_id: '',
      place_of_supply: originState,
      is_rcm: false,
      is_itc_eligible: true,
      tds_section_id: '',
      enable_round_off: true,
      original_invoice_id: initialOriginalId ? String(initialOriginalId) : '',
      supplier_invoice_no: '',
      supplier_invoice_date: '',
      narration: '',
      edit_reason: '',
      lines: [
        {
          item_id: '',
          godown_id: defaultGodown ? String(defaultGodown.id) : '',
          description: '',
          hsn_sac_code: '',
          unit_id: '',
          uqc_code: 'NOS',
          quantity: '1.00',
          unit_price: '0.00',
          discount_mode: 'PCT',
          discount_value: '0.00',
          tax_slab_id: '',
          is_itc_eligible: true,
          batch_ref: '',
        },
      ],
    },
  })

  const { fields, append, remove } = useFieldArray({ control, name: 'lines' })

  const watchedType = useWatch({ control, name: 'invoice_type' })
  const watchedSupply = useWatch({ control, name: 'supply_type' })
  const watchedPos = useWatch({ control, name: 'place_of_supply' })
  const watchedRcm = useWatch({ control, name: 'is_rcm' })
  const watchedTdsSectionId = useWatch({ control, name: 'tds_section_id' })
  const watchedRoundOff = useWatch({ control, name: 'enable_round_off' })
  const watchedPartyId = useWatch({ control, name: 'party_ledger_id' })
  const watchedOriginalId = useWatch({ control, name: 'original_invoice_id' })
  const watchedDate = useWatch({ control, name: 'invoice_date' })
  const rawWatchedLines = useWatch({ control, name: 'lines' })
  const watchedLines = useMemo(() => rawWatchedLines ?? [], [rawWatchedLines])

  // Sync URL prop transitions (F8 <-> F9) when not editing an existing invoice
  useEffect(() => {
    if (editingInvoiceId != null) return
    setValue('invoice_type', initialType)
    if (initialType === 'SALES' || initialType === 'CREDIT_NOTE') {
      setValue('is_rcm', false)
      setValue('tds_section_id', '')
    }
  }, [editingInvoiceId, initialType, setValue])

  // Prefill builder when editing an existing Voucher/Invoice in-place
  const editInv = editDetailQuery.data ?? null
  const isEditMode = editingInvoiceId != null
  const isEditLocked = Boolean(
    isEditMode && editInv && (editInv.status === 'CANCELLED' || Boolean(editInv.irn)),
  )

  useEffect(() => {
    if (editingInvoiceId == null) {
      prefilledEditRef.current = null
      return
    }
    if (!editInv || editInv.id !== editingInvoiceId) return
    const key = `${editInv.id}:${editInv.version_seq ?? 1}`
    if (prefilledEditRef.current === key) return
    prefilledEditRef.current = key
    setSelectedOriginalId(editInv.original_invoice_id)

    reset({
      invoice_type: editInv.invoice_type,
      supply_type: editInv.supply_type,
      invoice_date: editInv.invoice_date,
      due_date: editInv.due_date ?? '',
      party_ledger_id: String(editInv.party_ledger_id),
      place_of_supply: editInv.place_of_supply,
      is_rcm: editInv.is_rcm,
      is_itc_eligible: editInv.is_itc_eligible ?? true,
      tds_section_id: editInv.tds_section_id ? String(editInv.tds_section_id) : '',
      enable_round_off: true,
      original_invoice_id: editInv.original_invoice_id ? String(editInv.original_invoice_id) : '',
      supplier_invoice_no: editInv.supplier_invoice_no ?? '',
      supplier_invoice_date: editInv.supplier_invoice_date ?? '',
      narration: editInv.narration ?? '',
      edit_reason: '',
      lines: editInv.lines.map((ln) => {
        const useAmtDiscount =
          toScaledInt(ln.discount_amount) > 0n && toScaledInt(ln.discount_pct) === 0n
        return {
          item_id: ln.item_id ? String(ln.item_id) : '',
          godown_id: ln.godown_id ? String(ln.godown_id) : '',
          description: ln.description,
          hsn_sac_code: ln.hsn_sac_code ?? '',
          unit_id: ln.unit_id ? String(ln.unit_id) : '',
          uqc_code: ln.uqc_code,
          quantity: ln.quantity,
          unit_price: ln.unit_price,
          discount_mode: useAmtDiscount ? ('AMT' as const) : ('PCT' as const),
          discount_value: useAmtDiscount ? ln.discount_amount : ln.discount_pct,
          tax_slab_id: ln.tax_slab_id ? String(ln.tax_slab_id) : '',
          is_itc_eligible: ln.is_itc_eligible,
          batch_ref: ln.batch_ref ?? '',
        }
      }),
    })
  }, [editingInvoiceId, editInv, reset])

  // Auto-prefill Purchase Bill when launched from GSTR-2B "Draft Purchase"
  useEffect(() => {
    if (!prefillDraftPurchase) return
    const key = `${prefillDraftPurchase.supplier_gstin}:${prefillDraftPurchase.supplier_invoice_no}`
    if (prefilledDraftKeyRef.current === key) return
    if (ledgers.length === 0) return
    prefilledDraftKeyRef.current = key

    const matchedParty = ledgers.find(
      (l) =>
        (l.party_gstin ?? '').trim().toUpperCase() ===
        prefillDraftPurchase.supplier_gstin.trim().toUpperCase(),
    )
    const firstLn = prefillDraftPurchase.lines[0]
    const targetRate = firstLn
      ? Number(firstLn.igst_rate) + Number(firstLn.cgst_rate) + Number(firstLn.sgst_rate)
      : 18
    const matchedSlab = slabs.find(
      (s) => Math.abs(Number(s.igst_rate) - targetRate) < 0.05,
    )

    reset({
      invoice_type: 'PURCHASE',
      supply_type: 'REGULAR',
      invoice_date: prefillDraftPurchase.supplier_invoice_date || '2026-11-27',
      due_date: '',
      party_ledger_id: matchedParty ? String(matchedParty.id) : '',
      place_of_supply: prefillDraftPurchase.place_of_supply || originState,
      is_rcm: prefillDraftPurchase.is_rcm,
      is_itc_eligible: firstLn ? firstLn.is_itc_eligible : true,
      tds_section_id: matchedParty?.default_tds_section_id
        ? String(matchedParty.default_tds_section_id)
        : '',
      enable_round_off: true,
      original_invoice_id: '',
      supplier_invoice_no: prefillDraftPurchase.supplier_invoice_no,
      supplier_invoice_date: prefillDraftPurchase.supplier_invoice_date,
      narration: `GSTR-2B recon import (${prefillDraftPurchase.supplier_name})`,
      edit_reason: '',
      lines: [
        {
          item_id: '',
          godown_id: '',
          description:
            firstLn?.description ??
            `Purchase from ${prefillDraftPurchase.supplier_name}`,
          hsn_sac_code: firstLn?.hsn_sac_code ?? '',
          unit_id: '',
          uqc_code: firstLn?.uqc_code ?? 'NOS',
          quantity: firstLn?.quantity ?? '1.0000',
          unit_price: firstLn?.unit_price ?? prefillDraftPurchase.taxable_value,
          discount_mode: 'PCT',
          discount_value: '0.00',
          tax_slab_id: matchedSlab ? String(matchedSlab.id) : '',
          is_itc_eligible: firstLn ? firstLn.is_itc_eligible : true,
          batch_ref: '',
        },
      ],
    })
  }, [ledgers, originState, prefillDraftPurchase, reset, slabs])

  // Default godown once loaded
  useEffect(() => {
    if (!defaultGodown) return
    watchedLines.forEach((ln, idx) => {
      const selectedItem = items.find((i) => String(i.id) === ln?.item_id)
      if ((!selectedItem || selectedItem.item_type === 'GOODS') && !ln?.godown_id) {
        setValue(`lines.${idx}.godown_id`, String(defaultGodown.id))
      }
    })
  }, [defaultGodown, items, watchedLines, setValue])

  // Auto-populate when ?originalId=... is opened for Credit/Debit Note
  useEffect(() => {
    if (editingInvoiceId != null) return
    const orig = origDetailQuery.data
    if (!orig || prefilledOrigRef.current === orig.id) return
    prefilledOrigRef.current = orig.id

    const targetType: InvoiceType =
      orig.invoice_type === 'PURCHASE' ? 'DEBIT_NOTE' : 'CREDIT_NOTE'
    reset({
      invoice_type: targetType,
      supply_type: orig.supply_type,
      invoice_date: '2026-11-27',
      due_date: '',
      party_ledger_id: String(orig.party_ledger_id),
      place_of_supply: orig.place_of_supply,
      is_rcm: orig.is_rcm,
      is_itc_eligible: orig.is_itc_eligible ?? true,
      tds_section_id: '',
      enable_round_off: true,
      original_invoice_id: String(orig.id),
      supplier_invoice_no: orig.supplier_invoice_no ?? '',
      supplier_invoice_date: orig.supplier_invoice_date ?? '',
      narration: `Against ${orig.invoice_number}`,
      edit_reason: '',
      lines: orig.lines.map((ln) => ({
        item_id: ln.item_id ? String(ln.item_id) : '',
        godown_id: ln.godown_id ? String(ln.godown_id) : '',
        description: ln.description,
        hsn_sac_code: ln.hsn_sac_code ?? '',
        unit_id: ln.unit_id ? String(ln.unit_id) : '',
        uqc_code: ln.uqc_code,
        quantity: ln.quantity,
        unit_price: ln.unit_price,
        discount_mode: 'PCT' as const,
        discount_value: ln.discount_pct,
        tax_slab_id: ln.tax_slab_id ? String(ln.tax_slab_id) : '',
        is_itc_eligible: ln.is_itc_eligible,
        batch_ref: ln.batch_ref ?? '',
      })),
    })
  }, [editingInvoiceId, origDetailQuery.data, reset])

  const selectedParty = useMemo(
    () => ledgers.find((l) => String(l.id) === watchedPartyId) ?? null,
    [ledgers, watchedPartyId],
  )

  const selectedVendorGrade = useMemo(() => {
    if (!selectedParty) return null
    return (
      (vendorGradesQuery.data?.vendors ?? []).find(
        (v) => v.vendor_ledger_id === selectedParty.id,
      ) ?? null
    )
  }, [selectedParty, vendorGradesQuery.data?.vendors])

  const isBuySideDoc = watchedType === 'PURCHASE' || watchedType === 'DEBIT_NOTE'
  const isSalesSide = !isBuySideDoc
  const effectiveOriginState =
    (watchedType === 'CREDIT_NOTE' || watchedType === 'DEBIT_NOTE') && origDetailQuery.data
      ? origDetailQuery.data.origin_state_code
      : isBuySideDoc
        ? (selectedParty?.party_state_code ?? originState)
        : originState

  // Bind Alt+C while on the Invoice Builder to open inline + New Party drawer
  useEffect(() => {
    const handleAltC = (event: KeyboardEvent) => {
      if (
        event.altKey &&
        !event.ctrlKey &&
        !event.metaKey &&
        (event.key.toLowerCase() === 'c' || event.code === 'KeyC')
      ) {
        if (createPartyOpen || document.querySelector('[role="dialog"][aria-modal="true"]')) {
          return
        }
        event.preventDefault()
        setCreatePartyInitialName('')
        setCreatePartyOpen(true)
      }
    }
    window.addEventListener('keydown', handleAltC)
    return () => window.removeEventListener('keydown', handleAltC)
  }, [createPartyOpen])

  const handlePartyCreated = useCallback(
    (ledger: LedgerDTO) => {
      setRecentlyCreatedParty(ledger)
      setValue('party_ledger_id', String(ledger.id), { shouldValidate: true })
      if (watchedSupply === 'EXPORT_LUT' || watchedSupply === 'EXPORT_WPAY') {
        setValue('place_of_supply', '96', { shouldValidate: true })
      } else if (watchedType === 'PURCHASE' || watchedType === 'DEBIT_NOTE') {
        setValue('place_of_supply', originState, { shouldValidate: true })
      } else if (ledger.party_state_code) {
        setValue('place_of_supply', ledger.party_state_code, { shouldValidate: true })
      } else {
        setValue('place_of_supply', originState, { shouldValidate: true })
      }
      if (ledger.credit_days > 0 && watchedDate) {
        setValue('due_date', addDaysIso(watchedDate, ledger.credit_days))
      }
      if (watchedType === 'PURCHASE') {
        setValue(
          'tds_section_id',
          ledger.default_tds_section_id ? String(ledger.default_tds_section_id) : '',
        )
      }
    },
    [originState, setValue, watchedDate, watchedSupply, watchedType],
  )

  const handlePartyChange = useCallback(
    (ledgerIdStr: string) => {
      setValue('party_ledger_id', ledgerIdStr, { shouldValidate: true })
      const party = ledgers.find((l) => String(l.id) === ledgerIdStr)
      if (!party) return
      if (watchedSupply === 'EXPORT_LUT' || watchedSupply === 'EXPORT_WPAY') {
        setValue('place_of_supply', '96', { shouldValidate: true })
      } else if (watchedType === 'PURCHASE' || watchedType === 'DEBIT_NOTE') {
        setValue('place_of_supply', originState, { shouldValidate: true })
      } else if (party.party_state_code) {
        setValue('place_of_supply', party.party_state_code, { shouldValidate: true })
      } else {
        setValue('place_of_supply', originState, { shouldValidate: true })
      }
      if (party.credit_days > 0 && watchedDate) {
        setValue('due_date', addDaysIso(watchedDate, party.credit_days))
      }
      if (watchedType === 'PURCHASE') {
        setValue(
          'tds_section_id',
          party.default_tds_section_id ? String(party.default_tds_section_id) : '',
        )
      }
    },
    [ledgers, originState, setValue, watchedDate, watchedSupply, watchedType],
  )

  const handleSupplyChange = useCallback(
    (newSupply: GstSupplyType) => {
      setValue('supply_type', newSupply, { shouldValidate: true })
      if (newSupply !== 'REGULAR') {
        setValue('is_rcm', false)
      }
      if (newSupply === 'EXPORT_LUT' || newSupply === 'EXPORT_WPAY') {
        setValue('place_of_supply', '96', { shouldValidate: true })
      } else if (watchedType === 'PURCHASE' || watchedType === 'DEBIT_NOTE') {
        setValue('place_of_supply', originState, { shouldValidate: true })
      } else if (selectedParty?.party_state_code) {
        setValue('place_of_supply', selectedParty.party_state_code, {
          shouldValidate: true,
        })
      } else {
        setValue('place_of_supply', originState, { shouldValidate: true })
      }
    },
    [originState, selectedParty, setValue, watchedType],
  )

  const handleItemSelect = useCallback(
    (index: number, itemIdStr: string) => {
      setValue(`lines.${index}.item_id`, itemIdStr)
      const item = items.find((i) => String(i.id) === itemIdStr)
      if (!item) {
        setValue(`lines.${index}.unit_id`, '')
        setValue(`lines.${index}.uqc_code`, 'NOS')
        return
      }

      setValue(`lines.${index}.description`, item.name, { shouldValidate: true })
      setValue(`lines.${index}.hsn_sac_code`, item.hsn_sac_code ?? '')
      setValue(`lines.${index}.unit_id`, String(item.unit_id))
      setValue(
        `lines.${index}.uqc_code`,
        item.item_type === 'SERVICE' ? 'NA' : item.unit_uqc,
      )
      if (item.default_tax_slab_id) {
        setValue(`lines.${index}.tax_slab_id`, String(item.default_tax_slab_id))
      }
      const isBuySide = watchedType === 'PURCHASE' || watchedType === 'DEBIT_NOTE'
      setValue(
        `lines.${index}.unit_price`,
        isBuySide ? item.standard_purchase_cost : item.standard_selling_price,
        { shouldValidate: true },
      )
      if (item.item_type === 'SERVICE') {
        setValue(`lines.${index}.godown_id`, '')
      } else if (defaultGodown) {
        setValue(`lines.${index}.godown_id`, String(defaultGodown.id))
      }
    },
    [defaultGodown, items, setValue, watchedType],
  )

  const eligibleOriginalInvoices = useMemo(() => {
    const all = postedInvoicesQuery.data ?? []
    if (watchedType === 'CREDIT_NOTE') {
      return all.filter((i) => i.invoice_type === 'SALES')
    }
    if (watchedType === 'DEBIT_NOTE') {
      return all.filter((i) => i.invoice_type === 'PURCHASE')
    }
    return []
  }, [postedInvoicesQuery.data, watchedType])

  const partyLedgers = useMemo(() => {
    const primaryGroup =
      watchedType === 'PURCHASE' || watchedType === 'DEBIT_NOTE'
        ? 'Sundry Creditors'
        : 'Sundry Debtors'
    const allowedPartyGroups = new Set([
      'Sundry Debtors',
      'Sundry Creditors',
      'Cash-in-Hand',
      'Bank Accounts',
      'Bank OD A/c',
    ])
    const primary = ledgers.filter((l) => l.group_name === primaryGroup)
    const secondary = ledgers.filter(
      (l) => l.group_name !== primaryGroup && allowedPartyGroups.has(l.group_name),
    )
    const combined = [...primary, ...secondary]
    if (selectedParty && !combined.some((l) => l.id === selectedParty.id)) {
      return [selectedParty, ...combined]
    }
    return combined
  }, [ledgers, watchedType, selectedParty])

  // Real-time BigInt preview math matching backend gst_calculator.py
  const preview = useMemo(() => {
    const slabMap = new Map(slabs.map((s) => [String(s.id), s]))
    return calculateGstInvoiceBigInt(
      watchedLines.map((ln) => {
        const slab = slabMap.get(ln?.tax_slab_id ?? '')
        const isPct = ln?.discount_mode !== 'AMT'
        return {
          hsnSacCode: ln?.hsn_sac_code,
          quantity: ln?.quantity || '0',
          unitPrice: ln?.unit_price || '0',
          discountPct: isPct ? ln?.discount_value || '0' : '0',
          discountAmount: !isPct ? ln?.discount_value || '0' : '0',
          slabCgstRate: slab?.cgst_rate ?? '0',
          slabSgstRate: slab?.sgst_rate ?? '0',
          slabIgstRate: slab?.igst_rate ?? '0',
          slabCessRate: slab?.cess_rate ?? '0',
        }
      }),
      {
        originStateCode: effectiveOriginState,
        placeOfSupply: watchedPos || effectiveOriginState,
        supplyType: (watchedSupply ?? 'REGULAR') as GstSupplyType,
        isRcm: Boolean(watchedRcm),
        enableRoundOff: Boolean(watchedRoundOff),
      },
    )
  }, [slabs, watchedLines, effectiveOriginState, watchedPos, watchedSupply, watchedRcm, watchedRoundOff])

  const tdsPreviewEligible =
    watchedType === 'PURCHASE' &&
    Boolean(watchedPartyId) &&
    Boolean(watchedTdsSectionId) &&
    preview.taxableTotalScaled > 0n &&
    Boolean(watchedDate)

  useEffect(() => {
    if (!tdsPreviewEligible) return
    const timer = window.setTimeout(() => {
      setDebouncedTdsPayload({
        vendor_ledger_id: Number(watchedPartyId),
        tds_section_id: Number(watchedTdsSectionId),
        gross_amount: fromScaledInt(preview.taxableTotalScaled, 4),
        deduction_date: watchedDate,
      })
    }, 300)
    return () => window.clearTimeout(timer)
  }, [tdsPreviewEligible, watchedPartyId, watchedTdsSectionId, preview.taxableTotalScaled, watchedDate])

  const tdsPreviewQuery = useTdsPreview(tdsPreviewEligible ? debouncedTdsPayload : null)

  const selectedTdsSection = useMemo(
    () => tdsSections.find((s) => String(s.id) === watchedTdsSectionId) ?? null,
    [tdsSections, watchedTdsSectionId],
  )

  // Exact BigInt TDS calculation (preferring authoritative cumulative/Sec 206AA server response)
  const tdsSummary = useMemo(() => {
    if (watchedType !== 'PURCHASE' || !selectedTdsSection) {
      return {
        active: false,
        tdsScaled: 0n,
        netPayableScaled: preview.grandTotalScaled,
        rateLabel: '0.00%',
        triggerLabel: 'None',
        sec206aa: false,
      }
    }
    const srv = tdsPreviewQuery.data
    if (srv && srv.tds_section_id === selectedTdsSection.id) {
      const tdsScaled = toScaledInt(srv.tds_amount)
      const net = preview.grandTotalScaled > tdsScaled ? preview.grandTotalScaled - tdsScaled : 0n
      const triggerMap: Record<string, string> = {
        BELOW_THRESHOLD: 'Below Threshold',
        SINGLE_TXN_THRESHOLD: 'Single Txn Triggered',
        ANNUAL_AGGREGATE_CATCHUP: 'Cumulative Catch-Up',
        ANNUAL_AGGREGATE: 'Annual Aggregate',
        ANNUAL_EXCESS_194Q: 'Sec 194Q Excess > ₹50L',
        NO_THRESHOLD: 'Triggered',
      }
      return {
        active: true,
        tdsScaled,
        netPayableScaled: net,
        rateLabel: `${Number(srv.rate).toFixed(2)}%`,
        triggerLabel: srv.sec_206aa_applied
          ? 'Sec 206AA 20% No-PAN'
          : (triggerMap[srv.trigger_reason] ?? srv.trigger_reason),
        sec206aa: srv.sec_206aa_applied,
      }
    }
    const hasPan = Boolean(selectedParty?.party_pan && /^[A-Z]{5}[0-9]{4}[A-Z]$/.test(selectedParty.party_pan))
    const fallbackRateStr = !hasPan
      ? selectedTdsSection.rate_no_pan
      : selectedParty?.deductee_type === 'INDIVIDUAL_HUF'
        ? selectedTdsSection.rate_individual_huf
        : selectedTdsSection.rate_company_other
    const rateScaled = toScaledInt(fallbackRateStr)
    const tdsScaled = (preview.taxableTotalScaled * rateScaled) / 1_000_000n
    const net = preview.grandTotalScaled > tdsScaled ? preview.grandTotalScaled - tdsScaled : 0n
    return {
      active: true,
      tdsScaled,
      netPayableScaled: net,
      rateLabel: `${Number(fallbackRateStr).toFixed(2)}%`,
      triggerLabel: !hasPan ? 'Sec 206AA 20% No-PAN (Est.)' : 'Calculating…',
      sec206aa: !hasPan,
    }
  }, [watchedType, selectedTdsSection, tdsPreviewQuery.data, preview.grandTotalScaled, preview.taxableTotalScaled, selectedParty])

  const submitWithIntent = async (
    data: InvoiceBuilderFormOutput,
    intent: 'DRAFT' | 'POSTED' | 'POST_PRINT',
  ) => {
    setServerErrorState(null)

    let hasValidationIssue = false
    if (
      (data.invoice_type === 'CREDIT_NOTE' || data.invoice_type === 'DEBIT_NOTE') &&
      !data.original_invoice_id
    ) {
      setError('original_invoice_id', {
        message: 'Select original posted invoice (CGST Rule 53(1A))',
      })
      hasValidationIssue = true
    }

    // Cross-validate GOODS require godown and discount bounds
    data.lines.forEach((ln, idx) => {
      const item = items.find((i) => String(i.id) === ln.item_id)
      if (item && item.item_type === 'GOODS' && !ln.godown_id) {
        setError(`lines.${idx}.godown_id`, { message: 'Select godown for goods' })
        hasValidationIssue = true
      }
      if (ln.discount_mode === 'PCT' && toScaledInt(ln.discount_value) > 1_000_000n) {
        setError(`lines.${idx}.discount_value`, { message: 'Max 100%' })
        hasValidationIssue = true
      }
      const previewLine = preview.lines[idx]
      if (
        ln.discount_mode === 'AMT' &&
        previewLine &&
        toScaledInt(ln.discount_value) > previewLine.grossScaled
      ) {
        setError(`lines.${idx}.discount_value`, { message: 'Exceeds gross' })
        hasValidationIssue = true
      }
    })
    if (isEditMode && !editInv) return
    if (isEditMode && isEditLocked) {
      setServerErrorState({
        forType: initialType,
        message: editInv?.irn
          ? 'IRN-registered invoices cannot be edited directly; issue a Credit/Debit Note.'
          : 'Cancelled invoices cannot be edited.',
      })
      return
    }
    if (isEditMode && editInv?.status === 'POSTED' && data.edit_reason.trim().length < 3) {
      setError('edit_reason', {
        message: 'MCA Rule 3(1): Edit Reason is required (min 3 characters)',
      })
      hasValidationIssue = true
    }
    if (hasValidationIssue) return

    setActiveSubmitIntent(intent)
    const targetStatus = intent === 'DRAFT' ? 'DRAFT' : 'POSTED'

    const commonPayload = {
      invoice_type: data.invoice_type,
      supply_type: data.supply_type,
      invoice_date: data.invoice_date,
      due_date: data.due_date || null,
      party_ledger_id: Number(data.party_ledger_id),
      place_of_supply: data.place_of_supply,
      is_rcm: data.supply_type === 'REGULAR' ? data.is_rcm : false,
      is_itc_eligible:
        data.invoice_type === 'PURCHASE' || data.invoice_type === 'DEBIT_NOTE'
          ? data.is_itc_eligible
          : true,
      tds_section_id:
        data.invoice_type === 'PURCHASE' && data.tds_section_id
          ? Number(data.tds_section_id)
          : null,
      enable_round_off: data.enable_round_off,
      original_invoice_id: data.original_invoice_id
        ? Number(data.original_invoice_id)
        : null,
      supplier_invoice_no: data.supplier_invoice_no || null,
      supplier_invoice_date: data.supplier_invoice_date || null,
      narration: data.narration,
      lines: data.lines.map((ln) => ({
        item_id: ln.item_id ? Number(ln.item_id) : null,
        godown_id: ln.godown_id ? Number(ln.godown_id) : null,
        description: ln.description,
        hsn_sac_code: ln.hsn_sac_code || null,
        unit_id: ln.unit_id ? Number(ln.unit_id) : null,
        uqc_code: (ln.hsn_sac_code ?? '').trim().startsWith('99')
          ? 'NA'
          : ln.uqc_code || 'NOS',
        quantity: fromScaledInt(toScaledInt(ln.quantity), 4),
        unit_price: fromScaledInt(toScaledInt(ln.unit_price), 4),
        discount_pct:
          ln.discount_mode === 'PCT'
            ? fromScaledInt(toScaledInt(ln.discount_value), 4)
            : '0.0000',
        discount_amount:
          ln.discount_mode === 'AMT'
            ? fromScaledInt(toScaledInt(ln.discount_value), 4)
            : '0.0000',
        tax_slab_id: ln.tax_slab_id ? Number(ln.tax_slab_id) : null,
        is_itc_eligible:
          data.invoice_type === 'PURCHASE' || data.invoice_type === 'DEBIT_NOTE'
            ? ln.is_itc_eligible
            : true,
        batch_ref: ln.batch_ref || null,
      })),
    }

    try {
      const saved =
        isEditMode && editingInvoiceId != null && editInv
          ? await updateInvoice.mutateAsync({
              invoiceId: editingInvoiceId,
              payload: {
                status: targetStatus,
                ...commonPayload,
                expected_version_seq: editInv.version_seq ?? 1,
                edit_reason: data.edit_reason.trim(),
              },
            })
          : await createInvoice.mutateAsync({
              status: targetStatus,
              ...commonPayload,
            })
      onSaved(saved, intent === 'POST_PRINT')
    } catch (err) {
      if (err instanceof ApiError) {
        setServerErrorState({
          forType: initialType,
          message: err.message,
          details: err.details,
        })
      } else {
        setServerErrorState({
          forType: initialType,
          message: err instanceof Error ? err.message : 'Failed to save invoice.',
        })
      }
    }
  }

  const showSupplierFields = watchedType === 'PURCHASE'
  const showOriginalInvoice =
    watchedType === 'CREDIT_NOTE' || watchedType === 'DEBIT_NOTE'
  const showRcmToggle = watchedSupply === 'REGULAR'

  return (
    <div className="space-y-4 md:space-y-5">
      {/* Header Bar */}
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <button
            type="button"
            onClick={onBack}
            className="inline-flex items-center gap-1.5 text-[12.5px] font-medium text-muted-text hover:text-primary-text cursor-pointer"
          >
            <ArrowLeft className="h-3.5 w-3.5" strokeWidth={1.75} />
            <span>Back to Invoice Register</span>
          </button>
          <div className="mt-1 flex flex-wrap items-center gap-2.5">
            <h1 className="type-h1">
              {isEditMode && editInv
                ? `Editing ${editInv.invoice_number}`
                : 'GST Tax Invoice & Inventory Billing'}
            </h1>
            {isEditMode && editInv ? (
              <Badge variant="accent" icon={false}>
                <span className="code-mono">v{editInv.version_seq ?? 1}</span>
                <span className="ml-1">Audited Edit</span>
              </Badge>
            ) : null}
            <Badge variant={preview.isInterState ? 'accent' : 'neutral'} icon={false}>
              {watchedSupply === 'EXPORT_LUT' || watchedSupply === 'SEZ_LUT'
                ? 'Zero-Rated LUT'
                : preview.isInterState
                  ? 'Inter-State · IGST'
                  : 'Intra-State · CGST + SGST'}
            </Badge>
            {isEditMode && editInv && onOpenEditLog ? (
              <Button
                type="button"
                variant="secondary"
                size="sm"
                shortcut="Alt+Q"
                leftIcon={<History className="h-3.5 w-3.5" strokeWidth={1.75} />}
                onClick={() => onOpenEditLog(editInv)}
              >
                Edit Log
              </Button>
            ) : null}
          </div>
        </div>

        {/* Segmented Invoice Type Switcher */}
        <div
          role="tablist"
          aria-label="Invoice Document Type"
          className="inline-flex flex-wrap items-center gap-1 rounded-md border border-border-input bg-muted p-[3px]"
        >
          {INVOICE_TYPE_TABS.map((tab) => {
            const active = watchedType === tab.id
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                disabled={isEditMode}
                aria-selected={active}
                onClick={() => {
                  if (isEditMode) return
                  setValue('invoice_type', tab.id)
                  setSelectedOriginalId(null)
                  setValue('original_invoice_id', '')
                  if (tab.id === 'SALES' || tab.id === 'CREDIT_NOTE') {
                    setValue('is_rcm', false)
                    if (selectedParty?.party_state_code && watchedSupply === 'REGULAR') {
                      setValue('place_of_supply', selectedParty.party_state_code)
                    }
                  } else {
                    if (watchedSupply === 'EXPORT_LUT' || watchedSupply === 'EXPORT_WPAY') {
                      setValue('supply_type', 'REGULAR')
                    }
                    setValue('place_of_supply', originState)
                  }
                }}
                className={cn(
                  'inline-flex h-8 items-center gap-1.5 rounded-sm px-2.5 text-[12.5px] transition-colors duration-[var(--dur-fast)]',
                  isEditMode ? 'cursor-not-allowed opacity-70' : 'cursor-pointer',
                  active
                    ? 'bg-surface font-semibold text-primary-text shadow-sm'
                    : 'font-medium text-muted-text hover:text-primary-text',
                )}
              >
                <span>{tab.label}</span>
                {tab.shortcut && !isEditMode ? <Kbd>{tab.shortcut}</Kbd> : null}
              </button>
            )
          })}
        </div>
      </div>

      {/* Edit Lock Banner (IRN / Cancelled) */}
      {isEditMode && isEditLocked && editInv ? (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded-md border border-[var(--status-warning-border)] bg-warning-bg px-4 py-3 text-[13px] text-warning"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" strokeWidth={2} aria-hidden="true" />
          <div className="space-y-0.5">
            <p className="font-semibold">
              {editInv.irn
                ? 'IRN Registered — Direct Edit Locked'
                : 'Cancelled Document — Edit Locked'}
            </p>
            <p className="text-[12.5px]">
              {editInv.irn
                ? `IRN ${editInv.irn.slice(0, 16)}… is registered on the NIC portal. Issue a Credit/Debit Note instead of editing in place.`
                : 'Cancelled documents are preserved in the MCA Edit Log and cannot be modified.'}
            </p>
          </div>
        </div>
      ) : null}

      {/* Inline Backend Error Banner (e.g. HTTP 422 INSUFFICIENT_STOCK) */}
      {serverError ? (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded-md border border-[var(--status-danger-border)] bg-danger-bg px-4 py-3 text-[13px] text-danger"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" strokeWidth={2} aria-hidden="true" />
          <div className="space-y-1">
            <p className="font-semibold">{serverError.message}</p>
            {serverError.details &&
            'available_qty' in serverError.details &&
            'requested_qty' in serverError.details ? (
              <p className="code-mono text-[12px]">
                Requested: {String(serverError.details.requested_qty)} · Available in Godown:{' '}
                {String(serverError.details.available_qty)}
              </p>
            ) : null}
          </div>
        </div>
      ) : null}

      <form
        id={INVOICE_BUILDER_FORM_ID}
        onSubmit={handleSubmit((data) => submitWithIntent(data, 'POSTED'))}
        className="space-y-4"
        noValidate
      >
        {/* Header Metadata Card */}
        <Card>
          <div className="grid grid-cols-1 gap-4 md:grid-cols-12">
            <div className="md:col-span-5 flex flex-col gap-1.5">
              <label
                htmlFor="inv-party-select"
                className="text-[13px] font-medium text-primary-text"
              >
                {watchedType === 'PURCHASE' || watchedType === 'DEBIT_NOTE'
                  ? 'Supplier / Vendor Ledger'
                  : 'Customer / Buyer Ledger'}
              </label>
              <div className="flex items-center gap-2">
                <LedgerCombobox
                  id="inv-party-select"
                  ariaLabel={
                    watchedType === 'PURCHASE' || watchedType === 'DEBIT_NOTE'
                      ? 'Supplier / Vendor Ledger'
                      : 'Customer / Buyer Ledger'
                  }
                  ledgers={partyLedgers}
                  valueField="id"
                  value={watchedPartyId ? Number(watchedPartyId) : null}
                  error={errors.party_ledger_id?.message}
                  placeholder={
                    isSalesSide
                      ? 'Search customer by name, code, or GSTIN...'
                      : 'Search supplier by name, code, or GSTIN...'
                  }
                  onChange={(nextVal) =>
                    handlePartyChange(nextVal ? String(nextVal) : '')
                  }
                  onCreateNew={(typed) => {
                    setCreatePartyInitialName(typed)
                    setCreatePartyOpen(true)
                  }}
                  createNewLabel={isSalesSide ? 'New Customer' : 'New Vendor'}
                  className="min-w-0 flex-1"
                />
                <Button
                  type="button"
                  variant="secondary"
                  size="md"
                  onClick={() => {
                    setCreatePartyInitialName('')
                    setCreatePartyOpen(true)
                  }}
                  leftIcon={<Plus className="h-3.5 w-3.5" strokeWidth={2} />}
                  shortcut="Alt+C"
                  className="shrink-0 px-3 text-[13px]"
                >
                  New Party
                </Button>
              </div>
              {errors.party_ledger_id ? (
                <p className="text-[12px] font-medium text-danger">
                  {errors.party_ledger_id.message}
                </p>
              ) : selectedParty ? (
                <div className="space-y-1.5">
                  <div className="flex flex-wrap items-center gap-2 text-[12px] text-muted-text">
                    <span className="code-mono">
                      GSTIN: {selectedParty.party_gstin ?? 'Unregistered'}
                    </span>
                    <span>·</span>
                    <span>State: {getGstStateName(selectedParty.party_state_code)}</span>
                    {watchedType === 'PURCHASE' && selectedVendorGrade ? (
                      <VendorGradeBadge
                        grade={selectedVendorGrade.grade}
                        matchRate={selectedVendorGrade.match_rate}
                      />
                    ) : null}
                    {watchedType === 'PURCHASE' && selectedParty.is_msme_vendor ? (
                      <Badge variant="warning">
                        <Building2 className="h-3 w-3" />
                        MSME 43B(h) · {selectedParty.msme_payment_terms_days ?? 45}d cap
                        {selectedParty.msme_udyam_no ? ` (${selectedParty.msme_udyam_no})` : ''}
                      </Badge>
                    ) : null}
                  </div>
                  {watchedType === 'PURCHASE' &&
                  selectedVendorGrade &&
                  Number(selectedVendorGrade.gst_at_risk) > 0 ? (
                    <div className="flex flex-wrap items-center justify-between gap-2 rounded-sm border border-[var(--status-warning-border)] bg-warning-bg px-2.5 py-1.5 text-[11.5px]">
                      <span className="text-primary-text">
                        ITC Risk:{' '}
                        <span className="tabular-nums font-semibold">
                          {formatCurrency(selectedVendorGrade.gst_at_risk)}
                        </span>{' '}
                        across {selectedVendorGrade.missing_in_2b_count + selectedVendorGrade.mismatched_bills} past bill(s)
                      </span>
                      <a
                        href={buildWhatsAppChaserUrl(
                          selectedParty.party_phone ?? selectedVendorGrade.party_phone,
                          buildGstr2bVendorChaserText({
                            companyName: company?.name ?? 'Our Team',
                            vendorName: selectedParty.name,
                            missingInvoices: selectedVendorGrade.missing_invoices.map((m) => ({
                              invoiceNumber: m.supplier_invoice_no || m.invoice_number,
                              invoiceDate: m.invoice_date,
                              gstAmount: m.gst_at_risk,
                              issueType: m.issue_type,
                            })),
                            totalGstAtRisk: selectedVendorGrade.gst_at_risk,
                          }),
                        )}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1 font-medium text-accent hover:underline"
                      >
                        <MessageCircle className="h-3 w-3" />
                        WhatsApp Chaser
                      </a>
                    </div>
                  ) : null}
                </div>
              ) : null}
            </div>

            <div className="md:col-span-3 flex flex-col gap-1.5">
              <label
                htmlFor="inv-supply-type"
                className="text-[13px] font-medium text-primary-text"
              >
                GST Supply Type
              </label>
              <select
                id="inv-supply-type"
                value={watchedSupply}
                onChange={(e) => handleSupplyChange(e.target.value as GstSupplyType)}
                className="h-[var(--control-h)] w-full rounded-sm border border-border-input bg-surface px-3 text-[13.5px] text-primary-text"
              >
                {SUPPLY_TYPE_OPTIONS.filter(
                  (opt) =>
                    !isBuySideDoc ||
                    (opt.value !== 'EXPORT_LUT' && opt.value !== 'EXPORT_WPAY'),
                ).map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </div>

            <div className="md:col-span-2">
              <Input
                label="Invoice Date"
                type="date"
                error={errors.invoice_date?.message}
                {...register('invoice_date')}
              />
            </div>

            <div className="md:col-span-2">
              <Input label="Due Date" type="date" {...register('due_date')} />
            </div>

            <div className="md:col-span-4 flex flex-col gap-1.5">
              <label
                htmlFor="inv-pos-select"
                className="text-[13px] font-medium text-primary-text"
              >
                Place of Supply (Origin: {getGstStateName(effectiveOriginState)})
              </label>
              <select
                id="inv-pos-select"
                {...register('place_of_supply')}
                className="h-[var(--control-h)] w-full rounded-sm border border-border-input bg-surface px-3 text-[13.5px] text-primary-text"
              >
                {INDIAN_GST_STATES.map((st) => (
                  <option key={st.code} value={st.code}>
                    {st.code} · {st.name}
                  </option>
                ))}
              </select>
            </div>

            {showSupplierFields ? (
              <>
                <div className="md:col-span-3">
                  <Input
                    label="Supplier Invoice No."
                    placeholder="e.g. SMC/26-27/204"
                    className="tabular-mono"
                    {...register('supplier_invoice_no')}
                  />
                </div>
                <div className="md:col-span-2">
                  <Input
                    label="Supplier Inv. Date"
                    type="date"
                    {...register('supplier_invoice_date')}
                  />
                </div>
              </>
            ) : null}

            {showOriginalInvoice ? (
              <div className="md:col-span-5 flex flex-col gap-1.5">
                <label
                  htmlFor="inv-original-select"
                  className="text-[13px] font-medium text-primary-text"
                >
                  Original Posted Invoice * (CGST Rule 53(1A))
                </label>
                <select
                  id="inv-original-select"
                  value={watchedOriginalId ?? ''}
                  onChange={(e) => {
                    const val = e.target.value
                    prefilledOrigRef.current = null
                    setValue('original_invoice_id', val, { shouldValidate: true })
                    setSelectedOriginalId(val ? Number(val) : null)
                  }}
                  className={cn(
                    'h-[var(--control-h)] w-full rounded-sm border bg-surface px-3 text-[13.5px] text-primary-text',
                    errors.original_invoice_id ? 'border-danger' : 'border-border-input',
                  )}
                >
                  <option value="">Select original posted invoice...</option>
                  {eligibleOriginalInvoices.map((inv) => (
                    <option key={inv.id} value={inv.id}>
                      {inv.invoice_number} · {inv.party_name_snapshot} (
                      {formatCurrency(inv.grand_total)})
                    </option>
                  ))}
                </select>
                {errors.original_invoice_id ? (
                  <p className="text-[12px] font-medium text-danger">
                    {errors.original_invoice_id.message}
                  </p>
                ) : null}
              </div>
            ) : null}

            {watchedType === 'PURCHASE' ? (
              <div className="md:col-span-4 flex flex-col gap-1.5">
                <label
                  htmlFor="inv-tds-section"
                  className="text-[13px] font-medium text-primary-text"
                >
                  TDS Section (u/s 194 · Excl. GST)
                </label>
                <select
                  id="inv-tds-section"
                  {...register('tds_section_id')}
                  className="h-[var(--control-h)] w-full rounded-sm border border-border-input bg-surface px-3 text-[13.5px] text-primary-text"
                >
                  <option value="">No TDS Applicable</option>
                  {tdsSections.map((sec) => (
                    <option key={sec.id} value={sec.id}>
                      {sec.section_code} · {sec.description} ({Number(sec.rate_company_other).toFixed(1)}%)
                    </option>
                  ))}
                </select>
                {selectedParty ? (
                  <p className="text-[11.5px] text-muted-text">
                    PAN:{' '}
                    <span className="code-mono">
                      {selectedParty.party_pan ?? 'PANNOTAVBL (Sec 206AA 20%)'}
                    </span>{' '}
                    · {selectedParty.deductee_type === 'INDIVIDUAL_HUF' ? 'Ind/HUF' : 'Co/Other'}
                  </p>
                ) : null}
              </div>
            ) : null}

            <div className="md:col-span-3 flex flex-wrap items-end gap-4 pb-2">
              <label className="inline-flex items-center gap-2 text-[13px] font-medium text-primary-text cursor-pointer">
                <input
                  type="checkbox"
                  {...register('enable_round_off')}
                  className="h-4 w-4 rounded-sm border border-border-input accent-[var(--accent-primary)]"
                />
                <span>Nearest-Rupee Round Off</span>
              </label>

              {isBuySideDoc ? (
                <label className="inline-flex items-center gap-2 text-[13px] font-medium text-primary-text cursor-pointer">
                  <input
                    type="checkbox"
                    {...register('is_itc_eligible')}
                    className="h-4 w-4 rounded-sm border border-border-input accent-[var(--accent-primary)]"
                  />
                  <span>Header ITC Eligible (Sec 17(5))</span>
                </label>
              ) : null}

              {showRcmToggle ? (
                <label className="inline-flex items-center gap-2 text-[13px] font-medium text-primary-text cursor-pointer">
                  <input
                    type="checkbox"
                    {...register('is_rcm')}
                    className="h-4 w-4 rounded-sm border border-border-input accent-[var(--accent-primary)]"
                  />
                  <span>Reverse Charge (RCM)</span>
                </label>
              ) : null}
            </div>
          </div>

          {showRcmToggle && watchedRcm ? (
            <div
              role="status"
              className="mt-4 flex items-center gap-2.5 rounded-md border border-[var(--status-warning-border)] bg-warning-bg px-3.5 py-2.5 text-[13px] font-medium text-warning"
            >
              <AlertTriangle className="h-4 w-4 shrink-0" strokeWidth={1.75} aria-hidden="true" />
              <span>
                {isBuySideDoc
                  ? 'Reverse Charge Mechanism (RCM) active: Vendor payable excludes self-assessed GST. Ledger posts Input GST (Dr) and head-wise Output GST (RCM Cash) (Cr) separately.'
                  : 'Outward RCM (Sec 9(3)) active: Tax is disclosed on invoice for recipient compliance only; invoice total and books exclude Output GST liability.'}
              </span>
            </div>
          ) : null}
        </Card>

        {/* Line Items Grid */}
        <Card padding="none">
          <CardHeader>
            <div>
              <CardTitle>Invoice Line Items</CardTitle>
              <p className="mt-0.5 text-[12.5px] text-muted-text">
                Select inventory item to auto-fill HSN/SAC, UQC, GST slab, and godown.
              </p>
            </div>
            <Button
              variant="secondary"
              size="sm"
              leftIcon={<Plus className="h-3.5 w-3.5" strokeWidth={2} />}
              onClick={() =>
                append({
                  item_id: '',
                  godown_id: defaultGodown ? String(defaultGodown.id) : '',
                  description: '',
                  hsn_sac_code: '',
                  unit_id: '',
                  uqc_code: 'NOS',
                  quantity: '1.00',
                  unit_price: '0.00',
                  discount_mode: 'PCT',
                  discount_value: '0.00',
                  tax_slab_id: slabs[3]?.id ? String(slabs[3].id) : '',
                  is_itc_eligible: true,
                  batch_ref: '',
                })
              }
            >
              Add Line
            </Button>
          </CardHeader>

          <div className="table-scroll">
            <table className="w-max min-w-full table-auto border-separate border-spacing-0 text-left text-[13px]">
              <thead className="bg-table-header">
                <tr className="h-9 text-[11px] font-semibold uppercase tracking-[0.05em] text-muted-text">
                  <th className="min-w-[220px] px-3.5 py-2">Item / Description</th>
                  <th className="min-w-[150px] px-3.5 py-2">Godown</th>
                  <th className="min-w-[96px] px-3.5 py-2">HSN/SAC</th>
                  <th className="min-w-[100px] px-3.5 py-2 text-right">Qty</th>
                  <th className="min-w-[168px] px-3.5 py-2">Unit (UQC)</th>
                  <th className="min-w-[120px] px-3.5 py-2 text-right">Rate (₹)</th>
                  <th className="min-w-[144px] px-3.5 py-2 text-right">Discount</th>
                  <th className="min-w-[120px] px-3.5 py-2">GST Slab</th>
                  <th className="min-w-[116px] px-3.5 py-2 text-right">Taxable</th>
                  {preview.isInterState ? (
                    <th className="min-w-[110px] px-3.5 py-2 text-right">IGST</th>
                  ) : (
                    <>
                      <th className="min-w-[100px] px-3.5 py-2 text-right">CGST</th>
                      <th className="min-w-[100px] px-3.5 py-2 text-right">SGST</th>
                    </>
                  )}
                  <th className="min-w-[124px] px-3.5 py-2 text-right">Line Total</th>
                  <th className="min-w-[52px] px-3 py-2 text-center">Del</th>
                </tr>
              </thead>
              <tbody>
                {fields.map((field, idx) => {
                  const rowVals = watchedLines[idx]
                  const selectedItem = items.find((i) => String(i.id) === rowVals?.item_id)
                  const isService = selectedItem?.item_type === 'SERVICE'
                  const lineErr = errors.lines?.[idx]
                  const calc = preview.lines[idx]

                  return (
                    <tr key={field.id} className="border-b border-border-row align-top">
                      <td className="px-3 py-2.5 space-y-1.5">
                        <select
                          aria-label={`Line ${idx + 1} Item`}
                          value={rowVals?.item_id ?? ''}
                          onChange={(e) => handleItemSelect(idx, e.target.value)}
                          className="h-9 w-full rounded-sm border border-border-input bg-surface px-2 text-[13px] text-primary-text"
                        >
                          <option value="">Custom / Non-Item Line</option>
                          {items.map((it) => (
                            <option key={it.id} value={it.id}>
                              {it.sku} · {it.name} ({it.item_type === 'SERVICE' ? 'Svc' : it.valuation_method})
                            </option>
                          ))}
                        </select>
                        <input
                          type="text"
                          aria-label={`Line ${idx + 1} Description`}
                          placeholder="Item or service description..."
                          {...register(`lines.${idx}.description`)}
                          className={cn(
                            'h-8 w-full rounded-sm border bg-surface px-2 text-[12.5px] text-primary-text',
                            lineErr?.description ? 'border-danger' : 'border-border-input',
                          )}
                        />
                        {lineErr?.description ? (
                          <p className="text-[11px] text-danger">{lineErr.description.message}</p>
                        ) : null}
                      </td>

                      <td className="px-2.5 py-2.5">
                        {isService ? (
                          <div className="flex h-9 items-center justify-center rounded-sm border border-border-subtle bg-muted text-[12px] text-disabled-text">
                            N/A (Service)
                          </div>
                        ) : (
                          <>
                            <select
                              aria-label={`Line ${idx + 1} Godown`}
                              {...register(`lines.${idx}.godown_id`)}
                              className={cn(
                                'h-9 w-full rounded-sm border bg-surface px-2 text-[12.5px] text-primary-text',
                                lineErr?.godown_id ? 'border-danger' : 'border-border-input',
                              )}
                            >
                              <option value="">Select...</option>
                              {godowns.map((g) => (
                                <option key={g.id} value={g.id}>
                                  {g.code}
                                </option>
                              ))}
                            </select>
                            {watchedType === 'PURCHASE' ? (
                              <input
                                type="text"
                                placeholder="Batch (auto)"
                                aria-label={`Line ${idx + 1} Batch`}
                                {...register(`lines.${idx}.batch_ref`)}
                                className="mt-1.5 h-8 w-full rounded-sm border border-border-input bg-surface px-2 code-mono text-[11.5px] text-primary-text"
                              />
                            ) : null}
                          </>
                        )}
                      </td>

                      <td className="px-2.5 py-2.5">
                        <input
                          type="text"
                          aria-label={`Line ${idx + 1} HSN/SAC`}
                          placeholder="8544"
                          {...register(`lines.${idx}.hsn_sac_code`, {
                            onChange: (e: React.ChangeEvent<HTMLInputElement>) => {
                              if (
                                !selectedItem &&
                                e.target.value.trim().startsWith('99')
                              ) {
                                setValue(`lines.${idx}.unit_id`, '')
                                setValue(`lines.${idx}.uqc_code`, 'NA')
                              }
                            },
                          })}
                          className="h-9 w-full rounded-sm border border-border-input bg-surface px-2 code-mono text-[12.5px] text-primary-text"
                        />
                      </td>

                      <td className="px-2.5 py-2.5">
                        <input
                          type="text"
                          inputMode="decimal"
                          aria-label={`Line ${idx + 1} Quantity`}
                          {...register(`lines.${idx}.quantity`)}
                          className={cn(
                            'h-9 w-full rounded-sm border bg-surface px-2 text-right code-mono text-[13px] text-primary-text',
                            lineErr?.quantity ? 'border-danger' : 'border-border-input',
                          )}
                        />
                        {lineErr?.quantity ? (
                          <p className="mt-1 text-[11px] text-danger">{lineErr.quantity.message}</p>
                        ) : null}
                      </td>

                      <td className="px-2.5 py-2.5">
                        {selectedItem ? (
                          selectedItem.item_type === 'SERVICE' ? (
                            <div className="flex h-9 items-center justify-between rounded-sm border border-border-subtle bg-muted px-2.5 text-[12px] text-muted-text">
                              <span className="code-mono font-semibold text-primary-text">NA</span>
                              <span>Service</span>
                            </div>
                          ) : (
                            (() => {
                              const primaryUnit = units.find(
                                (u) => u.id === selectedItem.unit_id,
                              )
                              const compoundUnits = units.filter(
                                (u) => u.base_unit_id === selectedItem.unit_id,
                              )
                              const compatibleUnits = primaryUnit
                                ? [primaryUnit, ...compoundUnits]
                                : compoundUnits
                              const chosenUnit = units.find(
                                (u) => String(u.id) === (rowVals?.unit_id || String(selectedItem.unit_id)),
                              )

                              if (compatibleUnits.length > 1) {
                                return (
                                  <div>
                                    <select
                                      aria-label={`Line ${idx + 1} Unit`}
                                      value={rowVals?.unit_id || String(selectedItem.unit_id)}
                                      onChange={(e) => {
                                        const nextUnit = compatibleUnits.find(
                                          (u) => String(u.id) === e.target.value,
                                        )
                                        setValue(`lines.${idx}.unit_id`, e.target.value)
                                        if (nextUnit) {
                                          setValue(`lines.${idx}.uqc_code`, nextUnit.uqc_code)
                                        }
                                      }}
                                      className="h-9 w-full rounded-sm border border-border-input bg-surface px-2 text-[12.5px] text-primary-text"
                                    >
                                      {compatibleUnits.map((u) => (
                                        <option key={u.id} value={u.id}>
                                          {u.symbol} ({u.uqc_code})
                                        </option>
                                      ))}
                                    </select>
                                    {chosenUnit?.base_unit_id === selectedItem.unit_id &&
                                    chosenUnit.conversion_factor ? (
                                      <p className="mt-1 code-mono text-[10.5px] text-muted-text">
                                        1 {chosenUnit.symbol} = {chosenUnit.conversion_factor}{' '}
                                        {selectedItem.unit_symbol}
                                      </p>
                                    ) : null}
                                  </div>
                                )
                              }

                              return (
                                <div className="flex h-9 items-center justify-between rounded-sm border border-border-subtle bg-muted px-2.5 text-[12px] text-primary-text">
                                  <span className="truncate font-medium">
                                    {selectedItem.unit_symbol}
                                  </span>
                                  <span className="code-mono text-[11px] font-semibold text-accent">
                                    {selectedItem.unit_uqc}
                                  </span>
                                </div>
                              )
                            })()
                          )
                        ) : (rowVals?.hsn_sac_code ?? '').trim().startsWith('99') ? (
                          <div className="flex h-9 items-center justify-between rounded-sm border border-border-subtle bg-muted px-2.5 text-[12px] text-muted-text">
                            <span className="code-mono font-semibold text-primary-text">NA</span>
                            <span>SAC Service</span>
                          </div>
                        ) : (
                          <UqcCombobox
                            compact
                            excludeNA
                            ariaLabel={`Line ${idx + 1} GST UQC`}
                            value={rowVals?.uqc_code || 'NOS'}
                            onChange={(code) => {
                              setValue(`lines.${idx}.unit_id`, '')
                              setValue(`lines.${idx}.uqc_code`, code)
                            }}
                          />
                        )}
                      </td>

                      <td className="px-2.5 py-2.5">
                        <input
                          type="text"
                          inputMode="decimal"
                          aria-label={`Line ${idx + 1} Unit Price`}
                          {...register(`lines.${idx}.unit_price`)}
                          className={cn(
                            'h-9 w-full rounded-sm border bg-surface px-2 text-right code-mono text-[13px] text-primary-text',
                            lineErr?.unit_price ? 'border-danger' : 'border-border-input',
                          )}
                        />
                      </td>

                      <td className="px-2.5 py-2.5">
                        <div className="flex items-center gap-1">
                          <select
                            aria-label={`Line ${idx + 1} Discount Mode`}
                            {...register(`lines.${idx}.discount_mode`)}
                            className="h-9 w-12 shrink-0 rounded-sm border border-border-input bg-muted px-1 text-[12px] font-semibold text-primary-text"
                          >
                            <option value="PCT">%</option>
                            <option value="AMT">₹</option>
                          </select>
                          <input
                            type="text"
                            inputMode="decimal"
                            aria-label={`Line ${idx + 1} Discount`}
                            {...register(`lines.${idx}.discount_value`)}
                            className={cn(
                              'h-9 w-full rounded-sm border bg-surface px-2 text-right code-mono text-[12.5px] text-primary-text',
                              lineErr?.discount_value ? 'border-danger' : 'border-border-input',
                            )}
                          />
                        </div>
                        {lineErr?.discount_value ? (
                          <p className="mt-1 text-[11px] text-danger">
                            {lineErr.discount_value.message}
                          </p>
                        ) : null}
                      </td>

                      <td className="px-2.5 py-2.5">
                        <select
                          aria-label={`Line ${idx + 1} Tax Slab`}
                          {...register(`lines.${idx}.tax_slab_id`)}
                          className="h-9 w-full rounded-sm border border-border-input bg-surface px-2 text-[12.5px] text-primary-text"
                        >
                          <option value="">0% Nil</option>
                          {slabs.map((s) => (
                            <option key={s.id} value={s.id}>
                              {s.code}
                            </option>
                          ))}
                        </select>
                        {isBuySideDoc ? (
                          <label className="mt-1.5 inline-flex items-center gap-1.5 text-[11px] font-medium text-muted-text cursor-pointer">
                            <input
                              type="checkbox"
                              {...register(`lines.${idx}.is_itc_eligible`)}
                              className="h-3.5 w-3.5 rounded-sm border border-border-input accent-[var(--accent-primary)]"
                            />
                            <span
                              className={
                                rowVals?.is_itc_eligible === false ? 'text-warning font-semibold' : undefined
                              }
                            >
                              {rowVals?.is_itc_eligible === false ? 'Blocked 17(5)' : 'ITC Eligible'}
                            </span>
                          </label>
                        ) : null}
                      </td>

                      <td className="px-2.5 py-2.5 pt-4 text-right code-mono text-[13px] text-primary-text">
                        {formatCurrency(calc?.taxableScaled ?? 0n, { showSymbol: false })}
                      </td>

                      {preview.isInterState ? (
                        <td className="px-2.5 py-2.5 pt-3 text-right code-mono text-[12.5px] text-primary-text">
                          <div>{formatCurrency(calc?.igstAmountScaled ?? 0n, { showSymbol: false })}</div>
                          <div className="text-[11px] text-muted-text">
                            {formatTaxRateLabel(calc?.igstRateScaled ?? 0n)}
                          </div>
                        </td>
                      ) : (
                        <>
                          <td className="px-2.5 py-2.5 pt-3 text-right code-mono text-[12.5px] text-primary-text">
                            <div>
                              {formatCurrency(calc?.cgstAmountScaled ?? 0n, { showSymbol: false })}
                            </div>
                            <div className="text-[11px] text-muted-text">
                              {formatTaxRateLabel(calc?.cgstRateScaled ?? 0n)}
                            </div>
                          </td>
                          <td className="px-2.5 py-2.5 pt-3 text-right code-mono text-[12.5px] text-primary-text">
                            <div>
                              {formatCurrency(calc?.sgstAmountScaled ?? 0n, { showSymbol: false })}
                            </div>
                            <div className="text-[11px] text-muted-text">
                              {formatTaxRateLabel(calc?.sgstRateScaled ?? 0n)}
                            </div>
                          </td>
                        </>
                      )}

                      <td className="px-3 py-2.5 pt-4 text-right code-mono text-[13.5px] font-semibold text-primary-text">
                        {formatCurrency(calc?.lineTotalScaled ?? 0n, { showSymbol: false })}
                      </td>

                      <td className="px-2 py-2.5 text-center">
                        <button
                          type="button"
                          disabled={fields.length <= 1}
                          onClick={() => remove(idx)}
                          aria-label={`Remove line ${idx + 1}`}
                          className="inline-flex h-9 w-9 items-center justify-center rounded-sm text-muted-text hover:bg-danger-bg hover:text-danger disabled:cursor-not-allowed disabled:opacity-35 cursor-pointer"
                        >
                          <Trash2 className="h-4 w-4" strokeWidth={1.75} />
                        </button>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </Card>

        {/* Narration + Sticky Summary Footer */}
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12 items-start">
          <Card className="lg:col-span-6 space-y-3">
            <Input
              label="Narration / Delivery Note"
              placeholder="e.g. Being goods supplied against PO #... via Noida Warehouse"
              error={errors.narration?.message}
              {...register('narration')}
            />
            {isEditMode ? (
              <Input
                label={
                  editInv?.status === 'POSTED'
                    ? 'MCA Audit Edit Reason (Required)'
                    : 'Edit Reason (Optional for Draft)'
                }
                placeholder="e.g. Quantity revised from 5 to 8 per buyer amendment #PO-42"
                helperText="Recorded immutably in MCA Rule 3(1) Edit Log alongside Before/After diffs."
                error={errors.edit_reason?.message}
                disabled={isEditLocked}
                {...register('edit_reason')}
              />
            ) : null}
          </Card>

          <Card className="lg:col-span-6 space-y-4">
            <div className="grid grid-cols-2 gap-x-6 gap-y-2 text-[13px]">
              <div className="flex items-center justify-between">
                <span className="text-muted-text">Subtotal (Gross)</span>
                <span className="code-mono font-medium text-primary-text">
                  {formatCurrency(preview.subtotalScaled)}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-muted-text">Total Discount</span>
                <span className="code-mono font-medium text-primary-text">
                  {formatCurrency(preview.totalDiscountScaled)}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-muted-text">Taxable Value</span>
                <span className="code-mono font-semibold text-primary-text">
                  {formatCurrency(preview.taxableTotalScaled)}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-muted-text">
                  {preview.isInterState ? 'IGST Total' : 'CGST + SGST'}
                </span>
                <span className="code-mono font-medium text-primary-text">
                  {preview.isInterState
                    ? formatCurrency(preview.igstTotalScaled)
                    : `${formatCurrency(preview.cgstTotalScaled)} + ${formatCurrency(preview.sgstTotalScaled)}`}
                </span>
              </div>
              {preview.cessTotalScaled > 0n ? (
                <div className="flex items-center justify-between">
                  <span className="text-muted-text">Cess Total</span>
                  <span className="code-mono font-medium text-primary-text">
                    {formatCurrency(preview.cessTotalScaled)}
                  </span>
                </div>
              ) : null}
              <div className="flex items-center justify-between">
                <span className="text-muted-text">Round Off</span>
                <span className="code-mono font-medium text-primary-text">
                  {formatCurrency(preview.roundOffScaled, { negativeStyle: 'minus' })}
                </span>
              </div>
              <div className="col-span-2 mt-2 flex items-center justify-between border-t-2 border-border-strong pt-2.5">
                <div className="flex items-center gap-2">
                  <span className="type-h3">
                    {watchedRcm && showRcmToggle ? 'Vendor Payable (Excl. RCM Tax)' : 'Grand Total'}
                  </span>
                  <Badge
                    variant="success"
                    icon={<CheckCircle2 className="h-3.5 w-3.5" strokeWidth={2} />}
                  >
                    Auto-Balanced
                  </Badge>
                </div>
                <span className="type-h2 num-tabular font-bold text-primary-text">
                  {formatCurrency(preview.grandTotalScaled)}
                </span>
              </div>

              {tdsSummary.active ? (
                <div className="col-span-2 mt-1 space-y-1.5 rounded-sm border border-border-subtle bg-muted px-3 py-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="text-[12.5px] font-medium text-muted-text">
                        TDS u/s {selectedTdsSection?.section_code} ({tdsSummary.rateLabel})
                      </span>
                      <Badge
                        variant={tdsSummary.sec206aa ? 'warning' : 'accent'}
                        icon={false}
                      >
                        {tdsSummary.triggerLabel}
                      </Badge>
                    </div>
                    <span className="code-mono font-semibold text-warning">
                      −{formatCurrency(tdsSummary.tdsScaled)}
                    </span>
                  </div>
                  <div className="flex items-center justify-between border-t border-border-subtle pt-1.5">
                    <span className="text-[13px] font-semibold text-primary-text">
                      Net Vendor Payable (Post-TDS)
                    </span>
                    <span className="num-tabular text-[15px] font-bold text-primary-text">
                      {formatCurrency(tdsSummary.netPayableScaled)}
                    </span>
                  </div>
                </div>
              ) : null}
            </div>

            <div className="flex flex-wrap items-center justify-end gap-2.5 border-t border-border-subtle pt-3">
              {!isEditMode ? (
                <Button
                  type="button"
                  variant="secondary"
                  loading={createInvoice.isPending && activeSubmitIntent === 'DRAFT'}
                  leftIcon={<Save className="h-4 w-4" strokeWidth={1.75} />}
                  onClick={() => {
                    void handleSubmit((data) => submitWithIntent(data, 'DRAFT'))()
                  }}
                >
                  Save as Draft
                </Button>
              ) : null}
              <Button
                type="button"
                variant="secondary"
                disabled={isEditLocked || (isEditMode && editDetailQuery.isLoading)}
                loading={
                  (createInvoice.isPending || updateInvoice.isPending) &&
                  activeSubmitIntent === 'POST_PRINT'
                }
                leftIcon={<Printer className="h-4 w-4" strokeWidth={1.75} />}
                onClick={() => {
                  void handleSubmit((data) => submitWithIntent(data, 'POST_PRINT'))()
                }}
              >
                {isEditMode ? 'Save & Print A4' : 'Post & Print A4'}
              </Button>
              <Button
                type="submit"
                variant="primary"
                shortcut="Ctrl+Enter"
                disabled={isEditLocked || (isEditMode && editDetailQuery.isLoading)}
                loading={
                  (createInvoice.isPending || updateInvoice.isPending) &&
                  activeSubmitIntent === 'POSTED'
                }
                leftIcon={<Send className="h-4 w-4" strokeWidth={1.75} />}
              >
                {isEditMode ? 'Save Audited Edit' : 'Post Invoice'}
              </Button>
            </div>
          </Card>
        </div>
      </form>

      <CreateLedgerDrawer
        open={createPartyOpen}
        onClose={() => {
          setCreatePartyOpen(false)
          setCreatePartyInitialName('')
        }}
        preset={isSalesSide ? 'CUSTOMER' : 'VENDOR'}
        initialName={createPartyInitialName}
        onCreated={handlePartyCreated}
        onNotify={onNotify}
      />
    </div>
  )
}
