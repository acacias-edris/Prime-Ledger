import { useQueryClient } from '@tanstack/react-query'
import {
  createContext,
  createElement,
  type ReactNode,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from 'react'
import { ACTIVE_COMPANY_STORAGE_KEY } from '../lib/api'
import {
  authApi,
  type AuthTokenResponse,
  type AuthUser,
  clearAuthToken,
  type DemoResetResponse,
  getAuthToken,
  type LoginPayload,
  markSessionActive,
  onUnauthorized,
  type RegisterPayload,
  setAuthToken,
} from '../lib/auth'

export interface AuthActionOptions {
  deferCommit?: boolean
}

export interface AuthContextValue {
  user: AuthUser | null
  isAuthenticated: boolean
  isLoading: boolean
  demoModeEnabled: boolean
  sessionNotice: string | null
  clearSessionNotice: () => void
  commitAuthSession: (res: AuthTokenResponse) => void
  login: (payload: LoginPayload, options?: AuthActionOptions) => Promise<AuthTokenResponse>
  register: (payload: RegisterPayload, options?: AuthActionOptions) => Promise<AuthTokenResponse>
  launchDemo: (options?: AuthActionOptions) => Promise<AuthTokenResponse>
  resetDemo: () => Promise<DemoResetResponse>
  logout: () => void
}

const AuthContext = createContext<AuthContextValue | null>(null)

function persistActiveCompanyId(companyId: number | null): void {
  try {
    if (companyId === null) {
      window.localStorage.removeItem(ACTIVE_COMPANY_STORAGE_KEY)
    } else {
      window.localStorage.setItem(ACTIVE_COMPANY_STORAGE_KEY, String(companyId))
    }
  } catch {
    // Ignore storage errors in restricted contexts
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient()
  const [user, setUser] = useState<AuthUser | null>(null)
  const [isLoading, setIsLoading] = useState<boolean>(() => getAuthToken() !== null)
  const [demoModeEnabled, setDemoModeEnabled] = useState<boolean>(true)
  const [sessionNotice, setSessionNotice] = useState<string | null>(null)

  useEffect(() => {
    const unsubscribe = onUnauthorized((wasActiveSession) => {
      setUser(null)
      setIsLoading(false)
      if (wasActiveSession) {
        setSessionNotice('Your session expired. Sign in again or launch the demo.')
      }
      queryClient.clear()
    })
    return unsubscribe
  }, [queryClient])

  useEffect(() => {
    const token = getAuthToken()
    if (!token) {
      return
    }
    let cancelled = false
    authApi
      .getMe()
      .then((me) => {
        if (cancelled) return
        markSessionActive(true)
        setUser(me.user)
        setDemoModeEnabled(me.demo_mode_enabled)
        if (me.default_company_id !== null) {
          try {
            const existing = window.localStorage.getItem(ACTIVE_COMPANY_STORAGE_KEY)
            if (!existing) {
              persistActiveCompanyId(me.default_company_id)
            }
          } catch {
            // ignore
          }
        }
      })
      .catch(() => {
        if (cancelled) return
        markSessionActive(false)
        clearAuthToken()
        setUser(null)
      })
      .finally(() => {
        if (!cancelled) {
          setIsLoading(false)
        }
      })
    return () => {
      cancelled = true
    }
  }, [])

  const applyTokenResponse = useCallback(
    (res: AuthTokenResponse, options?: AuthActionOptions): AuthTokenResponse => {
      setAuthToken(res.access_token)
      persistActiveCompanyId(res.default_company_id)
      queryClient.clear()
      setSessionNotice(null)
      if (!options?.deferCommit) {
        markSessionActive(true)
        setUser(res.user)
      }
      return res
    },
    [queryClient],
  )

  const commitAuthSession = useCallback((res: AuthTokenResponse) => {
    markSessionActive(true)
    setUser(res.user)
  }, [])

  const login = useCallback(
    async (payload: LoginPayload, options?: AuthActionOptions) => {
      const res = await authApi.login(payload)
      return applyTokenResponse(res, options)
    },
    [applyTokenResponse],
  )

  const register = useCallback(
    async (payload: RegisterPayload, options?: AuthActionOptions) => {
      const res = await authApi.register(payload)
      return applyTokenResponse(res, options)
    },
    [applyTokenResponse],
  )

  const launchDemo = useCallback(
    async (options?: AuthActionOptions) => {
      const res = await authApi.demoLogin()
      return applyTokenResponse(res, options)
    },
    [applyTokenResponse],
  )

  const resetDemo = useCallback(async () => {
    const res = await authApi.demoReset()
    persistActiveCompanyId(res.default_company_id)
    queryClient.clear()
    await queryClient.invalidateQueries()
    return res
  }, [queryClient])

  const logout = useCallback(() => {
    markSessionActive(false)
    clearAuthToken()
    persistActiveCompanyId(null)
    setUser(null)
    setSessionNotice(null)
    queryClient.clear()
  }, [queryClient])

  const clearSessionNotice = useCallback(() => {
    setSessionNotice(null)
  }, [])

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      isAuthenticated: user !== null,
      isLoading,
      demoModeEnabled,
      sessionNotice,
      clearSessionNotice,
      commitAuthSession,
      login,
      register,
      launchDemo,
      resetDemo,
      logout,
    }),
    [
      user,
      isLoading,
      demoModeEnabled,
      sessionNotice,
      clearSessionNotice,
      commitAuthSession,
      login,
      register,
      launchDemo,
      resetDemo,
      logout,
    ],
  )

  return createElement(AuthContext, { value }, children)
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext)
  if (!ctx) {
    throw new Error('useAuth must be used within an AuthProvider')
  }
  return ctx
}
