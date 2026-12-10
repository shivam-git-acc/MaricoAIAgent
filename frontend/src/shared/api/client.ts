/**
 * The one place that talks to the backend.
 *
 * Two things it does that matter beyond plumbing:
 *
 * It preserves the server's error *code*. Every business refusal the agent can hit --
 * INSUFFICIENT_STOCK, RETAILER_NOT_CALLABLE, CONFIRMATION_STALE -- arrives as a stable
 * code plus a message safe to show. The console switches on the code and shows the
 * message; it never re-words a refusal, because re-wording one is how a UI ends up
 * telling an operator something the backend did not say.
 *
 * And it never retries a write. A retried order submission is a duplicate order.
 */

export class ApiError extends Error {
  // Written as plain fields rather than constructor parameter properties: the project
  // compiles with erasableSyntaxOnly, so only syntax that erases cleanly is allowed.
  readonly status: number
  readonly code: string
  readonly detail?: string

  constructor(status: number, code: string, message: string, detail?: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.detail = detail
  }
}

interface ErrorBody {
  error?: { code?: string; message?: string; detail?: string }
  code?: string
  message?: string
  detail?: string
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: {
      ...(init?.body ? { 'content-type': 'application/json' } : {}),
      ...init?.headers,
    },
  })

  if (!response.ok) {
    let body: ErrorBody = {}
    try {
      body = (await response.json()) as ErrorBody
    } catch {
      /* a non-JSON failure, e.g. the server is not running */
    }
    const error = body.error ?? body
    throw new ApiError(
      response.status,
      error.code ?? 'UNKNOWN',
      error.message ?? response.statusText ?? 'request failed',
      error.detail,
    )
  }

  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}

const get = <T>(path: string) => request<T>(path)
const post = <T>(path: string, body?: unknown) =>
  request<T>(path, { method: 'POST', body: body ? JSON.stringify(body) : undefined })
const patch = <T>(path: string, body?: unknown) =>
  request<T>(path, { method: 'PATCH', body: body ? JSON.stringify(body) : undefined })
const del = <T>(path: string) => request<T>(path, { method: 'DELETE' })

const V1 = '/api/v1'

export const api = {
  health: () => get<import('./types').Health>('/health'),

  retailers: (params: { query?: string; language?: string; city?: string; limit?: number }) => {
    const search = new URLSearchParams()
    if (params.query) search.set('query', params.query)
    if (params.language) search.set('language', params.language)
    if (params.city) search.set('city', params.city)
    search.set('limit', String(params.limit ?? 100))
    search.set('include_dnc', 'true')
    return get<import('./types').RetailerPage>(`${V1}/retailers?${search}`)
  },

  retailerContext: (id: string) =>
    get<import('./types').RetailerContext>(`${V1}/retailers/${id}/context`),

  recommendations: (id: string) =>
    get<import('./types').RecommendationResponse>(`${V1}/retailers/${id}/recommendations`),

  startCall: (body: { retailer_id: string; language?: string; override_reason?: string }) =>
    post<import('./types').CallOpening>(`${V1}/sessions`, body),

  sendMessage: (sessionId: string, body: { text: string; language?: string }) =>
    post<import('./types').Turn>(`${V1}/sessions/${sessionId}/messages`, body),

  session: (sessionId: string) =>
    get<import('./types').SessionState>(`${V1}/sessions/${sessionId}`),

  transcript: (sessionId: string) =>
    get<{ session_id: string; messages: import('./types').Message[] }>(
      `${V1}/sessions/${sessionId}/transcript`,
    ),

  trace: (sessionId: string) =>
    get<{ session_id: string; events: import('./types').TraceEvent[] }>(
      `${V1}/sessions/${sessionId}/trace`,
    ),

  endCall: (sessionId: string, outcome: string) =>
    post<import('./types').SessionState>(`${V1}/sessions/${sessionId}/end`, { outcome }),

  order: (orderId: string) => get<import('./types').DraftOrder>(`${V1}/orders/${orderId}`),

  addItem: (orderId: string, body: Record<string, unknown>) =>
    post<unknown>(`${V1}/orders/${orderId}/items`, body),

  updateItem: (orderId: string, sku: string, body: Record<string, unknown>) =>
    patch<unknown>(`${V1}/orders/${orderId}/items/${sku}`, body),

  removeItem: (orderId: string, sku: string) =>
    del<unknown>(`${V1}/orders/${orderId}/items/${sku}`),

  omsRecord: (orderId: string) =>
    get<Record<string, unknown>>(`${V1}/orders/${orderId}/oms-record`),

  callbacks: () => get<{ items: import('./types').CallbackTask[] }>(`${V1}/callbacks`),
  escalations: () => get<{ items: import('./types').Escalation[] }>(`${V1}/escalations`),
  insights: () => get<{ items: import('./types').MarketInsight[] }>(`${V1}/insights`),
  orders: () => get<{ items: import('./types').DraftOrder[] }>(`${V1}/orders`),

  tools: () => get<{ count: number; tools: import('./types').ToolSpecView[] }>(`${V1}/tools`),
  speechConfig: () => get<import('./types').SpeechConfig>(`${V1}/speech/config`),
}
