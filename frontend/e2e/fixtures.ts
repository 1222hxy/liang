import { expect, test as base, type Page } from '@playwright/test'
import { rawRiskReportFixture, riskWorkspaceFixture } from '../src/test/risk-fixture'

const reportPath = 'research/alpha-momentum.json'

const strategy = {
  description: '确定性趋势研究策略',
  id: 'alpha-momentum',
  interface: 'standard',
  market: 'spot-and-futures',
  name: 'Alpha Momentum',
  parameterLabel: 'Balanced',
  parameterSetId: 'balanced',
}

const runtimeStrategy = {
  ...strategy,
  description: '支持 L1 事件回放的运行时策略',
  id: 'runtime-alpha',
  interface: 'runtime',
  name: 'Runtime Alpha',
}

const datasetItems = Array.from({ length: 101 }, (_, index) => ({
  bars: 10_000 + index,
  bytes: 2_000_000 + index * 1_000,
  exchange: 'adapter',
  firstTime: 1_719_792_000 + index * 3_600,
  interval: '1h',
  lastTime: 1_720_396_800 + index * 3_600,
  marketType: 'Research',
  modified: 1_720_396_800 + index,
  name: `BTCUSDT-1h-${String(index).padStart(3, '0')}.zip`,
  path: `data/adapter/BTCUSDT/${String(index).padStart(3, '0')}.zip`,
  qualityScore: 98 - (index % 4),
  source: 'exchange-adapter',
  status: 'Ready',
  symbol: index === 42 ? 'ETHUSDT-UNIQUE' : 'BTCUSDT',
}))

const csvDataset = {
  bytes: 82_000,
  interval: '15m',
  modified: 1_720_500_000,
  name: 'research-sample.csv',
  path: 'data/csv/research-sample.csv',
  qualityScore: 93,
  rows: 3_200,
  source: 'csv',
  status: 'Ready',
  symbol: 'SOLUSDT',
}

const l1Dataset = {
  bytes: 4_200_000,
  endNs: 1_720_500_000_000_000_000,
  kind: 'l1-parquet',
  name: 'BTCUSDT-l1.parquet',
  path: 'data/l1/BTCUSDT-l1.parquet',
  rows: 52_000,
  startNs: 1_720_400_000_000_000_000,
  status: 'Ready',
  symbol: 'BTCUSDT',
}

const rawDataset = {
  bytes: 1_200_000,
  kind: 'raw-feed',
  modified: 1_720_510_000,
  name: 'ETHUSDT-raw.ndjson',
  path: 'data/raw/ETHUSDT-raw.ndjson',
  rows: 8_100,
  status: 'Ready',
  symbol: 'ETHUSDT',
}

const hftDataset = {
  bytes: 8_200_000,
  kind: 'hft-archive',
  modified: 1_720_520_000,
  name: 'BTCUSDT-hft.parquet',
  path: 'data/hft/BTCUSDT-hft.parquet',
  rows: 92_000,
  status: 'Incomplete',
  symbol: 'BTCUSDT',
}

const inventory = {
  binanceKlines: datasetItems,
  csvKlines: [csvDataset],
  hftDatasets: [hftDataset],
  l1Datasets: [l1Dataset],
  rawFeeds: [rawDataset],
}

const reportSummary = {
  bytes: 48_000,
  createdAt: '2026-07-12T10:00:00Z',
  finalCapital: 10_420,
  id: 'alpha-report',
  initialCapital: 10_000,
  interval: '1h',
  maxDrawdown: -0.032,
  mode: 'backtest',
  modified: 1_720_520_000,
  name: 'Alpha Momentum July',
  parameterLabel: 'Balanced',
  parameterSetId: 'balanced',
  path: reportPath,
  reliabilityScore: 86,
  sharpeRatio: 1.42,
  strategyId: 'alpha-momentum',
  strategyName: 'Alpha Momentum',
  symbol: 'BTCUSDT',
  timeRange: { start: '2026-06-01T00:00:00Z', end: '2026-06-30T23:00:00Z' },
  totalFees: 18,
  totalReturn: 0.042,
  totalSlippage: 7,
  totalTradingCost: 25,
  tradeCount: 3,
  winRate: 2 / 3,
}

const analysisReport = {
  configSnapshot: {
    dataset: { dataSource: 'mock', endTime: '2026-06-30', startTime: '2026-06-01', symbol: 'BTCUSDT', timeframe: '1h' },
    strategy: { strategyId: 'alpha-momentum', strategyName: 'Alpha Momentum' },
  },
  generatedAt: '2026-07-12T10:00:00Z',
  costAudit: { afterFeesAndSlippageReturn: 0.042, costToProfitRatio: 0.059, totalFees: 18, totalSlippageCost: 7, totalTradingCost: 25, warnings: [] },
  engineOrders: [{ clientOrderId: 'client-1', engineOrderId: 'engine-1', orderType: 'MARKET', quantity: 1, requestedQuantity: 1, side: 'BUY', time: 1_719_792_000 }],
  logs: [{ context: { phase: 'backtest' }, id: 'log-1', level: 'info', message: 'Research complete', time: 1_719_799_200 }],
  orderFills: [{ clientOrderId: 'client-1', engineOrderId: 'engine-1', fee: 2, fillId: 'fill-1', price: 100, quantity: 1, side: 'BUY', symbol: 'BTCUSDT', time: 1_719_792_000 }],
  orderLifecycle: [{ clientOrderId: 'client-1', engineOrderId: 'engine-1', eventType: 'FILLED', orderType: 'MARKET', quantity: 1, side: 'BUY', status: 'FILLED', symbol: 'BTCUSDT', time: 1_719_792_000 }],
  orders: [{ filledTime: 1_719_792_000, orderId: 'order-1', orderType: 'MARKET', quantity: 1, side: 'BUY', status: 'FILLED', symbol: 'BTCUSDT' }],
  positions: [{ assetQuantity: 1, cashBalance: 9_900, exposurePercent: 0.01, positionValue: 100, time: 1_719_792_000, totalEquity: 10_000, unrealizedPnl: 0 }],
  reportId: 'alpha-report',
  series: {
    custom: {
      signalStrength: [
        { time: 1_719_792_000, value: 0.2 },
        { time: 1_719_795_600, value: 0.8 },
        { time: 1_719_799_200, value: 0.5 },
      ],
    },
    drawdown: [
      { time: 1_719_792_000, value: 0 },
      { time: 1_719_795_600, value: -0.032 },
      { time: 1_719_799_200, value: -0.01 },
    ],
    equity: [
      { time: 1_719_792_000, value: 10_000 },
      { time: 1_719_795_600, value: 9_680 },
      { time: 1_719_799_200, value: 10_420 },
    ],
    equityComparison: [
      { benchmarkEquity: 10_000, grossEquity: 10_000, netEquity: 10_000, time: 1_719_792_000 },
      { benchmarkEquity: 10_050, grossEquity: 9_700, netEquity: 9_680, time: 1_719_795_600 },
      { benchmarkEquity: 10_120, grossEquity: 10_445, netEquity: 10_420, time: 1_719_799_200 },
    ],
    exposure: [{ time: 1_719_792_000, value: 0.2 }, { time: 1_719_799_200, value: 0.6 }],
    leverage: [{ time: 1_719_792_000, value: 1 }, { time: 1_719_799_200, value: 2 }],
    markers: [
      { action: 'entry', label: 'Entry', side: 'long', time: 1_719_792_000 },
      { action: 'exit', label: 'Exit', side: 'long', time: 1_719_799_200 },
    ],
    monthlyReturns: [{ endEquity: 10_420, endTime: 1_719_799_200, month: '2026-06', returnPct: 0.042, startEquity: 10_000, startTime: 1_719_792_000 }],
    pnlDistribution: [
      { pnl: 210, tradeId: 1 },
      { pnl: -80, tradeId: 2 },
      { pnl: 290, tradeId: 3 },
    ],
    price: [
      { close: 101, high: 102, low: 98, open: 100, time: 1_719_792_000 },
      { close: 99, high: 103, low: 97, open: 101, time: 1_719_795_600 },
      { close: 106, high: 107, low: 99, open: 99, time: 1_719_799_200 },
    ],
  },
  source: { interval: '1h', mode: 'mock', symbol: 'BTCUSDT' },
  strategy: { id: 'alpha-momentum', name: 'Alpha Momentum' },
  summary: {
    annualizedReturn: 0.64,
    avgHoldingMinutes: 120,
    costToProfitRatio: 0.059,
    finalCapital: 10_420,
    initialCapital: 10_000,
    maxDrawdown: -0.032,
    netProfit: 420,
    profitFactor: 1.8,
    sharpeRatio: 1.42,
    sortinoRatio: 1.9,
    totalTradingCost: 25,
    totalReturn: 0.042,
    tradeCount: 3,
    winRate: 2 / 3,
  },
  trades: [
    { entryTime: 1_719_792_000, exitReason: 'signal', exitTime: 1_719_795_600, pnl: 210, side: 'long', symbol: 'BTCUSDT' },
    { entryTime: 1_719_795_600, exitReason: 'stop', exitTime: 1_719_799_200, pnl: -80, side: 'short', symbol: 'BTCUSDT' },
  ],
  validation: {
    config: { folds: 2, monteCarloIterations: 40, monteCarloSeed: 17 },
    costSensitivity: {
      curves: [{ axis: 'fee', sharpe: [1.42, 1.05, 0.72], totalReturn: [0.042, 0.031, 0.018], x: [1, 1.5, 2] }],
    },
    method: 'walk-forward+montecarlo',
    monteCarlo: {
      iterations: 40,
      methods: {
        blockBootstrap: {
          histograms: { totalReturn: { bins: [-0.1, 0, 0.1, 0.2], counts: [4, 21, 15] } },
          totalReturn: { p05: -0.04, p50: 0.04, p95: 0.16 },
        },
      },
      seed: 17,
    },
    overfitting: { deflatedSharpe: 0.86, pbo: 0.12, trials: 9 },
    paramSensitivity: {
      axes: ['emaFast', 'emaSlow'],
      grid: [
        { coords: [0, 0], params: { emaFast: 8, emaSlow: 21 }, value: 0.8 },
        { coords: [0, 1], params: { emaFast: 8, emaSlow: 26 }, value: 0.7 },
      ],
      metric: 'sharpeRatio',
      plateauScore: 0.78,
      shape: [1, 2],
    },
    trials: 9,
    walkForward: {
      folds: [
        { foldIndex: 0, is: { sharpeRatio: 1.4 }, isRange: [1_719_792_000, 1_719_795_600], oos: { sharpeRatio: 0.9 }, oosRange: [1_719_795_600, 1_719_799_200], params: { emaFast: 8 } },
      ],
      isMetric: 'sharpeRatio',
      oosConsistency: 0.75,
      window: 'rolling',
    },
  },
}

export interface ApiFixtureState {
  createdBodies: unknown[]
  deletedReport: boolean
  requests: string[]
  sseRecoveryIds: Set<string>
  streamRequests: number
}

async function installApiFixtures(page: Page): Promise<ApiFixtureState> {
  const state: ApiFixtureState = {
    createdBodies: [],
    deletedReport: false,
    requests: [],
    sseRecoveryIds: new Set(),
    streamRequests: 0,
  }

  await page.route((url) => url.pathname.startsWith('/api/'), async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    const path = url.pathname
    const method = request.method()
    state.requests.push(`${method} ${path}`)

    const json = (body: unknown, status = 200) => route.fulfill({
      body: JSON.stringify(body),
      contentType: 'application/json',
      status,
    })

    if (method === 'GET' && path === '/api/health') {
      return json({
        adapterReady: true,
        baseUrl: null,
        credentials: { apiKey: false, apiSecret: false },
        detail: 'Research adapter ready',
        environment: 'E2E_RESEARCH',
        mode: 'backtest',
        status: 'ok',
        venue: 'swappable-adapter',
      })
    }
    if (method === 'GET' && path === '/api/risk/workspace') return json(riskWorkspaceFixture)
    if (method === 'GET' && path === '/api/risk/reports') return json({ schemaVersion: 1, reports: [{ reportId: rawRiskReportFixture.reportId, runId: rawRiskReportFixture.runId, activationStatus: rawRiskReportFixture.activationStatus, generatedAtMs: rawRiskReportFixture.generatedAtMs, path: 'visual-fixture.risk.json', totalDecisions: 3, clipCount: 1, rejectCount: 1 }] })
    if (method === 'GET' && path === '/api/risk/report') return json(rawRiskReportFixture)
    if (method === 'GET' && path === '/api/backtests/strategies') return json({ strategies: [strategy, runtimeStrategy] })
    if (method === 'GET' && path === '/api/strategies/local') return json({ schemaVersion: 2, strategies: [] })
    if (method === 'GET' && path === '/api/strategies/local/runs') return json({ runs: [] })
    if (method === 'GET' && path === '/api/backtests/playground/defaults') return json({ cost: { commissionBps: 4, slippageBps: 2 }, execution: { matchingMode: 'bar' }, futures: null, intervals: ['1m', '5m', '15m', '1h', '4h', '1d'], market: 'spot', profile: 'research', risk: { maxPositionPercent: 25 } })
    if (method === 'GET' && path === '/api/market-data/l1/datasets') return json({ datasets: [l1Dataset] })
    if (method === 'GET' && path === '/api/backtests/analysis/datasets') {
      return json({ datasets: [...datasetItems, csvDataset, l1Dataset, rawDataset, hftDataset], inventory })
    }
    if (method === 'GET' && path === '/api/backtests/analysis/runs') return json({ runs: state.deletedReport ? [] : [reportSummary] })
    if (method === 'GET' && path === '/api/backtests/analysis/run') return json(analysisReport)
    if (method === 'DELETE' && path === '/api/backtests/analysis/run') {
      state.deletedReport = true
      return json({ deleted: true, name: reportSummary.name, path: reportPath })
    }
    if (method === 'GET' && path === '/api/market-data/l1/collector') {
      return json({
        lastError: '', lastEventNs: 0, outputRoot: '', receiveSequence: 12, reconnects: 0,
        segmentId: 'segment-e2e', sessionId: 'session-e2e', status: 'running',
        watchlist: ['BTCUSDT'], writerError: '', writerQueueDepth: 0,
      })
    }
    if (method === 'GET' && path === '/api/backtests') {
      return json({ items: [{ backtestId: 'completed-task', createdAt: 1_720_520_000, message: '研究完成', progress: 100, reportPath, status: 'completed' }] })
    }
    if (method === 'POST' && (path === '/api/backtests' || path === '/api/backtests/validate')) {
      state.createdBodies.push(request.postDataJSON())
      const backtestId = path.endsWith('/validate') ? 'validation-task-e2e' : 'experiment-task-e2e'
      return json({ backtestId, configSnapshotId: 'snapshot-e2e', progress: 0, reportPath, status: 'queued' })
    }
    const statusMatch = path.match(/^\/api\/backtests\/([^/]+)\/status$/)
    if (method === 'GET' && statusMatch) {
      const backtestId = decodeURIComponent(statusMatch[1])
      const recovering = state.sseRecoveryIds.has(backtestId) && state.streamRequests < 3
      return json({
        backtestId,
        message: recovering ? '正在计算研究指标' : '研究完成',
        processedBars: recovering ? 60 : 100,
        progress: recovering ? 60 : 100,
        reportPath,
        status: recovering ? 'simulating' : 'completed',
        totalBars: 100,
      })
    }
    const streamMatch = path.match(/^\/api\/backtests\/([^/]+)\/stream$/)
    if (method === 'GET' && streamMatch) {
      const backtestId = decodeURIComponent(streamMatch[1])
      state.streamRequests += 1
      const progress = { backtestId, message: '完成 60%', processedBars: 60, progress: 60, timestamp: '2026-07-12T10:00:01Z', totalBars: 100, type: 'progress' }
      const metric = { backtestId, equity: 10_120, maxDrawdownPercent: -0.02, returnPercent: 0.012, timestamp: '2026-07-12T10:00:02Z', totalTrades: 2, type: 'metric' }
      const completed = { backtestId, reportId: 'alpha-report', reportPath, timestamp: '2026-07-12T10:00:03Z', type: 'completed' }
      const events = state.sseRecoveryIds.has(backtestId) && state.streamRequests <= 2
        ? [progress]
        : state.sseRecoveryIds.has(backtestId)
          ? [progress, metric, completed]
          : [completed]
      return route.fulfill({
        body: events.map((event) => `data: ${JSON.stringify(event)}\n\n`).join(''),
        contentType: 'text/event-stream',
        headers: { 'Cache-Control': 'no-cache' },
        status: 200,
      })
    }
    if (method === 'DELETE' && /^\/api\/backtests\/[^/]+$/.test(path)) {
      return json({ backtestId: path.split('/').at(-1), deleted: true })
    }
    if (method === 'POST' && path.endsWith('/cancel')) {
      return json({ backtestId: path.split('/').at(-2), status: 'cancelled' })
    }

    return json({ code: 'E2E_FIXTURE_MISSING', detail: `${method} ${path}` }, 404)
  })

  return state
}

export const test = base.extend<{ api: ApiFixtureState }>({
  api: async ({ page }, runFixture) => {
    const consoleProblems: string[] = []
    const failedResponses: string[] = []
    const networkFailures: string[] = []
    const pageErrors: string[] = []
    page.on('console', (message) => {
      if (message.type() === 'error' || message.type() === 'warning') {
        consoleProblems.push(`${message.type()}: ${message.text()}`)
      }
    })
    page.on('pageerror', (error) => pageErrors.push(error.message))
    page.on('requestfailed', (request) => {
      const failure = request.failure()?.errorText || 'unknown failure'
      if (failure !== 'net::ERR_ABORTED') networkFailures.push(`${request.method()} ${request.url()}: ${failure}`)
    })
    page.on('response', (response) => {
      if (response.status() >= 400) failedResponses.push(`${response.status()} ${response.url()}`)
    })
    const state = await installApiFixtures(page)
    await runFixture(state)
    expect(consoleProblems).toEqual([])
    expect(failedResponses).toEqual([])
    expect(networkFailures).toEqual([])
    expect(pageErrors).toEqual([])
  },
})

export { expect, reportPath }
