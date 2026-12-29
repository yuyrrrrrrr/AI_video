export interface ApiErrorPayload {
  code?: string
  message?: string
  details?: unknown
  request_id?: string
}

export interface ApiErrorBody {
  error?: ApiErrorPayload
}

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly requestId?: string
  readonly details?: unknown

  constructor(
    status: number,
    code: string,
    message: string,
    requestId?: string,
    details?: unknown,
  ) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.requestId = requestId
    this.details = details
  }
}

function newRequestId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `${Date.now()}-${Math.random().toString(16).slice(2)}`
}

/** 统一 API 客户端：透传 X-Request-ID，解析后端统一错误体 {error:{code,message,details,request_id}}。 */
export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  if (!headers.has('X-Request-ID')) {
    headers.set('X-Request-ID', newRequestId())
  }
  if (init.body && !(init.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }

  const response = await fetch(path, { ...init, headers })
  if (!response.ok) {
    let body: ApiErrorBody | null = null
    try {
      body = (await response.json()) as ApiErrorBody
    } catch {
      // 非 JSON 错误体（如代理层错误）
    }
    const requestId =
      body?.error?.request_id ?? response.headers.get('X-Request-ID') ?? undefined
    throw new ApiError(
      response.status,
      body?.error?.code ?? 'http_error',
      body?.error?.message ?? `请求失败（${response.status}）`,
      requestId,
      body?.error?.details,
    )
  }
  if (response.status === 204) {
    return undefined as T
  }
  return (await response.json()) as T
}

export interface HealthResponse {
  status: string
  app: string
  environment: string
}

export interface ReadyResponse {
  status: string
  database: string
  migrations: string[]
  latest_migration: string | null
  detail?: string
}

export function fetchHealth(): Promise<HealthResponse> {
  return apiFetch<HealthResponse>('/api/v1/health')
}

/** readiness 探针在未就绪时返回 503，需要读取响应体展示状态而不是当作异常。 */
export async function fetchReady(): Promise<ReadyResponse> {
  const response = await fetch('/api/v1/ready', {
    headers: { 'X-Request-ID': newRequestId() },
  })
  return (await response.json()) as ReadyResponse
}

export function describeError(error: unknown): string {
  if (error instanceof ApiError) {
    return error.requestId
      ? `${error.message}（request_id: ${error.requestId}）`
      : error.message
  }
  return error instanceof Error ? error.message : '请求失败'
}
