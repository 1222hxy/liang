import type { JsonValue } from './api'

export type TradingMode = 'backtest' | 'demo' | 'live' | string

export interface HealthResponse {
  adapterReady: boolean
  baseUrl: string | null
  credentials: {
    apiKey: boolean
    apiSecret: boolean
  }
  detail?: string
  environment: string
  mode: TradingMode
  status: 'ok' | 'configuration_error' | string
  venue: string
}

export interface BacktestStrategy {
  description: string
  id: string
  interface: string
  market: string
  name: string
  parameterLabel: string
  parameterSetId: string
}

export interface StrategiesResponse {
  strategies: BacktestStrategy[]
}

export interface LocalStrategySyntaxError {
  column: number | null
  line: number | null
  message: string
}

export interface BundleParameterSpec {
  choices?: string[]
  default: JsonValue
  description?: string
  maxLength?: number
  maximum?: number
  minLength?: number
  minimum?: number
  step?: number
  title: string
  type: 'integer' | 'number' | 'boolean' | 'string' | 'enum'
}

export interface BundleManifest {
  description: string
  id: string
  interface: 'ctx-v1'
  market: { default: 'spot' | 'futures'; supported: Array<'spot' | 'futures'> }
  name: string
  parameters: Record<string, BundleParameterSpec>
  risk: {
    clipPolicy: 'auto' | 'all_or_none'
    mode: 'dynamic' | 'guardrail_only'
  }
  schema: 'liang.strategy-bundle'
  schemaVersion: 1
  timeframes: { default: string; supported: string[] }
  universe: { configurable: boolean; default: string[]; maxSize: number; minSize: number }
}

export interface LocalStrategy {
  bundlePath?: string
  bundleSha256?: string
  declaredUniverse: string[]
  diagnostics?: Array<Record<string, unknown>>
  docstring: string
  id: string
  interface?: string
  manifest?: BundleManifest | null
  modifiedAt: string | null
  name: string
  path: string
  sizeBytes: number
  sourceSha256: string
  sourceKind?: 'bundle' | 'legacy-file'
  strategyId?: string
  strategyConfig?: Record<string, JsonValue>
  syntaxError: LocalStrategySyntaxError | null
  syntaxOk: boolean
  ready?: boolean
}

export interface LocalStrategiesResponse {
  schemaVersion: 2
  strategies: LocalStrategy[]
}

export interface BacktestConfigSnapshot {
  [key: string]: JsonValue | undefined
  capital?: Record<string, JsonValue>
  cost?: Record<string, JsonValue>
  dataset?: Record<string, JsonValue>
  execution?: Record<string, JsonValue>
  futures?: Record<string, JsonValue>
  id?: string
  risk?: Record<string, JsonValue>
  strategy?: Record<string, JsonValue>
  validation?: Record<string, JsonValue>
}

export interface CreateBacktestRequest {
  configSnapshot: BacktestConfigSnapshot
  defaultsProfile?: string
  name?: string
  quick?: boolean
}

export interface PlaygroundDefaults {
  cost: Record<string, number>
  execution: Record<string, JsonValue>
  futures: Record<string, JsonValue> | null
  intervals: KlineInterval[]
  market: 'spot' | 'futures'
  profile: string
  risk: Record<string, number>
}

export interface StrategyRunAttempt {
  bundlePath?: string
  bundleSha256?: string
  createdAt: string
  dataOrigin?: string | null
  defaultsProfile?: string | null
  draft: boolean
  error?: { message?: string; errorType?: string; traceback?: string } | null
  initialCapital: number
  interval: string
  leverage?: number | null
  marketType: string
  range: { start: string; end: string }
  reportPath?: string
  runId: string
  runKind: string
  scenarioKey: string
  sourceMtime?: string | null
  sourcePath: string
  sourceSha256: string
  strategyId?: string
  status: string
  summary?: AnalysisReportSummary | null
  symbol: string
  taskId: string
  updatedAt: string
}

export interface StrategyRunsResponse { runs: StrategyRunAttempt[] }

export type BacktestStatus =
  | 'queued'
  | 'loading'
  | 'simulating'
  | 'validating'
  | 'finalizing'
  | 'completed'
  | 'failed'
  | 'cancelled'
  | string

export interface BacktestTaskCreated {
  backtestId: string
  configSnapshotId: string
  progress: number
  reportPath: string
  status: BacktestStatus
}

export interface BacktestTaskSummary {
  backtestId: string
  createdAt: number
  message: string
  progress: number
  reportPath: string
  status: BacktestStatus
}

export interface BacktestsResponse {
  items: BacktestTaskSummary[]
}

export interface BacktestTaskStatusResponse {
  backtestId: string
  message: string
  processedBars: number
  progress: number
  reportPath: string
  status: BacktestStatus
  totalBars: number
}

export interface BacktestCancelResponse {
  backtestId: string
  status: BacktestStatus
}

export interface BacktestDeleteResponse {
  backtestId: string
  deleted: boolean
}

interface BacktestEventBase {
  backtestId: string
  timestamp: string
  type: string
}

export interface BacktestProgressEvent extends BacktestEventBase {
  message: string
  processedBars: number
  progress: number
  totalBars: number
  type: 'progress'
}

export interface BacktestLogEvent extends BacktestEventBase {
  level: 'debug' | 'info' | 'warning' | 'error' | string
  message: string
  type: 'log'
}

export interface BacktestTradeEvent extends BacktestEventBase {
  fee: number
  fillPrice: number
  quantity: number
  side: string
  signalPrice: number
  slippageCost: number
  symbol: string
  type: 'trade'
}

export interface BacktestMetricEvent extends BacktestEventBase {
  costToProfitRatio?: number
  deflatedSharpe?: number | null
  equity: number
  maxDrawdownPercent: number
  pbo?: number | null
  returnPercent: number
  totalFees?: number
  totalSlippageCost?: number
  totalTrades: number
  type: 'metric'
}

export interface BacktestCompletedEvent extends BacktestEventBase {
  reportId: string
  reportPath: string
  type: 'completed'
}

export interface BacktestErrorEvent extends BacktestEventBase {
  column?: number | null
  errorType?: string
  line?: number | null
  message: string
  missingRanges?: number[][]
  traceback?: string
  type: 'error'
}

export interface BacktestUnknownEvent extends BacktestEventBase {
  [key: string]: unknown
}

export type BacktestEvent =
  | BacktestProgressEvent
  | BacktestLogEvent
  | BacktestTradeEvent
  | BacktestMetricEvent
  | BacktestCompletedEvent
  | BacktestErrorEvent
  | BacktestUnknownEvent

export interface TimeRange {
  end: string | number
  start: string | number
}

export interface AnalysisRunSummary {
  bytes: number
  createdAt?: string | number | null
  finalCapital: number
  id: string
  initialCapital: number
  interval: string
  maxDrawdown: number
  mode: string
  modified: number
  name: string
  parameterLabel: string
  parameterSetId: string
  path: string
  reliabilityScore?: number | null
  sharpeRatio?: number | null
  strategyId: string
  strategyName: string
  symbol: string
  timeRange: TimeRange
  totalFees: number
  totalReturn: number
  totalSlippage: number
  totalTradingCost: number
  tradeCount: number
  winRate?: number | null
}

export interface AnalysisRunsResponse {
  runs: AnalysisRunSummary[]
}

export interface AnalysisReportSummary extends Record<string, unknown> {
  finalCapital: number
  initialCapital: number
  maxDrawdown: number
  totalReturn: number
  tradeCount: number
}

export interface AnalysisSeriesPoint extends Record<string, unknown> {
  time: number
  value: number
}

export type AnalysisCustomSeries = Record<string, AnalysisSeriesPoint[]>

export interface AnalysisReportSeries extends Record<string, unknown> {
  custom?: AnalysisCustomSeries
}

export interface AnalysisReport extends Record<string, unknown> {
  configSnapshot: BacktestConfigSnapshot
  createdAt?: string | number
  generatedAt?: string | number
  reportId: string
  riskCapabilityStatus?: string
  riskEnforcementStatus?: 'enforced' | 'unavailable' | 'invalid'
  riskEvidence?: Record<string, unknown> | null
  riskEvidenceError?: string
  runtime?: {
    approximations: string[]
    bundleSha256: string
    driver: Record<string, JsonValue>
    environmentFingerprint: Record<string, JsonValue> | null
    runConfig: Record<string, JsonValue> | null
  }
  events?: Array<Record<string, unknown>>
  series?: AnalysisReportSeries
  source: Record<string, unknown>
  strategy: Record<string, unknown>
  summary: AnalysisReportSummary
  trades?: Array<Record<string, unknown>>
}

export type KlineInterval = '1m' | '5m' | '15m' | '1h' | '4h' | '1d'

export interface DatasetItem extends Record<string, unknown> {
  bars?: number
  bytes?: number
  completeness?: number
  datasetVersion?: string
  duplicateBars?: number
  endNs?: number | null
  error?: string | null
  exchange?: string
  firstTime?: number | string | null
  gapCount?: number
  interval?: string
  kind?: string
  lastTime?: number | string | null
  marketType?: string
  missingBars?: number
  modified?: number
  name: string
  ohlcAnomalies?: number
  path: string
  priceAnomalies?: number
  qualityScore?: number
  rows?: number
  source?: string
  startNs?: number | null
  status?: string
  symbol?: string
  volumeAnomalies?: number
}

export interface DatasetInventory {
  binanceKlines: DatasetItem[]
  csvKlines: DatasetItem[]
  hftDatasets: DatasetItem[]
  l1Datasets: DatasetItem[]
  rawFeeds: DatasetItem[]
  warehouseBars: DatasetItem[]
}

export interface DatasetsResponse {
  datasets: DatasetItem[]
  inventory: DatasetInventory
}

export interface GenerateAnalysisSampleRequest {
  customStrategy?: Record<string, JsonValue> | null
  endDate?: string
  initialCapital?: number
  interval?: KlineInterval
  startDate?: string
  strategies?: string[]
  symbol?: string
  useBinanceData?: boolean
}

export interface GenerateAnalysisSampleResponse {
  created: AnalysisRunSummary[]
  fallbackReason: string | null
  interval: string
  mode: string
  symbol: string
  timeRange: TimeRange
}

export interface UploadCsvRequest {
  content: string
  exchange?: string
  fileName?: string
  interval?: KlineInterval
  marketType?: string
  symbol?: string
}

export interface UploadCsvResponse extends Record<string, unknown> {
  dataset: DatasetItem
  fieldMapping: Record<string, string>
  inventory: DatasetInventory
  preview: Array<Record<string, unknown>>
  rowCount: number
}

export interface PrepareDataRequest {
  endDate?: string
  interval?: KlineInterval
  startDate?: string
  symbol?: string
}

export interface BarWarehouseSyncRequest {
  endTime?: string | number
  market: 'spot' | 'futures'
  mode: 'increment' | 'backfill'
  startTime: string | number
  symbol: string
}

export interface PreparedDataFile extends Record<string, unknown> {
  bars: number
  bytes: number
  date: string
  modified: number
  name: string
  path: string
}

export interface PrepareDataResponse extends Record<string, unknown> {
  barCount: number
  fileCount: number
  files: PreparedDataFile[]
  interval: string
  inventory: DatasetInventory
  mode: string
  symbol: string
  timeRange: TimeRange
}

export interface DeleteAnalysisRunResponse {
  deleted: boolean
  name: string
  path: string
}

export type AnalysisExportFormat = 'json' | 'csv'

export interface L1DatasetsResponse {
  datasets: DatasetItem[]
}

export interface L1DatasetValidateRequest {
  endNs?: number | null
  startNs?: number | null
  symbol?: string
}

export interface L1Gap extends Record<string, unknown> {
  endNs?: number
  reason?: string
  startNs?: number
}

export interface L1DatasetValidation extends Record<string, unknown> {
  errors: string[]
  files: number
  gaps: L1Gap[]
  rows: number
  schemaVersion: string
  status: 'Ready' | 'Incomplete' | 'Error' | string
  symbol: string
}

export interface L1CollectorStatus extends Record<string, unknown> {
  lastError: string
  lastEventNs: number
  outputRoot: string
  receiveSequence: number
  reconnects: number
  segmentId: string
  sessionId: string
  status: string
  watchlist: string[]
  writerError: string
  writerQueueDepth: number
}

export interface L1WatchlistRequest {
  symbols: string[]
}

export interface L1WatchlistResponse {
  symbols: string[]
}
