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

export type BacktestStreamPhase = 'connecting' | 'open' | 'reconnecting' | 'offline' | 'closed'

export interface BacktestStreamState {
  attempt: number
  error?: Error
  phase: BacktestStreamPhase
}

export interface WatchBacktestEventsOptions {
  baseDelayMs?: number
  isTerminal?: () => boolean
  jitterRatio?: number
  maxDelayMs?: number
  maxSeenEvents?: number
  onEvent: (event: BacktestEvent) => void
  onReconnect?: () => boolean | void | Promise<boolean | void>
  onStateChange?: (state: BacktestStreamState) => void
  random?: () => number
}

const terminalEventTypes = new Set(['completed', 'error'])

export function backtestEventKey(event: BacktestEvent): string {
  return `${event.type}:${event.timestamp}:${JSON.stringify(event)}`
}

/**
 * Keeps the fetch-based SSE transport alive across short disconnects. The
 * server replays prior events on every connection, so deduplication lives at
 * this boundary rather than in individual pages.
 */
export async function watchBacktestEvents(
  backtestId: string,
  options: WatchBacktestEventsOptions,
  signal?: AbortSignal,
): Promise<void> {
  const {
    baseDelayMs = 500,
    isTerminal = () => false,
    jitterRatio = 0.25,
    maxDelayMs = 15_000,
    maxSeenEvents = 2000,
    onEvent,
    onReconnect,
    onStateChange = () => undefined,
    random = Math.random,
  } = options
  const seen = new Set<string>()
  const seenOrder: string[] = []
  let reconnectCount = 0
  let consecutiveFailures = 0

  while (!signal?.aborted && !isTerminal()) {
    if (!browserIsOnline()) {
      onStateChange({ attempt: reconnectCount, phase: 'offline' })
      if (!await waitUntilOnline(signal)) break
    }

    const attemptController = new AbortController()
    const abortAttempt = () => attemptController.abort()
    const abortForOffline = () => attemptController.abort()
    signal?.addEventListener('abort', abortAttempt, { once: true })
    if (typeof window !== 'undefined') window.addEventListener('offline', abortForOffline)

    let receivedEvent = false
    let terminalEvent = false
    let failure: Error | undefined
    onStateChange({ attempt: reconnectCount, phase: reconnectCount ? 'reconnecting' : 'connecting' })

    try {
      await streamBacktestEvents(backtestId, (event) => {
        if (!receivedEvent) onStateChange({ attempt: reconnectCount, phase: 'open' })
        receivedEvent = true
        const key = backtestEventKey(event)
        if (!seen.has(key)) {
          seen.add(key)
          seenOrder.push(key)
          if (seenOrder.length > maxSeenEvents) {
            const oldest = seenOrder.shift()
            if (oldest) seen.delete(oldest)
          }
          onEvent(event)
        }
        if (terminalEventTypes.has(event.type)) {
          terminalEvent = true
          attemptController.abort()
        }
      }, attemptController.signal)
    } catch (error) {
      if (!attemptController.signal.aborted) failure = error instanceof Error ? error : new Error('任务事件流中断。')
    } finally {
      signal?.removeEventListener('abort', abortAttempt)
      if (typeof window !== 'undefined') window.removeEventListener('offline', abortForOffline)
    }

    if (signal?.aborted || terminalEvent || isTerminal()) break
    if (!browserIsOnline()) continue

    reconnectCount += 1
    consecutiveFailures = receivedEvent ? 0 : consecutiveFailures + 1
    try {
      if (await onReconnect?.() || isTerminal()) break
    } catch (error) {
      failure = error instanceof Error ? error : new Error('刷新任务状态失败。')
    }
    onStateChange({ attempt: reconnectCount, error: failure, phase: 'reconnecting' })
    const exponent = Math.max(0, consecutiveFailures - 1)
    const base = Math.min(maxDelayMs, Math.max(0, baseDelayMs) * (2 ** Math.min(exponent, 8)))
    const jitter = base * Math.max(0, jitterRatio) * ((random() * 2) - 1)
    if (!await abortableDelay(Math.max(0, Math.round(base + jitter)), signal)) break
  }

  if (!signal?.aborted) onStateChange({ attempt: reconnectCount, phase: 'closed' })
}

function browserIsOnline() {
  return typeof navigator === 'undefined' || navigator.onLine !== false
}

function abortableDelay(delayMs: number, signal?: AbortSignal): Promise<boolean> {
  if (signal?.aborted) return Promise.resolve(false)
  if (delayMs <= 0) return Promise.resolve(true)
  return new Promise((resolve) => {
    const timeout = window.setTimeout(() => finish(true), delayMs)
    const onAbort = () => finish(false)
    const finish = (completed: boolean) => {
      window.clearTimeout(timeout)
      signal?.removeEventListener('abort', onAbort)
      resolve(completed)
    }
    signal?.addEventListener('abort', onAbort, { once: true })
  })
}

function waitUntilOnline(signal?: AbortSignal): Promise<boolean> {
  if (browserIsOnline()) return Promise.resolve(true)
  if (signal?.aborted || typeof window === 'undefined') return Promise.resolve(false)
  return new Promise((resolve) => {
    const onOnline = () => finish(true)
    const onAbort = () => finish(false)
    const finish = (online: boolean) => {
      window.removeEventListener('online', onOnline)
      signal?.removeEventListener('abort', onAbort)
      resolve(online)
    }
    window.addEventListener('online', onOnline, { once: true })
    signal?.addEventListener('abort', onAbort, { once: true })
  })
}
