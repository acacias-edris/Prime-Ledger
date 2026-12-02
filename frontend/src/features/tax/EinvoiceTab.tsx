import { useCallback, useMemo, useState } from 'react'
import { useForm } from 'react-hook-form'
import { zodResolver } from '@hookform/resolvers/zod'
import { z } from 'zod'
import {
  Check,
  CheckCircle2,
  Clock,
  Copy,
  Download,
  FileCode2,
  KeyRound,
  Lock,
  XCircle,
} from 'lucide-react'
import { ApiError } from '../../lib/api'
import { formatCurrency, formatDisplayDate } from '../../lib/format'
import {
  triggerBlobDownload,
  useEinvoiceList,
  useEinvoicePayload,
  useRecordIrn,
  type EinvoiceEligibleItemDTO,
} from '../../hooks/useIndiaTax'
import { Badge, type BadgeVariant } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Card, CardHeader, CardTitle } from '../../components/ui/Card'
import {
  DataTable,
  type DataTableColumnDef,
  type LedgerColumnMeta,
} from '../../components/ui/DataTable'
import { Drawer } from '../../components/ui/Drawer'
import { Input } from '../../components/ui/Input'

const recordIrnSchema = z.object({
  irn: z
    .string()
    .trim()
    .regex(/^[0-9a-fA-F]{64}$/, 'IRN must be exactly 64 hexadecimal characters'),
  ack_no: z.string().trim().min(1, 'Ack No. is required').max(32),
  ack_date: z.string().min(1, 'Ack Date is required'),
  signed_qr_code: z.string().trim().min(1, 'Signed QR payload is required'),
})

type RecordIrnFormData = z.infer<typeof recordIrnSchema>

function windowBadgeVariant(status: EinvoiceEligibleItemDTO['window_30_day_status']): BadgeVariant {
  if (status === 'OK') return 'success'
  if (status === 'WARNING') return 'warning'
  return 'danger'
}

export interface EinvoiceTabProps {
  period: string
  onNotify: (message: string) => void
}

export function EinvoiceTab({ period, onNotify }: EinvoiceTabProps) {
  const [filterByPeriod, setFilterByPeriod] = useState(true)
  const listQuery = useEinvoiceList(filterByPeriod ? period : undefined)
  const recordIrnMutation = useRecordIrn()

  const [previewInvoiceId, setPreviewInvoiceId] = useState<number | null>(null)
  const [irnTargetInvoice, setIrnTargetInvoice] = useState<EinvoiceEligibleItemDTO | null>(null)
  const [copiedId, setCopiedId] = useState<number | null>(null)

  const payloadQuery = useEinvoicePayload(previewInvoiceId)

  const {
    register,
    handleSubmit,
    reset,
    formState: { errors },
  } = useForm<RecordIrnFormData>({
    resolver: zodResolver(recordIrnSchema),
    defaultValues: {
      irn: '',
      ack_no: '',
      ack_date: new Date().toISOString().slice(0, 16),
      signed_qr_code: '',
    },
  })

  const items = listQuery.data ?? []

  const openIrnModal = useCallback(
    (item: EinvoiceEligibleItemDTO) => {
      setIrnTargetInvoice(item)
      reset({
        irn: '',
        ack_no: '',
        ack_date: new Date().toISOString().slice(0, 16),
        signed_qr_code: '',
      })
    },
    [reset],
  )

  const handleCopyIrn = useCallback(
    async (invoiceId: number, irn: string) => {
      try {
        await navigator.clipboard.writeText(irn)
        setCopiedId(invoiceId)
        window.setTimeout(() => setCopiedId(null), 1800)
        onNotify('Copied 64-char IRN to clipboard.')
      } catch {
        onNotify(`IRN: ${irn}`)
      }
    },
    [onNotify],
  )

  const submitIrn = async (form: RecordIrnFormData) => {
    if (!irnTargetInvoice) return
    try {
      const isoDt = new Date(form.ack_date).toISOString()
      const res = await recordIrnMutation.mutateAsync({
        invoiceId: irnTargetInvoice.invoice_id,
        payload: {
          irn: form.irn.trim().toLowerCase(),
          ack_no: form.ack_no.trim(),
          ack_date: isoDt,
          signed_qr_code: form.signed_qr_code.trim(),
        },
      })
      onNotify(`IRN recorded & locked on invoice ${res.invoice_number}.`)
      setIrnTargetInvoice(null)
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : 'Failed to record IRN.'
      onNotify(msg)
    }
  }

  const handleDownloadPayload = () => {
    if (!payloadQuery.data) return
    triggerBlobDownload(
      JSON.stringify(payloadQuery.data.payload, null, 2),
      `INV01_${payloadQuery.data.invoice_number.replaceAll('/', '_')}.json`,
      'application/json',
    )
    onNotify(`Downloaded NIC INV-01 v1.1 JSON for ${payloadQuery.data.invoice_number}.`)
  }

  const columns = useMemo<DataTableColumnDef<EinvoiceEligibleItemDTO>[]>(
    () => [
      {
        accessorKey: 'invoice_number',
        header: 'Invoice No & Date',
        cell: ({ row }) => (
          <div>
            <div className="code-mono font-semibold text-primary-text">
              {row.original.invoice_number}
            </div>
            <div className="text-[11.5px] text-muted-text">
              {formatDisplayDate(row.original.invoice_date)} · {row.original.invoice_type}
            </div>
          </div>
        ),
      },
      {
        accessorKey: 'party_name',
        header: 'Customer & GSTIN',
        cell: ({ row }) => (
          <div>
            <div className="font-medium text-primary-text">{row.original.party_name}</div>
            <div className="code-mono text-[11.5px] text-muted-text">
              {row.original.party_gstin ?? 'URP (Export)'} · {row.original.supply_type}
            </div>
          </div>
        ),
      },
      {
        accessorKey: 'grand_total',
        header: 'Invoice Value',
        meta: { align: 'right', mono: true } satisfies LedgerColumnMeta,
        cell: ({ row }) => formatCurrency(row.original.grand_total),
      },
      {
        accessorKey: 'window_30_day_status',
        header: '30-Day IRP Window',
        cell: ({ row }) => {
          const item = row.original
          return (
            <Badge
              variant={windowBadgeVariant(item.window_30_day_status)}
              icon={<Clock className="h-3.5 w-3.5" strokeWidth={1.75} />}
            >
              {item.window_30_day_status} ({item.days_since_invoice}d)
            </Badge>
          )
        },
      },
      {
        accessorKey: 'irn',
        header: 'IRN Status',
        cell: ({ row }) => {
          const item = row.original
          if (!item.irn) {
            return <Badge variant="neutral">Pending IRN</Badge>
          }
          return (
            <div className="flex items-center gap-1.5">
              <Badge variant="success" icon={<Lock className="h-3 w-3" strokeWidth={2} />}>
                Locked
              </Badge>
              <span className="code-mono text-[11.5px] text-primary-text">
                {item.irn.slice(0, 10)}…{item.irn.slice(-6)}
              </span>
              <button
                type="button"
                aria-label={`Copy IRN for ${item.invoice_number}`}
                onClick={() => void handleCopyIrn(item.invoice_id, item.irn as string)}
                className="rounded-sm p-1 text-muted-text hover:bg-muted hover:text-primary-text"
              >
                {copiedId === item.invoice_id ? (
                  <Check className="h-3.5 w-3.5 text-success" strokeWidth={2} />
                ) : (
                  <Copy className="h-3.5 w-3.5" strokeWidth={1.75} />
                )}
              </button>
            </div>
          )
        },
      },
      {
        id: 'actions',
        header: 'Actions',
        cell: ({ row }) => {
          const item = row.original
          return (
            <div className="flex items-center gap-1.5">
              <Button
                size="sm"
                variant="secondary"
                leftIcon={<FileCode2 className="h-3.5 w-3.5" strokeWidth={1.75} />}
                onClick={() => setPreviewInvoiceId(item.invoice_id)}
              >
                Preview INV-01 v1.1
              </Button>
              {!item.irn ? (
                <Button
                  size="sm"
                  variant="primary"
                  leftIcon={<KeyRound className="h-3.5 w-3.5" strokeWidth={1.75} />}
                  onClick={() => openIrnModal(item)}
                >
                  Record IRN
                </Button>
              ) : null}
            </div>
          )
        },
      },
    ],
    [copiedId, handleCopyIrn, openIrnModal],
  )

  return (
    <div className="space-y-4">
      <Card padding="none">
        <CardHeader className="px-5 pt-4 pb-3 border-b border-border-subtle">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <CardTitle>E-Invoice INV-01 v1.1 Register ({items.length})</CardTitle>
              <p className="mt-0.5 text-[12px] text-muted-text">
                B2B, SEZ, Export Sales &amp; Credit/Debit Notes · Recording an IRN locks the invoice against direct edits.
              </p>
            </div>
            <label className="flex items-center gap-2 text-[12.5px] font-medium text-primary-text">
              <input
                type="checkbox"
                checked={filterByPeriod}
                onChange={(e) => setFilterByPeriod(e.target.checked)}
                className="h-4 w-4 accent-[var(--accent-primary)]"
              />
              <span>Filter to period ({period})</span>
            </label>
          </div>
        </CardHeader>
        <div className="p-4">
          <DataTable
            data={items}
            columns={columns}
            density="compact"
            loading={listQuery.isLoading}
            ariaLabel="NIC E-Invoice Eligible Register"
            emptyTitle="No E-Invoice eligible documents"
            emptyDescription="Toggle period filter off to view all posted B2B/SEZ/Export invoices across the FY."
          />
        </div>
      </Card>

      {/* Preview INV-01 v1.1 JSON Drawer */}
      <Drawer
        open={previewInvoiceId !== null}
        onClose={() => setPreviewInvoiceId(null)}
        title={`NIC E-Invoice INV-01 v1.1 · ${payloadQuery.data?.invoice_number ?? ''}`}
        subtitle={`30-Day IRP Window: ${payloadQuery.data?.window_30_day_status ?? '...'} (${payloadQuery.data?.days_since_invoice ?? 0} days)`}
        footer={
          <div className="flex items-center justify-end gap-2">
            <Button variant="secondary" onClick={() => setPreviewInvoiceId(null)}>
              Close
            </Button>
            <Button
              variant="primary"
              disabled={!payloadQuery.data}
              leftIcon={<Download className="h-4 w-4" strokeWidth={1.75} />}
              onClick={handleDownloadPayload}
            >
              Download INV-01 JSON
            </Button>
          </div>
        }
      >
        {payloadQuery.isLoading ? (
          <p className="text-[13px] text-muted-text">Generating INV-01 v1.1 payload…</p>
        ) : payloadQuery.data ? (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center gap-2">
              {payloadQuery.data.is_valid ? (
                <Badge variant="success" icon={<CheckCircle2 className="h-3.5 w-3.5" />}>
                  NIC Schema &amp; ValDtls ±₹0.01 Valid
                </Badge>
              ) : (
                <Badge variant="danger" icon={<XCircle className="h-3.5 w-3.5" />}>
                  {payloadQuery.data.errors.length} Blocking Error(s)
                </Badge>
              )}
              <Badge variant={windowBadgeVariant(payloadQuery.data.window_30_day_status)}>
                IRP Window: {payloadQuery.data.window_30_day_status}
              </Badge>
            </div>

            {payloadQuery.data.errors.map((err, i) => (
              <div
                key={i}
                className="rounded-sm border border-[var(--status-danger-border)] bg-danger-bg px-3 py-2 text-[12px] text-danger"
              >
                <span className="code-mono font-semibold">{err.code}</span>: {err.message}
              </div>
            ))}

            {payloadQuery.data.warnings.map((w, i) => (
              <div
                key={i}
                className="rounded-sm border border-[var(--status-warning-border)] bg-warning-bg px-3 py-2 text-[12px] text-warning"
              >
                <span className="code-mono font-semibold">{w.code}</span>: {w.message}
              </div>
            ))}

            <pre className="max-h-[480px] overflow-auto rounded-md border border-border-subtle bg-muted p-3 code-mono text-[11.5px] leading-relaxed text-primary-text">
              {JSON.stringify(payloadQuery.data.payload, null, 2)}
            </pre>
          </div>
        ) : null}
      </Drawer>

      {/* Record IRN Modal Drawer */}
      <Drawer
        open={irnTargetInvoice !== null}
        onClose={() => setIrnTargetInvoice(null)}
        title={`Record IRN · ${irnTargetInvoice?.invoice_number ?? ''}`}
        subtitle="Persists IRP Ack & locks invoice against accidental edits (Credit/Debit Note required thereafter)"
        widthClassName="w-full sm:max-w-[520px]"
        footer={
          <div className="flex items-center justify-end gap-2">
            <Button variant="secondary" onClick={() => setIrnTargetInvoice(null)}>
              Cancel
            </Button>
            <Button
              variant="primary"
              loading={recordIrnMutation.isPending}
              leftIcon={<Lock className="h-4 w-4" strokeWidth={1.75} />}
              onClick={() => void handleSubmit(submitIrn)()}
            >
              Record IRN &amp; Lock Invoice
            </Button>
          </div>
        }
      >
        <form onSubmit={(e) => void handleSubmit(submitIrn)(e)} className="space-y-4">
          <Input
            label="64-Char Hex IRN (SHA-256)"
            placeholder="e.g. a1b2c3d4... (64 hex chars)"
            className="code-mono"
            error={errors.irn?.message}
            {...register('irn')}
          />
          <Input
            label="NIC Acknowledgement Number (AckNo)"
            placeholder="e.g. 112600009988776"
            className="code-mono"
            error={errors.ack_no?.message}
            {...register('ack_no')}
          />
          <Input
            label="Acknowledgement Date & Time (AckDt)"
            type="datetime-local"
            error={errors.ack_date?.message}
            {...register('ack_date')}
          />
          <div className="flex flex-col gap-1.5">
            <label
              htmlFor="einvoice-signed-qr"
              className="text-[13px] font-medium text-primary-text"
            >
              Signed QR Code Payload
            </label>
            <textarea
              id="einvoice-signed-qr"
              rows={4}
              placeholder="Paste signed JWT QR payload returned by NIC IRP"
              className="w-full rounded-sm border border-border-input bg-surface p-2.5 code-mono text-[12px] text-primary-text"
              {...register('signed_qr_code')}
            />
            {errors.signed_qr_code ? (
              <p className="text-[12px] font-medium text-danger">
                {errors.signed_qr_code.message}
              </p>
            ) : null}
          </div>
        </form>
      </Drawer>
    </div>
  )
}
