import { backtestEventSchema } from '@/schemas'
import type { BacktestEvent, SseMessage } from '@/types'
import { ApiError, resolveApiUrl } from './client'

export function parseSseBlock<T = unknown>(block: string): SseMessage<T> | null {
  const lines = block.split(/\r?\n/)
  let event = 'message'
  let id: string | undefined
  let retry: number | undefined
  const data: string[] = []
  for (const line of lines) {
    if (!line || line.startsWith(':')) continue
    const colon = line.indexOf(':')
    const field = colon < 0 ? line : line.slice(0, colon)
    const value = colon < 0 ? '' : line.slice(colon + 1).replace(/^ /, '')
    if (field === 'event') event = value || 'message'
    if (field === 'id') id = value
    if (field === 'retry' && Number.isFinite(Number(value))) retry = Number(value)
    if (field === 'data') data.push(value)
  }
  if (!data.length) return null
  const rawData = data.join('\n')
  let parsed: unknown = rawData
  try {
    parsed = JSON.parse(rawData)
  } catch {
    // Plain-text SSE messages are valid and remain strings.
  }
  return { event, id, retry, rawData, data: parsed as T }
}

export async function streamSse<T>(
  path: string,
  onMessage: (message: SseMessage<T>) => void,
  signal?: AbortSignal,
): Promise<void> {
  let response: Response
  try {
    response = await fetch(resolveApiUrl(path), {
      headers: { Accept: 'text/event-stream' },
      credentials: 'same-origin',
      signal,
    })
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') return
    throw new ApiError(error instanceof Error ? error.message : '任务事件流连接失败。', {
      code: 'NETWORK_ERROR',
      payload: error,
    })
  }
  if (!response.ok || !response.body) {
    throw new ApiError(`任务事件流不可用（HTTP ${response.status}）。`, {
      code: 'HTTP_ERROR',
      status: response.status,
    })
  }
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  while (true) {
    const { done, value } = await reader.read()
    buffer += decoder.decode(value || new Uint8Array(), { stream: !done })
    const frames = buffer.split(/\r?\n\r?\n/)
    buffer = frames.pop() || ''
    for (const frame of frames) {
      const message = parseSseBlock<T>(frame)
      if (message) onMessage(message)
    }
    if (done) break
  }
  if (buffer.trim()) {
    const message = parseSseBlock<T>(buffer)
    if (message) onMessage(message)
  }
}

export function streamBacktestEvents(
  backtestId: string,
  onEvent: (event: BacktestEvent) => void,
  signal?: AbortSignal,
) {
  return streamSse<unknown>(`/api/backtests/${encodeURIComponent(backtestId)}/stream`, (message) => {
    const parsed = backtestEventSchema.safeParse(message.data)
    if (parsed.success) onEvent(parsed.data as BacktestEvent)
  }, signal)
}
