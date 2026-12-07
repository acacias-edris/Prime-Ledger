export const AUTH_TOKEN_STORAGE_KEY = 'lp_auth_token'

const RAW_API_BASE_URL =
  (import.meta.env.VITE_API_BASE_URL as string | undefined)?.trim() ?? ''

export const API_BASE_URL = RAW_API_BASE_URL.replace(/\/+$/, '').replace(
  /\/api\/v1$/,
  '',
)

export function apiUrl(path: string): string {
  const normalizedPath = path.startsWith('/') ? path : `/${path}`
  return API_BASE_URL ? `${API_BASE_URL}${normalizedPath}` : normalizedPath
}

export function getAuthToken(): string | null {
  try {
    const token = window.localStorage.getItem(AUTH_TOKEN_STORAGE_KEY)
    return token && token.trim().length > 0 ? token.trim() : null
  } catch {
    return null
  }
}

export function setAuthToken(token: string): void {
  try {
    window.localStorage.setItem(AUTH_TOKEN_STORAGE_KEY, token)
  } catch {
    // Ignore storage errors in restricted contexts
  }
}

export function clearAuthToken(): void {
  try {
    window.localStorage.removeItem(AUTH_TOKEN_STORAGE_KEY)
  } catch {
    // Ignore storage errors in restricted contexts
  }
}

type UnauthorizedListener = (wasActiveSession: boolean) => void
const unauthorizedListeners = new Set<UnauthorizedListener>()
let activeAuthenticatedSession = false

export function markSessionActive(active: boolean): void {
  activeAuthenticatedSession = active
}

export function onUnauthorized(listener: UnauthorizedListener): () => void {
  unauthorizedListeners.add(listener)
  return () => {
    unauthorizedListeners.delete(listener)
  }
}

export function emitUnauthorized(): void {
  const wasActiveSession = activeAuthenticatedSession
  activeAuthenticatedSession = false
  clearAuthToken()
  for (const listener of unauthorizedListeners) {
    listener(wasActiveSession)
  }
}

export interface AuthUser {
  id: number
  email: string
  full_name: string
  is_active: boolean
  is_demo_user: boolean
  created_at_utc: string
}

export interface AuthTokenResponse {
  access_token: string
  token_type: 'bearer' | string
  expires_in_seconds: number
  user: AuthUser
  default_company_id: number | null
}

export interface AuthMeResponse {
  user: AuthUser
  authorized_company_count: number
  default_company_id: number | null
  demo_mode_enabled: boolean
}

export interface DemoCompanySummary {
  id: number
  name: string
  state_code: string
  state_name: string
}

export interface DemoResetResponse {
  status: string
  reset_at_utc: string
  companies: DemoCompanySummary[]
  default_company_id: number | null
}

export interface HealthStatusResponse {
  status: string
  version?: string
  dialect?: string
  demo_mode_enabled?: boolean
}

export interface LoginPayload {
  email: string
  password: string
}

export interface RegisterPayload {
  email: string
  password: string
  full_name: string
  company_name: string
  gstin?: string | null
  state_code: string
  state_name: string
  invite_code?: string | null
}

export class AuthRequestError extends Error {
  status: number
  errorCode: string

  constructor(message: string, status: number, errorCode = 'AUTH_ERROR') {
    super(message)
    this.name = 'AuthRequestError'
    this.status = status
    this.errorCode = errorCode
  }
}

async function authFetch<T>(
  path: string,
  init: RequestInit = {},
  options: { attachAuth?: boolean } = {},
): Promise<T> {
  const headers = new Headers(init.headers)
  if (!headers.has('Content-Type') && init.body && !(init.body instanceof FormData)) {
    headers.set('Content-Type', 'application/json')
  }
  if (options.attachAuth) {
    const token = getAuthToken()
    if (token && !headers.has('Authorization')) {
      headers.set('Authorization', `Bearer ${token}`)
    }
  }

  const res = await fetch(apiUrl(path), {
    ...init,
    headers,
  })

  if (!res.ok) {
    if (res.status === 401 && options.attachAuth) {
      emitUnauthorized()
    }
    let message = `Request failed (${res.status})`
    let errorCode = 'AUTH_ERROR'
    try {
      const payload = (await res.json()) as {
        message?: string
        error_code?: string
        detail?: string | { message?: string; error_code?: string }
      }
      if (typeof payload.detail === 'object' && payload.detail !== null) {
        message = payload.detail.message ?? message
        errorCode = payload.detail.error_code ?? errorCode
      } else {
        message =
          payload.message ??
          (typeof payload.detail === 'string' ? payload.detail : message)
        errorCode = payload.error_code ?? errorCode
      }
    } catch {
      // Non-JSON response fallback
    }
    throw new AuthRequestError(message, res.status, errorCode)
  }

  return (await res.json()) as T
}

export const authApi = {
  getHealth(): Promise<HealthStatusResponse> {
    return authFetch<HealthStatusResponse>('/api/v1/health')
  },
  login(payload: LoginPayload): Promise<AuthTokenResponse> {
    return authFetch<AuthTokenResponse>('/api/v1/auth/login', {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  },
  register(payload: RegisterPayload): Promise<AuthTokenResponse> {
    return authFetch<AuthTokenResponse>('/api/v1/auth/register', {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  },
  demoLogin(): Promise<AuthTokenResponse> {
    return authFetch<AuthTokenResponse>('/api/v1/auth/demo-login', {
      method: 'POST',
    })
  },
  getMe(): Promise<AuthMeResponse> {
    return authFetch<AuthMeResponse>('/api/v1/auth/me', {}, { attachAuth: true })
  },
  demoReset(): Promise<DemoResetResponse> {
    return authFetch<DemoResetResponse>(
      '/api/v1/auth/demo-reset',
      { method: 'POST' },
      { attachAuth: true },
    )
  },
}
