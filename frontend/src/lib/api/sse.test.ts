import { afterEach, describe, expect, it, vi } from 'vitest'
import type { BacktestEvent } from '@/types'
import { parseSseBlock, watchBacktestEvents } from './sse'

afterEach(() => {
  vi.unstubAllGlobals()
  Object.defineProperty(window.navigator, 'onLine', { configurable: true, value: true })
})

describe('SSE parsing', () => {
  it('parses named JSON events', () => {
    expect(parseSseBlock('event: progress\nid: 8\ndata: {"progress":42}')).toEqual({
      event: 'progress',
      id: '8',
      retry: undefined,
      rawData: '{"progress":42}',
      data: { progress: 42 },
    })
  })

  it('joins multiline data and ignores comments', () => {
    const parsed = parseSseBlock(': keepalive\nevent: log\ndata: first\ndata: second')
    expect(parsed?.event).toBe('log')
    expect(parsed?.data).toBe('first\nsecond')
  })

  it('ignores frames without data', () => {
    expect(parseSseBlock('event: ping\n')).toBeNull()
  })

  it('recovers after two disconnects without duplicating replayed events', async () => {
    const progress = { type: 'progress', backtestId: 'bt_1', timestamp: '2026-07-12T10:00:00Z', progress: 20 }
    const metric = { type: 'metric', backtestId: 'bt_1', timestamp: '2026-07-12T10:00:01Z', equity: 10_100, returnPercent: 0.01, maxDrawdownPercent: 0.02, totalTrades: 1 }
    const completed = { type: 'completed', backtestId: 'bt_1', timestamp: '2026-07-12T10:00:02Z', reportId: 'r1', reportPath: 'r1.json' }
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(sseResponse([progress]))
      .mockResolvedValueOnce(sseResponse([progress, metric]))
      .mockResolvedValueOnce(sseResponse([progress, metric, completed]))
    vi.stubGlobal('fetch', fetchMock)
    const received: BacktestEvent[] = []
    const phases: string[] = []
    const onReconnect = vi.fn(() => false)

    await watchBacktestEvents('bt_1', {
      baseDelayMs: 0,
      jitterRatio: 0,
      onEvent: (event) => received.push(event),
      onReconnect,
      onStateChange: (state) => phases.push(state.phase),
    })

    expect(fetchMock).toHaveBeenCalledTimes(3)
    expect(onReconnect).toHaveBeenCalledTimes(2)
    expect(received.map((event) => event.type)).toEqual(['progress', 'metric', 'completed'])
    expect(phases).toContain('reconnecting')
    expect(phases.at(-1)).toBe('closed')
  })

  it('waits for the browser to come online before opening the stream', async () => {
    Object.defineProperty(window.navigator, 'onLine', { configurable: true, value: false })
    const completed = { type: 'completed', backtestId: 'bt_2', timestamp: '2026-07-12T10:00:02Z', reportId: 'r2', reportPath: 'r2.json' }
    const fetchMock = vi.fn().mockResolvedValue(sseResponse([completed]))
    vi.stubGlobal('fetch', fetchMock)
    const phases: string[] = []

    const watching = watchBacktestEvents('bt_2', {
      baseDelayMs: 0,
      onEvent: () => undefined,
      onStateChange: (state) => phases.push(state.phase),
    })
    await Promise.resolve()
    expect(phases).toContain('offline')
    expect(fetchMock).not.toHaveBeenCalled()

    Object.defineProperty(window.navigator, 'onLine', { configurable: true, value: true })
    window.dispatchEvent(new Event('online'))
    await watching
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })
})

function sseResponse(events: Array<Record<string, unknown>>) {
  const encoder = new TextEncoder()
  const body = events.map((event) => `event: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`).join('')
  return new Response(new ReadableStream({ start(controller) { controller.enqueue(encoder.encode(body)); controller.close() } }), {
    status: 200,
    headers: { 'Content-Type': 'text/event-stream' },
  })
}
