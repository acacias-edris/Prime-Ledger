import { formatCurrency, formatDisplayDate } from './format'

export interface Gstr2bMissingChaserInvoice {
  invoiceNumber: string
  invoiceDate?: string
  gstAmount: string
  issueType?: string
}

export interface OverdueReceivableChaserInvoice {
  invoiceNumber: string
  invoiceDate?: string
  amountDue: string
}

export function normalizeIndianWhatsAppPhone(raw?: string | null): string | null {
  if (!raw) return null
  const digits = raw.replace(/\D+/g, '')
  if (digits.length === 12 && digits.startsWith('91')) {
    return digits
  }
  if (digits.length === 11 && digits.startsWith('0')) {
    return `91${digits.slice(1)}`
  }
  if (digits.length === 10) {
    return `91${digits}`
  }
  return null
}

export function buildUpiDeepLink({
  vpa,
  payeeName,
  amount2dp,
  invoiceNumber,
}: {
  vpa: string
  payeeName: string
  amount2dp: string
  invoiceNumber: string
}): string {
  return (
    `upi://pay?pa=${encodeURIComponent(vpa.trim())}` +
    `&pn=${encodeURIComponent(payeeName.trim())}` +
    `&am=${amount2dp}` +
    `&cu=INR` +
    `&tn=${encodeURIComponent(invoiceNumber.trim())}`
  )
}

export function buildGstr2bVendorChaserText({
  companyName,
  vendorName,
  missingInvoices,
  totalGstAtRisk,
}: {
  companyName: string
  vendorName: string
  missingInvoices: Gstr2bMissingChaserInvoice[]
  totalGstAtRisk: string
}): string {
  const invLines = missingInvoices
    .slice(0, 8)
    .map((inv) => {
      const dt = inv.invoiceDate ? ` (${formatDisplayDate(inv.invoiceDate)})` : ''
      const issue = inv.issueType === 'VALUE_MISMATCH' ? 'value mismatch' : 'missing in GSTR-2B'
      return `- ${inv.invoiceNumber}${dt}: GST ${formatCurrency(inv.gstAmount)} (${issue})`
    })
    .join('\n')

  return (
    `Namaste ${vendorName},\n\n` +
    `From ${companyName}: during our GSTR-2B ITC check, the following tax invoice(s) are not yet reflecting accurately in our GSTR-2B (ITC at risk: ${formatCurrency(totalGstAtRisk)}):\n` +
    `${invLines || '- Pending supplier GSTR-1 invoice upload'}\n\n` +
    `Kindly upload/amend these invoice(s) in your GSTR-1 before the 11th filing cutoff so we can process full GST release without ITC holdback.\n\n` +
    `Thank you!`
  )
}

export function buildOverdueReceivableChaserText({
  companyName,
  partyName,
  overdueInvoices,
  totalDue,
  upiUri,
}: {
  companyName: string
  partyName: string
  overdueInvoices: OverdueReceivableChaserInvoice[]
  totalDue: string
  upiUri?: string
}): string {
  const invLines = overdueInvoices
    .slice(0, 8)
    .map((inv) => {
      const dt = inv.invoiceDate ? ` (${formatDisplayDate(inv.invoiceDate)})` : ''
      return `- ${inv.invoiceNumber}${dt}: ${formatCurrency(inv.amountDue)}`
    })
    .join('\n')

  const upiBlock = upiUri ? `\n\nPay quickly via UPI:\n${upiUri}` : ''
  return (
    `Namaste ${partyName},\n\n` +
    `Gentle payment reminder from ${companyName}. Total outstanding due: ${formatCurrency(totalDue)}.\n` +
    `Pending invoice(s):\n${invLines || '- Outstanding balance'}` +
    `${upiBlock}\n\nThank you!`
  )
}

export function buildWhatsAppChaserUrl(
  phone: string | null | undefined,
  message: string,
): string {
  const normalized = normalizeIndianWhatsAppPhone(phone)
  const encoded = encodeURIComponent(message)
  return normalized
    ? `https://wa.me/${normalized}?text=${encoded}`
    : `https://wa.me/?text=${encoded}`
}

export function buildMailtoChaserUrl(
  email: string | undefined,
  subject: string,
  body: string,
): string {
  const target = email?.trim() ?? ''
  return `mailto:${encodeURIComponent(target)}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`
}
