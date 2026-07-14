import {
  analysisReportSchema,
  analysisRunsResponseSchema,
  backtestCancelResponseSchema,
  backtestDeleteResponseSchema,
  backtestTaskCreatedSchema,
  backtestTaskStatusSchema,
  backtestsResponseSchema,
  datasetsResponseSchema,
  deleteAnalysisRunResponseSchema,
  generateAnalysisSampleResponseSchema,
  healthResponseSchema,
  l1CollectorStatusSchema,
  l1DatasetValidationSchema,
  l1DatasetsResponseSchema,
  l1WatchlistResponseSchema,
  localStrategiesResponseSchema,
  playgroundDefaultsSchema,
  prepareDataResponseSchema,
  riskWorkspaceResponseSchema,
  rawRiskReportSchema,
  riskReportsResponseSchema,
  strategiesResponseSchema,
  strategyRunsResponseSchema,
  uploadCsvResponseSchema,
} from '@/schemas'
import type {
  AnalysisExportFormat,
  BarWarehouseSyncRequest,
  CreateBacktestRequest,
  GenerateAnalysisSampleRequest,
  L1DatasetValidateRequest,
  L1WatchlistRequest,
  PrepareDataRequest,
  UploadCsvRequest,
} from '@/types'
import { apiDelete, apiDownload, apiGet, apiPost, apiPut } from './client'

export const healthApi = {
  get: (signal?: AbortSignal) => apiGet('/api/health', healthResponseSchema, undefined, signal),
}

export const riskApi = {
  workspace: (signal?: AbortSignal) => apiGet('/api/risk/workspace', riskWorkspaceResponseSchema, undefined, signal),
  reports: (signal?: AbortSignal) => apiGet('/api/risk/reports', riskReportsResponseSchema, undefined, signal),
  report: (path: string, signal?: AbortSignal) => apiGet('/api/risk/report', rawRiskReportSchema, { path }, signal),
}

export const backtestsApi = {
  list: (signal?: AbortSignal) => apiGet('/api/backtests', backtestsResponseSchema, undefined, signal),
  strategies: (signal?: AbortSignal) => apiGet('/api/backtests/strategies', strategiesResponseSchema, undefined, signal),
  localStrategies: (signal?: AbortSignal) => apiGet('/api/strategies/local', localStrategiesResponseSchema, undefined, signal),
  playgroundDefaults: (market: 'spot' | 'futures', signal?: AbortSignal) => apiGet('/api/backtests/playground/defaults', playgroundDefaultsSchema, { market }, signal),
  strategyRuns: (identity: string, bundle: boolean, signal?: AbortSignal) => apiGet('/api/strategies/local/runs', strategyRunsResponseSchema, bundle ? { strategyId: identity } : { sourcePath: identity }, signal),
  create: (request: CreateBacktestRequest, signal?: AbortSignal) => apiPost('/api/backtests', request, backtestTaskCreatedSchema, signal),
  validate: (request: CreateBacktestRequest, signal?: AbortSignal) => apiPost('/api/backtests/validate', request, backtestTaskCreatedSchema, signal),
  status: (id: string, signal?: AbortSignal) => apiGet(`/api/backtests/${encodeURIComponent(id)}/status`, backtestTaskStatusSchema, undefined, signal),
  result: (id: string, signal?: AbortSignal) => apiGet(`/api/backtests/${encodeURIComponent(id)}/result`, analysisReportSchema, undefined, signal),
  cancel: (id: string, signal?: AbortSignal) => apiPost(`/api/backtests/${encodeURIComponent(id)}/cancel`, undefined, backtestCancelResponseSchema, signal),
  delete: (id: string, signal?: AbortSignal) => apiDelete(`/api/backtests/${encodeURIComponent(id)}`, backtestDeleteResponseSchema, undefined, signal),
}

export const analysisApi = {
  runs: (signal?: AbortSignal) => apiGet('/api/backtests/analysis/runs', analysisRunsResponseSchema, undefined, signal),
  run: (path: string, signal?: AbortSignal) => apiGet('/api/backtests/analysis/run', analysisReportSchema, { path }, signal),
  datasets: (signal?: AbortSignal) => apiGet('/api/backtests/analysis/datasets', datasetsResponseSchema, undefined, signal),
  generateSample: (request: GenerateAnalysisSampleRequest, signal?: AbortSignal) => apiPost('/api/backtests/analysis/generate-sample', request, generateAnalysisSampleResponseSchema, signal),
  uploadCsv: (request: UploadCsvRequest, signal?: AbortSignal) => apiPost('/api/backtests/analysis/upload-csv', request, uploadCsvResponseSchema, signal),
  prepareData: (request: PrepareDataRequest, signal?: AbortSignal) => apiPost('/api/backtests/analysis/prepare-data', request, prepareDataResponseSchema, signal),
  deleteRun: (path: string, signal?: AbortSignal) => apiDelete('/api/backtests/analysis/run', deleteAnalysisRunResponseSchema, { path }, signal),
  exportRun: (path: string, format: AnalysisExportFormat, signal?: AbortSignal) => apiDownload('/api/backtests/analysis/export', { path, format }, signal),
}

export const l1Api = {
  datasets: (signal?: AbortSignal) => apiGet('/api/market-data/l1/datasets', l1DatasetsResponseSchema, undefined, signal),
  validate: (request: L1DatasetValidateRequest, signal?: AbortSignal) => apiPost('/api/market-data/l1/validate', request, l1DatasetValidationSchema, signal),
  collector: (signal?: AbortSignal) => apiGet('/api/market-data/l1/collector', l1CollectorStatusSchema, undefined, signal),
  updateWatchlist: (request: L1WatchlistRequest, signal?: AbortSignal) => apiPut('/api/market-data/l1/collector/watchlist', request, l1WatchlistResponseSchema, signal),
}

export const barsApi = {
  sync: (request: BarWarehouseSyncRequest, signal?: AbortSignal) => apiPost('/api/market-data/bars/sync', request, backtestTaskCreatedSchema, signal),
}
