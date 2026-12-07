import { useEffect, useId, useState } from 'react'
import { AnimatePresence, motion } from 'motion/react'
import {
  ArrowRight,
  CheckCircle2,
  FileSpreadsheet,
  History,
  Scale,
  ShieldCheck,
} from 'lucide-react'
import { Kbd } from '../../components/ui/Kbd'
import { cn } from '../../lib/cn'

type PreviewMode = 'gst-split' | 'dr-cr' | 'edit-log'
type GstRoute = 'intra' | 'inter'

const PREVIEW_MODES: ReadonlyArray<{
  id: PreviewMode
  label: string
  icon: typeof FileSpreadsheet
}> = [
  { id: 'gst-split', label: 'F8 GST Split', icon: FileSpreadsheet },
  { id: 'dr-cr', label: 'F7 Dr = Cr', icon: Scale },
  { id: 'edit-log', label: 'Alt+Q Edit Log', icon: History },
]

const TACTILE_SHORTCUTS: ReadonlyArray<{
  keyLabel: string
  actionLabel: string
  targetMode?: PreviewMode
}> = [
  { keyLabel: 'F8', actionLabel: 'GST Split', targetMode: 'gst-split' },
  { keyLabel: 'F7', actionLabel: 'Dr = Cr', targetMode: 'dr-cr' },
  { keyLabel: 'Alt+Q', actionLabel: 'Edit Log', targetMode: 'edit-log' },
  { keyLabel: 'Ctrl+E', actionLabel: 'Excel' },
]

const CRISP_SPRING = {
  type: 'spring' as const,
  stiffness: 420,
  damping: 32,
}

const EASE_OUT_FAST = {
  duration: 0.16,
  ease: [0.16, 1, 0.3, 1] as const,
}

export function AuthInteractivePreview() {
  const [mode, setMode] = useState<PreviewMode>('gst-split')
  const [gstRoute, setGstRoute] = useState<GstRoute>('intra')
  const [excelNoticeVisible, setExcelNoticeVisible] = useState(false)
  const instanceId = useId()

  const previewTabLayoutId = `${instanceId}-preview-tab-pill`
  const gstRouteLayoutId = `${instanceId}-gst-route-pill`

  useEffect(() => {
    if (!excelNoticeVisible) return
    const timer = window.setTimeout(() => setExcelNoticeVisible(false), 1800)
    return () => window.clearTimeout(timer)
  }, [excelNoticeVisible])

  return (
    <div className="space-y-3.5">
      {/* Desktop Application Window Frame */}
      <div className="rounded-lg border border-[var(--auth-stage-border)] bg-surface text-primary-text overflow-hidden shadow-[var(--shadow-md)]">
        {/* Window Chrome Bar */}
        <div className="border-b border-border-subtle bg-table-header px-3.5 py-2.5 sm:px-4">
          <div className="flex flex-wrap items-center justify-between gap-2 mb-2.5">
            <div className="flex items-center gap-2.5 min-w-0">
              <div className="hidden sm:flex items-center gap-1.5 shrink-0" aria-hidden="true">
                <span className="h-2.5 w-2.5 rounded-full bg-border-strong/55" />
                <span className="h-2.5 w-2.5 rounded-full bg-border-strong/55" />
                <span className="h-2.5 w-2.5 rounded-full bg-border-strong/55" />
              </div>
              <span className="inline-flex items-center gap-1.5 rounded-full border border-border-subtle bg-surface px-2.5 py-0.5 text-[11px] font-semibold text-primary-text min-w-0">
                <span className="h-1.5 w-1.5 rounded-full bg-success shrink-0" aria-hidden="true" />
                <span className="truncate">Bharat Hardware &amp; Exports</span>
              </span>
            </div>
            <span className="code-mono text-[11px] font-medium text-muted-text">
              GSTIN 09AABCB1234F1Z5
            </span>
          </div>

          {/* 3 Mode Pills */}
          <div
            role="tablist"
            aria-label="Interactive accounting engine preview"
            className="grid grid-cols-3 gap-1 rounded-md border border-border-subtle bg-canvas p-1"
          >
            {PREVIEW_MODES.map((item) => {
              const Icon = item.icon
              const isActive = mode === item.id
              return (
                <button
                  key={item.id}
                  type="button"
                  role="tab"
                  aria-selected={isActive}
                  onClick={() => setMode(item.id)}
                  className={cn(
                    'relative min-h-[44px] sm:min-h-[34px] rounded-sm px-2 text-[12px] font-medium transition-colors duration-[var(--dur-fast)] ease-[var(--ease-out)] cursor-pointer inline-flex items-center justify-center gap-1.5 select-none',
                    isActive
                      ? 'text-primary-text'
                      : 'text-muted-text hover:text-primary-text',
                  )}
                >
                  {isActive ? (
                    <motion.div
                      layoutId={previewTabLayoutId}
                      transition={CRISP_SPRING}
                      className="absolute inset-0 rounded-sm border border-border-subtle bg-surface shadow-[var(--shadow-sm)]"
                    />
                  ) : null}
                  <span className="relative z-10 inline-flex items-center justify-center gap-1.5 min-w-0">
                    <Icon className="h-3.5 w-3.5 shrink-0 text-accent" strokeWidth={1.75} aria-hidden="true" />
                    <span className="truncate">{item.label}</span>
                  </span>
                </button>
              )
            })}
          </div>
        </div>

        {/* Dynamic Workbench Stage Body */}
        <motion.div
          layout
          transition={{ duration: 0.2, ease: [0.16, 1, 0.3, 1] }}
          className="p-3.5 sm:p-4"
        >
          <AnimatePresence mode="wait" initial={false}>
            {mode === 'gst-split' ? (
              <motion.div
                key="gst-split"
                initial={{ opacity: 0, y: 5 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -4 }}
                transition={EASE_OUT_FAST}
                className="space-y-3"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="code-mono text-[12px] font-semibold text-primary-text">
                      INV/26-27/0042
                    </span>
                    <span className="rounded-sm border border-border-subtle bg-muted px-1.5 py-0.5 text-[11px] font-medium text-muted-text">
                      Place of Supply
                    </span>
                  </div>

                  {/* Intra vs Inter State Toggle */}
                  <div
                    role="group"
                    aria-label="GST place of supply mode"
                    className="inline-grid grid-cols-2 rounded-md border border-border-subtle bg-muted p-0.5"
                  >
                    <button
                      type="button"
                      onClick={() => setGstRoute('intra')}
                      aria-pressed={gstRoute === 'intra'}
                      className={cn(
                        'relative min-h-[44px] sm:min-h-[30px] rounded-sm px-2.5 text-[11px] font-mono font-semibold cursor-pointer inline-flex items-center justify-center transition-colors',
                        gstRoute === 'intra' ? 'text-primary-text' : 'text-muted-text hover:text-primary-text',
                      )}
                    >
                      {gstRoute === 'intra' ? (
                        <motion.div
                          layoutId={gstRouteLayoutId}
                          transition={CRISP_SPRING}
                          className="absolute inset-0 rounded-sm border border-border-subtle bg-surface shadow-[var(--shadow-sm)]"
                        />
                      ) : null}
                      <span className="relative z-10">UP 09 → UP 09</span>
                    </button>

                    <button
                      type="button"
                      onClick={() => setGstRoute('inter')}
                      aria-pressed={gstRoute === 'inter'}
                      className={cn(
                        'relative min-h-[44px] sm:min-h-[30px] rounded-sm px-2.5 text-[11px] font-mono font-semibold cursor-pointer inline-flex items-center justify-center transition-colors',
                        gstRoute === 'inter' ? 'text-primary-text' : 'text-muted-text hover:text-primary-text',
                      )}
                    >
                      {gstRoute === 'inter' ? (
                        <motion.div
                          layoutId={gstRouteLayoutId}
                          transition={CRISP_SPRING}
                          className="absolute inset-0 rounded-sm border border-border-subtle bg-surface shadow-[var(--shadow-sm)]"
                        />
                      ) : null}
                      <span className="relative z-10">UP 09 → MH 27</span>
                    </button>
                  </div>
                </div>

                {/* Line-item & Animated Tax Split Ledger */}
                <div className="rounded-md border border-border-subtle bg-canvas/50 overflow-hidden">
                  <div className="flex items-center justify-between gap-3 border-b border-border-row px-3 py-2 bg-table-header">
                    <span className="text-[11px] font-semibold uppercase tracking-wider text-muted-text">
                      Supply &amp; Tax Head
                    </span>
                    <span className="text-[11px] font-semibold uppercase tracking-wider text-muted-text">
                      Amount (₹)
                    </span>
                  </div>

                  <div className="divide-y divide-border-row text-[13px]">
                    <div className="flex items-center justify-between gap-3 px-3 py-2 bg-surface">
                      <div className="min-w-0">
                        <p className="truncate font-medium text-primary-text">
                          Copper Wire Coil 2.5mm
                        </p>
                        <p className="code-mono text-[11px] text-muted-text">
                          HSN 8544 · 20 Nos × 725.00
                        </p>
                      </div>
                      <span className="font-mono tabular-nums font-medium text-primary-text shrink-0">
                        14,500.00
                      </span>
                    </div>

                    <motion.div layout transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}>
                      <AnimatePresence mode="wait" initial={false}>
                        {gstRoute === 'intra' ? (
                          <motion.div
                            key="intra-rows"
                            initial={{ opacity: 0, y: 4 }}
                            animate={{ opacity: 1, y: 0 }}
                            exit={{ opacity: 0, y: -4 }}
                            transition={EASE_OUT_FAST}
                            className="divide-y divide-border-row bg-surface"
                          >
                            <div className="flex items-center justify-between gap-3 px-3 py-1.5">
                              <span className="text-muted-text">Output CGST @ 9.00%</span>
                              <span className="font-mono tabular-nums text-primary-text">
                                1,305.00
                              </span>
                            </div>
                            <div className="flex items-center justify-between gap-3 px-3 py-1.5">
                              <span className="text-muted-text">Output SGST @ 9.00%</span>
                              <span className="font-mono tabular-nums text-primary-text">
                                1,305.00
                              </span>
                            </div>
                          </motion.div>
                        ) : (
                          <motion.div
                            key="inter-rows"
                            initial={{ opacity: 0, y: 4 }}
                            animate={{ opacity: 1, y: 0 }}
                            exit={{ opacity: 0, y: -4 }}
                            transition={EASE_OUT_FAST}
                            className="bg-surface"
                          >
                            <div className="flex items-center justify-between gap-3 px-3 py-1.5">
                              <span className="text-muted-text">Output IGST @ 18.00%</span>
                              <span className="font-mono tabular-nums text-primary-text">
                                2,610.00
                              </span>
                            </div>
                          </motion.div>
                        )}
                      </AnimatePresence>
                    </motion.div>

                    <div className="flex items-center justify-between gap-3 bg-row-group px-3 py-2 border-t border-border-strong">
                      <span className="text-[13px] font-semibold text-primary-text">
                        Invoice Total ({gstRoute === 'intra' ? 'Intra-State' : 'Inter-State'})
                      </span>
                      <span className="font-mono tabular-nums font-bold text-primary-text border-b-[3px] border-double border-border-strong pb-0.5">
                        ₹17,110.00
                      </span>
                    </div>
                  </div>
                </div>
              </motion.div>
            ) : mode === 'dr-cr' ? (
              <motion.div
                key="dr-cr"
                initial={{ opacity: 0, y: 5 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -4 }}
                transition={EASE_OUT_FAST}
                className="space-y-3"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="code-mono text-[12px] font-semibold text-primary-text">
                      SAL/26-27/0042
                    </span>
                    <span className="text-[12px] text-muted-text">05-Nov-2026</span>
                  </div>

                  <motion.span
                    initial={{ opacity: 0, scale: 0.96 }}
                    animate={{ opacity: 1, scale: 1 }}
                    transition={EASE_OUT_FAST}
                    className="inline-flex items-center gap-1.5 rounded-full border border-[var(--status-success-border)] bg-success-bg px-2.5 py-0.5 text-[11px] font-semibold text-success"
                  >
                    <CheckCircle2 className="h-3.5 w-3.5 shrink-0" strokeWidth={2} aria-hidden="true" />
                    <span className="font-mono tabular-nums">✓ Balanced · ₹0.0000</span>
                  </motion.span>
                </div>

                <div className="rounded-md border border-border-subtle overflow-hidden">
                  <table className="w-full border-collapse text-[12px]">
                    <thead>
                      <tr className="bg-table-header border-b border-border-row">
                        <th scope="col" className="px-3 py-2 text-left text-[11px] font-semibold uppercase tracking-wider text-muted-text">
                          Particulars (NUMERIC 18,4)
                        </th>
                        <th scope="col" className="px-3 py-2 text-right text-[11px] font-semibold uppercase tracking-wider text-muted-text border-l border-border-row">
                          Debit (₹)
                        </th>
                        <th scope="col" className="px-3 py-2 text-right text-[11px] font-semibold uppercase tracking-wider text-muted-text border-l border-border-row">
                          Credit (₹)
                        </th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border-row bg-surface">
                      <tr>
                        <td className="px-3 py-1.5 text-primary-text font-medium">
                          <span className="mr-1.5 text-[11px] font-mono text-muted-text">Dr</span>
                          Shree Ganesh Electricals
                        </td>
                        <td className="px-3 py-1.5 text-right font-mono tabular-nums text-primary-text border-l border-border-row">
                          17,110.0000
                        </td>
                        <td className="px-3 py-1.5 text-right font-mono text-disabled-text border-l border-border-row" aria-label="nil">
                          —
                        </td>
                      </tr>
                      <tr>
                        <td className="px-3 py-1.5 text-primary-text">
                          <span className="mr-1.5 text-[11px] font-mono text-muted-text">Cr</span>
                          Sales — Taxable 18%
                        </td>
                        <td className="px-3 py-1.5 text-right font-mono text-disabled-text border-l border-border-row" aria-label="nil">
                          —
                        </td>
                        <td className="px-3 py-1.5 text-right font-mono tabular-nums text-primary-text border-l border-border-row">
                          14,500.0000
                        </td>
                      </tr>
                      <tr>
                        <td className="px-3 py-1.5 text-primary-text">
                          <span className="mr-1.5 text-[11px] font-mono text-muted-text">Cr</span>
                          Output CGST 9%
                        </td>
                        <td className="px-3 py-1.5 text-right font-mono text-disabled-text border-l border-border-row" aria-label="nil">
                          —
                        </td>
                        <td className="px-3 py-1.5 text-right font-mono tabular-nums text-primary-text border-l border-border-row">
                          1,305.0000
                        </td>
                      </tr>
                      <tr>
                        <td className="px-3 py-1.5 text-primary-text">
                          <span className="mr-1.5 text-[11px] font-mono text-muted-text">Cr</span>
                          Output SGST 9%
                        </td>
                        <td className="px-3 py-1.5 text-right font-mono text-disabled-text border-l border-border-row" aria-label="nil">
                          —
                        </td>
                        <td className="px-3 py-1.5 text-right font-mono tabular-nums text-primary-text border-l border-border-row">
                          1,305.0000
                        </td>
                      </tr>
                    </tbody>
                    <tfoot>
                      <tr className="bg-row-group border-t border-border-strong font-semibold text-primary-text">
                        <td className="px-3 py-2 text-[12px]">Atomic Voucher Total</td>
                        <td className="px-3 py-2 text-right font-mono tabular-nums border-l border-border-row border-b-[3px] border-b-border-strong border-double">
                          17,110.0000
                        </td>
                        <td className="px-3 py-2 text-right font-mono tabular-nums border-l border-border-row border-b-[3px] border-b-border-strong border-double">
                          17,110.0000
                        </td>
                      </tr>
                    </tfoot>
                  </table>
                </div>
              </motion.div>
            ) : (
              <motion.div
                key="edit-log"
                initial={{ opacity: 0, y: 5 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -4 }}
                transition={EASE_OUT_FAST}
                className="space-y-3"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="code-mono text-[12px] font-semibold text-primary-text">
                      MCA Rule 11(g) Diff
                    </span>
                    <span className="rounded-sm border border-border-subtle bg-muted px-1.5 py-0.5 font-mono text-[11px] font-semibold text-muted-text">
                      v1 → v2
                    </span>
                  </div>

                  <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--status-success-border)] bg-success-bg px-2.5 py-0.5 text-[11px] font-semibold text-success">
                    <ShieldCheck className="h-3.5 w-3.5 shrink-0" strokeWidth={2} aria-hidden="true" />
                    <span>SHA-256 Chain Intact</span>
                  </span>
                </div>

                <div className="rounded-md border border-border-subtle bg-canvas/40 p-3 space-y-2.5">
                  <div className="flex items-center justify-between gap-2 text-[12px]">
                    <span className="font-medium text-muted-text">Field: Taxable Value</span>
                    <span className="code-mono text-[11px] text-disabled-text">SAL/26-27/0042</span>
                  </div>

                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-[1fr_auto_1fr] sm:items-center">
                    <div className="rounded-md border border-[var(--status-danger-border)] bg-danger-bg px-3 py-2">
                      <p className="text-[10px] font-semibold uppercase tracking-wider text-danger">
                        Before (v1)
                      </p>
                      <p className="mt-0.5 font-mono tabular-nums text-[14px] font-semibold text-danger line-through">
                        ₹14,500.00
                      </p>
                    </div>

                    <div className="hidden sm:flex items-center justify-center text-muted-text" aria-hidden="true">
                      <ArrowRight className="h-4 w-4" strokeWidth={1.75} />
                    </div>

                    <div className="rounded-md border border-[var(--status-success-border)] bg-success-bg px-3 py-2">
                      <p className="text-[10px] font-semibold uppercase tracking-wider text-success">
                        After (v2)
                      </p>
                      <p className="mt-0.5 font-mono tabular-nums text-[14px] font-semibold text-success">
                        ₹16,200.00
                      </p>
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center justify-between gap-2 pt-1 text-[11px] text-muted-text border-t border-border-row">
                    <span>Actor: Aarav Mehta, CA</span>
                    <span className="code-mono text-disabled-text">
                      hash: e3b0c442…9a1f · append-only
                    </span>
                  </div>
                </div>
              </motion.div>
            )}
          </AnimatePresence>
        </motion.div>
      </div>

      {/* Wired Tactile Shortcut Strip on Auth Showcase Stage */}
      <div className="desktop-only-hint flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          {TACTILE_SHORTCUTS.map((sc) => {
            const isActive = sc.targetMode === mode
            return (
              <motion.button
                key={sc.keyLabel}
                type="button"
                onClick={() => {
                  if (sc.targetMode) {
                    setMode(sc.targetMode)
                  } else {
                    setExcelNoticeVisible(true)
                  }
                }}
                whileHover={{ y: -1 }}
                whileTap={{ scale: 0.96 }}
                transition={CRISP_SPRING}
                className={cn(
                  'inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-[12px] font-medium transition-colors cursor-pointer select-none',
                  isActive
                    ? 'border-accent bg-[var(--auth-stage-surface)] text-[var(--auth-stage-text)]'
                    : 'border-[var(--auth-stage-border)] bg-[var(--auth-stage-surface)] text-[var(--auth-stage-muted)] hover:text-[var(--auth-stage-text)]',
                )}
              >
                <Kbd className="border-[var(--auth-stage-border)] bg-transparent text-[var(--auth-stage-text)]">
                  {sc.keyLabel}
                </Kbd>
                <span>{sc.actionLabel}</span>
              </motion.button>
            )
          })}
        </div>

        <AnimatePresence initial={false}>
          {excelNoticeVisible ? (
            <motion.span
              key="excel-export-chip"
              initial={{ opacity: 0, y: 3 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -3 }}
              transition={EASE_OUT_FAST}
              className="code-mono inline-flex items-center gap-1 rounded-sm border border-[var(--auth-stage-border)] bg-[var(--auth-stage-surface)] px-2 py-1 text-[11px] text-[var(--auth-stage-text)]"
            >
              <CheckCircle2 className="h-3 w-3 text-success shrink-0" strokeWidth={2} aria-hidden="true" />
              <span>CA Audit Pack .xlsx ready inside workspace</span>
            </motion.span>
          ) : null}
        </AnimatePresence>
      </div>
    </div>
  )
}
