import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { AnalysisReport, BacktestErrorEvent, LocalStrategy } from '@/types'
import { buildPlaygroundSnapshot, PlaygroundResult } from './strategy-detail-page'

vi.mock('recharts', () => ({
  Area: () => null, AreaChart: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  CartesianGrid: () => null, Line: () => null, LineChart: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  ResponsiveContainer: ({ children }: { children: React.ReactNode }) => <div>{children}</div>, Tooltip: () => null,
  XAxis: () => null, YAxis: () => null,
}))

const strategy: LocalStrategy = {
  declaredUniverse: ['BTCUSDT', 'ETHUSDT'], docstring: 'alpha', id: 'alpha', modifiedAt: '2026-07-12T00:00:00Z',
  name: 'alpha.py', path: 'alpha.py', sizeBytes: 100, sourceSha256: 'abcdef123456', syntaxError: null, syntaxOk: true,
  strategyConfig: { market: 'futures', leverage: 3, marginMode: 'cross', capitalFraction: 0.6, maxTotalExposure: 2 },
}

const bundleStrategy: LocalStrategy = {
  ...strategy,
  bundlePath: 'location-can-change', bundleSha256: 'b'.repeat(64), id: 'bundle-alpha',
  interface: 'ctx-v1', name: 'Bundle Alpha', path: 'location-can-change', ready: true,
  sourceKind: 'bundle', strategyId: 'bundle-alpha',
  manifest: {
    description: 'Bundle test.', id: 'bundle-alpha', interface: 'ctx-v1',
    market: { default: 'futures', supported: ['futures'] }, name: 'Bundle Alpha',
    parameters: { lookback: { default: 20, maximum: 200, minimum: 2, step: 1, title: 'Lookback', type: 'integer' } },
    risk: { clipPolicy: 'auto', enforcementStatus: 'declared-only', mode: 'dynamic' },
    schema: 'liang.strategy-bundle', schemaVersion: 1,
    timeframes: { default: '1h', supported: ['1h'] },
    universe: { configurable: false, default: ['BTCUSDT', 'ETHUSDT'], maxSize: 2, minSize: 2 },
  },
}

describe('strategy detail playground', () => {
  it('builds a user-selected single-symbol snapshot from strategy defaults', () => {
    const snapshot = buildPlaygroundSnapshot(strategy, { capital: 20_000, endDate: '2026-06-30', interval: '15m', leverage: 2, market: 'futures', startDate: '2026-06-01', symbol: 'ETHUSDT' })
    expect(snapshot.dataset).toMatchObject({ dataSource: 'warehouse', marketType: 'futures', symbol: 'ETHUSDT', symbols: ['ETHUSDT'], timeframe: '15m' })
    expect(snapshot.futures).toMatchObject({ leverage: 2, marginMode: 'cross' })
    expect(snapshot.strategy).toMatchObject({ params: { sourcePath: 'alpha.py', capitalFraction: 0.6, maxTotalExposure: 2 } })
  })

  it('builds a full declared-universe snapshot for a formal run', () => {
    const snapshot = buildPlaygroundSnapshot(strategy, { capital: 20_000, endDate: '2026-06-30', interval: '15m', leverage: 2, market: 'futures', startDate: '2026-06-01', symbol: 'ETHUSDT' }, false)
    expect(snapshot.dataset).toMatchObject({ symbol: 'BTCUSDT', symbols: ['BTCUSDT', 'ETHUSDT'] })
  })

  it('pins Bundle identity and keeps a non-configurable universe intact', () => {
    const snapshot = buildPlaygroundSnapshot(bundleStrategy, { capital: 20_000, endDate: '2026-06-30', interval: '1h', leverage: 2, market: 'futures', params: { lookback: 30 }, startDate: '2026-06-01', symbol: 'ETHUSDT' })

    expect(snapshot.strategy).toEqual({ strategyId: 'bundle-alpha', strategyName: 'Bundle Alpha', interface: 'ctx-v1', expectedBundleSha256: 'b'.repeat(64), market: 'futures', params: { lookback: 30 } })
    expect(snapshot.dataset).toMatchObject({ symbol: 'ETHUSDT', symbols: ['BTCUSDT', 'ETHUSDT'], timeframe: '1h' })
    expect(JSON.stringify(snapshot)).not.toContain('sourcePath')
  })

  it('renders successful KPIs and real data origin', () => {
    const report = {
      configSnapshot: {}, reportId: 'r1', source: { mode: 'warehouse-fetched' }, strategy: {},
      summary: { finalCapital: 11_000, initialCapital: 10_000, maxDrawdown: 0.08, totalReturn: 0.1, tradeCount: 4 },
      events: [{ type: 'position_config', time: 1, symbol: 'ETHUSDT', previous: 1, value: 3 }],
      series: { equity: [{ time: 1, value: 10_000 }], drawdown: [{ time: 1, value: 0 }] },
      trades: [
        { symbol: 'ETHUSDT', direction: 'SHORT', leverage: 3, pnl: 125 },
        { symbol: 'BTCUSDT', direction: 'LONG', leverage: 2, pnl: -25 },
      ],
    } as AnalysisReport
    render(<PlaygroundResult result={report} error={null} />)
    expect(screen.getByText('总收益')).toBeInTheDocument()
    expect(screen.getByText('真实数据 · 本次已补齐')).toBeInTheDocument()
    expect(screen.getByText('权益曲线')).toBeInTheDocument()
    expect(screen.getByText('组合仓位结果')).toBeInTheDocument()
    const leverageSection = screen.getByText('动态杠杆记录').parentElement
    expect(leverageSection).toHaveTextContent('ETHUSDT')
    expect(leverageSection).toHaveTextContent('→')
  })

  it('renders structured failure details and traceback', () => {
    const error = { backtestId: 'bt1', timestamp: '2026-07-12T00:00:00Z', type: 'error', errorType: 'SyntaxError', message: 'invalid syntax', line: 8, traceback: 'Traceback\n  line 8' } as BacktestErrorEvent
    render(<PlaygroundResult result={null} error={error} />)
    expect(screen.getByText('SyntaxError')).toBeInTheDocument()
    expect(screen.getByText('invalid syntax')).toBeInTheDocument()
    expect(screen.getByText('完整 traceback')).toBeInTheDocument()
  })
})
