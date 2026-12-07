import { useCallback, useEffect, useMemo, useState } from 'react'
import { AnimatePresence, MotionConfig, motion } from 'motion/react'
import { CheckCircle2, Construction } from 'lucide-react'
import type { AuditEntityType, VoucherDTO } from './lib/api'
import { WORKSPACE_NAV_META, type VoucherType } from './lib/dummyData'
import type { InvoiceDetailDTO, InvoiceListItemDTO, InvoiceType } from './api/gstInventory'
import { useCompanyContext, useDayBook, useLedgers } from './hooks/useAccounting'
import { useKeymap } from './hooks/useKeymap'
import { useTheme, type ThemeMode } from './hooks/useTheme'
import { AuthProvider, useAuth } from './hooks/useAuth'
import { AuthPage } from './features/auth/AuthPage'
import {
  loadInitialWorkspacePersona,
  saveWorkspacePersona,
  WorkspacePersonaContext,
  type WorkspacePersona,
} from './hooks/useWorkspacePersona'
import { AppShell } from './components/layout/AppShell'
import { Button } from './components/ui/Button'
import { Card } from './components/ui/Card'
import { CommandPalette } from './components/ui/CommandPalette'
import { EmptyState } from './components/ui/EmptyState'
import { ShortcutSheetModal } from './components/ui/ShortcutSheetModal'
import { AuditTrailView } from './features/audit/AuditTrailView'
import { EditLogDrawer } from './features/audit/EditLogDrawer'
import { FinancialCommandPage } from './features/dashboard/FinancialCommandPage'
import {
  QUICK_VOUCHER_FORM_ID,
  QuickVoucherDrawer,
} from './features/dashboard/QuickVoucherDrawer'
import { ChartOfAccountsView } from './features/accounting/ChartOfAccountsView'
import { DayBookView } from './features/accounting/DayBookView'
import { LedgerStatementView } from './features/accounting/LedgerStatementView'
import { TrialBalanceView } from './features/accounting/TrialBalanceView'
import { ProfitLossView } from './features/accounting/ProfitLossView'
import { BalanceSheetView } from './features/accounting/BalanceSheetView'
import {
  INVOICE_BUILDER_FORM_ID,
  InvoiceBuilderPage,
} from './features/vouchers/InvoiceBuilderPage'
import { InvoiceListPage } from './features/vouchers/InvoiceListPage'
import { TaxInvoicePrintView } from './features/vouchers/TaxInvoicePrintView'
import { InventoryPage } from './features/inventory/InventoryPage'
import { BankingReconWorkbench } from './features/banking/BankingReconWorkbench'
import { QUICK_ADD_RECON_FORM_ID } from './features/banking/ReconContextInspector'
import { ComplianceHubPage, type IndiaTaxTab } from './features/tax/ComplianceHubPage'
import { AutomationPage } from './features/automation/AutomationPage'
import { BulkImportPage } from './features/imports/BulkImportPage'
import { CleanupRadarView } from './features/reports/CleanupRadarView'
import { InvoiceStudioView } from './features/settings/InvoiceStudioView'
import {
  ColumnarRegisterView,
  type ColumnarRegisterInitialState,
} from './features/reports/ColumnarRegisterView'
import { XRayDrawer } from './components/XRayDrawer'
import type { DraftPurchasePayloadDTO } from './hooks/useIndiaTax'

interface ParsedRoute {
  nav: string
  invoiceType: InvoiceType
  originalInvoiceId: number | null
  editInvoiceId: number | null
  printInvoiceId: number | null
  bankingViewMode: 'recon' | 'brs'
  bankingUploadOpen: boolean
  taxTab: IndiaTaxTab
}

function parseLocationRoute(): ParsedRoute {
  const path = window.location.pathname.replace(/\/+$/, '') || '/'
  const params = new URLSearchParams(window.location.search)

  if (path === '/invoices/new') {
    const rawType = (params.get('type') || 'SALES').toUpperCase()
    const validType: InvoiceType =
      rawType === 'PURCHASE' || rawType === 'CREDIT_NOTE' || rawType === 'DEBIT_NOTE'
        ? rawType
        : 'SALES'
    const rawOrig = params.get('originalId')
    const origNum = rawOrig ? Number.parseInt(rawOrig, 10) : NaN
    return {
      nav: validType === 'PURCHASE' ? 'new-purchase' : 'new-sale',
      invoiceType: validType,
      originalInvoiceId: Number.isFinite(origNum) && origNum > 0 ? origNum : null,
      editInvoiceId: null,
      printInvoiceId: null,
      bankingViewMode: 'recon',
      bankingUploadOpen: false,
      taxTab: 'gstr1',
    }
  }

  const editMatch = path.match(/^\/invoices\/(\d+)\/edit$/)
  if (editMatch) {
    return {
      nav: 'edit-invoice',
      invoiceType: 'SALES',
      originalInvoiceId: null,
      editInvoiceId: Number.parseInt(editMatch[1], 10),
      printInvoiceId: null,
      bankingViewMode: 'recon',
      bankingUploadOpen: false,
      taxTab: 'gstr1',
    }
  }

  const printMatch = path.match(/^\/invoices\/(\d+)\/print$/)
  if (printMatch) {
    return {
      nav: 'invoice-print',
      invoiceType: 'SALES',
      originalInvoiceId: null,
      editInvoiceId: null,
      printInvoiceId: Number.parseInt(printMatch[1], 10),
      bankingViewMode: 'recon',
      bankingUploadOpen: false,
      taxTab: 'gstr1',
    }
  }

  if (path === '/invoices') {
    return {
      nav: 'invoices',
      invoiceType: 'SALES',
      originalInvoiceId: null,
      editInvoiceId: null,
      printInvoiceId: null,
      bankingViewMode: 'recon',
      bankingUploadOpen: false,
      taxTab: 'gstr1',
    }
  }
  if (path === '/inventory') {
    return {
      nav: 'inventory',
      invoiceType: 'SALES',
      originalInvoiceId: null,
      editInvoiceId: null,
      printInvoiceId: null,
      bankingViewMode: 'recon',
      bankingUploadOpen: false,
      taxTab: 'gstr1',
    }
  }
  if (path === '/banking' || path === '/banking/brs') {
    return {
      nav: 'banking',
      invoiceType: 'SALES',
      originalInvoiceId: null,
      editInvoiceId: null,
      printInvoiceId: null,
      bankingViewMode: path === '/banking/brs' ? 'brs' : 'recon',
      bankingUploadOpen: params.get('upload') === '1',
      taxTab: 'gstr1',
    }
  }
  if (path === '/tax' || path.startsWith('/tax/')) {
    const seg = path.replace('/tax/', '') as IndiaTaxTab
    const validTabs: IndiaTaxTab[] = [
      'gstr1',
      'gstr2b',
      'gstr3b',
      'einvoice',
      'tds',
      'ytd-recon',
      'gstr9',
      'ca-board',
    ]
    return {
      nav: 'tax',
      invoiceType: 'SALES',
      originalInvoiceId: null,
      editInvoiceId: null,
      printInvoiceId: null,
      bankingViewMode: 'recon',
      bankingUploadOpen: false,
      taxTab: validTabs.includes(seg) ? seg : 'gstr1',
    }
  }
  const simpleMap: Record<string, string> = {
    '/coa': 'coa',
    '/daybook': 'daybook',
    '/ledger-statement': 'ledger-statement',
    '/trial-balance': 'trial-balance',
    '/profit-loss': 'profit-loss',
    '/balance-sheet': 'balance-sheet',
    '/columnar-register': 'columnar-register',
    '/audit-trail': 'audit-trail',
    '/automation': 'automation',
    '/bulk-import': 'bulk-import',
    '/cleanup-radar': 'cleanup-radar',
    '/invoice-studio': 'invoice-studio',
  }
  return {
    nav: simpleMap[path] ?? 'dashboard',
    invoiceType: 'SALES',
    originalInvoiceId: null,
    editInvoiceId: null,
    printInvoiceId: null,
    bankingViewMode: 'recon',
    bankingUploadOpen: false,
    taxTab: 'gstr1',
  }
}

function AuthenticatedWorkspace({
  theme,
  onToggleTheme,
}: {
  theme: ThemeMode
  onToggleTheme: () => void
}) {
  const { user, logout, resetDemo } = useAuth()
  const [demoResetBusy, setDemoResetBusy] = useState(false)

  const initialRoute = useMemo(() => parseLocationRoute(), [])
  const [activeNav, setActiveNav] = useState<string>(initialRoute.nav)
  const [invoiceBuilderType, setInvoiceBuilderType] = useState<InvoiceType>(
    initialRoute.invoiceType,
  )
  const [originalInvoiceId, setOriginalInvoiceId] = useState<number | null>(
    initialRoute.originalInvoiceId,
  )
  const [editingInvoiceId, setEditingInvoiceId] = useState<number | null>(
    initialRoute.editInvoiceId,
  )
  const [printInvoiceId, setPrintInvoiceId] = useState<number | null>(
    initialRoute.printInvoiceId,
  )
  const [bankingViewMode, setBankingViewMode] = useState<'recon' | 'brs'>(
    initialRoute.bankingViewMode,
  )
  const [bankingUploadOpen, setBankingUploadOpen] = useState<boolean>(
    initialRoute.bankingUploadOpen,
  )
  const [taxTab, setTaxTab] = useState<IndiaTaxTab>(initialRoute.taxTab)
  const [draftPurchasePrefill, setDraftPurchasePrefill] =
    useState<DraftPurchasePayloadDTO | null>(null)

  const [mobileNavOpen, setMobileNavOpen] = useState(false)
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [shortcutSheetOpen, setShortcutSheetOpen] = useState(false)

  const [drawerOpen, setDrawerOpen] = useState(false)
  const [drawerVoucherType, setDrawerVoucherType] = useState<VoucherType>('JOURNAL')
  const [editingVoucher, setEditingVoucher] = useState<VoucherDTO | null>(null)

  const [selectedVoucherId, setSelectedVoucherId] = useState<number | null>(null)
  const [selectedInvoiceId, setSelectedInvoiceId] = useState<number | null>(null)
  const [selectedInvoiceRef, setSelectedInvoiceRef] = useState<string | null>(null)
  const [selectedLedgerId, setSelectedLedgerId] = useState<number | null>(null)
  const [columnarInitialState, setColumnarInitialState] =
    useState<ColumnarRegisterInitialState | undefined>(undefined)
  const [columnarMountKey, setColumnarMountKey] = useState(0)
  const [editLogTarget, setEditLogTarget] = useState<{
    entityType: AuditEntityType
    entityId: number
    entityRef?: string
  } | null>(null)
  const [xrayVoucherId, setXrayVoucherId] = useState<number | null>(null)
  const [toastMessage, setToastMessage] = useState<string | null>(null)
  const [persona, setPersonaState] = useState<WorkspacePersona>(() =>
    loadInitialWorkspacePersona(),
  )

  const setPersona = useCallback((next: WorkspacePersona) => {
    setPersonaState(next)
    saveWorkspacePersona(next)
  }, [])

  const togglePersona = useCallback(() => {
    setPersonaState((prev) => {
      const next: WorkspacePersona = prev === 'ACCOUNTANT' ? 'OWNER' : 'ACCOUNTANT'
      saveWorkspacePersona(next)
      return next
    })
  }, [])

  const personaContextValue = useMemo(
    () => ({ persona, setPersona, togglePersona }),
    [persona, setPersona, togglePersona],
  )

  const companyQuery = useCompanyContext()
  const dayBookQuery = useDayBook()
  const ledgersQuery = useLedgers()

  const vouchers = useMemo(() => dayBookQuery.data?.vouchers ?? [], [dayBookQuery.data])
  const ledgers = useMemo(() => ledgersQuery.data ?? [], [ledgersQuery.data])

  const pushPath = useCallback((url: string) => {
    if (window.location.pathname + window.location.search !== url) {
      window.history.pushState(null, '', url)
    }
  }, [])

  useEffect(() => {
    const onPopState = () => {
      const parsed = parseLocationRoute()
      setActiveNav(parsed.nav)
      setInvoiceBuilderType(parsed.invoiceType)
      setOriginalInvoiceId(parsed.originalInvoiceId)
      setEditingInvoiceId(parsed.editInvoiceId)
      setPrintInvoiceId(parsed.printInvoiceId)
      setBankingViewMode(parsed.bankingViewMode)
      setBankingUploadOpen(parsed.bankingUploadOpen)
      setTaxTab(parsed.taxTab)
    }
    window.addEventListener('popstate', onPopState)
    return () => window.removeEventListener('popstate', onPopState)
  }, [])

  useEffect(() => {
    if (!toastMessage) return
    const timer = window.setTimeout(() => setToastMessage(null), 3500)
    return () => window.clearTimeout(timer)
  }, [toastMessage])

  const navigateToNewInvoice = useCallback(
    (type: InvoiceType, origId?: number) => {
      setDrawerOpen(false)
      setEditingVoucher(null)
      setPaletteOpen(false)
      setShortcutSheetOpen(false)
      setMobileNavOpen(false)
      setDraftPurchasePrefill(null)
      setEditingInvoiceId(null)
      setInvoiceBuilderType(type)
      setOriginalInvoiceId(origId ?? null)
      setActiveNav(type === 'PURCHASE' ? 'new-purchase' : 'new-sale')
      const qs = new URLSearchParams({ type })
      if (origId) qs.set('originalId', String(origId))
      pushPath(`/invoices/new?${qs.toString()}`)
    },
    [pushPath],
  )

  const navigateToEditInvoice = useCallback(
    (invoiceId: number) => {
      setDrawerOpen(false)
      setEditingVoucher(null)
      setPaletteOpen(false)
      setShortcutSheetOpen(false)
      setMobileNavOpen(false)
      setDraftPurchasePrefill(null)
      setOriginalInvoiceId(null)
      setEditingInvoiceId(invoiceId)
      setActiveNav('edit-invoice')
      pushPath(`/invoices/${invoiceId}/edit`)
    },
    [pushPath],
  )

  const handleDraftPurchaseFrom2b = useCallback(
    (prefill: DraftPurchasePayloadDTO) => {
      setDrawerOpen(false)
      setEditingVoucher(null)
      setPaletteOpen(false)
      setShortcutSheetOpen(false)
      setMobileNavOpen(false)
      setDraftPurchasePrefill(prefill)
      setEditingInvoiceId(null)
      setOriginalInvoiceId(null)
      setInvoiceBuilderType('PURCHASE')
      setActiveNav('new-purchase')
      pushPath('/invoices/new?type=PURCHASE')
    },
    [pushPath],
  )

  const navigateToPrintInvoice = useCallback(
    (invoiceId: number) => {
      setDrawerOpen(false)
      setPaletteOpen(false)
      setPrintInvoiceId(invoiceId)
      setActiveNav('invoice-print')
      pushPath(`/invoices/${invoiceId}/print`)
    },
    [pushPath],
  )

  const handleSelectNav = useCallback(
    (navId: string) => {
      if (navId === 'new-sale') {
        navigateToNewInvoice('SALES')
        return
      }
      if (navId === 'new-purchase') {
        navigateToNewInvoice('PURCHASE')
        return
      }
      if (navId === 'banking-upload') {
        setActiveNav('banking')
        setBankingViewMode('recon')
        setBankingUploadOpen(true)
        pushPath('/banking')
        return
      }
      if (navId === 'banking-brs') {
        setActiveNav('banking')
        setBankingViewMode('brs')
        setBankingUploadOpen(false)
        pushPath('/banking/brs')
        return
      }
      if (navId === 'banking') {
        setActiveNav('banking')
        setBankingViewMode('recon')
        setBankingUploadOpen(false)
        pushPath('/banking')
        return
      }
      if (navId === 'tax' || navId.startsWith('tax-')) {
        const sub = navId.replace('tax-', '') as IndiaTaxTab
        const validTabs: IndiaTaxTab[] = [
          'gstr1',
          'gstr2b',
          'gstr3b',
          'einvoice',
          'tds',
          'ytd-recon',
          'gstr9',
          'ca-board',
        ]
        const nextTab = navId === 'tax' ? taxTab : validTabs.includes(sub) ? sub : 'gstr1'
        setActiveNav('tax')
        setTaxTab(nextTab)
        pushPath(nextTab === 'gstr1' ? '/tax' : `/tax/${nextTab}`)
        return
      }
      setActiveNav(navId)
      const pathMap: Record<string, string> = {
        dashboard: '/',
        invoices: '/invoices',
        inventory: '/inventory',
        banking: '/banking',
        coa: '/coa',
        daybook: '/daybook',
        'ledger-statement': '/ledger-statement',
        'trial-balance': '/trial-balance',
        'profit-loss': '/profit-loss',
        'balance-sheet': '/balance-sheet',
        'columnar-register': '/columnar-register',
        'audit-trail': '/audit-trail',
        automation: '/automation',
        'bulk-import': '/bulk-import',
        'cleanup-radar': '/cleanup-radar',
        'invoice-studio': '/invoice-studio',
      }
      if (pathMap[navId]) {
        pushPath(pathMap[navId])
      }
    },
    [navigateToNewInvoice, pushPath, taxTab],
  )

  const handleOpenVoucher = useCallback(
    (type: VoucherType) => {
      if (type === 'SALES') {
        navigateToNewInvoice('SALES')
        return
      }
      if (type === 'PURCHASE') {
        navigateToNewInvoice('PURCHASE')
        return
      }
      setEditingVoucher(null)
      setPaletteOpen(false)
      setShortcutSheetOpen(false)
      setMobileNavOpen(false)
      setDrawerVoucherType(type)
      setDrawerOpen(true)
    },
    [navigateToNewInvoice],
  )

  const handleEditVoucher = useCallback(
    (voucher: VoucherDTO) => {
      if (voucher.invoice_id) {
        navigateToEditInvoice(voucher.invoice_id)
        return
      }
      const mappedType: VoucherType =
        voucher.voucher_type === 'CONTRA' ||
        voucher.voucher_type === 'PAYMENT' ||
        voucher.voucher_type === 'RECEIPT' ||
        voucher.voucher_type === 'JOURNAL'
          ? voucher.voucher_type
          : 'JOURNAL'
      setPaletteOpen(false)
      setShortcutSheetOpen(false)
      setMobileNavOpen(false)
      setEditingVoucher(voucher)
      setDrawerVoucherType(mappedType)
      setDrawerOpen(true)
    },
    [navigateToEditInvoice],
  )

  const handleOpenVoucherEditLog = useCallback((voucher: VoucherDTO) => {
    setEditLogTarget({
      entityType: 'VOUCHER',
      entityId: voucher.id,
      entityRef: voucher.voucher_number,
    })
  }, [])

  const handleOpenInvoiceEditLog = useCallback(
    (inv: InvoiceListItemDTO | InvoiceDetailDTO) => {
      setEditLogTarget({
        entityType: 'INVOICE',
        entityId: inv.id,
        entityRef: inv.invoice_number,
      })
    },
    [],
  )

  const handleTogglePalette = useCallback(() => {
    setMobileNavOpen(false)
    setShortcutSheetOpen(false)
    setPaletteOpen((prev) => !prev)
  }, [])

  const handleToggleShortcutSheet = useCallback(() => {
    setPaletteOpen(false)
    setMobileNavOpen(false)
    setShortcutSheetOpen((prev) => !prev)
  }, [])

  const handleEscape = useCallback(() => {
    if (shortcutSheetOpen) {
      setShortcutSheetOpen(false)
    } else if (paletteOpen) {
      setPaletteOpen(false)
    } else if (xrayVoucherId !== null) {
      setXrayVoucherId(null)
    } else if (editLogTarget) {
      setEditLogTarget(null)
    } else if (drawerOpen) {
      setDrawerOpen(false)
      setEditingVoucher(null)
    } else if (mobileNavOpen) {
      setMobileNavOpen(false)
    } else if (bankingUploadOpen) {
      setBankingUploadOpen(false)
    } else if (selectedVoucherId !== null) {
      setSelectedVoucherId(null)
    } else if (selectedInvoiceId !== null) {
      setSelectedInvoiceId(null)
      setSelectedInvoiceRef(null)
    }
  }, [
    shortcutSheetOpen,
    paletteOpen,
    xrayVoucherId,
    editLogTarget,
    drawerOpen,
    mobileNavOpen,
    bankingUploadOpen,
    selectedVoucherId,
    selectedInvoiceId,
  ])

  const isInvoiceBuilderActive =
    activeNav === 'new-sale' ||
    activeNav === 'new-purchase' ||
    activeNav === 'edit-invoice'

  const handleOpenEditLogShortcut = useCallback(() => {
    if (editLogTarget) {
      setEditLogTarget(null)
      return
    }
    if (activeNav === 'edit-invoice' && editingInvoiceId !== null) {
      setEditLogTarget({
        entityType: 'INVOICE',
        entityId: editingInvoiceId,
      })
      return
    }
    if (drawerOpen && editingVoucher) {
      setEditLogTarget({
        entityType: 'VOUCHER',
        entityId: editingVoucher.id,
        entityRef: editingVoucher.voucher_number,
      })
      return
    }
    if (activeNav === 'invoice-print' && printInvoiceId !== null) {
      setEditLogTarget({
        entityType: 'INVOICE',
        entityId: printInvoiceId,
      })
      return
    }
    if (activeNav === 'invoices' && selectedInvoiceId !== null) {
      setEditLogTarget({
        entityType: 'INVOICE',
        entityId: selectedInvoiceId,
        entityRef: selectedInvoiceRef ?? undefined,
      })
      return
    }
    if (selectedVoucherId !== null) {
      const selectedVoucher = vouchers.find((v) => v.id === selectedVoucherId)
      setEditLogTarget({
        entityType: 'VOUCHER',
        entityId: selectedVoucherId,
        entityRef: selectedVoucher?.voucher_number,
      })
      return
    }
    if (selectedInvoiceId !== null) {
      setEditLogTarget({
        entityType: 'INVOICE',
        entityId: selectedInvoiceId,
        entityRef: selectedInvoiceRef ?? undefined,
      })
      return
    }
    handleSelectNav('audit-trail')
    setToastMessage('Opened MCA Audit Trail — select any voucher or invoice row for Alt+Q diff log.')
  }, [
    activeNav,
    drawerOpen,
    editLogTarget,
    editingInvoiceId,
    editingVoucher,
    handleSelectNav,
    printInvoiceId,
    selectedInvoiceId,
    selectedInvoiceRef,
    selectedVoucherId,
    vouchers,
  ])

  const handleSubmitActiveForm = useCallback(() => {
    if (drawerOpen) {
      const form = document.getElementById(QUICK_VOUCHER_FORM_ID) as HTMLFormElement | null
      form?.requestSubmit()
      return
    }
    if (isInvoiceBuilderActive) {
      const invForm = document.getElementById(INVOICE_BUILDER_FORM_ID) as HTMLFormElement | null
      invForm?.requestSubmit()
      return
    }
    if (activeNav === 'banking') {
      const qaForm = document.getElementById(QUICK_ADD_RECON_FORM_ID) as HTMLFormElement | null
      qaForm?.requestSubmit()
    }
  }, [drawerOpen, isInvoiceBuilderActive, activeNav])

  const handleOpenColumnar = useCallback(
    (opts?: ColumnarRegisterInitialState) => {
      setColumnarInitialState(opts)
      setColumnarMountKey((k) => k + 1)
      handleSelectNav('columnar-register')
    },
    [handleSelectNav],
  )

  const handleF8Override = useCallback(() => {
    if (
      drawerOpen ||
      paletteOpen ||
      shortcutSheetOpen ||
      editLogTarget !== null ||
      xrayVoucherId !== null
    ) {
      return false
    }
    if (activeNav === 'invoices') {
      handleOpenColumnar({ registerType: 'SALES' })
      return true
    }
    if (activeNav === 'ledger-statement') {
      handleOpenColumnar({ registerType: 'LEDGER', ledgerId: selectedLedgerId })
      return true
    }
    return false
  }, [
    activeNav,
    drawerOpen,
    editLogTarget,
    handleOpenColumnar,
    paletteOpen,
    selectedLedgerId,
    shortcutSheetOpen,
    xrayVoucherId,
  ])

  useKeymap({
    onOpenCommandPalette: handleTogglePalette,
    onOpenVoucher: handleOpenVoucher,
    onF8Override: handleF8Override,
    onOpenEditLog: handleOpenEditLogShortcut,
    onEscape: handleEscape,
    onSubmitActiveForm: handleSubmitActiveForm,
    onToggleShortcutSheet: handleToggleShortcutSheet,
    isFormSubmitEnabled: drawerOpen || isInvoiceBuilderActive || activeNav === 'banking',
  })

  const handleVoucherPosted = useCallback((saved: VoucherDTO) => {
    setSelectedVoucherId(saved.id)
    setToastMessage(
      (saved.version_seq ?? 1) > 1
        ? `Updated ${saved.voucher_number} (v${saved.version_seq})`
        : `Posted ${saved.voucher_number} (${saved.voucher_type})`,
    )
    setEditingVoucher(null)
  }, [])

  const handleOpenLedgerStatement = useCallback(
    (ledgerId: number) => {
      setSelectedLedgerId(ledgerId)
      handleSelectNav('ledger-statement')
    },
    [handleSelectNav],
  )

  const handleInvoiceSaved = useCallback(
    (saved: InvoiceDetailDTO, openPrint: boolean) => {
      const wasEditing = editingInvoiceId !== null
      setEditingInvoiceId(null)
      setToastMessage(
        wasEditing
          ? `Saved audited edit to ${saved.invoice_number} (v${saved.version_seq ?? 1})`
          : `${saved.status === 'POSTED' ? 'Posted' : 'Saved draft'} ${saved.invoice_number} (${saved.invoice_type})`,
      )
      if (openPrint) {
        navigateToPrintInvoice(saved.id)
      } else {
        handleSelectNav('invoices')
      }
    },
    [editingInvoiceId, handleSelectNav, navigateToPrintInvoice],
  )

  const handleResetDemo = useCallback(async () => {
    setDemoResetBusy(true)
    try {
      await resetDemo()
      handleSelectNav('dashboard')
      setToastMessage('Interactive demo sandbox reset to clean synthetic GST books.')
    } catch (err) {
      setToastMessage(
        err instanceof Error ? err.message : 'Unable to reset demo sandbox.',
      )
    } finally {
      setDemoResetBusy(false)
    }
  }, [handleSelectNav, resetDemo])

  const handleQuickDemoAction = useCallback(
    (action: 'invoice' | 'editlog' | 'excel') => {
      if (action === 'invoice') {
        navigateToNewInvoice('SALES')
      } else if (action === 'editlog') {
        handleOpenEditLogShortcut()
      } else {
        handleSelectNav('tax:ca-board')
      }
    },
    [handleOpenEditLogShortcut, handleSelectNav, navigateToNewInvoice],
  )

  const activeNavMeta = WORKSPACE_NAV_META.find((n) => n.id === activeNav)

  const renderWorkspace = () => {
    switch (activeNav) {
      case 'dashboard':
        return (
          <FinancialCommandPage
            selectedVoucherId={selectedVoucherId}
            onSelectVoucher={(v) => setSelectedVoucherId(v?.id ?? null)}
            onOpenVoucher={handleOpenVoucher}
            onEditVoucher={handleEditVoucher}
            onOpenEditLog={handleOpenVoucherEditLog}
            onOpenVoucherXRay={(vid) => setXrayVoucherId(vid)}
            onOpenLedgerStatement={handleOpenLedgerStatement}
            onNavigateReport={handleSelectNav}
            onNotify={setToastMessage}
          />
        )
      case 'invoices':
        return (
          <InvoiceListPage
            selectedInvoiceId={selectedInvoiceId}
            onSelectInvoice={(inv) => {
              setSelectedInvoiceId(inv?.id ?? null)
              setSelectedInvoiceRef(inv?.invoice_number ?? null)
            }}
            onNewInvoice={navigateToNewInvoice}
            onEditInvoice={navigateToEditInvoice}
            onOpenEditLog={handleOpenInvoiceEditLog}
            onOpenVoucherXRay={(vid) => setXrayVoucherId(vid)}
            onOpenColumnar={handleOpenColumnar}
            onPrintInvoice={navigateToPrintInvoice}
            onNotify={setToastMessage}
          />
        )
      case 'new-sale':
      case 'new-purchase':
        return (
          <InvoiceBuilderPage
            initialType={invoiceBuilderType}
            initialOriginalId={originalInvoiceId}
            prefillDraftPurchase={draftPurchasePrefill}
            onBack={() => handleSelectNav('invoices')}
            onSaved={handleInvoiceSaved}
            onNotify={setToastMessage}
          />
        )
      case 'edit-invoice':
        return (
          <InvoiceBuilderPage
            initialType="SALES"
            editingInvoiceId={editingInvoiceId}
            onBack={() => {
              setEditingInvoiceId(null)
              handleSelectNav('invoices')
            }}
            onSaved={handleInvoiceSaved}
            onOpenEditLog={handleOpenInvoiceEditLog}
            onNotify={setToastMessage}
          />
        )
      case 'invoice-print':
        return printInvoiceId ? (
          <TaxInvoicePrintView
            invoiceId={printInvoiceId}
            onBack={() => handleSelectNav('invoices')}
          />
        ) : (
          <InvoiceListPage
            selectedInvoiceId={selectedInvoiceId}
            onSelectInvoice={(inv) => {
              setSelectedInvoiceId(inv?.id ?? null)
              setSelectedInvoiceRef(inv?.invoice_number ?? null)
            }}
            onNewInvoice={navigateToNewInvoice}
            onEditInvoice={navigateToEditInvoice}
            onOpenEditLog={handleOpenInvoiceEditLog}
            onOpenVoucherXRay={(vid) => setXrayVoucherId(vid)}
            onPrintInvoice={navigateToPrintInvoice}
            onNotify={setToastMessage}
          />
        )
      case 'inventory':
        return <InventoryPage onNotify={setToastMessage} />
      case 'banking':
        return (
          <BankingReconWorkbench
            viewMode={bankingViewMode}
            onChangeViewMode={(mode) => {
              setBankingViewMode(mode)
              pushPath(mode === 'brs' ? '/banking/brs' : '/banking')
            }}
            uploadModalOpen={bankingUploadOpen}
            onSetUploadModalOpen={setBankingUploadOpen}
            onNotify={setToastMessage}
          />
        )
      case 'coa':
        return (
          <ChartOfAccountsView
            onOpenLedgerStatement={handleOpenLedgerStatement}
            onNotify={setToastMessage}
          />
        )
      case 'daybook':
        return (
          <DayBookView
            selectedVoucherId={selectedVoucherId}
            onSelectVoucher={(v) => setSelectedVoucherId(v?.id ?? null)}
            onOpenVoucher={handleOpenVoucher}
            onEditVoucher={handleEditVoucher}
            onOpenEditLog={handleOpenVoucherEditLog}
            onOpenVoucherXRay={(vid) => setXrayVoucherId(vid)}
            onOpenLedgerStatement={handleOpenLedgerStatement}
            onNotify={setToastMessage}
          />
        )
      case 'audit-trail':
        return (
          <AuditTrailView
            onOpenEditLog={(entityType, entityId, entityRef) =>
              setEditLogTarget({ entityType, entityId, entityRef })
            }
            onNotify={setToastMessage}
          />
        )
      case 'ledger-statement':
        return (
          <LedgerStatementView
            selectedLedgerId={selectedLedgerId}
            onSelectLedger={setSelectedLedgerId}
            onOpenVoucherXRay={(vid) => setXrayVoucherId(vid)}
            onOpenColumnar={handleOpenColumnar}
            onNotify={setToastMessage}
            onBackToCoa={() => handleSelectNav('coa')}
          />
        )
      case 'trial-balance':
        return (
          <TrialBalanceView
            onOpenLedgerStatement={handleOpenLedgerStatement}
            onNotify={setToastMessage}
          />
        )
      case 'profit-loss':
        return (
          <ProfitLossView
            onOpenLedgerStatement={handleOpenLedgerStatement}
            onNotify={setToastMessage}
          />
        )
      case 'balance-sheet':
        return (
          <BalanceSheetView
            onOpenLedgerStatement={handleOpenLedgerStatement}
            onNotify={setToastMessage}
          />
        )
      case 'columnar-register':
        return (
          <ColumnarRegisterView
            key={columnarMountKey}
            initialState={columnarInitialState}
            onOpenVoucherXRay={(vid) => setXrayVoucherId(vid)}
            onNotify={setToastMessage}
          />
        )
      case 'tax':
        return (
          <ComplianceHubPage
            activeTab={taxTab}
            onChangeTab={(nextTab) => {
              setTaxTab(nextTab)
              pushPath(nextTab === 'gstr1' ? '/tax' : `/tax/${nextTab}`)
            }}
            onDraftPurchaseFrom2b={handleDraftPurchaseFrom2b}
            onNavigateTrialBalance={() => handleSelectNav('trial-balance')}
            onNotify={setToastMessage}
          />
        )
      case 'automation':
        return (
          <AutomationPage
            onOpenVoucherXRay={(vid) => setXrayVoucherId(vid)}
            onNotify={setToastMessage}
          />
        )
      case 'bulk-import':
        return (
          <BulkImportPage
            onNavigate={handleSelectNav}
            onNotify={setToastMessage}
          />
        )
      case 'cleanup-radar':
        return (
          <CleanupRadarView
            onOpenVoucherXRay={(vid) => setXrayVoucherId(vid)}
            onOpenLedgerStatement={handleOpenLedgerStatement}
            onOpenBanking={() => handleSelectNav('banking')}
            onNotify={setToastMessage}
          />
        )
      case 'invoice-studio':
        return <InvoiceStudioView onNotify={setToastMessage} />
      default:
        return (
          <Card className="my-4">
            <EmptyState
              icon={<Construction className="h-5 w-5" strokeWidth={1.75} />}
              title={`${activeNavMeta?.label ?? 'Workspace'} — Scheduled for ${activeNavMeta?.milestoneTag ?? 'Upcoming Milestone'}`}
              description="Milestone 3 completes GST Billing, Perpetual FIFO/WAC Inventory, and A4 Tax Invoice printing."
              action={
                <div className="flex flex-wrap items-center justify-center gap-2">
                  <Button variant="primary" onClick={() => handleSelectNav('dashboard')}>
                    Return to Dashboard
                  </Button>
                  <Button
                    variant="secondary"
                    onClick={() => handleOpenVoucher('SALES')}
                    shortcut="F8"
                  >
                    New Sales Invoice
                  </Button>
                </div>
              }
            />
          </Card>
        )
    }
  }

  return (
    <WorkspacePersonaContext value={personaContextValue}>
      <AppShell
        activeNav={activeNav}
        onSelectNav={handleSelectNav}
        company={companyQuery.data}
        user={user}
        onLogout={logout}
        onResetDemo={handleResetDemo}
        demoResetBusy={demoResetBusy}
        onQuickDemoAction={handleQuickDemoAction}
        theme={theme}
        onToggleTheme={onToggleTheme}
        onOpenCommandPalette={() => setPaletteOpen(true)}
        onOpenVoucher={handleOpenVoucher}
        onOpenShortcutSheet={() => setShortcutSheetOpen(true)}
        mobileNavOpen={mobileNavOpen}
        onSetMobileNavOpen={setMobileNavOpen}
        hidePrintLetterhead={activeNav === 'invoice-print'}
        onNotify={setToastMessage}
      >
        {renderWorkspace()}
      </AppShell>

      <QuickVoucherDrawer
        open={drawerOpen}
        voucherType={drawerVoucherType}
        editingVoucher={editingVoucher}
        onChangeVoucherType={setDrawerVoucherType}
        onClose={() => {
          setDrawerOpen(false)
          setEditingVoucher(null)
        }}
        onVoucherPosted={handleVoucherPosted}
        onEditInInvoiceBuilder={navigateToEditInvoice}
        onOpenEditLog={handleOpenVoucherEditLog}
        onNotify={setToastMessage}
      />

      <EditLogDrawer
        open={editLogTarget !== null}
        entityType={editLogTarget?.entityType ?? null}
        entityId={editLogTarget?.entityId ?? null}
        entityRef={editLogTarget?.entityRef ?? null}
        onClose={() => setEditLogTarget(null)}
      />

      <XRayDrawer
        open={xrayVoucherId !== null}
        voucherId={xrayVoucherId}
        onClose={() => setXrayVoucherId(null)}
        onOpenEditLog={(vid, vno) =>
          setEditLogTarget({
            entityType: 'VOUCHER',
            entityId: vid,
            entityRef: vno,
          })
        }
      />

      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        vouchers={vouchers}
        ledgers={ledgers}
        onOpenVoucher={handleOpenVoucher}
        onSelectNav={handleSelectNav}
        onSelectLedger={handleOpenLedgerStatement}
        onSelectVoucher={(v) => {
          handleSelectNav('dashboard')
          setSelectedVoucherId(v.id)
        }}
      />

      <ShortcutSheetModal
        open={shortcutSheetOpen}
        onClose={() => setShortcutSheetOpen(false)}
      />

      {toastMessage ? (
        <div
          role="status"
          aria-live="polite"
          className="fixed bottom-20 md:bottom-5 right-5 z-[var(--z-toast)] flex items-center gap-2 rounded-md border border-[var(--status-success-border)] bg-raised px-4 py-3 text-[13px] font-medium text-primary-text shadow-md print:hidden"
        >
          <CheckCircle2 className="h-4 w-4 shrink-0 text-success" strokeWidth={2} />
          <span>{toastMessage}</span>
        </div>
      ) : null}
    </WorkspacePersonaContext>
  )
}

const AUTH_GATE_EASE = [0.16, 1, 0.3, 1] as const

function AuthGate() {
  const { theme, toggleTheme } = useTheme()
  const { isAuthenticated, isLoading } = useAuth()

  return (
    <AnimatePresence mode="wait" initial={false}>
      {isLoading ? (
        <motion.div
          key="auth-loading"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.16, ease: AUTH_GATE_EASE }}
          className="flex min-h-screen items-center justify-center bg-canvas px-4 text-primary-text"
        >
          <div className="flex items-center gap-3 rounded-lg border border-border-subtle bg-surface px-5 py-4 shadow-sm">
            <div className="flex h-8 w-8 items-center justify-center rounded-md bg-accent text-accent-foreground text-[13px] font-bold">
              LP
            </div>
            <div>
              <p className="text-[14px] font-semibold text-primary-text">LedgerPrime</p>
              <p className="text-[12px] text-muted-text">Verifying session…</p>
            </div>
          </div>
        </motion.div>
      ) : !isAuthenticated ? (
        <motion.div
          key="auth-page"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.18, ease: AUTH_GATE_EASE }}
        >
          <AuthPage theme={theme} onToggleTheme={toggleTheme} />
        </motion.div>
      ) : (
        <motion.div
          key="auth-workspace"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.22, ease: AUTH_GATE_EASE }}
        >
          <AuthenticatedWorkspace theme={theme} onToggleTheme={toggleTheme} />
        </motion.div>
      )}
    </AnimatePresence>
  )
}

export default function App() {
  return (
    <MotionConfig reducedMotion="user">
      <AuthProvider>
        <AuthGate />
      </AuthProvider>
    </MotionConfig>
  )
}
