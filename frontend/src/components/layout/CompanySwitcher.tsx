import { useEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import {
  ArrowRightLeft,
  Building2,
  CalendarClock,
  Check,
  ChevronDown,
  Lock,
  Plus,
  ShieldCheck,
  Unlock,
} from 'lucide-react'
import { cn } from '../../lib/cn'
import {
  setActiveCompanyId,
  type CompanyContextDTO,
  type FiscalYearCarryForwardDTO,
} from '../../lib/api'
import { formatCurrency, formatDisplayDate } from '../../lib/format'
import { INDIAN_GST_STATES } from '../../lib/gstMath'
import {
  useCarryForwardFiscalYear,
  useCompanies,
  useCreateCompany,
  useCreateFiscalYear,
  useFiscalYears,
  useLockFiscalYear,
} from '../../api/automation'
import { Badge } from '../ui/Badge'
import { Button } from '../ui/Button'
import { Drawer } from '../ui/Drawer'
import { Input } from '../ui/Input'

export interface CompanySwitcherProps {
  activeCompany?: CompanyContextDTO
  onNotify: (message: string) => void
}

export function CompanySwitcher({ activeCompany, onNotify }: CompanySwitcherProps) {
  const queryClient = useQueryClient()
  const companiesQuery = useCompanies()
  const createCompany = useCreateCompany()

  const [menuOpen, setMenuOpen] = useState(false)
  const [newModalOpen, setNewModalOpen] = useState(false)
  const [fyDrawerOpen, setFyDrawerOpen] = useState(false)
  const menuRef = useRef<HTMLDivElement>(null)

  const [coName, setCoName] = useState('')
  const [coLegalName, setCoLegalName] = useState('')
  const [coStateCode, setCoStateCode] = useState('27')
  const [coGstin, setCoGstin] = useState('')
  const [coFyYear, setCoFyYear] = useState('2026')
  const [coAddress, setCoAddress] = useState('')
  const [coError, setCoError] = useState<string | null>(null)

  const fiscalYearsQuery = useFiscalYears(fyDrawerOpen)
  const createFy = useCreateFiscalYear()
  const lockFy = useLockFiscalYear()
  const carryForwardFy = useCarryForwardFiscalYear()
  const [newFyYear, setNewFyYear] = useState('2027')
  const [lockDates, setLockDates] = useState<Record<number, string>>({})
  const [cfResult, setCfResult] = useState<FiscalYearCarryForwardDTO | null>(null)
  const [fyError, setFyError] = useState<string | null>(null)

  useEffect(() => {
    if (!menuOpen) return
    const handleOutside = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setMenuOpen(false)
      }
    }
    window.addEventListener('mousedown', handleOutside)
    return () => window.removeEventListener('mousedown', handleOutside)
  }, [menuOpen])

  const companies = companiesQuery.data ?? []
  const displayName = activeCompany?.legal_name ?? 'Bharat Hardware & Exports Pvt. Ltd.'
  const displayState = activeCompany?.state_code ?? '09'
  const displayStateAbbr =
    displayState === '27'
      ? 'MH'
      : displayState === '09'
        ? 'UP'
        : displayState === '29'
          ? 'KA'
          : displayState === '07'
            ? 'DL'
            : 'IN'
  const fyLabel = activeCompany?.active_fiscal_year.label ?? 'FY 2026-27'

  const handleSwitchCompany = async (companyId: number, label: string) => {
    setActiveCompanyId(companyId)
    setMenuOpen(false)
    setCfResult(null)
    await queryClient.invalidateQueries()
    onNotify(`Switched active books to ${label}`)
  }

  const handleCreateCompany = async (e: React.FormEvent) => {
    e.preventDefault()
    setCoError(null)
    const fyStart = Number.parseInt(coFyYear, 10)
    if (!coName.trim() || !coLegalName.trim()) {
      setCoError('Company name and legal name are required.')
      return
    }
    if (!Number.isFinite(fyStart) || fyStart < 2000 || fyStart > 2099) {
      setCoError('Enter a valid FY start year (e.g. 2026).')
      return
    }
    try {
      const created = await createCompany.mutateAsync({
        name: coName.trim(),
        legal_name: coLegalName.trim(),
        state_code: coStateCode,
        gstin: coGstin.trim() ? coGstin.trim().toUpperCase() : null,
        fy_start_year: fyStart,
        address: coAddress.trim() || null,
      })
      setNewModalOpen(false)
      setCoName('')
      setCoLegalName('')
      setCoGstin('')
      setCoAddress('')
      await handleSwitchCompany(created.id, created.legal_name)
    } catch (err) {
      setCoError(err instanceof Error ? err.message : 'Failed to bootstrap Indian company.')
    }
  }

  const handleAddNextFy = async () => {
    setFyError(null)
    const yearNum = Number.parseInt(newFyYear, 10)
    if (!Number.isFinite(yearNum) || yearNum < 2000 || yearNum > 2099) {
      setFyError('Enter a valid Apr–Mar FY start year.')
      return
    }
    try {
      const created = await createFy.mutateAsync(yearNum)
      onNotify(`Created ${created.label}`)
      setNewFyYear(String(yearNum + 1))
    } catch (err) {
      setFyError(err instanceof Error ? err.message : 'Failed to create fiscal year.')
    }
  }

  const handleSaveLock = async (fyId: number, nextClosed?: boolean) => {
    setFyError(null)
    try {
      const rawDate = lockDates[fyId]
      const updated = await lockFy.mutateAsync({
        fyId,
        payload: {
          ...(rawDate !== undefined ? { lock_date: rawDate || null } : {}),
          ...(nextClosed !== undefined ? { is_closed: nextClosed } : {}),
          reason: 'Updated from Fiscal Year Lock console',
        },
      })
      onNotify(
        updated.is_closed
          ? `${updated.label} closed`
          : updated.lock_date
            ? `Books locked up to ${formatDisplayDate(updated.lock_date)}`
            : `${updated.label} period lock cleared`,
      )
    } catch (err) {
      setFyError(err instanceof Error ? err.message : 'Failed to update FY lock.')
    }
  }

  const handleCarryForward = async (sourceFyId: number) => {
    setFyError(null)
    try {
      const res = await carryForwardFy.mutateAsync({ fyId: sourceFyId })
      setCfResult(res)
      onNotify(
        `Carried forward ${formatCurrency(res.net_profit_transferred)} P&L into ${res.opening_voucher_number}`,
      )
    } catch (err) {
      setFyError(err instanceof Error ? err.message : 'Carry-forward failed.')
    }
  }

  return (
    <>
      <div ref={menuRef} className="relative">
        <button
          type="button"
          onClick={() => setMenuOpen((prev) => !prev)}
          aria-expanded={menuOpen}
          aria-haspopup="menu"
          className="flex min-w-0 min-h-[40px] items-center gap-2 rounded-md border border-border-input bg-surface px-2.5 py-1.5 hover:bg-muted transition-colors duration-[var(--dur-fast)] cursor-pointer"
        >
          <Building2
            className="hidden sm:block h-4 w-4 shrink-0 text-accent"
            strokeWidth={1.75}
            aria-hidden="true"
          />
          <div className="min-w-0 flex flex-col sm:flex-row sm:items-center sm:gap-2 text-left">
            <span className="truncate text-[14px] font-semibold leading-tight text-primary-text max-w-[150px] sm:max-w-[230px]">
              {displayName}
            </span>
            <span className="hidden md:inline-flex shrink-0 code-mono text-[11px] font-semibold text-accent rounded-sm border border-border-subtle bg-muted px-1.5 py-0.5">
              {displayStateAbbr} · {displayState}
            </span>
            <span className="shrink-0 code-mono text-[11px] font-semibold text-muted-text sm:rounded-sm sm:border sm:border-border-subtle sm:bg-muted sm:px-1.5 sm:py-0.5">
              {fyLabel}
            </span>
          </div>
          <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted-text" strokeWidth={1.75} />
        </button>

        {menuOpen ? (
          <div
            role="menu"
            className="absolute left-0 top-full z-[var(--z-palette)] mt-1.5 w-[330px] max-w-[92vw] rounded-md border border-border-strong bg-raised py-1.5 shadow-md"
          >
            <div className="px-3 py-1.5 text-[11px] font-semibold uppercase tracking-[0.05em] text-muted-text">
              Indian Entities (INR · Apr–Mar)
            </div>
            <div className="max-h-60 overflow-y-auto">
              {companies.map((c) => {
                const isActive = activeCompany ? c.id === activeCompany.id : false
                return (
                  <button
                    key={c.id}
                    type="button"
                    role="menuitem"
                    onClick={() => void handleSwitchCompany(c.id, c.legal_name)}
                    className={cn(
                      'flex w-full items-center justify-between gap-2 px-3 py-2 text-left text-[13px] hover:bg-row-hover cursor-pointer',
                      isActive && 'bg-row-selected',
                    )}
                  >
                    <div className="min-w-0">
                      <p className="truncate font-semibold text-primary-text">{c.legal_name}</p>
                      <p className="mt-0.5 code-mono text-[11px] text-muted-text">
                        State {c.state_code} · {c.gstin ?? 'Unregistered'} · {c.active_fiscal_year.label}
                      </p>
                    </div>
                    {isActive ? (
                      <Check className="h-4 w-4 shrink-0 text-accent" strokeWidth={2} />
                    ) : null}
                  </button>
                )
              })}
            </div>

            <div className="my-1.5 border-t border-border-subtle" />

            <button
              type="button"
              role="menuitem"
              onClick={() => {
                setMenuOpen(false)
                setFyDrawerOpen(true)
              }}
              className="flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] font-medium text-primary-text hover:bg-row-hover cursor-pointer"
            >
              <CalendarClock className="h-4 w-4 text-accent" strokeWidth={1.75} />
              <span>Fiscal Years &amp; Period Lock</span>
            </button>

            <button
              type="button"
              role="menuitem"
              onClick={() => {
                setMenuOpen(false)
                setCoError(null)
                setNewModalOpen(true)
              }}
              className="flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] font-medium text-accent hover:bg-row-hover cursor-pointer"
            >
              <Plus className="h-4 w-4" strokeWidth={2} />
              <span>New Indian Company</span>
            </button>
          </div>
        ) : null}
      </div>

      {/* Bootstrap New Indian Company Drawer */}
      <Drawer
        open={newModalOpen}
        onClose={() => setNewModalOpen(false)}
        title="Bootstrap New Indian Company"
        subtitle="Creates Company, Apr–Mar Fiscal Year, 28 Tally Groups, GST Slabs, and System Ledgers atomically."
      >
        <form onSubmit={handleCreateCompany} className="space-y-4">
          {coError ? (
            <div
              role="alert"
              className="rounded-md border border-[var(--status-danger-border)] bg-danger-bg px-3 py-2.5 text-[13px] text-danger"
            >
              {coError}
            </div>
          ) : null}

          <Input
            label="Short Display Name"
            placeholder="e.g. Kaveri Robotics India"
            value={coName}
            onChange={(e) => setCoName(e.target.value)}
            required
          />
          <Input
            label="Legal Entity Name"
            placeholder="e.g. Kaveri Robotics India Pvt. Ltd."
            value={coLegalName}
            onChange={(e) => setCoLegalName(e.target.value)}
            required
          />

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="flex flex-col gap-1.5">
              <label
                htmlFor="new-co-state"
                className="text-[13px] font-medium text-primary-text"
              >
                GST State Code
              </label>
              <select
                id="new-co-state"
                value={coStateCode}
                onChange={(e) => setCoStateCode(e.target.value)}
                className="h-[var(--control-h)] rounded-sm border border-border-input bg-surface px-2.5 text-[13px] text-primary-text"
              >
                {INDIAN_GST_STATES.map((s) => (
                  <option key={s.code} value={s.code}>
                    {s.code} — {s.name}
                  </option>
                ))}
              </select>
            </div>

            <Input
              label="Initial FY Start Year"
              type="number"
              value={coFyYear}
              onChange={(e) => setCoFyYear(e.target.value)}
              helperText="Apr 1 → Mar 31 Indian Financial Year"
            />
          </div>

          <Input
            label="GSTIN (Optional — Mod-36 Validated)"
            placeholder="e.g. 27AAACK1234F1Z..."
            value={coGstin}
            onChange={(e) => setCoGstin(e.target.value.toUpperCase())}
            className="code-mono uppercase"
          />

          <Input
            label="Registered Office Address (Optional)"
            placeholder="e.g. Industrial Estate Phase II, Bengaluru 560058"
            value={coAddress}
            onChange={(e) => setCoAddress(e.target.value)}
          />

          <div className="flex items-center justify-end gap-2 border-t border-border-subtle pt-4">
            <Button type="button" variant="secondary" onClick={() => setNewModalOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" variant="primary" loading={createCompany.isPending}>
              Create &amp; Switch Company
            </Button>
          </div>
        </form>
      </Drawer>

      {/* Multi-FY, Period Lock & Year-End Carry-Forward Drawer */}
      <Drawer
        open={fyDrawerOpen}
        onClose={() => setFyDrawerOpen(false)}
        title="Fiscal Years & Period Lock"
        subtitle={`${displayName} · INR (Apr–Mar)`}
        widthClassName="max-w-2xl"
      >
        <div className="space-y-4">
          {fyError ? (
            <div
              role="alert"
              className="rounded-md border border-[var(--status-danger-border)] bg-danger-bg px-3 py-2.5 text-[13px] text-danger"
            >
              {fyError}
            </div>
          ) : null}

          {cfResult ? (
            <div className="rounded-md border border-[var(--status-success-border)] bg-success-bg px-4 py-3 text-[13px] text-success space-y-1">
              <div className="flex items-center gap-2 font-semibold">
                <ShieldCheck className="h-4 w-4 shrink-0" strokeWidth={2} />
                <span>
                  Balanced Opening Journal {cfResult.opening_voucher_number} Posted
                </span>
              </div>
              <p className="code-mono text-[12px]">
                Dr {formatCurrency(cfResult.total_opening_dr)} = Cr{' '}
                {formatCurrency(cfResult.total_opening_cr)} · Net Profit Transferred:{' '}
                {formatCurrency(cfResult.net_profit_transferred)} · Diff:{' '}
                {cfResult.difference}
              </p>
            </div>
          ) : null}

          {/* Create Next FY bar */}
          <div className="flex flex-wrap items-end gap-2 rounded-md border border-border-subtle bg-muted p-3">
            <div className="w-40">
              <Input
                label="Add FY Start Year"
                type="number"
                value={newFyYear}
                onChange={(e) => setNewFyYear(e.target.value)}
              />
            </div>
            <Button
              type="button"
              variant="secondary"
              loading={createFy.isPending}
              leftIcon={<Plus className="h-4 w-4" strokeWidth={1.75} />}
              onClick={() => void handleAddNextFy()}
            >
              Create Apr–Mar FY
            </Button>
          </div>

          {/* List of FYs */}
          <div className="space-y-3">
            {(fiscalYearsQuery.data ?? []).map((fy) => {
              const draftDate =
                lockDates[fy.id] !== undefined ? lockDates[fy.id] : (fy.lock_date ?? '')
              return (
                <div
                  key={fy.id}
                  className="rounded-md border border-border-subtle bg-surface p-3.5 space-y-3"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="code-mono text-[14px] font-semibold text-primary-text">
                          {fy.label}
                        </span>
                        {fy.is_closed || fy.is_locked ? (
                          <Badge
                            variant="danger"
                            icon={<Lock className="h-3 w-3" strokeWidth={2} />}
                          >
                            Closed / Locked
                          </Badge>
                        ) : fy.lock_date ? (
                          <Badge
                            variant="warning"
                            icon={<Lock className="h-3 w-3" strokeWidth={2} />}
                          >
                            Locked ≤ {formatDisplayDate(fy.lock_date)}
                          </Badge>
                        ) : (
                          <Badge
                            variant="success"
                            icon={<Unlock className="h-3 w-3" strokeWidth={2} />}
                          >
                            Open
                          </Badge>
                        )}
                      </div>
                      <p className="mt-0.5 code-mono text-[12px] text-muted-text">
                        {formatDisplayDate(fy.start_date)} → {formatDisplayDate(fy.end_date)}
                      </p>
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      <Button
                        type="button"
                        variant="secondary"
                        size="sm"
                        loading={lockFy.isPending}
                        onClick={() => void handleSaveLock(fy.id, !(fy.is_closed || fy.is_locked))}
                      >
                        {fy.is_closed || fy.is_locked ? 'Reopen FY' : 'Close FY'}
                      </Button>
                      <Button
                        type="button"
                        variant="primary"
                        size="sm"
                        loading={carryForwardFy.isPending}
                        leftIcon={<ArrowRightLeft className="h-3.5 w-3.5" strokeWidth={1.75} />}
                        onClick={() => void handleCarryForward(fy.id)}
                      >
                        Carry Forward Closing Balances
                      </Button>
                    </div>
                  </div>

                  <div className="flex flex-wrap items-end gap-2 border-t border-border-subtle pt-2.5">
                    <div className="w-48">
                      <label className="mb-1 block text-[12px] font-medium text-muted-text">
                        Books Lock Date (GST Period Seal)
                      </label>
                      <input
                        type="date"
                        min={fy.start_date}
                        max={fy.end_date}
                        value={draftDate}
                        onChange={(e) =>
                          setLockDates((prev) => ({ ...prev, [fy.id]: e.target.value }))
                        }
                        className="h-9 w-full rounded-sm border border-border-input bg-surface px-2.5 code-mono text-[13px] text-primary-text"
                      />
                    </div>
                    <Button
                      type="button"
                      variant="secondary"
                      size="sm"
                      loading={lockFy.isPending}
                      onClick={() => void handleSaveLock(fy.id)}
                    >
                      Save Lock Date
                    </Button>
                    {fy.lock_date ? (
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={() => {
                          setLockDates((prev) => ({ ...prev, [fy.id]: '' }))
                          void lockFy.mutateAsync({
                            fyId: fy.id,
                            payload: { lock_date: null, reason: 'Cleared lock date' },
                          })
                        }}
                      >
                        Clear
                      </Button>
                    ) : null}
                  </div>
                </div>
              )
            })}
          </div>
        </div>
      </Drawer>
    </>
  )
}
