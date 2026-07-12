import { render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '@/App'

const payloads: Record<string, unknown> = {
  '/api/health': { status: 'ok', environment: 'LOCAL_BACKTEST', venue: 'adapter', mode: 'backtest', baseUrl: null, adapterReady: true, credentials: { apiKey: false, apiSecret: false } },
  '/api/backtests/strategies': { strategies: [] },
  '/api/backtests/analysis/runs': { runs: [] },
  '/api/backtests/analysis/datasets': { datasets: [], inventory: { binanceKlines: [], csvKlines: [], hftDatasets: [], l1Datasets: [], rawFeeds: [], warehouseBars: [] } },
  '/api/backtests': { items: [] },
  '/api/market-data/l1/collector': { status: 'stopped', sessionId: '', segmentId: '', watchlist: [], receiveSequence: 0, lastEventNs: 0, lastError: '', reconnects: 0, writerQueueDepth: 0, writerError: '', outputRoot: '' },
}

beforeEach(() => {
  window.location.hash = '#/overview'
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const path = new URL(String(input), window.location.origin).pathname
    const payload = payloads[path]
    return new Response(JSON.stringify(payload ?? { detail: 'not found' }), {
      status: payload ? 200 : 404,
      headers: { 'Content-Type': 'application/json' },
    })
  }))
})

afterEach(() => vi.unstubAllGlobals())

describe('application shell', () => {
  it('renders the quantitative overview without trading controls', async () => {
    render(<App />)
    expect(await screen.findByRole('heading', { name: '量化总览' }, { timeout: 3000 })).toBeInTheDocument()
    expect(await screen.findByText('回测隔离')).toBeInTheDocument()
    expect(screen.queryByText('从策略假设到可验证的系统证据')).not.toBeInTheDocument()
    expect(screen.queryByText('买入')).not.toBeInTheDocument()
    expect(screen.queryByText('卖出')).not.toBeInTheDocument()
  })
})
