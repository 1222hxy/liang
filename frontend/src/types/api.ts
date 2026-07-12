export type JsonPrimitive = string | number | boolean | null

export type JsonValue =
  | JsonPrimitive
  | JsonValue[]
  | { [key: string]: JsonValue }

export type QueryPrimitive = string | number | boolean

export type QueryValue = QueryPrimitive | QueryPrimitive[] | null | undefined

export type QueryParams = Record<string, QueryValue>

export type ApiErrorCode =
  | 'ABORTED'
  | 'HTTP_ERROR'
  | 'INVALID_RESPONSE'
  | 'NETWORK_ERROR'
  | 'TIMEOUT'

export interface DownloadResult {
  blob: Blob
  contentType: string
  filename: string | null
}

export interface SseMessage<TData = unknown> {
  data: TData
  event: string
  id?: string
  rawData: string
  retry?: number
}
