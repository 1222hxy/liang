import type { ZodType } from 'zod'
import type { DownloadResult, QueryParams } from '@/types'

const configuredBaseUrl = String(import.meta.env.VITE_API_BASE_URL ?? '').trim()

export const API_BASE_URL = configuredBaseUrl.replace(/\/+$/, '')

export type ApiErrorCode = 'ABORTED' | 'HTTP_ERROR' | 'INVALID_RESPONSE' | 'NETWORK_ERROR'

export class ApiError extends Error {
  readonly code: ApiErrorCode
  readonly status: number | null
  readonly detail: string
  readonly payload: unknown

  constructor(message: string, options: { code: ApiErrorCode; status?: number | null; detail?: string; payload?: unknown }) {
    super(message)
    this.name = 'ApiError'
    this.code = options.code
    this.status = options.status ?? null
    this.detail = options.detail ?? message
    this.payload = options.payload
  }
}

export function resolveApiUrl(path: string, query?: QueryParams): string {
  if (/^https?:\/\//i.test(path)) {
    throw new ApiError('API 路径必须是由当前部署解析的相对路径。', { code: 'INVALID_RESPONSE' })
  }
  const normalizedPath = `/${path.replace(/^\/+/, '')}`
  const base = API_BASE_URL ? `${API_BASE_URL}${normalizedPath}` : normalizedPath
  const search = encodeQuery(query)
  return search ? `${base}?${search}` : base
}

function encodeQuery(query?: QueryParams): string {
  if (!query) return ''
  const values = new URLSearchParams()
  for (const [key, value] of Object.entries(query)) {
    if (value === null || value === undefined || value === '') continue
    const items = Array.isArray(value) ? value : [value]
    for (const item of items) values.append(key, String(item))
  }
  return values.toString()
}

interface RequestOptions<T> extends Omit<RequestInit, 'body'> {
  body?: unknown
  query?: QueryParams
  schema?: ZodType<T>
}

export async function apiRequest<T>(path: string, options: RequestOptions<T> = {}): Promise<T> {
  const { body, query, schema, headers, ...init } = options
  let response: Response
  try {
    response = await fetch(resolveApiUrl(path, query), {
      ...init,
      body: body === undefined ? undefined : JSON.stringify(body),
      credentials: 'same-origin',
      headers: {
        Accept: 'application/json',
        ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
        ...headers,
      },
    })
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw new ApiError('请求已取消。', { code: 'ABORTED' })
    }
    throw new ApiError(error instanceof Error ? error.message : '无法连接量化服务。', {
      code: 'NETWORK_ERROR',
      payload: error,
    })
  }

  const payload = await readPayload(response)
  if (!response.ok) {
    const detail = extractDetail(payload) || `HTTP ${response.status}`
    throw new ApiError(detail, { code: 'HTTP_ERROR', status: response.status, detail, payload })
  }

  if (!schema) return payload as T
  const parsed = schema.safeParse(payload)
  if (!parsed.success) {
    throw new ApiError('服务返回的数据结构无法识别。', {
      code: 'INVALID_RESPONSE',
      status: response.status,
      detail: parsed.error.message,
      payload,
    })
  }
  return parsed.data
}

export function apiGet<T>(path: string, schema?: ZodType<T>, query?: QueryParams, signal?: AbortSignal) {
  return apiRequest<T>(path, { method: 'GET', schema, query, signal })
}

export function apiPost<T>(path: string, body?: unknown, schema?: ZodType<T>, signal?: AbortSignal) {
  return apiRequest<T>(path, { method: 'POST', body, schema, signal })
}

export function apiPut<T>(path: string, body?: unknown, schema?: ZodType<T>, signal?: AbortSignal) {
  return apiRequest<T>(path, { method: 'PUT', body, schema, signal })
}

export function apiDelete<T>(path: string, schema?: ZodType<T>, query?: QueryParams, signal?: AbortSignal) {
  return apiRequest<T>(path, { method: 'DELETE', schema, query, signal })
}

export async function apiDownload(path: string, query?: QueryParams, signal?: AbortSignal): Promise<DownloadResult> {
  let response: Response
  try {
    response = await fetch(resolveApiUrl(path, query), { credentials: 'same-origin', signal })
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw new ApiError('下载已取消。', { code: 'ABORTED' })
    }
    throw new ApiError(error instanceof Error ? error.message : '下载失败。', { code: 'NETWORK_ERROR', payload: error })
  }
  if (!response.ok) {
    const payload = await readPayload(response)
    const detail = extractDetail(payload) || `HTTP ${response.status}`
    throw new ApiError(detail, { code: 'HTTP_ERROR', status: response.status, payload })
  }
  return {
    blob: await response.blob(),
    contentType: response.headers.get('Content-Type') || 'application/octet-stream',
    filename: contentDispositionFilename(response.headers.get('Content-Disposition')),
  }
}

export function saveDownload(result: DownloadResult, fallbackName: string) {
  const url = URL.createObjectURL(result.blob)
  const link = document.createElement('a')
  link.href = url
  link.download = result.filename || fallbackName
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}

async function readPayload(response: Response): Promise<unknown> {
  if (response.status === 204) return null
  const contentType = response.headers.get('Content-Type') || ''
  if (contentType.includes('application/json')) return response.json().catch(() => null)
  return response.text().catch(() => '')
}

function extractDetail(payload: unknown): string {
  if (typeof payload === 'string') return payload
  if (payload && typeof payload === 'object' && 'detail' in payload) {
    const detail = (payload as { detail?: unknown }).detail
    return typeof detail === 'string' ? detail : JSON.stringify(detail)
  }
  return ''
}

function contentDispositionFilename(header: string | null): string | null {
  if (!header) return null
  const utf8 = header.match(/filename\*=UTF-8''([^;]+)/i)
  if (utf8?.[1]) return decodeURIComponent(utf8[1])
  return header.match(/filename="?([^";]+)"?/i)?.[1] ?? null
}
