import { type FormEvent, useEffect, useId, useRef, useState } from 'react'
import { AnimatePresence, motion, useAnimate, useReducedMotion } from 'motion/react'
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Eye,
  EyeOff,
  KeyRound,
  Loader2,
  Lock,
  Moon,
  ShieldCheck,
  Sparkles,
  Sun,
} from 'lucide-react'
import { Button } from '../../components/ui/Button'
import { authApi, AuthRequestError, type AuthTokenResponse } from '../../lib/auth'
import { cn } from '../../lib/cn'
import { useAuth } from '../../hooks/useAuth'
import type { ThemeMode } from '../../hooks/useTheme'
import { AuthInteractivePreview } from './AuthInteractivePreview'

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

interface BootSequenceState {
  tokenResponse: AuthTokenResponse
  actorLabel: string
}

interface PasswordStrength {
  score: 0 | 1 | 2 | 3 | 4
  label: string
  barColorVar: string
  textClass: string
}

function evaluatePasswordStrength(password: string): PasswordStrength {
  if (!password) {
    return {
      score: 0,
      label: 'Min 8 characters',
      barColorVar: 'var(--border-subtle)',
      textClass: 'text-muted-text',
    }
  }
  const hasMinLen = password.length >= 8
  const hasMixedCase = /[a-z]/.test(password) && /[A-Z]/.test(password)
  const hasDigit = /\d/.test(password)
  const hasSymbolOrLong = /[^A-Za-z0-9]/.test(password) || password.length >= 12
  const passed = [hasMinLen, hasMixedCase, hasDigit, hasSymbolOrLong].filter(Boolean).length

  if (!hasMinLen || passed <= 1) {
    return {
      score: 1,
      label: 'Weak',
      barColorVar: 'var(--status-danger)',
      textClass: 'text-danger',
    }
  }
  if (passed === 2) {
    return {
      score: 2,
      label: 'Fair',
      barColorVar: 'var(--status-warning)',
      textClass: 'text-warning',
    }
  }
  if (passed === 3) {
    return {
      score: 3,
      label: 'Good',
      barColorVar: 'var(--status-success)',
      textClass: 'text-success',
    }
  }
  return {
    score: 4,
    label: 'Strong',
    barColorVar: 'var(--status-success)',
    textClass: 'text-success',
  }
}

const BOOT_STEPS: ReadonlyArray<{ id: string; label: string }> = [
  { id: 'jwt', label: 'JWT & Tenant ACL Verified' },
  { id: 'ledger', label: 'FY 2026–27 Ledger Balanced' },
  { id: 'workspace', label: 'Opening Workspace...' },
]

const STAGE_PROOF_ITEMS: ReadonlyArray<string> = [
  'NUMERIC(18,4) Zero-Float',
  '47 GST Portal UQCs',
  'MCA Rule 11(g) SHA-256',
  'GSTR-1/2B/3B/9 & 26Q',
]

const CRISP_SPRING = {
  type: 'spring' as const,
  stiffness: 420,
  damping: 32,
}

const EASE_OUT = [0.16, 1, 0.3, 1] as const

interface AuthPageProps {
  theme: ThemeMode
  onToggleTheme: () => void
}

export function AuthPage({ theme, onToggleTheme }: AuthPageProps) {
  const {
    login,
    register,
    launchDemo,
    commitAuthSession,
    sessionNotice,
    clearSessionNotice,
  } = useAuth()
  const shouldReduceMotion = useReducedMotion()
  const instanceId = useId()
  const authTabLayoutId = `${instanceId}-auth-tab-indicator`

  const [activeTab, setActiveTab] = useState<AuthTab>('login')
  const [wakeState, setWakeState] = useState<BackendWakeState>('checking')
  const [serverDemoEnabled, setServerDemoEnabled] = useState<boolean>(true)
  const [demoHovered, setDemoHovered] = useState<boolean>(false)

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
  const [bootState, setBootState] = useState<BootSequenceState | null>(null)
  const [bootStepIndex, setBootStepIndex] = useState<number>(0)

  const [vaultScope, animateVault] = useAnimate<HTMLDivElement>()
  const stageRef = useRef<HTMLElement>(null)
  const spotlightRef = useRef<HTMLDivElement>(null)
  const rafIdRef = useRef<number | null>(null)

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

  useEffect(() => {
    return () => {
      if (rafIdRef.current !== null) {
        window.cancelAnimationFrame(rafIdRef.current)
      }
    }
  }, [])

  useEffect(() => {
    if (!bootState) return

    const stepTwoTimer = window.setTimeout(() => setBootStepIndex(1), 180)
    const stepThreeTimer = window.setTimeout(() => setBootStepIndex(2), 360)
    const finishTimer = window.setTimeout(() => {
      commitAuthSession(bootState.tokenResponse)
    }, 580)

    return () => {
      window.clearTimeout(stepTwoTimer)
      window.clearTimeout(stepThreeTimer)
      window.clearTimeout(finishTimer)
    }
  }, [bootState, commitAuthSession])

  const handleStagePointerMove = (event: React.PointerEvent<HTMLElement>) => {
    if (shouldReduceMotion || event.pointerType !== 'mouse') return
    const clientX = event.clientX
    const clientY = event.clientY
    if (rafIdRef.current !== null) {
      window.cancelAnimationFrame(rafIdRef.current)
    }
    rafIdRef.current = window.requestAnimationFrame(() => {
      rafIdRef.current = null
      const stageEl = stageRef.current
      const spotEl = spotlightRef.current
      if (!stageEl || !spotEl) return
      const rect = stageEl.getBoundingClientRect()
      spotEl.style.setProperty('--mx', `${clientX - rect.left}px`)
      spotEl.style.setProperty('--my', `${clientY - rect.top}px`)
    })
  }

  const triggerErrorShake = () => {
    if (shouldReduceMotion || !vaultScope.current) return
    void animateVault(
      vaultScope.current,
      { x: [0, -6, 6, -4, 4, 0] },
      { duration: 0.35, ease: EASE_OUT },
    )
  }

  const startWorkspaceBoot = (res: AuthTokenResponse, actorLabel: string) => {
    if (shouldReduceMotion) {
      commitAuthSession(res)
      return
    }
    setBootStepIndex(0)
    setBootState({ tokenResponse: res, actorLabel })
  }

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
      const res = await launchDemo({ deferCommit: true })
      startWorkspaceBoot(res, 'Portfolio Sandbox · Bharat Hardware & Deccan Precision')
    } catch (err) {
      setErrorMessage(formatAuthError(err))
      triggerErrorShake()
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
      const res = await login(
        {
          email: loginEmail.trim(),
          password: loginPassword,
        },
        { deferCommit: true },
      )
      startWorkspaceBoot(res, res.user.full_name || res.user.email)
    } catch (err) {
      setErrorMessage(formatAuthError(err))
      triggerErrorShake()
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
      const res = await register(
        {
          email: regEmail.trim(),
          password: regPassword,
          full_name: fullName.trim(),
          company_name: companyName.trim(),
          gstin: cleanedGstin ? cleanedGstin : null,
          state_code: stateCode,
          state_name: selectedStateObj.name,
          invite_code: inviteCode.trim() || null,
        },
        { deferCommit: true },
      )
      startWorkspaceBoot(res, `${companyName.trim()} · FY 2026–27`)
    } catch (err) {
      setErrorMessage(formatAuthError(err))
      triggerErrorShake()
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

  const passwordStrength = evaluatePasswordStrength(regPassword)

  const inputClass =
    'h-[var(--control-h)] w-full rounded-md border border-border-input bg-surface px-3 text-[14px] text-primary-text placeholder:text-disabled-text focus:border-accent focus:outline-none focus:ring-2 focus:ring-ring-focus/20 transition-colors duration-[var(--dur-fast)]'

  const renderApiStatusPill = (compact = false) => (
    <AnimatePresence mode="wait" initial={false}>
      {wakeState === 'waking' ? (
        <motion.span
          key="status-waking"
          role="status"
          initial={{ opacity: 0, y: -2 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: 2 }}
          transition={{ duration: 0.16, ease: EASE_OUT }}
          className={cn(
            'inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-medium',
            compact
              ? 'border-[var(--status-warning-border)] bg-warning-bg text-warning'
              : 'border-[var(--status-warning-border)] bg-warning-bg text-warning',
          )}
        >
          <span className="h-1.5 w-1.5 rounded-full bg-warning animate-pulse shrink-0" />
          <span className="whitespace-nowrap">
            {compact ? 'Waking API…' : 'Waking up cloud API...'}
          </span>
        </motion.span>
      ) : wakeState === 'ready' ? (
        <motion.span
          key="status-ready"
          initial={{ opacity: 0, y: -2 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: 2 }}
          transition={{ duration: 0.16, ease: EASE_OUT }}
          className="inline-flex items-center gap-1.5 rounded-full border border-[var(--status-success-border)] bg-success-bg px-2.5 py-1 text-[11px] font-medium text-success"
        >
          <span className="h-1.5 w-1.5 rounded-full bg-success shrink-0" />
          <span className="whitespace-nowrap">API Online</span>
        </motion.span>
      ) : null}
    </AnimatePresence>
  )

  const renderThemeToggle = (onDarkBanner = false) => (
    <button
      type="button"
      onClick={onToggleTheme}
      aria-label={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
      className={cn(
        'flex h-[var(--control-h)] w-[var(--control-h)] shrink-0 items-center justify-center rounded-md border transition-colors duration-[var(--dur-fast)] ease-[var(--ease-out)] cursor-pointer',
        onDarkBanner
          ? 'border-[var(--auth-stage-border)] bg-[var(--auth-stage-surface)] text-[var(--auth-stage-text)] hover:bg-[var(--auth-stage-border)]'
          : 'border-border-input bg-surface text-primary-text hover:bg-muted',
      )}
    >
      <AnimatePresence mode="wait" initial={false}>
        {theme === 'dark' ? (
          <motion.span
            key="theme-sun"
            initial={{ rotate: -45, opacity: 0, scale: 0.85 }}
            animate={{ rotate: 0, opacity: 1, scale: 1 }}
            exit={{ rotate: 45, opacity: 0, scale: 0.85 }}
            transition={{ duration: 0.16, ease: EASE_OUT }}
            className="inline-flex items-center justify-center"
          >
            <Sun className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
          </motion.span>
        ) : (
          <motion.span
            key="theme-moon"
            initial={{ rotate: 45, opacity: 0, scale: 0.85 }}
            animate={{ rotate: 0, opacity: 1, scale: 1 }}
            exit={{ rotate: -45, opacity: 0, scale: 0.85 }}
            transition={{ duration: 0.16, ease: EASE_OUT }}
            className="inline-flex items-center justify-center"
          >
            <Moon className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
          </motion.span>
        )}
      </AnimatePresence>
    </button>
  )

  return (
    <div className="min-h-screen w-full grid grid-cols-1 lg:grid-cols-[minmax(0,1.35fr)_minmax(440px,1fr)] bg-canvas text-primary-text overflow-x-clip">
      {/* Left Panel: Deep Ink-Navy Showcase Stage */}
      <section
        ref={stageRef}
        onPointerMove={handleStagePointerMove}
        aria-label="LedgerPrime interactive architecture showcase"
        className="order-2 lg:order-1 relative overflow-hidden bg-[var(--auth-stage-bg)] text-[var(--auth-stage-text)] flex flex-col justify-between p-6 sm:p-8 xl:p-12"
      >
        {/* 32px x 32px Architectural Hairline Grid + Cursor Spotlight */}
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 z-0 overflow-hidden"
        >
          <div className="auth-ledger-grid absolute inset-0" />
          <div ref={spotlightRef} className="auth-radial-spotlight absolute inset-0" />
        </div>

        {/* Top Brand Lockup (Desktop Showcase) */}
        <div className="relative z-10 hidden lg:flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-3 min-w-0">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-md bg-accent text-accent-foreground text-[13px] font-bold shadow-[var(--shadow-sm)]">
              LP
            </div>
            <div className="min-w-0">
              <p className="text-[15px] font-semibold leading-tight text-[var(--auth-stage-text)] truncate">
                LedgerPrime
              </p>
              <p className="text-[12px] font-medium text-[var(--auth-stage-muted)] truncate">
                Domestic India Edition
              </p>
            </div>
          </div>

          <span className="inline-flex items-center gap-2 rounded-full border border-[var(--auth-stage-border)] bg-[var(--auth-stage-surface)] px-3 py-1 text-[11px] font-medium text-[var(--auth-stage-text)]">
            <span className="h-1.5 w-1.5 rounded-full bg-accent shrink-0" aria-hidden="true" />
            <span>FY 2026–27 · INR (₹) Lakh/Crore · PostgreSQL RLS</span>
          </span>
        </div>

        {/* Middle: Hero Typography + Framed Interactive Product Stage */}
        <div className="relative z-10 my-auto py-2 lg:py-8 space-y-6">
          <div className="space-y-3">
            <h1 className="text-[26px] sm:text-[32px] xl:text-[38px] font-bold tracking-[-0.03em] leading-[1.12] text-[var(--auth-stage-text)]">
              Keyboard-First Double-Entry Accounting for Indian CAs &amp; SMEs.
            </h1>
            <p className="max-w-[56ch] text-[14px] sm:text-[15px] leading-relaxed text-[var(--auth-stage-muted)]">
              Tally Prime voucher velocity (<span className="code-mono text-[var(--auth-stage-text)]">F4–F9</span>),
              strict <span className="code-mono text-[var(--auth-stage-text)]">Decimal</span> money integrity,
              and automated GSTR-1/2B/3B/9 &amp; Form 26Q compliance.
            </p>
          </div>

          <AuthInteractivePreview />
        </div>

        {/* Bottom Anchored Proof Bar */}
        <footer className="relative z-10 mt-6 pt-5 border-t border-[var(--auth-stage-border)]">
          <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-[11px] text-[var(--auth-stage-muted)]">
            {STAGE_PROOF_ITEMS.map((item, idx) => (
              <span
                key={item}
                className="code-mono inline-flex items-center gap-2 font-medium"
              >
                {idx > 0 ? (
                  <span className="hidden sm:inline text-[var(--auth-stage-border)]" aria-hidden="true">
                    ·
                  </span>
                ) : null}
                <span>{item}</span>
              </span>
            ))}
          </div>
        </footer>
      </section>

      {/* Right Panel: Clean Full-Height Auth Rail */}
      <section
        aria-label="Authentication workspace access"
        className="order-1 lg:order-2 bg-surface lg:border-l border-border-subtle flex flex-col justify-between p-5 sm:p-10 xl:p-14"
      >
        {/* Mobile (< lg) Sleek Compact Navy Brand Banner */}
        <div className="-mx-5 -mt-5 mb-6 sm:-mx-10 sm:-mt-10 sm:mb-8 bg-[var(--auth-stage-bg)] text-[var(--auth-stage-text)] border-b border-[var(--auth-stage-border)] px-5 py-3.5 sm:px-10 flex items-center justify-between gap-3 lg:hidden">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-accent text-accent-foreground text-[12px] font-bold">
              LP
            </div>
            <div className="min-w-0">
              <p className="text-[14px] font-semibold leading-tight text-[var(--auth-stage-text)] truncate">
                LedgerPrime
              </p>
              <p className="text-[11px] font-medium text-[var(--auth-stage-muted)] truncate">
                FY 2026–27 · INR (₹)
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            {renderApiStatusPill(true)}
            {renderThemeToggle(true)}
          </div>
        </div>

        {/* Desktop (lg+) Top Utility Row */}
        <div className="hidden lg:flex items-center justify-end gap-2.5">
          {renderApiStatusPill(false)}
          {renderThemeToggle(false)}
        </div>

        {/* Center Auth Container (Directly on Clean Rail — No Redundant Card Frame) */}
        <div className="mx-auto my-auto w-full max-w-[400px] py-2">
          <motion.div ref={vaultScope}>
            <AnimatePresence mode="wait" initial={false}>
              {bootState ? (
                <motion.div
                  key="boot-sequence"
                  initial={{ opacity: 0, y: 6 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -4 }}
                  transition={{ duration: 0.18, ease: EASE_OUT }}
                  className="py-4 space-y-5"
                  role="status"
                  aria-live="polite"
                >
                  <div className="flex items-center gap-3">
                    <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-md bg-row-selected text-accent border border-border-subtle">
                      <ShieldCheck className="h-5 w-5" strokeWidth={1.75} aria-hidden="true" />
                    </div>
                    <div className="min-w-0">
                      <p className="text-[15px] font-semibold text-primary-text">
                        Workspace Boot Sequence
                      </p>
                      <p className="truncate text-[12px] text-muted-text">
                        {bootState.actorLabel}
                      </p>
                    </div>
                  </div>

                  <div className="space-y-2.5 rounded-md border border-border-subtle bg-canvas/70 p-3.5">
                    {BOOT_STEPS.map((step, index) => {
                      const completed = bootStepIndex > index || index === 0
                      const active = bootStepIndex === index
                      return (
                        <motion.div
                          key={step.id}
                          initial={{ opacity: 0, y: 4 }}
                          animate={{ opacity: 1, y: 0 }}
                          transition={{
                            duration: 0.16,
                            delay: index * 0.08,
                            ease: EASE_OUT,
                          }}
                          className="flex items-center justify-between gap-3 text-[13px]"
                        >
                          <div className="flex items-center gap-2.5 min-w-0">
                            {completed ? (
                              <motion.span
                                initial={{ scale: 0.85, opacity: 0 }}
                                animate={{ scale: 1, opacity: 1 }}
                                transition={{ duration: 0.16, ease: EASE_OUT }}
                                className="inline-flex shrink-0 text-success"
                              >
                                <CheckCircle2 className="h-4 w-4" strokeWidth={2} aria-hidden="true" />
                              </motion.span>
                            ) : active ? (
                              <Loader2
                                className="h-4 w-4 shrink-0 text-accent animate-spin"
                                strokeWidth={2}
                                aria-hidden="true"
                              />
                            ) : (
                              <span
                                className="h-4 w-4 shrink-0 rounded-full border border-border-strong"
                                aria-hidden="true"
                              />
                            )}
                            <span
                              className={cn(
                                'truncate font-medium',
                                completed || active ? 'text-primary-text' : 'text-muted-text',
                              )}
                            >
                              {step.label}
                            </span>
                          </div>
                          <span className="code-mono text-[11px] text-disabled-text shrink-0">
                            {completed ? 'OK' : active ? 'RUN' : 'WAIT'}
                          </span>
                        </motion.div>
                      )
                    })}
                  </div>

                  <div className="h-1.5 w-full overflow-hidden rounded-full bg-muted">
                    <motion.div
                      initial={{ scaleX: 0.08 }}
                      animate={{ scaleX: 1 }}
                      transition={{ duration: 0.55, ease: EASE_OUT }}
                      style={{ transformOrigin: 'left' }}
                      className="h-full w-full bg-accent"
                    />
                  </div>
                </motion.div>
              ) : (
                <motion.div
                  key="auth-rail-forms"
                  initial={{ opacity: 0 }}
                  animate={{ opacity: 1 }}
                  exit={{ opacity: 0 }}
                  transition={{ duration: 0.15, ease: EASE_OUT }}
                >
                  {/* Portfolio Demo Section */}
                  {serverDemoEnabled ? (
                    <div>
                      <span className="inline-flex items-center gap-1 rounded-sm border border-border-subtle bg-row-selected px-2 py-0.5 text-[11px] font-semibold uppercase tracking-wide text-accent">
                        <Sparkles className="h-3 w-3 shrink-0" strokeWidth={2} aria-hidden="true" />
                        <span>Portfolio Live Sandbox</span>
                      </span>
                      <h2 className="mt-2.5 text-[20px] font-semibold tracking-[-0.015em] text-primary-text leading-snug">
                        Explore Synthetic GST Books
                      </h2>
                      <p className="mt-1 text-[13px] text-muted-text">
                        Bharat Hardware &amp; Deccan Precision · Synthetic FY 2026–27
                      </p>

                      <motion.div
                        className="mt-4 w-full"
                        whileTap={
                          !demoLoading && !submitting ? { scale: 0.985 } : undefined
                        }
                        transition={{ type: 'spring', stiffness: 500, damping: 32 }}
                        onHoverStart={() => setDemoHovered(true)}
                        onHoverEnd={() => setDemoHovered(false)}
                      >
                        <Button
                          type="button"
                          variant="primary"
                          size="md"
                          loading={demoLoading}
                          disabled={demoLoading || submitting}
                          onClick={handleDemoClick}
                          className="h-11 w-full inline-flex items-center justify-center gap-2 text-[14px] font-semibold"
                        >
                          <span>
                            {demoLoading
                              ? 'Signing into Interactive Demo…'
                              : 'Launch Interactive Demo (No Sign-Up)'}
                          </span>
                          {!demoLoading ? (
                            <motion.span
                              className="inline-flex shrink-0 items-center"
                              animate={{ x: demoHovered ? 3 : 0 }}
                              transition={{ duration: 0.16, ease: EASE_OUT }}
                              aria-hidden="true"
                            >
                              <ArrowRight className="h-4 w-4" strokeWidth={2} />
                            </motion.span>
                          ) : null}
                        </Button>
                      </motion.div>

                      <div className="my-6 flex items-center gap-3" aria-hidden="true">
                        <div className="h-px flex-1 bg-border-subtle" />
                        <span className="text-[11px] font-semibold uppercase tracking-wider text-muted-text whitespace-nowrap">
                          OR SIGN IN WITH ACCOUNT
                        </span>
                        <div className="h-px flex-1 bg-border-subtle" />
                      </div>
                    </div>
                  ) : null}

                  {/* Segmented Control: Sign In <-> Tester Sign Up */}
                  <div
                    role="tablist"
                    aria-label="Authentication mode"
                    className="mb-4 grid grid-cols-2 gap-1 rounded-md border border-border-subtle bg-muted p-1"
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
                        'relative h-[var(--control-h)] rounded-sm text-[13px] font-medium transition-colors duration-[var(--dur-fast)] cursor-pointer inline-flex items-center justify-center select-none',
                        activeTab === 'login'
                          ? 'text-primary-text'
                          : 'text-muted-text hover:text-primary-text',
                      )}
                    >
                      {activeTab === 'login' ? (
                        <motion.div
                          layoutId={authTabLayoutId}
                          transition={CRISP_SPRING}
                          className="absolute inset-0 rounded-sm border border-border-subtle bg-surface shadow-[var(--shadow-sm)]"
                        />
                      ) : null}
                      <span className="relative z-10">Sign In</span>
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
                        'relative h-[var(--control-h)] rounded-sm text-[13px] font-medium transition-colors duration-[var(--dur-fast)] cursor-pointer inline-flex items-center justify-center select-none',
                        activeTab === 'register'
                          ? 'text-primary-text'
                          : 'text-muted-text hover:text-primary-text',
                      )}
                    >
                      {activeTab === 'register' ? (
                        <motion.div
                          layoutId={authTabLayoutId}
                          transition={CRISP_SPRING}
                          className="absolute inset-0 rounded-sm border border-border-subtle bg-surface shadow-[var(--shadow-sm)]"
                        />
                      ) : null}
                      <span className="relative z-10">Tester Sign Up (Invite)</span>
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

                  <AnimatePresence initial={false}>
                    {errorMessage ? (
                      <motion.div
                        key="auth-error-callout"
                        role="alert"
                        initial={{ opacity: 0, y: -4, scale: 0.98 }}
                        animate={{ opacity: 1, y: 0, scale: 1 }}
                        exit={{ opacity: 0, y: -4, scale: 0.98 }}
                        transition={{ duration: 0.16, ease: EASE_OUT }}
                        className="mb-4 flex items-start gap-2 rounded-md border border-[var(--status-danger-border)] bg-danger-bg px-3 py-2.5 text-[13px] text-danger"
                      >
                        <AlertTriangle
                          className="mt-0.5 h-4 w-4 shrink-0"
                          strokeWidth={1.75}
                          aria-hidden="true"
                        />
                        <span>{errorMessage}</span>
                      </motion.div>
                    ) : null}
                  </AnimatePresence>

                  {/* Morphing Tab Panel Container */}
                  <motion.div
                    layout
                    transition={{ duration: 0.2, ease: EASE_OUT }}
                  >
                    <AnimatePresence mode="wait" initial={false}>
                      {activeTab === 'login' ? (
                        <motion.form
                          key="login"
                          onSubmit={handleLoginSubmit}
                          initial={{ opacity: 0, y: 6 }}
                          animate={{ opacity: 1, y: 0 }}
                          exit={{ opacity: 0, y: -4 }}
                          transition={{ duration: 0.16, ease: EASE_OUT }}
                          className="space-y-4"
                        >
                          <motion.div
                            initial={{ opacity: 0, y: 6 }}
                            animate={{ opacity: 1, y: 0 }}
                            transition={{ duration: 0.16, delay: 0.02, ease: EASE_OUT }}
                          >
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
                          </motion.div>

                          <motion.div
                            initial={{ opacity: 0, y: 6 }}
                            animate={{ opacity: 1, y: 0 }}
                            transition={{ duration: 0.16, delay: 0.05, ease: EASE_OUT }}
                          >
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
                                className={cn(inputClass, 'pr-11')}
                              />
                              <button
                                type="button"
                                onClick={() => setShowLoginPassword((prev) => !prev)}
                                aria-label={showLoginPassword ? 'Hide password' : 'Show password'}
                                className="absolute inset-y-0 right-0 flex w-11 items-center justify-center text-muted-text hover:text-primary-text cursor-pointer"
                              >
                                {showLoginPassword ? (
                                  <EyeOff className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
                                ) : (
                                  <Eye className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
                                )}
                              </button>
                            </div>
                          </motion.div>

                          <motion.div
                            initial={{ opacity: 0, y: 6 }}
                            animate={{ opacity: 1, y: 0 }}
                            transition={{ duration: 0.16, delay: 0.08, ease: EASE_OUT }}
                            whileTap={
                              !submitting && !demoLoading ? { scale: 0.985 } : undefined
                            }
                          >
                            <Button
                              type="submit"
                              variant="secondary"
                              loading={submitting}
                              disabled={submitting || demoLoading}
                              leftIcon={
                                <Lock className="h-4 w-4 shrink-0" strokeWidth={1.75} aria-hidden="true" />
                              }
                              className="h-[var(--control-h)] w-full inline-flex items-center justify-center gap-2 font-semibold"
                            >
                              <span>{submitting ? 'Authenticating…' : 'Sign In to Workspace'}</span>
                            </Button>
                          </motion.div>
                        </motion.form>
                      ) : (
                        <motion.form
                          key="register"
                          onSubmit={handleRegisterSubmit}
                          initial={{ opacity: 0, y: 6 }}
                          animate={{ opacity: 1, y: 0 }}
                          exit={{ opacity: 0, y: -4 }}
                          transition={{ duration: 0.16, ease: EASE_OUT }}
                          className="space-y-3.5"
                        >
                          <div className="rounded-md border border-border-subtle bg-canvas px-3 py-2 text-[12px] text-muted-text">
                            Private beta workspaces bootstrap a fresh Indian FY 2026–27 ledger and
                            require a valid Tester Invite Code.
                          </div>

                          <motion.div
                            initial={{ opacity: 0, y: 6 }}
                            animate={{ opacity: 1, y: 0 }}
                            transition={{ duration: 0.16, delay: 0.02, ease: EASE_OUT }}
                            className="grid grid-cols-1 gap-3 sm:grid-cols-2"
                          >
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
                          </motion.div>

                          <motion.div
                            initial={{ opacity: 0, y: 6 }}
                            animate={{ opacity: 1, y: 0 }}
                            transition={{ duration: 0.16, delay: 0.045, ease: EASE_OUT }}
                          >
                            <div className="mb-1 flex items-center justify-between gap-2">
                              <label
                                htmlFor="reg-password"
                                className="block text-[12px] font-medium text-muted-text"
                              >
                                Password
                              </label>
                              <span
                                className={cn(
                                  'text-[11px] font-medium',
                                  passwordStrength.textClass,
                                )}
                              >
                                {passwordStrength.label}
                              </span>
                            </div>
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
                                className={cn(inputClass, 'pr-11')}
                              />
                              <button
                                type="button"
                                onClick={() => setShowRegPassword((prev) => !prev)}
                                aria-label={showRegPassword ? 'Hide password' : 'Show password'}
                                className="absolute inset-y-0 right-0 flex w-11 items-center justify-center text-muted-text hover:text-primary-text cursor-pointer"
                              >
                                {showRegPassword ? (
                                  <EyeOff className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
                                ) : (
                                  <Eye className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
                                )}
                              </button>
                            </div>

                            {/* Live 4-bar Password Strength Meter */}
                            <div
                              className="mt-2 grid grid-cols-4 gap-1.5"
                              aria-hidden="true"
                            >
                              {[0, 1, 2, 3].map((barIdx) => {
                                const active = barIdx < passwordStrength.score
                                return (
                                  <div
                                    key={barIdx}
                                    className="h-1.5 w-full overflow-hidden rounded-full bg-muted"
                                  >
                                    <motion.div
                                      initial={false}
                                      animate={{
                                        scaleX: active ? 1 : 0,
                                        backgroundColor: active
                                          ? passwordStrength.barColorVar
                                          : 'var(--border-subtle)',
                                      }}
                                      transition={{ duration: 0.18, ease: EASE_OUT }}
                                      style={{ transformOrigin: 'left' }}
                                      className="h-full w-full rounded-full"
                                    />
                                  </div>
                                )
                              })}
                            </div>
                          </motion.div>

                          <motion.div
                            initial={{ opacity: 0, y: 6 }}
                            animate={{ opacity: 1, y: 0 }}
                            transition={{ duration: 0.16, delay: 0.07, ease: EASE_OUT }}
                            className="grid grid-cols-1 gap-3 sm:grid-cols-2"
                          >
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
                          </motion.div>

                          <motion.div
                            initial={{ opacity: 0, y: 6 }}
                            animate={{ opacity: 1, y: 0 }}
                            transition={{ duration: 0.16, delay: 0.095, ease: EASE_OUT }}
                            className="grid grid-cols-1 gap-3 sm:grid-cols-2"
                          >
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
                          </motion.div>

                          <motion.div
                            initial={{ opacity: 0, y: 6 }}
                            animate={{ opacity: 1, y: 0 }}
                            transition={{ duration: 0.16, delay: 0.12, ease: EASE_OUT }}
                            whileTap={
                              !submitting && !demoLoading ? { scale: 0.985 } : undefined
                            }
                          >
                            <Button
                              type="submit"
                              variant="secondary"
                              loading={submitting}
                              disabled={submitting || demoLoading}
                              leftIcon={
                                <KeyRound className="h-4 w-4 shrink-0" strokeWidth={1.75} aria-hidden="true" />
                              }
                              className="h-[var(--control-h)] w-full inline-flex items-center justify-center gap-2 font-semibold"
                            >
                              <span>
                                {submitting ? 'Provisioning Books…' : 'Create Private Workspace'}
                              </span>
                            </Button>
                          </motion.div>
                        </motion.form>
                      )}
                    </AnimatePresence>
                  </motion.div>
                </motion.div>
              )}
            </AnimatePresence>
          </motion.div>
        </div>

        {/* Bottom Footer */}
        <div className="mx-auto w-full max-w-[400px] pt-6 text-center lg:text-left">
          <p className="text-[12px] text-disabled-text">
            Portfolio sandbox runs on 100% synthetic FY 2026–27 records — zero sign-up required.
          </p>
        </div>
      </section>
    </div>
  )
}
