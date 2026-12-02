import {
  CheckCircle2,
  FileCode2,
  FileText,
  History,
  Repeat,
  ShieldCheck,
  Sparkles,
} from 'lucide-react'
import { formatBookAmountCell, formatCurrency, formatDisplayDate } from '../lib/format'
import { useTenantBlobUrl, useVoucherXRay } from '../api/automation'
import { Badge, StatusIndicator } from './ui/Badge'
import { Button } from './ui/Button'
import { Drawer } from './ui/Drawer'

export interface XRayDrawerProps {
  open: boolean
  voucherId: number | null
  onClose: () => void
  onOpenEditLog?: (voucherId: number, voucherNumber: string) => void
}

export function XRayDrawer({
  open,
  voucherId,
  onClose,
  onOpenEditLog,
}: XRayDrawerProps) {
  const xrayQuery = useVoucherXRay(voucherId, open)
  const data = xrayQuery.data
  const ocrDoc = data?.ocr_document ?? null
  const { blobUrl: ocrPreviewUrl, loading: ocrPreviewLoading } = useTenantBlobUrl(
    ocrDoc?.preview_url,
    open && Boolean(ocrDoc),
  )

  return (
    <Drawer
      open={open}
      onClose={onClose}
      title={
        data
          ? `Glass-Box X-Ray · ${data.voucher.voucher_number}`
          : 'Glass-Box Voucher X-Ray'
      }
      subtitle={
        data
          ? `${data.voucher.voucher_type} · ${formatDisplayDate(data.voucher.voucher_date)} · v${data.voucher.version_seq ?? 1}`
          : 'Double-entry lines, source bill attachment, GSTR-2B status, and MCA audit history'
      }
      widthClassName="max-w-3xl"
    >
      {xrayQuery.isLoading ? (
        <div className="space-y-3">
          {Array.from({ length: 4 }).map((_, idx) => (
            <div key={idx} className="h-14 rounded-md bg-muted animate-pulse" />
          ))}
        </div>
      ) : xrayQuery.isError ? (
        <div
          role="alert"
          className="rounded-md border border-[var(--status-danger-border)] bg-danger-bg px-4 py-3 text-[13px] text-danger"
        >
          {xrayQuery.error.message}
        </div>
      ) : data ? (
        <div className="space-y-5">
          {/* Status & Provenance Strip */}
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border-subtle bg-muted px-3.5 py-2.5">
            <div className="flex flex-wrap items-center gap-2">
              <StatusIndicator
                variant={
                  data.voucher.status === 'POSTED'
                    ? 'success'
                    : data.voucher.status === 'CANCELLED'
                      ? 'danger'
                      : 'neutral'
                }
              >
                {data.voucher.status}
              </StatusIndicator>
              <Badge
                variant="success"
                icon={<CheckCircle2 className="h-3.5 w-3.5" strokeWidth={2} />}
              >
                Balanced {formatCurrency(data.voucher.total_debit)}
              </Badge>
              {ocrDoc ? (
                <Badge
                  variant="accent"
                  icon={<Sparkles className="h-3.5 w-3.5" strokeWidth={1.75} />}
                >
                  OCR Source #{ocrDoc.id}
                </Badge>
              ) : null}
              {data.recurring_template ? (
                <Badge
                  variant="accent"
                  icon={<Repeat className="h-3.5 w-3.5" strokeWidth={1.75} />}
                >
                  Recurring: {data.recurring_template.name}
                </Badge>
              ) : null}
              {data.gstr2b_status ? (
                <Badge
                  variant={
                    data.gstr2b_status.match_status === 'EXACT_MATCH'
                      ? 'success'
                      : 'warning'
                  }
                  icon={<ShieldCheck className="h-3.5 w-3.5" strokeWidth={1.75} />}
                >
                  GSTR-2B: {data.gstr2b_status.match_status}
                </Badge>
              ) : null}
            </div>

            {onOpenEditLog ? (
              <Button
                type="button"
                variant="secondary"
                size="sm"
                leftIcon={<History className="h-3.5 w-3.5" strokeWidth={1.75} />}
                onClick={() => onOpenEditLog(data.voucher.id, data.voucher.voucher_number)}
              >
                Full Edit Log
              </Button>
            ) : null}
          </div>

          {data.voucher.narration ? (
            <p className="text-[13px] text-muted-text">
              <span className="font-semibold text-primary-text">Narration: </span>
              {data.voucher.narration}
            </p>
          ) : null}

          {/* Double-Entry Legs */}
          <section className="space-y-2">
            <h3 className="type-h3">Double-Entry General Ledger Lines</h3>
            <div className="table-scroll rounded-md border border-border-subtle">
              <table className="w-full min-w-[460px] border-collapse text-[13px]">
                <thead className="bg-table-header">
                  <tr className="h-9 border-b border-border-row text-[11px] font-semibold uppercase tracking-[0.05em] text-muted-text">
                    <th className="px-3 py-2 text-left">Code</th>
                    <th className="px-3 py-2 text-left">Ledger Account</th>
                    <th className="px-3 py-2 pr-4 text-right">Debit (₹)</th>
                    <th className="border-l border-border-row px-3 py-2 pr-4 text-right">
                      Credit (₹)
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {data.voucher.lines.map((ln) => {
                    const dr = formatBookAmountCell(ln.debit_amount)
                    const cr = formatBookAmountCell(ln.credit_amount)
                    return (
                      <tr key={ln.id} className="border-b border-border-row last:border-b-0">
                        <td className="px-3 py-2 code-mono text-muted-text">{ln.ledger_code}</td>
                        <td className="px-3 py-2 font-medium text-primary-text">
                          {ln.ledger_name}
                          {ln.line_narration ? (
                            <p className="text-[11.5px] font-normal text-muted-text">
                              {ln.line_narration}
                            </p>
                          ) : null}
                        </td>
                        <td className="px-3 py-2 pr-4 text-right code-mono text-primary-text">
                          {dr.text}
                        </td>
                        <td className="border-l border-border-row px-3 py-2 pr-4 text-right code-mono text-primary-text">
                          {cr.text}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          </section>

          {/* Attached Source OCR Bill Preview */}
          {ocrDoc ? (
            <section className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <h3 className="type-h3 flex items-center gap-1.5">
                  <FileText className="h-4 w-4 text-accent" strokeWidth={1.75} />
                  <span>Attached Source Bill ({ocrDoc.file_name})</span>
                </h3>
                {ocrDoc.confidence_score ? (
                  <span className="code-mono text-[12px] text-muted-text">
                    Confidence {(Number(ocrDoc.confidence_score) * 100).toFixed(0)}%
                  </span>
                ) : null}
              </div>

              <div className="grid grid-cols-1 gap-3 md:grid-cols-2 rounded-md border border-border-subtle bg-surface p-3">
                <div className="min-h-[220px] rounded-sm border border-border-subtle bg-muted overflow-hidden flex items-center justify-center">
                  {ocrPreviewLoading ? (
                    <span className="text-[12.5px] text-muted-text">Loading attachment…</span>
                  ) : ocrPreviewUrl ? (
                    ocrDoc.mime_type === 'application/pdf' ? (
                      <iframe
                        src={ocrPreviewUrl}
                        title={ocrDoc.file_name}
                        className="h-[240px] w-full border-0"
                      />
                    ) : (
                      <img
                        src={ocrPreviewUrl}
                        alt={ocrDoc.file_name}
                        className="max-h-[240px] w-auto object-contain"
                      />
                    )
                  ) : (
                    <span className="text-[12.5px] text-muted-text">
                      Preview unavailable
                    </span>
                  )}
                </div>

                {ocrDoc.extracted ? (
                  <div className="space-y-2 text-[12.5px]">
                    <div>
                      <p className="text-muted-text">Supplier</p>
                      <p className="font-semibold text-primary-text">
                        {ocrDoc.extracted.supplier_name}
                      </p>
                      <p className="code-mono text-[11.5px] text-muted-text">
                        GSTIN: {ocrDoc.extracted.supplier_gstin ?? 'N/A'}
                      </p>
                    </div>
                    <div className="grid grid-cols-2 gap-2 border-t border-border-subtle pt-2">
                      <div>
                        <p className="text-muted-text">Bill No.</p>
                        <p className="code-mono font-medium text-primary-text">
                          {ocrDoc.extracted.invoice_number}
                        </p>
                      </div>
                      <div>
                        <p className="text-muted-text">Taxable</p>
                        <p className="code-mono font-medium text-primary-text">
                          {formatCurrency(ocrDoc.extracted.taxable_value)}
                        </p>
                      </div>
                      <div>
                        <p className="text-muted-text">GST</p>
                        <p className="code-mono text-primary-text">
                          {ocrDoc.extracted.is_inter_state
                            ? `IGST ${formatCurrency(ocrDoc.extracted.igst_amount)}`
                            : `CGST+SGST ${formatCurrency(
                                String(
                                  Number(ocrDoc.extracted.cgst_amount) +
                                    Number(ocrDoc.extracted.sgst_amount),
                                ),
                              )}`}
                        </p>
                      </div>
                      <div>
                        <p className="text-muted-text">Grand Total</p>
                        <p className="code-mono font-semibold text-primary-text">
                          {formatCurrency(ocrDoc.extracted.grand_total)}
                        </p>
                      </div>
                    </div>
                  </div>
                ) : null}
              </div>
            </section>
          ) : null}

          {/* GSTR-2B Recon Box */}
          {data.gstr2b_status ? (
            <section className="rounded-md border border-border-subtle bg-surface p-3 text-[12.5px] space-y-1">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-primary-text">
                  GSTR-2B Portal Reconciliation ({data.gstr2b_status.return_period})
                </span>
                <span className="code-mono text-muted-text">
                  IMS: {data.gstr2b_status.ims_action}
                </span>
              </div>
              <p className="code-mono text-muted-text">
                Portal Taxable {formatCurrency(data.gstr2b_status.portal_taxable_value)} vs
                Books {formatCurrency(data.gstr2b_status.books_taxable_value)}
              </p>
            </section>
          ) : null}

          {/* MCA Audit Trail History */}
          <section className="space-y-2">
            <h3 className="type-h3 flex items-center gap-1.5">
              <FileCode2 className="h-4 w-4 text-accent" strokeWidth={1.75} />
              <span>MCA Rule 3(1) Edit Log ({data.audit_history.length} versions)</span>
            </h3>
            {data.audit_history.length === 0 ? (
              <p className="text-[12.5px] text-muted-text">
                No audit log records recorded for this voucher yet.
              </p>
            ) : (
              <div className="space-y-2">
                {data.audit_history.map((entry) => (
                  <div
                    key={entry.id}
                    className="rounded-md border border-border-subtle bg-surface px-3 py-2.5 text-[12.5px] space-y-1"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <Badge variant="neutral" icon={false}>
                          <span className="code-mono">v{entry.version_seq}</span>
                        </Badge>
                        <span className="font-semibold text-primary-text">
                          {entry.action_type}
                        </span>
                        <span className="text-muted-text">by {entry.actor_name}</span>
                      </div>
                      <span className="code-mono text-[11px] text-muted-text">
                        {entry.logged_at_utc.replace('T', ' ').slice(0, 19)} UTC
                      </span>
                    </div>
                    {entry.edit_reason ? (
                      <p className="text-primary-text">{entry.edit_reason}</p>
                    ) : null}
                    {entry.field_diffs.length > 0 ? (
                      <div className="space-y-1 border-t border-border-subtle pt-1.5">
                        {entry.field_diffs.map((d, idx) => (
                          <div key={idx} className="flex flex-wrap items-center gap-1.5 text-[12px]">
                            <span className="font-medium text-muted-text">{d.label}:</span>
                            <span className="code-mono rounded-sm bg-danger-bg px-1 text-danger line-through">
                              {d.old === null || d.old === undefined ? '—' : String(d.old)}
                            </span>
                            <span className="text-muted-text">→</span>
                            <span className="code-mono rounded-sm bg-success-bg px-1 text-success">
                              {d.new === null || d.new === undefined ? '—' : String(d.new)}
                            </span>
                          </div>
                        ))}
                      </div>
                    ) : null}
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      ) : null}
    </Drawer>
  )
}
