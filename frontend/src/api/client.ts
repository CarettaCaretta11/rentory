/**
 * The one way to call the backend. Owner: Kamran.
 *
 *   const me = await api.get<UserOut>('/auth/me')
 *   await api.post('/orgs/3/invitations', { email, role })
 *   api.get('/loans/tasks', { background: true })   // polling: doesn't extend the session
 *
 * - Sends the session cookie (same origin via the Vite proxy).
 * - Adds the CSRF header to every state-changing request (backend: app/core/csrf.py).
 * - Throws ApiError for any non-2xx, so a failure is never shown as success (INT-COMM-05).
 *
 * Types: run `npm run gen:api` while the backend is up, then use
 *   import type { components } from './schema'
 *   type UserOut = components['schemas']['UserOut']
 */

export class ApiError extends Error {
  readonly status: number
  readonly detail: unknown

  constructor(status: number, detail: unknown) {
    super(typeof detail === 'string' ? detail : `Request failed (${status})`)
    this.status = status
    this.detail = detail
  }
}

type Options = { background?: boolean; signal?: AbortSignal; idempotencyKey?: string }

const BASE = '/api/v1'

async function request<T>(method: string, path: string, body?: unknown, opts: Options = {}) {
  const headers: Record<string, string> = {}
  if (method !== 'GET') headers['X-Rentory-CSRF'] = '1'
  if (opts.background) headers['X-Rentory-Background'] = '1'
  if (opts.idempotencyKey !== undefined) headers['Idempotency-Key'] = opts.idempotencyKey

  let payload: BodyInit | undefined
  if (body instanceof FormData) {
    payload = body // multipart (photo uploads); the browser sets Content-Type
  } else if (body !== undefined) {
    headers['Content-Type'] = 'application/json'
    payload = JSON.stringify(body)
  }

  const res = await fetch(BASE + path, {
    method,
    headers,
    body: payload,
    credentials: 'same-origin',
    signal: opts.signal,
  })
  if (res.status === 204) return undefined as T
  const data = res.headers.get('content-type')?.includes('application/json')
    ? await res.json()
    : await res.text()
  if (!res.ok) throw new ApiError(res.status, (data as { detail?: unknown })?.detail ?? data)
  return data as T
}

export const api = {
  get: <T>(path: string, opts?: Options) => request<T>('GET', path, undefined, opts),
  post: <T>(path: string, body?: unknown, opts?: Options) => request<T>('POST', path, body, opts),
  put: <T>(path: string, body?: unknown, opts?: Options) => request<T>('PUT', path, body, opts),
  patch: <T>(path: string, body?: unknown, opts?: Options) => request<T>('PATCH', path, body, opts),
  delete: <T>(path: string, opts?: Options) => request<T>('DELETE', path, undefined, opts),
}
