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
  onUnauthorized,
  type RegisterPayload,
  setAuthToken,
} from '../lib/auth'

export interface AuthContextValue {
  user: AuthUser | null
  isAuthenticated: boolean
  isLoading: boolean
  demoModeEnabled: boolean
  sessionNotice: string | null
  clearSessionNotice: () => void
  login: (payload: LoginPayload) => Promise<AuthTokenResponse>
  register: (payload: RegisterPayload) => Promise<AuthTokenResponse>
  launchDemo: () => Promise<AuthTokenResponse>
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
    const unsubscribe = onUnauthorized(() => {
      setUser(null)
      setIsLoading(false)
      setSessionNotice('Your session expired. Sign in again or launch the demo.')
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
    (res: AuthTokenResponse): AuthTokenResponse => {
      setAuthToken(res.access_token)
      persistActiveCompanyId(res.default_company_id)
      queryClient.clear()
      setSessionNotice(null)
      setUser(res.user)
      return res
    },
    [queryClient],
  )

  const login = useCallback(
    async (payload: LoginPayload) => {
      const res = await authApi.login(payload)
      return applyTokenResponse(res)
    },
    [applyTokenResponse],
  )

  const register = useCallback(
    async (payload: RegisterPayload) => {
      const res = await authApi.register(payload)
      return applyTokenResponse(res)
    },
    [applyTokenResponse],
  )

  const launchDemo = useCallback(async () => {
    const res = await authApi.demoLogin()
    return applyTokenResponse(res)
  }, [applyTokenResponse])

  const resetDemo = useCallback(async () => {
    const res = await authApi.demoReset()
    persistActiveCompanyId(res.default_company_id)
    queryClient.clear()
    await queryClient.invalidateQueries()
    return res
  }, [queryClient])

  const logout = useCallback(() => {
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
