import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { BacktestStrategy, LocalStrategy } from '@/types'
import { StrategiesPage } from './strategies-page'

const mocks = vi.hoisted(() => ({ useLocalStrategiesQuery: vi.fn(), useStrategiesQuery: vi.fn() }))

vi.mock('@/lib/api', () => ({ useLocalStrategiesQuery: mocks.useLocalStrategiesQuery, useStrategiesQuery: mocks.useStrategiesQuery }))

const strategy = (overrides: Partial<BacktestStrategy> = {}): BacktestStrategy => ({
  description: '用于自动化研究的紧凑策略说明。',
  id: 'runtime-alpha',
  interface: 'runtime',
  market: 'spot',
  name: 'Runtime Alpha',
  parameterLabel: 'Balanced',
  parameterSetId: 'balanced',
  ...overrides,
})

const localStrategy: LocalStrategy = {
  declaredUniverse: ['BTCUSDT', 'ETHUSDT'],
  docstring: '本地动量策略。',
  id: 'momentum',
  modifiedAt: '2026-07-12T08:00:00Z',
  name: 'momentum.py',
  path: 'momentum.py',
  sizeBytes: 1024,
  sourceSha256: '1234567890abcdef',
  syntaxError: null,
  syntaxOk: true,
}

const bundleStrategy: LocalStrategy = {
  ...localStrategy,
  bundlePath: 'ema-cross-location',
  bundleSha256: 'a'.repeat(64),
  docstring: 'Causal EMA crossover.',
  id: 'ema-cross',
  interface: 'ctx-v1',
  manifest: {
    description: 'Causal EMA crossover.', id: 'ema-cross', interface: 'ctx-v1',
    market: { default: 'futures', supported: ['futures'] }, name: 'EMA Cross', parameters: {},
    risk: { clipPolicy: 'auto', enforcementStatus: 'declared-only', mode: 'dynamic' },
    schema: 'liang.strategy-bundle', schemaVersion: 1,
    timeframes: { default: '1h', supported: ['1h'] },
    universe: { configurable: true, default: ['BTCUSDT'], maxSize: 4, minSize: 1 },
  },
  name: 'EMA Cross',
  path: 'ema-cross-location',
  ready: true,
  sourceKind: 'bundle',
  strategyId: 'ema-cross',
}

describe('StrategiesPage', () => {
  beforeEach(() => {
    mocks.useStrategiesQuery.mockReset()
    mocks.useLocalStrategiesQuery.mockReset()
    mocks.useLocalStrategiesQuery.mockReturnValue({ data: { strategies: [localStrategy] }, error: null, isFetching: false, isLoading: false, refetch: vi.fn() })
    mocks.useStrategiesQuery.mockReturnValue({
      data: {
        strategies: [
          strategy(),
          strategy({ id: 'beta', interface: 'preset', market: 'futures', name: 'Beta Trend', parameterLabel: 'Conservative', parameterSetId: 'conservative' }),
        ],
      },
      error: null,
      isFetching: false,
      isLoading: false,
      refetch: vi.fn(),
    })
  })

  it('uses the shared query, removes placeholder boxes, and keeps one primary card action', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter><StrategiesPage /></MemoryRouter>)

    expect(mocks.useStrategiesQuery).toHaveBeenCalledTimes(1)
    expect(mocks.useLocalStrategiesQuery).toHaveBeenCalledTimes(1)
    expect(screen.getByText('momentum.py')).toBeInTheDocument()
    expect(screen.getByText('BTCUSDT')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '正式回测' })).toHaveAttribute('href', '/experiments/new?sourcePath=momentum.py&step=data')
    expect(screen.queryByText('向导中配置')).not.toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: '内置策略' }))
    expect(screen.getAllByRole('link', { name: '创建实验' })).toHaveLength(2)
    expect(screen.getAllByText(/Balanced|Conservative/)).toHaveLength(2)

    await user.click(screen.getByRole('button', { name: 'Runtime Alpha' }))
    expect(await screen.findByRole('dialog')).toHaveTextContent('runtime-alpha')
    expect(screen.getByRole('link', { name: '用此策略创建实验' })).toHaveAttribute('href', '/experiments/new?strategy=runtime-alpha')
  })

  it('filters the compact strategy catalog by keyword', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter><StrategiesPage /></MemoryRouter>)

    await user.click(screen.getByRole('tab', { name: '内置策略' }))
    await user.type(screen.getByRole('textbox', { name: '搜索策略' }), 'beta')
    expect(screen.getByText(/1 \/ 2 个策略/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Beta Trend' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Runtime Alpha' })).not.toBeInTheDocument()
  })

  it('shows stable Bundle identity and declared-only risk state', () => {
    mocks.useLocalStrategiesQuery.mockReturnValue({ data: { schemaVersion: 2, strategies: [bundleStrategy] }, error: null, isFetching: false, isLoading: false, refetch: vi.fn() })
    render(<MemoryRouter><StrategiesPage /></MemoryRouter>)

    expect(screen.getByText('Bundle')).toBeInTheDocument()
    expect(screen.getByText('风险仅声明')).toBeInTheDocument()
    expect(screen.getByText(/ema-cross · ema-cross-location/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'EMA Cross' })).toHaveAttribute('href', '/strategies/ema-cross')
  })
})
