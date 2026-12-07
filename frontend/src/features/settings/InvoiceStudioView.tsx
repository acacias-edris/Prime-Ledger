import { useEffect, useMemo, useState } from 'react'
import QRCode from 'qrcode'
import {
  Check,
  ImagePlus,
  LayoutTemplate,
  QrCode,
  RotateCcw,
  Save,
  Trash2,
} from 'lucide-react'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Card } from '../../components/ui/Card'
import { useCompanyContext } from '../../hooks/useAccounting'
import { useInvoiceTemplate, useUpdateInvoiceTemplate } from '../../hooks/useReporting'
import type {
  InvoiceTemplateConfigDTO,
  InvoiceTemplateHeaderStyle,
  InvoiceTemplateLayout,
} from '../../lib/api'
import { buildUpiDeepLink } from '../../lib/chaser'
import { cn } from '../../lib/cn'
import { formatCurrency } from '../../lib/format'

export interface InvoiceStudioViewProps {
  onNotify?: (message: string) => void
}

const DEFAULT_TEMPLATE_STATE: InvoiceTemplateConfigDTO = {
  layout: 'CLASSIC_GST',
  header_style: 'MONOCHROME',
  bank_name: null,
  bank_ifsc: null,
  bank_account_masked: null,
  bank_branch: null,
  upi_vpa: null,
  upi_payee_name: null,
  logo_data_url: null,
  signatory_title: 'Authorised Signatory',
  terms_and_conditions:
    'Goods once sold will not be taken back. Interest @18% p.a. will be charged on delayed payments. Subject to local jurisdiction.',
  show_hsn: true,
  show_uqc: true,
  show_discount: true,
  show_upi_qr: true,
  show_bank_details: true,
  show_batch_expiry: true,
}

const MAX_LOGO_FILE_BYTES = 150 * 1024

const IFSC_REGEX = /^[A-Z]{4}0[A-Z0-9]{6}$/
const UPI_VPA_REGEX = /^[\w.-]{2,256}@[a-zA-Z]{2,64}$/

const LAYOUT_OPTIONS: Array<{
  id: InvoiceTemplateLayout
  label: string
  description: string
}> = [
  {
    id: 'CLASSIC_GST',
    label: 'Classic GST',
    description: 'Traditional bordered Tally-grade GST tax grid with HSN & tax split.',
  },
  {
    id: 'CLEAN_MODERN',
    label: 'Clean Modern',
    description: 'Airy executive layout with soft header rule and open spacing.',
  },
  {
    id: 'COMPACT_SERVICE',
    label: 'Compact Service',
    description: 'Tight single-page layout tuned for retainers & SAC service bills.',
  },
]

const HEADER_OPTIONS: Array<{
  id: InvoiceTemplateHeaderStyle
  label: string
}> = [
  { id: 'MONOCHROME', label: 'Monochrome' },
  { id: 'SUBTLE_SLATE', label: 'Subtle Slate' },
  { id: 'CLASSIC_BORDERED', label: 'Classic Bordered' },
]

export function InvoiceStudioView({ onNotify }: InvoiceStudioViewProps) {
  const { data: company } = useCompanyContext()
  const templateQuery = useInvoiceTemplate()
  const updateMutation = useUpdateInvoiceTemplate()

  const [draft, setDraft] = useState<InvoiceTemplateConfigDTO | null>(null)
  const [logoError, setLogoError] = useState<string | null>(null)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [savedBanner, setSavedBanner] = useState(false)
  const [sampleQrSvg, setSampleQrSvg] = useState<string>('')

  const form = useMemo<InvoiceTemplateConfigDTO>(
    () => draft ?? templateQuery.data ?? DEFAULT_TEMPLATE_STATE,
    [draft, templateQuery.data],
  )

  const patchForm = (patch: Partial<InvoiceTemplateConfigDTO>) => {
    setSavedBanner(false)
    setSaveError(null)
    setDraft((prev) => ({
      ...(prev ?? templateQuery.data ?? DEFAULT_TEMPLATE_STATE),
      ...patch,
    }))
  }

  const ifscTrimmed = (form.bank_ifsc ?? '').trim().toUpperCase()
  const ifscValid = !ifscTrimmed || IFSC_REGEX.test(ifscTrimmed)
  const vpaTrimmed = (form.upi_vpa ?? '').trim()
  const vpaValid = !vpaTrimmed || UPI_VPA_REGEX.test(vpaTrimmed)

  const effectiveUpiLink = useMemo(() => {
    if (!form.show_upi_qr || !vpaTrimmed || !vpaValid) return ''
    return buildUpiDeepLink({
      vpa: vpaTrimmed,
      payeeName: (form.upi_payee_name || company?.legal_name || 'Merchant').trim(),
      amount2dp: '14160.00',
      invoiceNumber: 'INV-26-27/0042',
    })
  }, [company?.legal_name, form.show_upi_qr, form.upi_payee_name, vpaTrimmed, vpaValid])

  useEffect(() => {
    let active = true
    if (!effectiveUpiLink) {
      void Promise.resolve().then(() => {
        if (active) setSampleQrSvg('')
      })
      return () => {
        active = false
      }
    }
    QRCode.toString(effectiveUpiLink, { type: 'svg', margin: 1, width: 92 })
      .then((svg) => {
        if (active) setSampleQrSvg(svg)
      })
      .catch(() => {
        if (active) setSampleQrSvg('')
      })
    return () => {
      active = false
    }
  }, [effectiveUpiLink])

  const handleLogoUpload = (file: File | null) => {
    setLogoError(null)
    if (!file) return
    if (!['image/png', 'image/jpeg', 'image/jpg', 'image/webp'].includes(file.type)) {
      setLogoError('Only PNG, JPEG, or WebP logos are allowed (no SVG files).')
      return
    }
    if (file.size > MAX_LOGO_FILE_BYTES) {
      setLogoError('Logo image must be 150 KB or smaller.')
      return
    }
    const reader = new FileReader()
    reader.onload = () => {
      const result = typeof reader.result === 'string' ? reader.result : ''
      if (result.length > MAX_LOGO_FILE_BYTES) {
        setLogoError('Encoded base64 logo exceeds the 150 KB limit. Please compress further.')
        return
      }
      patchForm({ logo_data_url: result })
    }
    reader.onerror = () => {
      setLogoError('Could not read the selected image file.')
    }
    reader.readAsDataURL(file)
  }

  const handleSave = async () => {
    setSaveError(null)
    if (!ifscValid) {
      setSaveError('Please fix the Bank IFSC format (e.g., HDFC0000482).')
      return
    }
    if (!vpaValid) {
      setSaveError('Please enter a valid UPI VPA (e.g., business@icici).')
      return
    }
    try {
      const saved = await updateMutation.mutateAsync({
        ...form,
        bank_ifsc: ifscTrimmed || null,
        upi_vpa: vpaTrimmed || null,
      })
      setDraft(saved)
      setSavedBanner(true)
      onNotify?.('Visual Invoice Studio template saved for active company.')
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : 'Failed to save template.')
    }
  }

  const headerThemeClass =
    form.header_style === 'CLASSIC_BORDERED'
      ? 'border-2 border-[var(--text-primary)] bg-[var(--bg-surface)] p-3'
      : form.header_style === 'SUBTLE_SLATE'
        ? 'border border-[var(--border-subtle)] bg-[var(--bg-surface-muted)] p-3'
        : 'border-b border-[var(--border-strong)] pb-3'

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-[20px] font-semibold tracking-tight text-[var(--text-primary)]">
            Visual Invoice & UPI QR Studio
          </h1>
          <p className="mt-0.5 text-[13px] text-[var(--text-secondary)]">
            Customize GST print layout, bank settlement block, company logo (≤ 150 KB PNG/WebP/JPEG), and dynamic NPCI UPI payment QR codes.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <Button
            size="sm"
            variant="ghost"
            leftIcon={<RotateCcw className="h-3.5 w-3.5" />}
            onClick={() => {
              setSavedBanner(false)
              setSaveError(null)
              setDraft(DEFAULT_TEMPLATE_STATE)
            }}
          >
            Reset Defaults
          </Button>
          <Button
            size="sm"
            variant="primary"
            leftIcon={<Save className="h-3.5 w-3.5" />}
            loading={updateMutation.isPending}
            onClick={() => void handleSave()}
          >
            Save Template
          </Button>
        </div>
      </div>

      {savedBanner && (
        <div className="flex items-center gap-2 rounded-[var(--radius-md)] border border-[var(--status-success-fg)]/30 bg-[var(--status-success-bg)] px-3 py-2 text-[12px] font-medium text-[var(--status-success-fg)]">
          <Check className="h-4 w-4" />
          Template persisted for {company?.name ?? 'active company'}. Open any Sales invoice print preview to inspect.
        </div>
      )}

      {saveError && (
        <div className="rounded-[var(--radius-md)] border border-[var(--status-danger-fg)]/30 bg-[var(--status-danger-bg)] px-3 py-2 text-[12px] text-[var(--status-danger-fg)]">
          {saveError}
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        {/* Left Controls */}
        <div className="space-y-4 xl:col-span-5">
          <Card padding="md" className="space-y-3">
            <div className="flex items-center gap-2 text-[13px] font-semibold text-[var(--text-primary)]">
              <LayoutTemplate className="h-4 w-4 text-[var(--accent-primary)]" />
              Layout & Header Theme
            </div>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
              {LAYOUT_OPTIONS.map((opt) => {
                const selected = form.layout === opt.id
                return (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={() => patchForm({ layout: opt.id })}
                    className={cn(
                      'rounded-[var(--radius-md)] border p-2.5 text-left transition',
                      selected
                        ? 'border-[var(--accent-primary)] bg-[var(--accent-subtle)]'
                        : 'border-[var(--border-subtle)] bg-[var(--bg-surface)] hover:bg-[var(--bg-surface-hover)]',
                    )}
                  >
                    <div className="text-[12px] font-semibold text-[var(--text-primary)]">
                      {opt.label}
                    </div>
                    <div className="mt-1 text-[11px] leading-snug text-[var(--text-secondary)]">
                      {opt.description}
                    </div>
                  </button>
                )
              })}
            </div>

            <div className="pt-1">
              <div className="mb-1.5 text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                Header Style
              </div>
              <div className="inline-flex rounded-[var(--radius-md)] border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-0.5">
                {HEADER_OPTIONS.map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={() => patchForm({ header_style: opt.id })}
                    className={cn(
                      'rounded-[var(--radius-sm)] px-2.5 py-1 text-[11px] font-medium transition',
                      form.header_style === opt.id
                        ? 'bg-[var(--bg-surface)] text-[var(--text-primary)] shadow-xs'
                        : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]',
                    )}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>
          </Card>

          <Card padding="md" className="space-y-3">
            <div className="flex items-center gap-2 text-[13px] font-semibold text-[var(--text-primary)]">
              <QrCode className="h-4 w-4 text-[var(--accent-primary)]" />
              Bank Details & UPI QR Configuration
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label className="space-y-1 text-[12px]">
                <span className="font-medium text-[var(--text-secondary)]">Bank Name</span>
                <input
                  type="text"
                  value={form.bank_name ?? ''}
                  onChange={(e) => patchForm({ bank_name: e.target.value || null })}
                  placeholder="HDFC Bank Ltd."
                  className="w-full rounded-[var(--radius-sm)] border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-[12px] text-[var(--text-primary)]"
                />
              </label>

              <label className="space-y-1 text-[12px]">
                <span className="font-medium text-[var(--text-secondary)]">IFSC Code</span>
                <input
                  type="text"
                  maxLength={11}
                  value={form.bank_ifsc ?? ''}
                  onChange={(e) =>
                    patchForm({ bank_ifsc: e.target.value.toUpperCase() || null })
                  }
                  placeholder="HDFC0000482"
                  className={cn(
                    'code-mono w-full rounded-[var(--radius-sm)] border bg-[var(--bg-surface)] px-2.5 py-1.5 text-[12px] text-[var(--text-primary)]',
                    ifscValid
                      ? 'border-[var(--border-subtle)]'
                      : 'border-[var(--status-danger-fg)]',
                  )}
                />
                {!ifscValid && (
                  <span className="text-[11px] text-[var(--status-danger-fg)]">
                    Invalid 11-char IFSC format
                  </span>
                )}
              </label>

              <label className="space-y-1 text-[12px]">
                <span className="font-medium text-[var(--text-secondary)]">
                  Account No. (Masked/Display)
                </span>
                <input
                  type="text"
                  value={form.bank_account_masked ?? ''}
                  onChange={(e) =>
                    patchForm({ bank_account_masked: e.target.value || null })
                  }
                  placeholder="XXXX XXXX 4821"
                  className="code-mono w-full rounded-[var(--radius-sm)] border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-[12px] text-[var(--text-primary)]"
                />
              </label>

              <label className="space-y-1 text-[12px]">
                <span className="font-medium text-[var(--text-secondary)]">Branch</span>
                <input
                  type="text"
                  value={form.bank_branch ?? ''}
                  onChange={(e) => patchForm({ bank_branch: e.target.value || null })}
                  placeholder="Andheri East, Mumbai"
                  className="w-full rounded-[var(--radius-sm)] border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-[12px] text-[var(--text-primary)]"
                />
              </label>

              <label className="space-y-1 text-[12px]">
                <span className="font-medium text-[var(--text-secondary)]">UPI VPA</span>
                <input
                  type="text"
                  value={form.upi_vpa ?? ''}
                  onChange={(e) => patchForm({ upi_vpa: e.target.value || null })}
                  placeholder="bharathardware@hdfcbank"
                  className={cn(
                    'code-mono w-full rounded-[var(--radius-sm)] border bg-[var(--bg-surface)] px-2.5 py-1.5 text-[12px] text-[var(--text-primary)]',
                    vpaValid
                      ? 'border-[var(--border-subtle)]'
                      : 'border-[var(--status-danger-fg)]',
                  )}
                />
                {!vpaValid && (
                  <span className="text-[11px] text-[var(--status-danger-fg)]">
                    Expected handle@bank format
                  </span>
                )}
              </label>

              <label className="space-y-1 text-[12px]">
                <span className="font-medium text-[var(--text-secondary)]">
                  UPI Payee Name
                </span>
                <input
                  type="text"
                  value={form.upi_payee_name ?? ''}
                  onChange={(e) =>
                    patchForm({ upi_payee_name: e.target.value || null })
                  }
                  placeholder={company?.legal_name ?? 'Bharat Hardware Pvt. Ltd.'}
                  className="w-full rounded-[var(--radius-sm)] border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-[12px] text-[var(--text-primary)]"
                />
              </label>
            </div>
          </Card>

          <Card padding="md" className="space-y-3">
            <div className="flex items-center justify-between">
              <span className="flex items-center gap-2 text-[13px] font-semibold text-[var(--text-primary)]">
                <ImagePlus className="h-4 w-4 text-[var(--accent-primary)]" />
                Company Logo & Footer Controls
              </span>
              {form.logo_data_url && (
                <Button
                  size="sm"
                  variant="ghost"
                  leftIcon={<Trash2 className="h-3 w-3" />}
                  onClick={() => patchForm({ logo_data_url: null })}
                >
                  Clear Logo
                </Button>
              )}
            </div>

            <div className="flex items-center gap-3">
              <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-[var(--radius-sm)] border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3 py-1.5 text-[12px] font-medium text-[var(--text-primary)] hover:bg-[var(--bg-surface-hover)]">
                <ImagePlus className="h-3.5 w-3.5" />
                <span>Upload PNG / JPEG / WebP (≤150 KB)</span>
                <input
                  type="file"
                  accept="image/png,image/jpeg,image/webp"
                  className="sr-only"
                  onChange={(e) => handleLogoUpload(e.target.files?.[0] ?? null)}
                />
              </label>
              {form.logo_data_url && (
                <img
                  src={form.logo_data_url}
                  alt="Company logo preview"
                  className="h-10 w-10 rounded border border-[var(--border-subtle)] bg-white object-contain p-0.5"
                />
              )}
            </div>
            {logoError && (
              <div className="text-[11px] text-[var(--status-danger-fg)]">{logoError}</div>
            )}

            <div className="grid grid-cols-2 gap-2 pt-1 text-[12px]">
              {(
                [
                  ['show_hsn', 'Show HSN / SAC'],
                  ['show_uqc', 'Show Unit (UQC)'],
                  ['show_discount', 'Show Discount %'],
                  ['show_batch_expiry', 'Show Batch / Expiry'],
                  ['show_bank_details', 'Show Bank Block'],
                  ['show_upi_qr', 'Show Dynamic UPI QR'],
                ] as const
              ).map(([fieldKey, label]) => (
                <label
                  key={fieldKey}
                  className="flex cursor-pointer items-center gap-2 rounded-[var(--radius-sm)] border border-[var(--border-subtle)] px-2.5 py-1.5 text-[var(--text-primary)]"
                >
                  <input
                    type="checkbox"
                    checked={Boolean(form[fieldKey])}
                    onChange={(e) => patchForm({ [fieldKey]: e.target.checked })}
                    className="h-3.5 w-3.5 accent-[var(--accent-primary)]"
                  />
                  <span>{label}</span>
                </label>
              ))}
            </div>

            <label className="block space-y-1 text-[12px]">
              <span className="font-medium text-[var(--text-secondary)]">Signatory Title</span>
              <input
                type="text"
                value={form.signatory_title}
                onChange={(e) => patchForm({ signatory_title: e.target.value })}
                className="w-full rounded-[var(--radius-sm)] border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-[12px] text-[var(--text-primary)]"
              />
            </label>

            <label className="block space-y-1 text-[12px]">
              <span className="font-medium text-[var(--text-secondary)]">
                Terms & Declarations
              </span>
              <textarea
                rows={3}
                value={form.terms_and_conditions ?? ''}
                onChange={(e) =>
                  patchForm({ terms_and_conditions: e.target.value || null })
                }
                className="w-full rounded-[var(--radius-sm)] border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-[12px] text-[var(--text-primary)]"
              />
            </label>
          </Card>
        </div>

        {/* Right Live A4 Preview */}
        <div className="xl:col-span-7">
          <Card padding="md" className="xl:sticky xl:top-16">
            <div className="mb-3 flex items-center justify-between">
              <div className="flex items-center gap-2">
                <span className="text-[12px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                  Live A4 Print Preview
                </span>
                <Badge variant="neutral">{form.layout.replace(/_/g, ' ')}</Badge>
              </div>
              <span className="text-[11px] text-[var(--text-secondary)]">
                Exact print rules applied to Sales Tax Invoices
              </span>
            </div>

            <div className="rounded-[var(--radius-sm)] border border-[var(--border-strong)] bg-white p-5 text-[var(--text-primary)] shadow-sm">
              {/* Seller Header */}
              <div className={cn('flex items-start justify-between gap-4', headerThemeClass)}>
                <div className="flex items-start gap-3">
                  {form.logo_data_url && (
                    <img
                      src={form.logo_data_url}
                      alt="Logo"
                      className="h-12 w-12 shrink-0 object-contain"
                    />
                  )}
                  <div>
                    <div className="text-[15px] font-bold tracking-tight">
                      {company?.legal_name ?? 'Bharat Hardware Pvt. Ltd.'}
                    </div>
                    <div className="code-mono mt-0.5 text-[11px] text-[var(--text-secondary)]">
                      GSTIN: {company?.gstin ?? '27AABCU9603R1ZM'} · State Code:{' '}
                      {company?.state_code ?? '27'}
                    </div>
                    <div className="mt-0.5 text-[11px] text-[var(--text-secondary)]">
                      {company?.address ?? 'Plot 42, MIDC Industrial Area, Andheri East, Mumbai'}
                    </div>
                  </div>
                </div>
                <div className="text-right">
                  <div className="text-[14px] font-bold uppercase tracking-wide">
                    Tax Invoice
                  </div>
                  <div className="code-mono mt-0.5 text-[11px]">INV-26-27/0042</div>
                  <div className="text-[11px] text-[var(--text-secondary)]">15 Nov 2026</div>
                </div>
              </div>

              {/* Sample Line Grid */}
              <div className="mt-4 overflow-x-auto">
                <table className="w-full border-collapse text-[11px]">
                  <thead>
                    <tr className="border-y border-[var(--border-strong)] bg-[var(--bg-surface-muted)] text-left">
                      <th className="px-2 py-1.5 font-semibold">Item & Description</th>
                      {form.show_hsn && <th className="px-2 py-1.5 font-semibold">HSN</th>}
                      <th className="px-2 py-1.5 text-right font-semibold">Qty</th>
                      {form.show_uqc && <th className="px-2 py-1.5 font-semibold">UQC</th>}
                      {form.show_discount && (
                        <th className="px-2 py-1.5 text-right font-semibold">Disc%</th>
                      )}
                      <th className="px-2 py-1.5 text-right font-semibold">Taxable</th>
                      <th className="px-2 py-1.5 text-right font-semibold">Total</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr className="border-b border-[var(--border-subtle)]">
                      <td className="px-2 py-2">
                        <div className="font-medium">Bosch GSB 500 RE Impact Drill Kit</div>
                        {form.show_batch_expiry && (
                          <div className="text-[10px] text-[var(--text-muted)]">
                            Batch B-2609 · Mfg Sep 2026
                          </div>
                        )}
                      </td>
                      {form.show_hsn && <td className="code-mono px-2 py-2">8467</td>}
                      <td className="px-2 py-2 text-right tabular-nums">4</td>
                      {form.show_uqc && <td className="px-2 py-2">NOS</td>}
                      {form.show_discount && (
                        <td className="px-2 py-2 text-right tabular-nums">5.00%</td>
                      )}
                      <td className="px-2 py-2 text-right tabular-nums">
                        {formatCurrency('12000.00')}
                      </td>
                      <td className="px-2 py-2 text-right font-semibold tabular-nums">
                        {formatCurrency('14160.00')}
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>

              {/* Settlement Footer */}
              <div className="mt-4 grid grid-cols-1 gap-3 border-t border-[var(--border-strong)] pt-3 sm:grid-cols-12">
                <div className="space-y-2 sm:col-span-6">
                  {form.show_bank_details && (
                    <div className="rounded border border-[var(--border-subtle)] bg-[var(--bg-surface-muted)]/60 p-2 text-[10px]">
                      <div className="font-semibold uppercase tracking-wide text-[var(--text-secondary)]">
                        Bank Details (NEFT / RTGS)
                      </div>
                      <div>Bank: {form.bank_name || 'Set your bank name'}</div>
                      <div className="code-mono">
                        A/c: {form.bank_account_masked || 'XXXX XXXX 0000'} · IFSC:{' '}
                        {form.bank_ifsc || 'HDFC0000000'}
                      </div>
                      {form.bank_branch && <div>Branch: {form.bank_branch}</div>}
                    </div>
                  )}
                  {form.terms_and_conditions && (
                    <div className="text-[10px] leading-snug text-[var(--text-secondary)]">
                      <span className="font-semibold">Terms: </span>
                      {form.terms_and_conditions}
                    </div>
                  )}
                </div>

                <div className="flex items-end justify-between gap-3 sm:col-span-6">
                  {form.show_upi_qr && vpaTrimmed && sampleQrSvg ? (
                    <div className="flex flex-col items-center rounded border border-[var(--border-subtle)] p-1.5 text-center">
                      <div
                        className="h-[84px] w-[84px]"
                        dangerouslySetInnerHTML={{ __html: sampleQrSvg }}
                      />
                      <div className="mt-1 text-[9px] font-semibold uppercase">
                        Scan to Pay via UPI
                      </div>
                      <div className="code-mono text-[9px] text-[var(--text-secondary)]">
                        {vpaTrimmed}
                      </div>
                    </div>
                  ) : (
                    <div className="text-[10px] text-[var(--text-muted)]">
                      {form.show_upi_qr
                        ? 'Enter a valid UPI VPA to render live NPCI QR.'
                        : 'UPI QR disabled'}
                    </div>
                  )}

                  <div className="text-right text-[10px]">
                    <div className="font-semibold">
                      For {company?.legal_name ?? 'Bharat Hardware Pvt. Ltd.'}
                    </div>
                    <div className="mt-8 border-t border-[var(--border-strong)] pt-1 font-medium">
                      {form.signatory_title || 'Authorised Signatory'}
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </Card>
        </div>
      </div>
    </div>
  )
}
