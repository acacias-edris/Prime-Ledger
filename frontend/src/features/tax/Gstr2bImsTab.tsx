import { useCallback, useMemo, useRef, useState, type DragEvent } from 'react'
import {
  AlertTriangle,
  Copy,
  Download,
  FilePlus2,
  FileUp,
  MessageCircle,
  ShieldAlert,
} from 'lucide-react'
import { ApiError } from '../../lib/api'
import { buildGstr2bVendorChaserText, buildWhatsAppChaserUrl } from '../../lib/chaser'
import { formatCurrency, formatDisplayDate } from '../../lib/format'
import { useCompanyContext } from '../../hooks/useAccounting'
import {
  indiaTaxApi,
  useGstr2bRecon,
  useImportGstr2b,
  useUpdateImsAction,
  useVendorGrades,
  type DraftPurchasePayloadDTO,
  type Gstr2bMissingIn2bItemDTO,
  type Gstr2bReconStatus,
  type Gstr2bRecordDTO,
  type ImsAction,
} from '../../hooks/useIndiaTax'
import { Badge, type BadgeVariant } from '../../components/ui/Badge'
import { VendorGradeBadge } from '../../components/ui/VendorGradeBadge'
import { Button } from '../../components/ui/Button'
import { Card, CardHeader, CardTitle } from '../../components/ui/Card'
import {
  DataTable,
  type DataTableColumnDef,
  type LedgerColumnMeta,
} from '../../components/ui/DataTable'

const MAX_JSON_BYTES = 5 * 1024 * 1024

function reconBadge(status: Gstr2bReconStatus): {
  variant: BadgeVariant
  label: string
} {
  switch (status) {
    case 'EXACT_MATCH':
      return { variant: 'success', label: 'Exact Match' }
    case 'VALUE_MISMATCH':
      return { variant: 'warning', label: 'Value Mismatch' }
    case 'MISSING_IN_BOOKS':
      return { variant: 'danger', label: 'Missing in Books' }
    case 'MISSING_IN_2B':
      return { variant: 'danger', label: 'Missing in 2B' }
    case 'REJECTED_IMS':
      return { variant: 'neutral', label: 'Rejected (IMS)' }
    case 'PENDING_IMS':
      return { variant: 'accent', label: 'Pending (IMS)' }
  }
}

export interface Gstr2bImsTabProps {
  period: string
  onDraftPurchaseFrom2b: (payload: DraftPurchasePayloadDTO) => void
  onNotify: (message: string) => void
}

export function Gstr2bImsTab({
  period,
  onDraftPurchaseFrom2b,
  onNotify,
}: Gstr2bImsTabProps) {
  const fileInputRef = useRef<HTMLInputElement>(null)
  const [tolerance] = useState('1.0000')
  const [statusFilter, setStatusFilter] = useState<'ALL' | Gstr2bReconStatus>('ALL')
  const [dragActive, setDragActive] = useState(false)
  const [imsErrorBanner, setImsErrorBanner] = useState<string | null>(null)
  const [exportingCsv, setExportingCsv] = useState(false)

  const companyQuery = useCompanyContext()
  const reconQuery = useGstr2bRecon(period, tolerance)
  const vendorGradesQuery = useVendorGrades()
  const importMutation = useImportGstr2b()
  const imsMutation = useUpdateImsAction()

  const vendorGrades = vendorGradesQuery.data?.vendors
  const vendorGradesByGstin = useMemo(() => {
    const m = new Map<string, NonNullable<typeof vendorGrades>[number]>()
    for (const v of vendorGrades ?? []) {
      if (v.vendor_gstin) m.set(v.vendor_gstin.toUpperCase(), v)
      m.set(`NAME:${v.vendor_name.trim().toLowerCase()}`, v)
    }
    return m
  }, [vendorGrades])

  const summary = reconQuery.data?.summary
  const portalRecords = useMemo(() => {
    const all = reconQuery.data?.records ?? []
    if (statusFilter === 'ALL') return all
    return all.filter((r) => r.recon_status === statusFilter)
  }, [reconQuery.data, statusFilter])

  const missingIn2b = useMemo(
    () => reconQuery.data?.missing_in_2b ?? [],
    [reconQuery.data],
  )

  const handleUploadFile = async (file: File) => {
    setImsErrorBanner(null)
    if (file.size > MAX_JSON_BYTES) {
      setImsErrorBanner('File exceeds 5 MB upload limit (HTTP 413 protection).')
      return
    }
    try {
      const res = await importMutation.mutateAsync({ period, file, tolerance })
      const s = res.reconciliation.summary
      onNotify(
        `GSTR-2B imported: ${res.imported_count} new, ${res.updated_count} updated · Exact ${s.exact_match}, Mismatch ${s.value_mismatch}, Missing ${s.missing_in_books}.`,
      )
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : 'GSTR-2B JSON import failed.'
      setImsErrorBanner(msg)
      onNotify(msg)
    }
  }

  const handleDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault()
    setDragActive(false)
    const file = e.dataTransfer.files?.[0]
    if (file) void handleUploadFile(file)
  }

  const handleImsChange = useCallback(
    async (record: Gstr2bRecordDTO, nextAction: ImsAction) => {
      setImsErrorBanner(null)
      try {
        const updated = await imsMutation.mutateAsync({
          recordId: record.id,
          ims_action: nextAction,
          tolerance,
        })
        onNotify(
          `IMS action updated to ${updated.ims_action} on ${updated.invoice_no} (${updated.recon_status}).`,
        )
      } catch (err) {
        const msg =
          err instanceof ApiError
            ? `${err.errorCode ? `${err.errorCode}: ` : ''}${err.message}`
            : 'IMS statutory guard rejected action.'
        setImsErrorBanner(msg)
        onNotify(msg)
      }
    },
    [imsMutation, onNotify, tolerance],
  )

  const handleDownloadCsv = async () => {
    setExportingCsv(true)
    try {
      await indiaTaxApi.downloadGstr2bMismatchCsv(period, tolerance)
      onNotify(`Downloaded formula-safe GSTR2B_Mismatch_${period}.csv`)
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : 'CSV export failed.'
      onNotify(msg)
    } finally {
      setExportingCsv(false)
    }
  }

  const columns = useMemo<DataTableColumnDef<Gstr2bRecordDTO>[]>(
    () => [
      {
        accessorKey: 'supplier_name',
        header: 'Supplier & GSTIN',
        cell: ({ row }) => {
          const r = row.original
          const vg =
            (r.supplier_gstin
              ? vendorGradesByGstin.get(r.supplier_gstin.toUpperCase())
              : undefined) ??
            (r.supplier_name
              ? vendorGradesByGstin.get(`NAME:${r.supplier_name.trim().toLowerCase()}`)
              : undefined)
          return (
            <div>
              <div className="flex flex-wrap items-center gap-1.5 font-medium text-primary-text">
                <span>{r.supplier_name || 'Supplier'}</span>
                {vg ? (
                  <VendorGradeBadge grade={vg.grade} matchRate={vg.match_rate} />
                ) : null}
              </div>
              <div className="flex items-center gap-1.5 text-[11.5px] text-muted-text">
                <span className="code-mono">{r.supplier_gstin}</span>
                <Badge variant="neutral" icon={false}>
                  {r.doc_category}
                </Badge>
                {r.is_reverse_charge ? (
                  <Badge variant="warning" icon={false}>
                    RCM
                  </Badge>
                ) : null}
              </div>
            </div>
          )
        },
      },
      {
        accessorKey: 'invoice_no',
        header: 'Invoice / Book Ref',
        cell: ({ row }) => {
          const r = row.original
          return (
            <div>
              <div className="code-mono font-medium text-primary-text">
                {r.invoice_no}
              </div>
              <div className="text-[11.5px] text-muted-text">
                {formatDisplayDate(r.invoice_date)}
                {r.book_invoice_number ? ` · Book: ${r.book_invoice_number}` : ''}
              </div>
            </div>
          )
        },
      },
      {
        accessorKey: 'taxable_value',
        header: 'Portal vs Book Taxable',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
        cell: ({ row }) => {
          const r = row.original
          return (
            <div className="num-tabular">
              <div className="font-medium text-primary-text">
                {formatCurrency(r.taxable_value)}
              </div>
              <div className="text-[11px] text-muted-text">
                Book: {formatCurrency(r.book_taxable_value)}
              </div>
            </div>
          )
        },
      },
      {
        id: 'portal_vs_book_tax',
        header: 'Portal vs Book Tax',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
        cell: ({ row }) => {
          const r = row.original
          const portalTax = (
            Number(r.igst_amount) +
            Number(r.cgst_amount) +
            Number(r.sgst_amount) +
            Number(r.cess_amount)
          ).toFixed(4)
          return (
            <div className="num-tabular">
              <div className="font-medium text-primary-text">
                {formatCurrency(portalTax)}
              </div>
              <div className="text-[11px] text-muted-text">
                Book: {formatCurrency(r.book_total_tax)}
              </div>
            </div>
          )
        },
      },
      {
        accessorKey: 'variance_amount',
        header: 'Variance',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
        cell: ({ row }) => (
          <span
            className={
              Number(row.original.variance_amount) !== 0
                ? 'num-tabular font-semibold text-warning'
                : 'num-tabular text-muted-text'
            }
          >
            {formatCurrency(row.original.variance_amount, { negativeStyle: 'minus' })}
          </span>
        ),
      },
      {
        accessorKey: 'recon_status',
        header: 'Recon Status',
        cell: ({ row }) => {
          const meta = reconBadge(row.original.recon_status)
          return <Badge variant={meta.variant}>{meta.label}</Badge>
        },
      },
      {
        id: 'ims_action',
        header: 'IMS Action',
        cell: ({ row }) => {
          const r = row.original
          return (
            <div className="flex items-center gap-1.5">
              <select
                aria-label={`IMS Action for ${r.invoice_no}`}
                value={r.ims_action}
                disabled={imsMutation.isPending}
                onChange={(e) => void handleImsChange(r, e.target.value as ImsAction)}
                className="h-8 rounded-sm border border-border-input bg-surface px-2 text-[12px] font-medium text-primary-text"
              >
                <option value="NAT">NAT (No Action)</option>
                <option value="A">A · Accept</option>
                <option value="P">P · Pending</option>
                <option value="R">R · Reject</option>
              </select>
              {r.recon_status === 'MISSING_IN_BOOKS' && r.draft_purchase_payload ? (
                <Button
                  size="sm"
                  variant="secondary"
                  leftIcon={<FilePlus2 className="h-3.5 w-3.5" strokeWidth={1.75} />}
                  onClick={() =>
                    onDraftPurchaseFrom2b(r.draft_purchase_payload as DraftPurchasePayloadDTO)
                  }
                >
                  Draft Purchase
                </Button>
              ) : null}
              {r.recon_status === 'VALUE_MISMATCH' ? (() => {
                const vg =
                  (r.supplier_gstin
                    ? vendorGradesByGstin.get(r.supplier_gstin.toUpperCase())
                    : undefined) ??
                  (r.supplier_name
                    ? vendorGradesByGstin.get(`NAME:${r.supplier_name.trim().toLowerCase()}`)
                    : undefined)
                const msg = buildGstr2bVendorChaserText({
                  companyName: companyQuery.data?.name ?? 'Our Team',
                  vendorName: r.supplier_name || 'Supplier',
                  missingInvoices: [
                    {
                      invoiceNumber: r.invoice_no,
                      invoiceDate: r.invoice_date,
                      gstAmount: r.variance_amount,
                      issueType: 'VALUE_MISMATCH',
                    },
                  ],
                  totalGstAtRisk: r.variance_amount,
                })
                return (
                  <>
                    <a
                      href={buildWhatsAppChaserUrl(vg?.party_phone, msg)}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex h-8 items-center gap-1 rounded-sm border border-border-input bg-surface px-2 text-[11.5px] font-medium text-primary-text hover:bg-muted"
                    >
                      <MessageCircle className="h-3.5 w-3.5 text-success" />
                      WhatsApp
                    </a>
                    <button
                      type="button"
                      onClick={() => {
                        void navigator.clipboard.writeText(msg)
                        onNotify('Mismatch chaser copied to clipboard.')
                      }}
                      className="inline-flex h-8 items-center gap-1 rounded-sm border border-border-input bg-surface px-2 text-[11.5px] font-medium text-primary-text hover:bg-muted cursor-pointer"
                    >
                      <Copy className="h-3.5 w-3.5" />
                      Copy
                    </button>
                  </>
                )
              })() : null}
            </div>
          )
        },
      },
    ],
    [
      companyQuery.data?.name,
      handleImsChange,
      imsMutation.isPending,
      onDraftPurchaseFrom2b,
      onNotify,
      vendorGradesByGstin,
    ],
  )

  const missing2bColumns = useMemo<DataTableColumnDef<Gstr2bMissingIn2bItemDTO>[]>(
    () => [
      {
        accessorKey: 'supplier_name',
        header: 'Supplier & GSTIN',
        cell: ({ row }) => {
          const vg =
            (row.original.supplier_gstin
              ? vendorGradesByGstin.get(row.original.supplier_gstin.toUpperCase())
              : undefined) ??
            vendorGradesByGstin.get(`NAME:${row.original.supplier_name.trim().toLowerCase()}`)
          return (
            <div>
              <div className="flex flex-wrap items-center gap-1.5 font-medium text-primary-text">
                <span>{row.original.supplier_name}</span>
                {vg ? <VendorGradeBadge grade={vg.grade} matchRate={vg.match_rate} /> : null}
              </div>
              <div className="code-mono text-[11.5px] text-muted-text">
                {row.original.supplier_gstin ?? 'Unregistered'}
              </div>
            </div>
          )
        },
      },
      {
        accessorKey: 'invoice_number',
        header: 'Book Invoice / Bill No',
        cell: ({ row }) => (
          <div>
            <div className="code-mono font-medium text-primary-text">
              {row.original.supplier_invoice_no || row.original.invoice_number}
            </div>
            <div className="text-[11.5px] text-muted-text">
              {row.original.invoice_number} · {formatDisplayDate(row.original.invoice_date)}
            </div>
          </div>
        ),
      },
      {
        accessorKey: 'taxable_total',
        header: 'Book Taxable',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
        cell: ({ row }) => formatCurrency(row.original.taxable_total),
      },
      {
        accessorKey: 'tax_total',
        header: 'Claimed Book Tax',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
        cell: ({ row }) => formatCurrency(row.original.tax_total),
      },
      {
        accessorKey: 'recon_status',
        header: 'Chaser Action',
        cell: ({ row }) => {
          const r = row.original
          const vg =
            (r.supplier_gstin
              ? vendorGradesByGstin.get(r.supplier_gstin.toUpperCase())
              : undefined) ??
            vendorGradesByGstin.get(`NAME:${r.supplier_name.trim().toLowerCase()}`)
          const msg = buildGstr2bVendorChaserText({
            companyName: companyQuery.data?.name ?? 'Our Team',
            vendorName: r.supplier_name,
            missingInvoices: [
              {
                invoiceNumber: r.supplier_invoice_no || r.invoice_number,
                invoiceDate: r.invoice_date,
                gstAmount: r.tax_total,
                issueType: 'MISSING_IN_2B',
              },
            ],
            totalGstAtRisk: r.tax_total,
          })
          return (
            <div className="flex flex-wrap items-center gap-1.5">
              <a
                href={buildWhatsAppChaserUrl(vg?.party_phone, msg)}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex h-7 items-center gap-1 rounded-sm border border-border-input bg-surface px-2 text-[11.5px] font-medium text-primary-text hover:bg-muted"
              >
                <MessageCircle className="h-3.5 w-3.5 text-success" />
                WhatsApp Chaser
              </a>
              <button
                type="button"
                onClick={() => {
                  void navigator.clipboard.writeText(msg)
                  onNotify(`Copied chaser for ${r.supplier_invoice_no || r.invoice_number}`)
                }}
                className="inline-flex h-7 items-center gap-1 rounded-sm border border-border-input bg-surface px-2 text-[11.5px] font-medium text-primary-text hover:bg-muted cursor-pointer"
              >
                <Copy className="h-3.5 w-3.5" />
                Copy Message
              </button>
            </div>
          )
        },
      },
    ],
    [companyQuery.data?.name, onNotify, vendorGradesByGstin],
  )

  return (
    <div className="space-y-4">
      {/* Upload Dropzone + Export Mismatch CSV */}
      <Card padding="sm">
        <div
          onDragOver={(e) => {
            e.preventDefault()
            setDragActive(true)
          }}
          onDragLeave={() => setDragActive(false)}
          onDrop={handleDrop}
          className={
            dragActive
              ? 'flex flex-wrap items-center justify-between gap-4 rounded-md border-2 border-dashed border-accent bg-row-selected px-4 py-3'
              : 'flex flex-wrap items-center justify-between gap-4 rounded-md border border-dashed border-border-input bg-muted px-4 py-3'
          }
        >
          <div className="flex items-center gap-3">
            <FileUp className="h-5 w-5 text-accent" strokeWidth={1.75} />
            <div>
              <div className="text-[13.5px] font-semibold text-primary-text">
                Import GST Portal GSTR-2B JSON ({period})
              </div>
              <div className="text-[12px] text-muted-text">
                Idempotent upsert · 5 MB max · Automatically runs 3-way Books reconciliation &amp; IMS checks
              </div>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <input
              ref={fileInputRef}
              type="file"
              accept=".json,application/json"
              className="hidden"
              onChange={(e) => {
                const file = e.target.files?.[0]
                if (file) void handleUploadFile(file)
                e.target.value = ''
              }}
            />
            <Button
              variant="primary"
              size="sm"
              loading={importMutation.isPending}
              leftIcon={<FileUp className="h-4 w-4" strokeWidth={1.75} />}
              onClick={() => fileInputRef.current?.click()}
            >
              Upload GSTR-2B JSON
            </Button>
            <Button
              variant="secondary"
              size="sm"
              loading={exportingCsv}
              leftIcon={<Download className="h-4 w-4" strokeWidth={1.75} />}
              onClick={() => void handleDownloadCsv()}
            >
              Export Mismatch CSV
            </Button>
          </div>
        </div>

        {imsErrorBanner ? (
          <div
            role="alert"
            className="mt-3 flex items-center justify-between gap-2 rounded-sm border border-[var(--status-danger-border)] bg-danger-bg px-3 py-2 text-[12.5px] font-medium text-danger"
          >
            <div className="flex items-center gap-2">
              <ShieldAlert className="h-4 w-4 shrink-0" strokeWidth={1.75} />
              <span>{imsErrorBanner}</span>
            </div>
            <button
              type="button"
              className="text-[11.5px] underline"
              onClick={() => setImsErrorBanner(null)}
            >
              Dismiss
            </button>
          </div>
        ) : null}
      </Card>

      {/* 4-Bucket KPI Strip */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <button
          type="button"
          onClick={() =>
            setStatusFilter((prev) => (prev === 'EXACT_MATCH' ? 'ALL' : 'EXACT_MATCH'))
          }
          className="text-left"
        >
          <Card padding="sm" className="border-[var(--status-success-border)]">
            <div className="flex items-center justify-between">
              <span className="text-[12px] font-semibold text-success">Exact Match</span>
              <Badge variant="success" icon={false}>
                {summary?.exact_match ?? 0}
              </Badge>
            </div>
            <div className="mt-1 num-tabular text-[17px] font-bold text-primary-text">
              {formatCurrency(summary?.exact_match_tax ?? '0')}
            </div>
            <div className="text-[11px] text-muted-text">Eligible Portal Tax</div>
          </Card>
        </button>

        <button
          type="button"
          onClick={() =>
            setStatusFilter((prev) =>
              prev === 'VALUE_MISMATCH' ? 'ALL' : 'VALUE_MISMATCH',
            )
          }
          className="text-left"
        >
          <Card padding="sm" className="border-[var(--status-warning-border)]">
            <div className="flex items-center justify-between">
              <span className="text-[12px] font-semibold text-warning">Value Mismatch</span>
              <Badge variant="warning" icon={false}>
                {summary?.value_mismatch ?? 0}
              </Badge>
            </div>
            <div className="mt-1 num-tabular text-[17px] font-bold text-primary-text">
              {formatCurrency(summary?.value_mismatch_variance ?? '0')}
            </div>
            <div className="text-[11px] text-muted-text">Sec 16(2)(aa) min(Portal, Book)</div>
          </Card>
        </button>

        <button
          type="button"
          onClick={() =>
            setStatusFilter((prev) =>
              prev === 'MISSING_IN_BOOKS' ? 'ALL' : 'MISSING_IN_BOOKS',
            )
          }
          className="text-left"
        >
          <Card padding="sm" className="border-[var(--status-danger-border)]">
            <div className="flex items-center justify-between">
              <span className="text-[12px] font-semibold text-danger">Missing in Books</span>
              <Badge variant="danger" icon={false}>
                {summary?.missing_in_books ?? 0}
              </Badge>
            </div>
            <div className="mt-1 num-tabular text-[17px] font-bold text-primary-text">
              {formatCurrency(summary?.missing_in_books_tax ?? '0')}
            </div>
            <div className="text-[11px] text-muted-text">1-click Draft Purchase ready</div>
          </Card>
        </button>

        <Card padding="sm" className="border-[var(--status-danger-border)]">
          <div className="flex items-center justify-between">
            <span className="text-[12px] font-semibold text-danger">Missing in 2B</span>
            <Badge variant="danger" icon={false}>
              {summary?.missing_in_2b ?? 0}
            </Badge>
          </div>
          <div className="mt-1 num-tabular text-[17px] font-bold text-primary-text">
            {formatCurrency(summary?.missing_in_2b_tax ?? '0')}
          </div>
          <div className="text-[11px] text-muted-text">Unfiled by vendor on portal</div>
        </Card>
      </div>

      {/* Portal GSTR-2B vs Books Table with Inline IMS Action */}
      <Card padding="none">
        <CardHeader className="px-5 pt-4 pb-3 border-b border-border-subtle">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <CardTitle>
              Portal GSTR-2B &amp; IMS Reconciliation ({portalRecords.length} records)
            </CardTitle>
            <div className="flex flex-wrap items-center gap-1.5">
              {(
                ['ALL', 'EXACT_MATCH', 'VALUE_MISMATCH', 'MISSING_IN_BOOKS', 'PENDING_IMS', 'REJECTED_IMS'] as const
              ).map((f) => (
                <button
                  key={f}
                  type="button"
                  onClick={() => setStatusFilter(f)}
                  className={
                    statusFilter === f
                      ? 'rounded-sm border border-accent bg-row-selected px-2 py-1 text-[11.5px] font-semibold text-accent'
                      : 'rounded-sm border border-border-subtle bg-surface px-2 py-1 text-[11.5px] text-muted-text hover:text-primary-text'
                  }
                >
                  {f === 'ALL' ? 'All Portal Rows' : reconBadge(f).label}
                </button>
              ))}
            </div>
          </div>
        </CardHeader>
        <div className="p-4">
          <DataTable
            data={portalRecords}
            columns={columns}
            density="compact"
            loading={reconQuery.isLoading}
            ariaLabel="GSTR-2B Portal Reconciliation Table"
            emptyTitle="No GSTR-2B records uploaded for period"
            emptyDescription="Upload a GSTN GSTR-2B JSON above to run 3-way reconciliation & IMS actions."
          />
        </div>
      </Card>

      {/* Missing in 2B Book Purchases Table */}
      <Card padding="none">
        <CardHeader className="px-5 pt-4 pb-3 border-b border-border-subtle">
          <div className="flex items-center gap-2">
            <AlertTriangle className="h-4 w-4 text-warning" strokeWidth={1.75} />
            <CardTitle>Purchase Invoices in Books Missing in GSTR-2B ({missingIn2b.length})</CardTitle>
          </div>
        </CardHeader>
        <div className="p-4">
          <DataTable
            data={missingIn2b}
            columns={missing2bColumns}
            density="compact"
            loading={reconQuery.isLoading}
            ariaLabel="Missing in GSTR-2B Purchase Register"
            emptyTitle="All book purchase bills accounted in GSTR-2B"
            emptyDescription="No unmatched posted Purchase Invoices in this period."
          />
        </div>
      </Card>
    </div>
  )
}
