import { type FormEvent, useEffect, useState } from 'react'
import {
  ArrowRight,
  Building2,
  CheckCircle2,
  Eye,
  EyeOff,
  FileSpreadsheet,
  KeyRound,
  Lock,
  Moon,
  ShieldCheck,
  Sparkles,
  Sun,
} from 'lucide-react'
import { Button } from '../../components/ui/Button'
import { Card } from '../../components/ui/Card'
import { authApi, AuthRequestError } from '../../lib/auth'
import { cn } from '../../lib/cn'
import { useAuth } from '../../hooks/useAuth'
import type { ThemeMode } from '../../hooks/useTheme'

const INDIAN_GST_STATES: ReadonlyArray<{ code: string; name: string }> = [
  { code: '01', name: 'Jammu & Kashmir' },
  { code: '02', name: 'Himachal Pradesh' },
  { code: '03', name: 'Punjab' },
  { code: '04', name: 'Chandigarh' },
  { code: '05', name: 'Uttarakhand' },
  { code: '06', name: 'Haryana' },
  { code: '07', name: 'Delhi' },
  { code: '08', name: 'Rajasthan' },
  { code: '09', name: 'Uttar Pradesh' },
  { code: '10', name: 'Bihar' },
  { code: '11', name: 'Sikkim' },
  { code: '12', name: 'Arunachal Pradesh' },
  { code: '13', name: 'Nagaland' },
  { code: '14', name: 'Manipur' },
  { code: '15', name: 'Mizoram' },
  { code: '16', name: 'Tripura' },
  { code: '17', name: 'Meghalaya' },
  { code: '18', name: 'Assam' },
  { code: '19', name: 'West Bengal' },
  { code: '20', name: 'Jharkhand' },
  { code: '21', name: 'Odisha' },
  { code: '22', name: 'Chhattisgarh' },
  { code: '23', name: 'Madhya Pradesh' },
  { code: '24', name: 'Gujarat' },
  { code: '26', name: 'Dadra & Nagar Haveli and Daman & Diu' },
  { code: '27', name: 'Maharashtra' },
  { code: '29', name: 'Karnataka' },
  { code: '30', name: 'Goa' },
  { code: '31', name: 'Lakshadweep' },
  { code: '32', name: 'Kerala' },
  { code: '33', name: 'Tamil Nadu' },
  { code: '34', name: 'Puducherry' },
  { code: '35', name: 'Andaman & Nicobar Islands' },
  { code: '36', name: 'Telangana' },
  { code: '37', name: 'Andhra Pradesh' },
  { code: '38', name: 'Ladakh' },
  { code: '97', name: 'Other Territory' },
]

type AuthTab = 'login' | 'register'
type BackendWakeState = 'checking' | 'ready' | 'waking'

interface AuthPageProps {
  theme: ThemeMode
  onToggleTheme: () => void
}

export function AuthPage({ theme, onToggleTheme }: AuthPageProps) {
  const { login, register, launchDemo, sessionNotice, clearSessionNotice } = useAuth()

  const [activeTab, setActiveTab] = useState<AuthTab>('login')
  const [wakeState, setWakeState] = useState<BackendWakeState>('checking')
  const [serverDemoEnabled, setServerDemoEnabled] = useState<boolean>(true)

  // Login form state
  const [loginEmail, setLoginEmail] = useState('')
  const [loginPassword, setLoginPassword] = useState('')
  const [showLoginPassword, setShowLoginPassword] = useState(false)

  // Invite-gated Sign-Up state
  const [fullName, setFullName] = useState('')
  const [regEmail, setRegEmail] = useState('')
  const [regPassword, setRegPassword] = useState('')
  const [showRegPassword, setShowRegPassword] = useState(false)
  const [companyName, setCompanyName] = useState('')
  const [gstin, setGstin] = useState('')
  const [stateCode, setStateCode] = useState('27')
  const [inviteCode, setInviteCode] = useState('')

  const [submitting, setSubmitting] = useState(false)
  const [demoLoading, setDemoLoading] = useState(false)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)

  useEffect(() => {
    let active = true
    let retryTimer: number | null = null

    const probeHealth = async () => {
      try {
        const res = await authApi.getHealth()
        if (!active) return
        setWakeState('ready')
        if (typeof res.demo_mode_enabled === 'boolean') {
          setServerDemoEnabled(res.demo_mode_enabled)
        }
      } catch {
        if (!active) return
        setWakeState('waking')
        retryTimer = window.setTimeout(probeHealth, 4500)
      }
    }

    const slowBannerTimer = window.setTimeout(() => {
      if (active) {
        setWakeState((curr) => (curr === 'checking' ? 'waking' : curr))
      }
    }, 1500)

    void probeHealth()

    return () => {
      active = false
      window.clearTimeout(slowBannerTimer)
      if (retryTimer !== null) window.clearTimeout(retryTimer)
    }
  }, [])

  const selectedStateObj =
    INDIAN_GST_STATES.find((s) => s.code === stateCode) ?? INDIAN_GST_STATES[0]

  const formatAuthError = (err: unknown): string => {
    if (err instanceof AuthRequestError) {
      return err.message
    }
    if (err instanceof Error) {
      return err.message
    }
    return 'Unable to complete authentication request.'
  }

  const handleDemoClick = async () => {
    clearSessionNotice()
    setErrorMessage(null)
    setDemoLoading(true)
    try {
      await launchDemo()
    } catch (err) {
      setErrorMessage(formatAuthError(err))
    } finally {
      setDemoLoading(false)
    }
  }

  const handleLoginSubmit = async (e: FormEvent) => {
    e.preventDefault()
    clearSessionNotice()
    setErrorMessage(null)
    setSubmitting(true)
    try {
      await login({
        email: loginEmail.trim(),
        password: loginPassword,
      })
    } catch (err) {
      setErrorMessage(formatAuthError(err))
    } finally {
      setSubmitting(false)
    }
  }

  const handleRegisterSubmit = async (e: FormEvent) => {
    e.preventDefault()
    clearSessionNotice()
    setErrorMessage(null)
    setSubmitting(true)
    try {
      const cleanedGstin = gstin.trim().toUpperCase()
      await register({
        email: regEmail.trim(),
        password: regPassword,
        full_name: fullName.trim(),
        company_name: companyName.trim(),
        gstin: cleanedGstin ? cleanedGstin : null,
        state_code: stateCode,
        state_name: selectedStateObj.name,
        invite_code: inviteCode.trim() || null,
      })
    } catch (err) {
      setErrorMessage(formatAuthError(err))
    } finally {
      setSubmitting(false)
    }
  }

  const handleGstinChange = (raw: string) => {
    const upper = raw.toUpperCase().replace(/[^A-Z0-9]/g, '').slice(0, 15)
    setGstin(upper)
    if (upper.length >= 2) {
      const prefix = upper.slice(0, 2)
      if (INDIAN_GST_STATES.some((s) => s.code === prefix)) {
        setStateCode(prefix)
      }
    }
  }

  const inputClass =
    'h-[var(--control-h)] w-full rounded-md border border-border-input bg-surface px-3 text-[14px] text-primary-text placeholder:text-disabled-text focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/20'

  return (
    <div className="min-h-screen bg-canvas text-primary-text flex flex-col">
      {/* Top Minimal Header */}
      <header className="border-b border-border-subtle bg-chrome px-4 py-3 lg:px-8">
        <div className="mx-auto flex max-w-6xl items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-md bg-accent text-accent-foreground text-[13px] font-bold">
              LP
            </div>
            <div>
              <p className="text-[14px] font-semibold leading-tight text-primary-text">
                LedgerPrime
              </p>
              <p className="text-[11px] font-medium text-muted-text">
                Domestic India Accounting &amp; GST Compliance
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            {wakeState === 'waking' ? (
              <span
                role="status"
                className="inline-flex items-center gap-1.5 rounded-full border border-[var(--status-warning-border)] bg-warning-bg px-2.5 py-1 text-[11px] font-medium text-warning"
              >
                <span className="h-1.5 w-1.5 rounded-full bg-warning animate-pulse" />
                Waking API (~15–30s)…
              </span>
            ) : wakeState === 'ready' ? (
              <span className="hidden sm:inline-flex items-center gap-1.5 rounded-full border border-[var(--status-success-border)] bg-success-bg px-2.5 py-1 text-[11px] font-medium text-success">
                <span className="h-1.5 w-1.5 rounded-full bg-success" />
                API Ready
              </span>
            ) : null}

            <button
              type="button"
              onClick={onToggleTheme}
              aria-label={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
              className="flex h-[var(--control-h)] w-[var(--control-h)] items-center justify-center rounded-md border border-border-input bg-surface text-primary-text hover:bg-muted transition-colors cursor-pointer"
            >
              {theme === 'dark' ? (
                <Sun className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
              ) : (
                <Moon className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
              )}
            </button>
          </div>
        </div>
      </header>

      {/* Main Split Workspace */}
      <main className="mx-auto flex w-full max-w-6xl flex-1 items-center px-4 py-6 lg:px-8 lg:py-10">
        <div className="grid w-full grid-cols-1 gap-6 lg:grid-cols-12 lg:items-center lg:gap-10">
          {/* Right Auth Column renders FIRST on mobile for rapid Demo/Login */}
          <div className="order-1 lg:order-2 lg:col-span-6 space-y-4">
            {serverDemoEnabled ? (
              <Card className="border-accent/30 bg-surface p-5 shadow-sm">
                <div className="flex flex-col gap-3">
                  <div className="flex items-start justify-between gap-3">
                    <div>
                      <span className="inline-flex items-center gap-1 rounded-sm border border-border-subtle bg-row-selected px-2 py-0.5 text-[11px] font-semibold uppercase tracking-wide text-accent">
                        <Sparkles className="h-3 w-3" strokeWidth={2} />
                        Portfolio Live Sandbox
                      </span>
                      <h2 className="mt-2 text-[17px] font-semibold text-primary-text">
                        Explore LedgerPrime with Synthetic GST Books
                      </h2>
                      <p className="mt-1 text-[13px] text-muted-text">
                        Pre-loaded with Bharat Hardware &amp; Exports and Deccan Precision:
                        F4–F9 vouchers, GSTR-2B/3B reconciliation, TDS 26Q, BRS, and CA Edit Logs.
                      </p>
                    </div>
                  </div>
                  <Button
                    type="button"
                    variant="primary"
                    size="md"
                    disabled={demoLoading || submitting}
                    onClick={handleDemoClick}
                    className="h-11 w-full justify-center text-[14px] font-semibold"
                  >
                    <span>
                      {demoLoading
                        ? 'Signing into Interactive Demo…'
                        : 'Launch Interactive Demo (No Sign-Up)'}
                    </span>
                    <ArrowRight className="h-4 w-4" strokeWidth={2} aria-hidden="true" />
                  </Button>
                </div>
              </Card>
            ) : null}

            <Card className="p-5 sm:p-6">
              {/* Tabs */}
              <div
                role="tablist"
                aria-label="Authentication mode"
                className="mb-5 grid grid-cols-2 rounded-md border border-border-input bg-canvas p-1"
              >
                <button
                  type="button"
                  role="tab"
                  aria-selected={activeTab === 'login'}
                  onClick={() => {
                    setActiveTab('login')
                    setErrorMessage(null)
                  }}
                  className={cn(
                    'h-9 rounded-sm text-[13px] font-medium transition-colors cursor-pointer',
                    activeTab === 'login'
                      ? 'bg-surface text-primary-text shadow-xs'
                      : 'text-muted-text hover:text-primary-text',
                  )}
                >
                  Sign In
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={activeTab === 'register'}
                  onClick={() => {
                    setActiveTab('register')
                    setErrorMessage(null)
                  }}
                  className={cn(
                    'h-9 rounded-sm text-[13px] font-medium transition-colors cursor-pointer',
                    activeTab === 'register'
                      ? 'bg-surface text-primary-text shadow-xs'
                      : 'text-muted-text hover:text-primary-text',
                  )}
                >
                  Tester Sign Up (Invite)
                </button>
              </div>

              {sessionNotice ? (
                <div
                  role="status"
                  className="mb-4 rounded-md border border-[var(--status-warning-border)] bg-warning-bg px-3 py-2.5 text-[13px] text-warning"
                >
                  {sessionNotice}
                </div>
              ) : null}

              {errorMessage ? (
                <div
                  role="alert"
                  className="mb-4 rounded-md border border-[var(--status-danger-border)] bg-danger-bg px-3 py-2.5 text-[13px] text-danger"
                >
                  {errorMessage}
                </div>
              ) : null}

              {activeTab === 'login' ? (
                <form onSubmit={handleLoginSubmit} className="space-y-4">
                  <div>
                    <label
                      htmlFor="login-email"
                      className="mb-1.5 block text-[12px] font-medium text-muted-text"
                    >
                      Work Email
                    </label>
                    <input
                      id="login-email"
                      type="email"
                      required
                      autoComplete="email"
                      placeholder="ca@company.in"
                      value={loginEmail}
                      onChange={(e) => setLoginEmail(e.target.value)}
                      className={inputClass}
                    />
                  </div>

                  <div>
                    <label
                      htmlFor="login-password"
                      className="mb-1.5 block text-[12px] font-medium text-muted-text"
                    >
                      Password
                    </label>
                    <div className="relative">
                      <input
                        id="login-password"
                        type={showLoginPassword ? 'text' : 'password'}
                        required
                        autoComplete="current-password"
                        placeholder="Enter password"
                        value={loginPassword}
                        onChange={(e) => setLoginPassword(e.target.value)}
                        className={cn(inputClass, 'pr-10')}
                      />
                      <button
                        type="button"
                        onClick={() => setShowLoginPassword((prev) => !prev)}
                        aria-label={showLoginPassword ? 'Hide password' : 'Show password'}
                        className="absolute inset-y-0 right-0 flex w-10 items-center justify-center text-muted-text hover:text-primary-text cursor-pointer"
                      >
                        {showLoginPassword ? (
                          <EyeOff className="h-4 w-4" strokeWidth={1.75} />
                        ) : (
                          <Eye className="h-4 w-4" strokeWidth={1.75} />
                        )}
                      </button>
                    </div>
                  </div>

                  <Button
                    type="submit"
                    variant="secondary"
                    disabled={submitting || demoLoading}
                    className="h-10 w-full justify-center font-semibold"
                  >
                    <Lock className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
                    <span>{submitting ? 'Authenticating…' : 'Sign In to Workspace'}</span>
                  </Button>
                </form>
              ) : (
                <form onSubmit={handleRegisterSubmit} className="space-y-3.5">
                  <div className="rounded-md border border-border-subtle bg-canvas px-3 py-2 text-[12px] text-muted-text">
                    Private beta workspaces bootstrap a fresh Indian FY 2026-27 ledger and
                    require a valid Tester Invite Code.
                  </div>

                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <div>
                      <label
                        htmlFor="reg-fullname"
                        className="mb-1 block text-[12px] font-medium text-muted-text"
                      >
                        Full Name
                      </label>
                      <input
                        id="reg-fullname"
                        type="text"
                        required
                        autoComplete="name"
                        placeholder="Aarav Mehta, CA"
                        value={fullName}
                        onChange={(e) => setFullName(e.target.value)}
                        className={inputClass}
                      />
                    </div>
                    <div>
                      <label
                        htmlFor="reg-email"
                        className="mb-1 block text-[12px] font-medium text-muted-text"
                      >
                        Work Email
                      </label>
                      <input
                        id="reg-email"
                        type="email"
                        required
                        autoComplete="email"
                        placeholder="aarav@firm.in"
                        value={regEmail}
                        onChange={(e) => setRegEmail(e.target.value)}
                        className={inputClass}
                      />
                    </div>
                  </div>

                  <div>
                    <label
                      htmlFor="reg-password"
                      className="mb-1 block text-[12px] font-medium text-muted-text"
                    >
                      Password (minimum 8 characters)
                    </label>
                    <div className="relative">
                      <input
                        id="reg-password"
                        type={showRegPassword ? 'text' : 'password'}
                        required
                        minLength={8}
                        autoComplete="new-password"
                        placeholder="Create strong password"
                        value={regPassword}
                        onChange={(e) => setRegPassword(e.target.value)}
                        className={cn(inputClass, 'pr-10')}
                      />
                      <button
                        type="button"
                        onClick={() => setShowRegPassword((prev) => !prev)}
                        aria-label={showRegPassword ? 'Hide password' : 'Show password'}
                        className="absolute inset-y-0 right-0 flex w-10 items-center justify-center text-muted-text hover:text-primary-text cursor-pointer"
                      >
                        {showRegPassword ? (
                          <EyeOff className="h-4 w-4" strokeWidth={1.75} />
                        ) : (
                          <Eye className="h-4 w-4" strokeWidth={1.75} />
                        )}
                      </button>
                    </div>
                  </div>

                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <div>
                      <label
                        htmlFor="reg-company"
                        className="mb-1 block text-[12px] font-medium text-muted-text"
                      >
                        Company Name
                      </label>
                      <input
                        id="reg-company"
                        type="text"
                        required
                        placeholder="Mehta Precision LLP"
                        value={companyName}
                        onChange={(e) => setCompanyName(e.target.value)}
                        className={inputClass}
                      />
                    </div>
                    <div>
                      <label
                        htmlFor="reg-state"
                        className="mb-1 block text-[12px] font-medium text-muted-text"
                      >
                        GST Registration State
                      </label>
                      <select
                        id="reg-state"
                        value={stateCode}
                        onChange={(e) => setStateCode(e.target.value)}
                        className={inputClass}
                      >
                        {INDIAN_GST_STATES.map((st) => (
                          <option key={st.code} value={st.code}>
                            {st.code} — {st.name}
                          </option>
                        ))}
                      </select>
                    </div>
                  </div>

                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <div>
                      <label
                        htmlFor="reg-gstin"
                        className="mb-1 block text-[12px] font-medium text-muted-text"
                      >
                        GSTIN (Optional)
                      </label>
                      <input
                        id="reg-gstin"
                        type="text"
                        maxLength={15}
                        placeholder="27AABCU9603R1ZM"
                        value={gstin}
                        onChange={(e) => handleGstinChange(e.target.value)}
                        className={cn(inputClass, 'code-mono uppercase')}
                      />
                    </div>
                    <div>
                      <label
                        htmlFor="reg-invite"
                        className="mb-1 block text-[12px] font-medium text-muted-text"
                      >
                        Tester Invite Code
                      </label>
                      <input
                        id="reg-invite"
                        type="text"
                        required
                        placeholder="Enter invite code"
                        value={inviteCode}
                        onChange={(e) => setInviteCode(e.target.value)}
                        className={cn(inputClass, 'code-mono')}
                      />
                    </div>
                  </div>

                  <Button
                    type="submit"
                    variant="secondary"
                    disabled={submitting || demoLoading}
                    className="h-10 w-full justify-center font-semibold"
                  >
                    <KeyRound className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
                    <span>{submitting ? 'Provisioning Books…' : 'Create Private Workspace'}</span>
                  </Button>
                </form>
              )}
            </Card>
          </div>

          {/* Left Editorial Trust Column */}
          <div className="order-2 lg:order-1 lg:col-span-6 space-y-5">
            <div>
              <span className="inline-flex items-center gap-1.5 rounded-md border border-border-subtle bg-surface px-2.5 py-1 text-[12px] font-medium text-muted-text">
                <Building2 className="h-3.5 w-3.5 text-accent" strokeWidth={1.75} />
                FY 2026-27 · INR Lakhing · PostgreSQL RLS Ready
              </span>
              <h1 className="mt-3 text-[26px] font-semibold tracking-tight text-primary-text sm:text-[32px] leading-tight">
                Keyboard-First Double-Entry Accounting for Indian CAs &amp; SMEs.
              </h1>
              <p className="mt-2.5 text-[14px] leading-relaxed text-muted-text">
                Built around Tally Prime voucher speed (<span className="code-mono">F4–F9</span>),
                strict Decimal money integrity, MCA Rule 11(g) Edit Logs, and end-to-end
                GSTR-1/2B/3B/9 &amp; Form 26Q compliance.
              </p>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="rounded-lg border border-border-subtle bg-surface p-3.5">
                <div className="flex items-center gap-2 text-[13px] font-semibold text-primary-text">
                  <CheckCircle2 className="h-4 w-4 text-success shrink-0" strokeWidth={1.75} />
                  <span>Exact Decimal Ledger</span>
                </div>
                <p className="mt-1 text-[12px] text-muted-text">
                  NUMERIC(18,4) double-entry atomicity with server-enforced Debit = Credit locks.
                </p>
              </div>

              <div className="rounded-lg border border-border-subtle bg-surface p-3.5">
                <div className="flex items-center gap-2 text-[13px] font-semibold text-primary-text">
                  <ShieldCheck className="h-4 w-4 text-accent shrink-0" strokeWidth={1.75} />
                  <span>MCA Immutable Audit Trail</span>
                </div>
                <p className="mt-1 text-[12px] text-muted-text">
                  Every voucher post, edit, and cancellation diffs cleanly in append-only logs.
                </p>
              </div>

              <div className="rounded-lg border border-border-subtle bg-surface p-3.5">
                <div className="flex items-center gap-2 text-[13px] font-semibold text-primary-text">
                  <FileSpreadsheet className="h-4 w-4 text-accent shrink-0" strokeWidth={1.75} />
                  <span>GST, TDS &amp; CA Workbooks</span>
                </div>
                <p className="mt-1 text-[12px] text-muted-text">
                  IMS GSTR-2B matching, GSTR-9 annual summary, and Tally-style Excel exports.
                </p>
              </div>

              <div className="rounded-lg border border-border-subtle bg-surface p-3.5">
                <div className="flex items-center gap-2 text-[13px] font-semibold text-primary-text">
                  <Lock className="h-4 w-4 text-success shrink-0" strokeWidth={1.75} />
                  <span>Multi-Company Tenant ACLs</span>
                </div>
                <p className="mt-1 text-[12px] text-muted-text">
                  Argon2id + JWT auth backed by per-company authorization and PostgreSQL RLS.
                </p>
              </div>
            </div>

            <p className="text-[12px] text-disabled-text">
              Note: All pre-loaded demo GSTINs, bank statements, and vouchers in the Portfolio
              Sandbox are 100% synthetic dummy test records.
            </p>
          </div>
        </div>
      </main>
    </div>
  )
}
