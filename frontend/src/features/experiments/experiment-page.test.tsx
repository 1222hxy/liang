import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { BacktestStrategy, DatasetItem, LocalStrategy } from '@/types'
import { buildExperimentSnapshot, ExperimentPage, experimentSchema, type ExperimentValues } from './experiment-page'

afterEach(() => vi.unstubAllGlobals())

const strategy: BacktestStrategy = {
  description: 'runtime strategy',
  id: 'runtime-ema-cross',
  interface: 'runtime',
  market: 'futures',
  name: 'Runtime EMA Cross',
  parameterLabel: 'Balanced',
  parameterSetId: 'balanced',
}

function values(overrides: Partial<ExperimentValues> = {}): ExperimentValues {
  return {
    allowIncompleteData: false,
    cancelLatencyMs: 0,
    dataSource: 'mock',
    datasetPath: '',
    endDate: '2026-07-10',
    initialCapital: 10_000,
    interval: '1h',
    l1DatasetPath: '',
    leverage: 2,
    makerFee: 0.001,
    marketType: 'spot',
    maxDrawdown: 0.2,
    monteCarloIterations: 40,
    monteCarloSeed: 17,
    name: 'research task',
    pboBlocks: 4,
    primarySymbol: 'BTCUSDT',
    scriptName: 'Script Alpha',
    scriptSource: 'def handle_data(context, data):\n    pass\n',
    sourcePath: '',
    slippage: 0.0005,
    startDate: '2026-07-01',
    strategyId: strategy.id,
    strategyMode: 'preset',
    submitLatencyMs: 0,
    takerFee: 0.001,
    taskType: 'backtest',
    universe: 'ETHUSDT',
    validationEmbargoBars: 0,
    validationFolds: 3,
    validationPurgeBars: 1,
    validationWindow: 'rolling',
    visibleQueueMultiplier: 1,
    ...overrides,
  }
}

describe('experiment request builder', () => {
  it('builds a bar-based validation snapshot from real validation fields', () => {
    const snapshot = buildExperimentSnapshot(values({ taskType: 'validation' }), strategy)

    expect(snapshot.dataset).toMatchObject({ dataSource: 'mock', symbol: 'BTCUSDT', symbols: ['BTCUSDT', 'ETHUSDT'], timeframe: '1h' })
    expect(snapshot.execution).toMatchObject({ matchingMode: 'bar', fillPriceModel: 'next_open', executionDelayBars: 1 })
    expect(snapshot.capital).toMatchObject({ maxTotalExposurePercent: 1 })
    expect(snapshot.cost).toMatchObject({ slippageModel: 'percent', buySlippageRate: 0.0005, sellSlippageRate: 0.0005 })
    expect(snapshot.validation).toEqual({
      embargoBars: 0,
      folds: 3,
      monteCarloIterations: 40,
      monteCarloSeed: 17,
      pboBlocks: 4,
      purgeBars: 1,
      window: 'rolling',
    })
  })

  it('builds an observed L1 replay snapshot only from an actual dataset path', () => {
    const l1Dataset: DatasetItem = { name: 'BTCUSDT', path: 'data/l1/symbol=BTCUSDT', symbol: 'BTCUSDT' }
    const snapshot = buildExperimentSnapshot(values({
      allowIncompleteData: true,
      cancelLatencyMs: 8,
      dataSource: 'l1-parquet',
      l1DatasetPath: l1Dataset.path,
      submitLatencyMs: 12,
      universe: '',
      visibleQueueMultiplier: 1.5,
    }), strategy, l1Dataset)

    expect(snapshot.dataset).toMatchObject({ allowIncompleteData: true, dataPath: l1Dataset.path, datasetId: l1Dataset.path, dataSource: 'l1-parquet', symbols: ['BTCUSDT'], timeframe: 'tick' })
    expect(snapshot.execution).toMatchObject({ cancelLatencyMs: 8, matchingMode: 'l1_observed', submitLatencyMs: 12, visibleQueueMultiplier: 1.5 })
    expect(snapshot.cost).toMatchObject({ buySlippageRate: 0, sellSlippageRate: 0, slippageModel: 'observed' })
    expect(snapshot.validation).toBeUndefined()
  })

  it('supports script snapshots and rejects the unsupported L1 validation combination', () => {
    const script = buildExperimentSnapshot(values({ strategyMode: 'inline', strategyId: '', universe: '' }))
    expect(script.strategy).toMatchObject({ interface: 'script', params: { sourceCode: expect.stringContaining('handle_data') } })
    expect(experimentSchema.safeParse(values({ strategyMode: 'inline', strategyId: '' })).success).toBe(true)
    expect(experimentSchema.safeParse(values({ strategyMode: 'local', sourcePath: 'alpha.py', strategyId: '' })).success).toBe(true)

    const parsed = experimentSchema.safeParse(values({ dataSource: 'l1-parquet', l1DatasetPath: 'data/l1', taskType: 'validation' }))
    expect(parsed.success).toBe(false)
    if (!parsed.success) expect(parsed.error.issues).toContainEqual(expect.objectContaining({ path: ['dataSource'], message: expect.stringContaining('暂不支持') }))
  })

  it('submits a local strategy by sourcePath without duplicating source code', () => {
    const local: LocalStrategy = {
      declaredUniverse: ['BTCUSDT'], docstring: 'local', id: 'alpha', modifiedAt: '2026-07-12T00:00:00Z',
      name: 'alpha.py', path: 'alpha.py', sizeBytes: 100, sourceSha256: 'abc', syntaxError: null, syntaxOk: true,
    }
    const snapshot = buildExperimentSnapshot(values({ sourcePath: 'alpha.py', strategyId: '', strategyMode: 'local' }), undefined, undefined, local)

    expect(snapshot.strategy).toMatchObject({ interface: 'script', params: { sourcePath: 'alpha.py' } })
    expect(snapshot.strategy).not.toHaveProperty('params.sourceCode')
  })

  it('submits the validation task type through the real centralized endpoint hook', async () => {
    const user = userEvent.setup()
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(String(input), window.location.origin).pathname
      if (path === '/api/backtests/strategies') return jsonResponse({ strategies: [strategy] })
      if (path === '/api/strategies/local') return jsonResponse({ schemaVersion: 2, strategies: [] })
      if (path === '/api/backtests/analysis/datasets') return jsonResponse({ datasets: [], inventory: { binanceKlines: [], csvKlines: [], hftDatasets: [], l1Datasets: [], rawFeeds: [] } })
      if (path === '/api/backtests/validate' && init?.method === 'POST') return jsonResponse({ backtestId: 'btv_created', configSnapshotId: '', progress: 0, reportPath: '', status: 'queued' })
      return jsonResponse({ detail: 'not found' }, 404)
    })
    vi.stubGlobal('fetch', fetchMock)
    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
    const { container } = render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/experiments/new?strategy=runtime-ema-cross']}>
          <Routes>
            <Route path="/experiments/new" element={<ExperimentPage />} />
            <Route path="/experiments/:taskId" element={<p>task created</p>} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    )

    expect(await screen.findAllByText('Runtime EMA Cross')).not.toHaveLength(0)
    expect(screen.getByText('步骤 1 / 4')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^数据/ })).toBeDisabled()
    expect(container.querySelector('[data-slot="experiment-actions"]')).toHaveClass('sticky', 'bottom-0')
    await user.click(screen.getByRole('tab', { name: '稳健性验证' }))
    await user.click(screen.getByRole('button', { name: '下一步' }))
    expect(screen.getByRole('button', { name: /^数据/ })).toHaveAttribute('aria-current', 'step')
    expect(await screen.findByLabelText('主标的')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '下一步' }))
    expect(await screen.findByLabelText('初始资金')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '下一步' }))
    await user.click(await screen.findByRole('button', { name: '创建验证任务' }))
    expect(await screen.findByText('task created')).toBeInTheDocument()

    const call = fetchMock.mock.calls.find(([input]) => new URL(String(input), window.location.origin).pathname === '/api/backtests/validate')
    expect(call?.[1]?.method).toBe('POST')
    const payload = JSON.parse(String(call?.[1]?.body)) as { configSnapshot: Record<string, unknown> }
    expect(payload.configSnapshot).toHaveProperty('validation')
  })

  it('prefills local source metadata and opens the data step from the strategy table URL', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const path = new URL(String(input), window.location.origin).pathname
      if (path === '/api/backtests/strategies') return jsonResponse({ strategies: [strategy] })
      if (path === '/api/strategies/local') return jsonResponse({ schemaVersion: 2, strategies: [{ declaredUniverse: ['ETHUSDT', 'BTCUSDT'], docstring: 'local alpha', id: 'alpha', modifiedAt: '2026-07-12T00:00:00Z', name: 'alpha.py', path: 'alpha.py', sizeBytes: 100, sourceSha256: 'abc123', syntaxError: null, syntaxOk: true }] })
      if (path === '/api/backtests/analysis/datasets') return jsonResponse({ datasets: [], inventory: { binanceKlines: [], csvKlines: [], hftDatasets: [], l1Datasets: [], rawFeeds: [] } })
      return jsonResponse({ detail: 'not found' }, 404)
    })
    vi.stubGlobal('fetch', fetchMock)
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(<QueryClientProvider client={client}><MemoryRouter initialEntries={['/experiments/new?sourcePath=alpha.py&step=data']}><Routes><Route path="/experiments/new" element={<ExperimentPage />} /></Routes></MemoryRouter></QueryClientProvider>)

    await waitFor(() => expect(screen.getByLabelText('主标的')).toHaveValue('ETHUSDT'))
    expect(screen.getByLabelText('附加标的')).toHaveValue('BTCUSDT')
    expect(screen.getByRole('button', { name: '上一步' })).toBeEnabled()
  })
})

function jsonResponse(payload: unknown, status = 200) {
  return new Response(JSON.stringify(payload), { status, headers: { 'Content-Type': 'application/json' } })
}
