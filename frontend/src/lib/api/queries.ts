import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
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
import { analysisApi, backtestsApi, barsApi, healthApi, l1Api, riskApi } from './endpoints'

export const queryKeys = {
  health: ['health'] as const,
  riskWorkspace: ['risk', 'workspace'] as const,
  riskReports: ['risk', 'reports'] as const,
  riskReport: (path: string) => ['risk', 'report', path] as const,
  strategies: ['backtests', 'strategies'] as const,
  localStrategies: ['strategies', 'local'] as const,
  playgroundDefaults: (market: string) => ['backtests', 'playground-defaults', market] as const,
  strategyRuns: (identity: string) => ['strategies', 'local', identity, 'runs'] as const,
  backtests: ['backtests'] as const,
  backtestStatus: (id: string) => ['backtests', id, 'status'] as const,
  backtestResult: (id: string) => ['backtests', id, 'result'] as const,
  analysisRuns: ['analysis', 'runs'] as const,
  analysisRun: (path: string) => ['analysis', 'run', path] as const,
  datasets: ['analysis', 'datasets'] as const,
  l1Datasets: ['l1', 'datasets'] as const,
  l1Collector: ['l1', 'collector'] as const,
}

const terminalBacktestStatuses = new Set(['completed', 'failed', 'cancelled'])

export function useHealthQuery() {
  return useQuery({ queryKey: queryKeys.health, queryFn: ({ signal }) => healthApi.get(signal), refetchInterval: 30_000 })
}

export function useRiskWorkspaceQuery() {
  return useQuery({ queryKey: queryKeys.riskWorkspace, queryFn: ({ signal }) => riskApi.workspace(signal), refetchInterval: 15_000 })
}

export function useRiskReportsQuery() {
  return useQuery({ queryKey: queryKeys.riskReports, queryFn: ({ signal }) => riskApi.reports(signal), refetchInterval: 15_000 })
}

export function useRiskReportQuery(path: string, enabled = true) {
  return useQuery({ queryKey: queryKeys.riskReport(path), queryFn: ({ signal }) => riskApi.report(path, signal), enabled: enabled && Boolean(path) })
}

export function useStrategiesQuery() {
  return useQuery({ queryKey: queryKeys.strategies, queryFn: ({ signal }) => backtestsApi.strategies(signal) })
}

export function useLocalStrategiesQuery() {
  return useQuery({
    queryKey: queryKeys.localStrategies,
    queryFn: ({ signal }) => backtestsApi.localStrategies(signal),
    refetchInterval: 10_000,
    refetchOnWindowFocus: true,
  })
}

export function usePlaygroundDefaultsQuery(market: 'spot' | 'futures') {
  return useQuery({ queryKey: queryKeys.playgroundDefaults(market), queryFn: ({ signal }) => backtestsApi.playgroundDefaults(market, signal) })
}

export function useStrategyRunsQuery(identity: string, bundle = false) {
  return useQuery({ queryKey: queryKeys.strategyRuns(identity), queryFn: ({ signal }) => backtestsApi.strategyRuns(identity, bundle, signal), enabled: Boolean(identity) })
}

export function useBacktestsQuery() {
  return useQuery({ queryKey: queryKeys.backtests, queryFn: ({ signal }) => backtestsApi.list(signal), refetchInterval: 5_000 })
}

export function useBacktestStatusQuery(id: string, enabled = true) {
  return useQuery({
    queryKey: queryKeys.backtestStatus(id),
    queryFn: ({ signal }) => backtestsApi.status(id, signal),
    enabled: enabled && Boolean(id),
    refetchInterval: (query) => terminalBacktestStatuses.has(query.state.data?.status || '') ? false : 2_000,
  })
}

export function useBacktestResultQuery(id: string, enabled = true) {
  return useQuery({ queryKey: queryKeys.backtestResult(id), queryFn: ({ signal }) => backtestsApi.result(id, signal), enabled: enabled && Boolean(id) })
}

export function useCreateBacktestMutation() {
  const client = useQueryClient()
  return useMutation({ mutationFn: (request: CreateBacktestRequest) => backtestsApi.create(request), onSuccess: () => client.invalidateQueries({ queryKey: queryKeys.backtests }) })
}

export function useCreateValidationMutation() {
  const client = useQueryClient()
  return useMutation({ mutationFn: (request: CreateBacktestRequest) => backtestsApi.validate(request), onSuccess: () => client.invalidateQueries({ queryKey: queryKeys.backtests }) })
}

export function useCancelBacktestMutation() {
  const client = useQueryClient()
  return useMutation({ mutationFn: (id: string) => backtestsApi.cancel(id), onSuccess: (_, id) => { void client.invalidateQueries({ queryKey: queryKeys.backtests }); void client.invalidateQueries({ queryKey: queryKeys.backtestStatus(id) }) } })
}

export function useDeleteBacktestMutation() {
  const client = useQueryClient()
  return useMutation({ mutationFn: (id: string) => backtestsApi.delete(id), onSuccess: () => client.invalidateQueries({ queryKey: queryKeys.backtests }) })
}

export function useAnalysisRunsQuery() {
  return useQuery({ queryKey: queryKeys.analysisRuns, queryFn: ({ signal }) => analysisApi.runs(signal) })
}

export function useAnalysisRunQuery(path: string, enabled = true) {
  return useQuery({ queryKey: queryKeys.analysisRun(path), queryFn: ({ signal }) => analysisApi.run(path, signal), enabled: enabled && Boolean(path) })
}

export function useDatasetsQuery() {
  return useQuery({ queryKey: queryKeys.datasets, queryFn: ({ signal }) => analysisApi.datasets(signal) })
}

export function useGenerateAnalysisSampleMutation() {
  const client = useQueryClient()
  return useMutation({ mutationFn: (request: GenerateAnalysisSampleRequest) => analysisApi.generateSample(request), onSuccess: () => client.invalidateQueries({ queryKey: queryKeys.analysisRuns }) })
}

export function useUploadCsvMutation() {
  const client = useQueryClient()
  return useMutation({ mutationFn: (request: UploadCsvRequest) => analysisApi.uploadCsv(request), onSuccess: () => client.invalidateQueries({ queryKey: queryKeys.datasets }) })
}

export function usePrepareDataMutation() {
  const client = useQueryClient()
  return useMutation({ mutationFn: (request: PrepareDataRequest) => analysisApi.prepareData(request), onSuccess: () => client.invalidateQueries({ queryKey: queryKeys.datasets }) })
}

export function useBarWarehouseSyncMutation() {
  return useMutation({ mutationFn: (request: BarWarehouseSyncRequest) => barsApi.sync(request) })
}

export function useDeleteAnalysisRunMutation() {
  const client = useQueryClient()
  return useMutation({ mutationFn: (path: string) => analysisApi.deleteRun(path), onSuccess: () => client.invalidateQueries({ queryKey: queryKeys.analysisRuns }) })
}

export function useExportAnalysisMutation() {
  return useMutation({ mutationFn: ({ path, format }: { path: string; format: AnalysisExportFormat }) => analysisApi.exportRun(path, format) })
}

export function useL1DatasetsQuery() {
  return useQuery({ queryKey: queryKeys.l1Datasets, queryFn: ({ signal }) => l1Api.datasets(signal) })
}

export function useL1CollectorQuery() {
  return useQuery({ queryKey: queryKeys.l1Collector, queryFn: ({ signal }) => l1Api.collector(signal), refetchInterval: 10_000, retry: false })
}

export function useValidateL1DatasetMutation() {
  return useMutation({ mutationFn: (request: L1DatasetValidateRequest) => l1Api.validate(request) })
}

export function useUpdateL1WatchlistMutation() {
  const client = useQueryClient()
  return useMutation({ mutationFn: (request: L1WatchlistRequest) => l1Api.updateWatchlist(request), onSuccess: () => client.invalidateQueries({ queryKey: queryKeys.l1Collector }) })
}
