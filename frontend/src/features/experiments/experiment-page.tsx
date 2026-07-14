import { zodResolver } from '@hookform/resolvers/zod'
import { ArrowLeft, ArrowRight, Check, Database, FlaskConical, Settings2 } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { type Resolver, useForm } from 'react-hook-form'
import { useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import { toast } from 'sonner'
import { z } from 'zod'
import { PageHeader } from '@/components/layout/page-header'
import { WorkspacePage } from '@/components/layout/workspace-page'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Separator } from '@/components/ui/separator'
import { Switch } from '@/components/ui/switch'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Textarea } from '@/components/ui/textarea'
import { useCreateBacktestMutation, useCreateValidationMutation, useDatasetsQuery, useLocalStrategiesQuery, useStrategiesQuery } from '@/lib/api'
import { cn } from '@/lib/utils'
import type { BacktestConfigSnapshot, BacktestStrategy, DatasetItem, LocalStrategy } from '@/types'

export const experimentSchema = z.object({
  name: z.string().trim().min(2, '请输入实验名称。').max(80),
  taskType: z.enum(['backtest', 'validation']),
  strategyMode: z.enum(['preset', 'local', 'inline']),
  strategyId: z.string().trim(),
  sourcePath: z.string(),
  scriptName: z.string(),
  scriptSource: z.string(),
  primarySymbol: z.string().trim().min(2).transform((value) => value.toUpperCase()),
  universe: z.string(),
  interval: z.enum(['1m', '5m', '15m', '1h', '4h', '1d']),
  startDate: z.string().min(1, '请选择开始日期。'),
  endDate: z.string().min(1, '请选择结束日期。'),
  dataSource: z.enum(['mock', 'warehouse', 'binance-download', 'local-kline', 'l1-parquet']),
  marketType: z.enum(['spot', 'futures']),
  datasetPath: z.string(),
  l1DatasetPath: z.string(),
  allowIncompleteData: z.boolean(),
  initialCapital: z.coerce.number().positive('初始资金必须大于 0。'),
  makerFee: z.coerce.number().min(0).max(0.1),
  takerFee: z.coerce.number().min(0).max(0.1),
  slippage: z.coerce.number().min(0).max(0.1),
  maxDrawdown: z.coerce.number().min(0).max(1),
  leverage: z.coerce.number().min(1).max(125),
  submitLatencyMs: z.coerce.number().min(0).max(60_000),
  cancelLatencyMs: z.coerce.number().min(0).max(60_000),
  visibleQueueMultiplier: z.coerce.number().min(0.1).max(10),
  validationFolds: z.coerce.number().int().min(1).max(10),
  validationWindow: z.enum(['rolling', 'expanding']),
  validationPurgeBars: z.coerce.number().int().min(0).max(1000),
  validationEmbargoBars: z.coerce.number().int().min(0).max(1000),
  monteCarloIterations: z.coerce.number().int().min(2).max(2000),
  monteCarloSeed: z.coerce.number().int().min(0).max(2_147_483_647),
  pboBlocks: z.coerce.number().int().min(2).max(32),
}).superRefine((values, context) => {
  if (values.strategyMode === 'preset' && !values.strategyId) context.addIssue({ code: 'custom', path: ['strategyId'], message: '请选择策略。' })
  if (new Date(values.endDate) < new Date(values.startDate)) context.addIssue({ code: 'custom', path: ['endDate'], message: '结束日期不能早于开始日期。' })
  if (values.strategyMode === 'local' && !values.sourcePath) context.addIssue({ code: 'custom', path: ['sourcePath'], message: '请选择本地策略。' })
  if (values.strategyMode === 'inline' && !values.scriptSource.includes('handle_data')) context.addIssue({ code: 'custom', path: ['scriptSource'], message: '脚本需要定义 handle_data。' })
  if (values.dataSource === 'l1-parquet' && !values.l1DatasetPath) context.addIssue({ code: 'custom', path: ['l1DatasetPath'], message: '请选择 L1 数据集。' })
  if (values.dataSource === 'local-kline' && !values.datasetPath) context.addIssue({ code: 'custom', path: ['datasetPath'], message: '请选择已有 K 线数据集。' })
  if (values.dataSource === 'l1-parquet' && values.taskType === 'validation') context.addIssue({ code: 'custom', path: ['dataSource'], message: 'L1 观测回放暂不支持基于 K 线的稳健性验证。' })
})

export type ExperimentValues = z.infer<typeof experimentSchema>

interface CloneNavigationState {
  configSnapshot?: BacktestConfigSnapshot
  reportName?: string
}

const steps = [
  { title: '策略', description: '任务与决策逻辑', icon: FlaskConical },
  { title: '数据', description: '样本与数据边界', icon: Database },
  { title: '执行与风险', description: '成本、撮合与验证', icon: Settings2 },
  { title: '确认', description: '检查实验快照', icon: Check },
]

function isoDate(offsetDays = 0) {
  const date = new Date()
  date.setDate(date.getDate() + offsetDays)
  return date.toISOString().slice(0, 10)
}

const scriptTemplate = `def initialize(context):
    set_universe(["BTCUSDT"])

def handle_data(context, data):
    # 在这里编写策略决策；运行时负责订单、风控与审计。
    pass
`

function objectValue(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {}
}

function stringValue(value: unknown): string {
  return value === null || value === undefined ? '' : String(value)
}

function numberValue(value: unknown, fallback: number): number {
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : fallback
}

function datasetDate(value: unknown): string {
  if (value === null || value === undefined || value === '') return ''
  const numeric = Number(value)
  let date: Date
  if (Number.isFinite(numeric)) {
    const milliseconds = numeric > 1_000_000_000_000_000 ? numeric / 1_000_000 : numeric < 10_000_000_000 ? numeric * 1000 : numeric
    date = new Date(milliseconds)
  } else {
    date = new Date(String(value))
  }
  return Number.isFinite(date.getTime()) ? date.toISOString().slice(0, 10) : ''
}

function experimentSymbols(primarySymbol: string, universe: string) {
  const secondary = universe.split(/[,，\s]+/).map((item) => item.trim().toUpperCase()).filter(Boolean)
  return [...new Set([primarySymbol.trim().toUpperCase(), ...secondary])].filter(Boolean)
}

export function buildExperimentSnapshot(data: ExperimentValues, selectedStrategy?: BacktestStrategy, selectedL1Dataset?: DatasetItem, selectedLocalStrategy?: LocalStrategy): BacktestConfigSnapshot {
  const isL1 = data.dataSource === 'l1-parquet'
  const marketType = isL1 ? 'futures' : data.strategyMode === 'preset' && selectedStrategy?.market === 'futures' ? 'futures' : data.marketType
  const primarySymbol = (selectedL1Dataset?.symbol || data.primarySymbol).toUpperCase()
  const symbols = isL1 ? [primarySymbol] : experimentSymbols(primarySymbol, data.universe)
  const strategyName = data.strategyMode === 'local' ? selectedLocalStrategy?.name || data.sourcePath : data.strategyMode === 'inline' ? data.scriptName : selectedStrategy?.name || data.strategyId
  const bundleParams = Object.fromEntries(
    Object.entries(selectedLocalStrategy?.manifest?.parameters || {}).map(([name, spec]) => [name, spec.default]),
  )
  const snapshot: BacktestConfigSnapshot = {
    strategy: data.strategyMode === 'local'
      ? selectedLocalStrategy?.sourceKind === 'bundle'
        ? { strategyId: selectedLocalStrategy.strategyId || selectedLocalStrategy.id, strategyName, interface: 'ctx-v1', expectedBundleSha256: selectedLocalStrategy.bundleSha256 || selectedLocalStrategy.sourceSha256, market: marketType, params: bundleParams }
        : { strategyId: `local-${selectedLocalStrategy?.id || 'strategy'}`, strategyName, interface: 'script', market: marketType, params: { sourcePath: data.sourcePath, market: marketType, leverage: data.leverage, interface: 'script' } }
      : data.strategyMode === 'inline'
      ? { strategyId: 'script-strategy', strategyName, interface: 'script', market: marketType, params: { sourceCode: data.scriptSource, market: marketType, leverage: data.leverage, interface: 'script' } }
      : { strategyId: data.strategyId, strategyName, strategyVersion: 'v1', params: {} },
    dataset: {
      symbol: primarySymbol,
      symbols,
      timeframe: isL1 ? 'tick' : data.interval,
      startTime: data.startDate,
      endTime: data.endDate,
      dataSource: data.dataSource,
      marketType,
      allowIncompleteData: isL1 ? data.allowIncompleteData : false,
      ...(isL1 ? { datasetId: data.l1DatasetPath, dataPath: data.l1DatasetPath } : {}),
      ...(data.dataSource === 'local-kline' ? { datasetId: data.datasetPath, dataPath: data.datasetPath } : {}),
    },
    capital: { initialBalance: data.initialCapital, quoteCurrency: 'USDT', maxTotalExposurePercent: 1 },
    cost: { makerFeeRate: data.makerFee, takerFeeRate: data.takerFee, slippageModel: isL1 ? 'observed' : 'percent', buySlippageRate: isL1 ? 0 : data.slippage, sellSlippageRate: isL1 ? 0 : data.slippage },
    execution: isL1
      ? { matchingMode: 'l1_observed', signalPriceModel: 'market_event_or_bar_close', fillPriceModel: 'observed_bbo_and_trade', executionDelayBars: 0, submitLatencyMs: data.submitLatencyMs, cancelLatencyMs: data.cancelLatencyMs, visibleQueueMultiplier: data.visibleQueueMultiplier, positionMode: 'one_way', allowPartialFill: true }
      : { matchingMode: 'bar', signalPriceModel: 'current_close', fillPriceModel: 'next_open', executionDelayBars: 1, orderType: 'market', allowPartialFill: false },
    risk: { maxDrawdownStopPercent: data.maxDrawdown },
    futures: { leverage: data.leverage },
  }
  if (data.taskType === 'validation') {
    snapshot.validation = {
      folds: data.validationFolds,
      window: data.validationWindow,
      purgeBars: data.validationPurgeBars,
      embargoBars: data.validationEmbargoBars,
      monteCarloIterations: data.monteCarloIterations,
      monteCarloSeed: data.monteCarloSeed,
      pboBlocks: data.pboBlocks,
    }
  }
  return snapshot
}

function FieldError({ message }: { message?: string }) {
  return message ? <p className="text-xs text-destructive">{message}</p> : null
}

export function ExperimentPage() {
  const navigate = useNavigate()
  const location = useLocation()
  const submitLock = useRef(false)
  const [params] = useSearchParams()
  const strategiesQuery = useStrategiesQuery()
  const localStrategiesQuery = useLocalStrategiesQuery()
  const datasetsQuery = useDatasetsQuery()
  const createBacktest = useCreateBacktestMutation()
  const createValidation = useCreateValidationMutation()
  const requestedSourcePath = params.get('sourcePath') || ''
  const requestedDatasetPath = params.get('datasetPath') || ''
  const [step, setStep] = useState(params.get('step') === 'data' ? 1 : 0)
  const cloneState = location.state as CloneNavigationState | null
  const cloneSnapshot = cloneState?.configSnapshot
  const [cloneWarning, setCloneWarning] = useState('')
  const form = useForm<ExperimentValues>({
    resolver: zodResolver(experimentSchema) as Resolver<ExperimentValues>,
    defaultValues: {
      name: '策略研究实验',
      taskType: params.get('mode') === 'validation' ? 'validation' : 'backtest',
      strategyMode: requestedSourcePath ? 'local' : 'preset',
      strategyId: params.get('strategy') || '',
      sourcePath: requestedSourcePath,
      scriptName: '脚本策略',
      scriptSource: scriptTemplate,
      primarySymbol: params.get('symbol') || 'BTCUSDT',
      universe: '',
      interval: (params.get('interval') as ExperimentValues['interval']) || '1h',
      startDate: params.get('startDate') || isoDate(-7),
      endDate: params.get('endDate') || isoDate(-1),
      dataSource: 'warehouse',
      marketType: 'spot',
      datasetPath: requestedDatasetPath,
      l1DatasetPath: '',
      allowIncompleteData: false,
      initialCapital: 10_000,
      makerFee: 0.001,
      takerFee: 0.001,
      slippage: 0.0005,
      maxDrawdown: 0.2,
      leverage: 1,
      submitLatencyMs: 0,
      cancelLatencyMs: 0,
      visibleQueueMultiplier: 1,
      validationFolds: 3,
      validationWindow: 'rolling',
      validationPurgeBars: 1,
      validationEmbargoBars: 0,
      monteCarloIterations: 40,
      monteCarloSeed: 17,
      pboBlocks: 4,
    },
  })
  const values = form.watch()
  const strategies = useMemo(() => strategiesQuery.data?.strategies ?? [], [strategiesQuery.data?.strategies])
  const localStrategies = useMemo(() => localStrategiesQuery.data?.strategies ?? [], [localStrategiesQuery.data?.strategies])
  const l1Datasets = useMemo(() => datasetsQuery.data?.inventory.l1Datasets ?? [], [datasetsQuery.data?.inventory.l1Datasets])
  const klineDatasets = useMemo(() => [...(datasetsQuery.data?.inventory.binanceKlines ?? []), ...(datasetsQuery.data?.inventory.csvKlines ?? [])], [datasetsQuery.data?.inventory.binanceKlines, datasetsQuery.data?.inventory.csvKlines])
  const isL1 = values.dataSource === 'l1-parquet'
  const isValidation = values.taskType === 'validation'
  const selectableStrategies = isL1 ? strategies.filter((item) => item.interface === 'runtime') : strategies
  const selectedStrategy = strategies.find((item) => item.id === values.strategyId)
  const selectedLocalStrategy = localStrategies.find((item) => item.path === values.sourcePath)
  const selectedL1Dataset = l1Datasets.find((item) => item.path === values.l1DatasetPath)
  const selectedKlineDataset = klineDatasets.find((item) => item.path === values.datasetPath)
  const symbols = useMemo(() => experimentSymbols(values.primarySymbol, values.universe), [values.primarySymbol, values.universe])
  const creating = createBacktest.isPending || createValidation.isPending
  const localPrefillApplied = useRef(false)
  const cloneApplied = useRef(false)
  const datasetPrefillApplied = useRef(false)
  const cloneStrategyParams = objectValue(objectValue(cloneSnapshot?.strategy).params)
  const cloneFrozenSource = stringValue(cloneStrategyParams.sourceCode)

  useEffect(() => {
    if (!requestedSourcePath || !selectedLocalStrategy || localPrefillApplied.current) return
    localPrefillApplied.current = true
    const [primary, ...secondary] = selectedLocalStrategy.declaredUniverse
    if (primary) form.setValue('primarySymbol', primary)
    form.setValue('universe', secondary.join(', '))
    form.setValue('name', `${selectedLocalStrategy.name} 回测`)
  }, [form, requestedSourcePath, selectedLocalStrategy])

  useEffect(() => {
    if (!requestedDatasetPath || !selectedKlineDataset || datasetPrefillApplied.current) return
    datasetPrefillApplied.current = true
    form.setValue('dataSource', 'local-kline')
    form.setValue('datasetPath', selectedKlineDataset.path)
    if (selectedKlineDataset.symbol) form.setValue('primarySymbol', selectedKlineDataset.symbol)
    if (selectedKlineDataset.interval && ['1m', '5m', '15m', '1h', '4h', '1d'].includes(selectedKlineDataset.interval)) form.setValue('interval', selectedKlineDataset.interval as ExperimentValues['interval'])
    const firstDate = datasetDate(selectedKlineDataset.firstTime)
    const lastDate = datasetDate(selectedKlineDataset.lastTime)
    if (firstDate) form.setValue('startDate', firstDate)
    if (lastDate) form.setValue('endDate', lastDate)
  }, [form, requestedDatasetPath, selectedKlineDataset])

  useEffect(() => {
    if (!cloneSnapshot || cloneApplied.current) return
    const strategy = objectValue(cloneSnapshot.strategy)
    const strategyParams = objectValue(strategy.params)
    const sourcePath = stringValue(strategyParams.sourcePath)
    const strategyId = stringValue(strategy.strategyId)
    const expectedBundleSha256 = stringValue(strategy.expectedBundleSha256)
    const isBundle = stringValue(strategy.interface) === 'ctx-v1'
    if ((sourcePath || isBundle) && localStrategiesQuery.isLoading) return

    const local = localStrategies.find((item) => sourcePath
      ? item.path === sourcePath
      : isBundle && item.sourceKind === 'bundle' && (
        item.strategyId === strategyId
        || item.id === strategyId
        || Boolean(expectedBundleSha256 && (item.bundleSha256 === expectedBundleSha256 || item.sourceSha256 === expectedBundleSha256))
      ))
    const frozenSource = stringValue(strategyParams.sourceCode)
    const frozenHash = stringValue(strategyParams.sourceSha256)
    let strategyMode: ExperimentValues['strategyMode'] = 'preset'
    if (local) {
      strategyMode = 'local'
      if (frozenHash && frozenHash !== local.sourceSha256) setCloneWarning('本地策略已在该报告之后修改，当前将使用磁盘上的最新版本。')
    } else if (sourcePath || frozenSource) {
      strategyMode = 'inline'
      if (sourcePath && !local) setCloneWarning('报告引用的本地策略文件已不存在，已回填历史冻结源码。')
    }

    const dataset = objectValue(cloneSnapshot.dataset)
    const cost = objectValue(cloneSnapshot.cost)
    const execution = objectValue(cloneSnapshot.execution)
    const risk = objectValue(cloneSnapshot.risk)
    const futures = objectValue(cloneSnapshot.futures)
    const validation = objectValue(cloneSnapshot.validation)
    const capital = objectValue(cloneSnapshot.capital)
    const rawSymbols = Array.isArray(dataset.symbols) ? dataset.symbols.map(String) : []
    const primarySymbol = stringValue(dataset.symbol) || rawSymbols[0] || 'BTCUSDT'
    const rawDataSource = stringValue(dataset.dataSource)
    const marketType: ExperimentValues['marketType'] = stringValue(dataset.marketType).toLowerCase() === 'futures' ? 'futures' : 'spot'
    const dataSource: ExperimentValues['dataSource'] = rawDataSource === 'l1-parquet' || rawDataSource.includes('l1-observed') ? 'l1-parquet' : rawDataSource === 'warehouse' ? 'warehouse' : rawDataSource === 'binance-download' ? 'binance-download' : 'mock'
    const rawInterval = stringValue(dataset.timeframe || dataset.interval)
    const interval = ['1m', '5m', '15m', '1h', '4h', '1d'].includes(rawInterval) ? rawInterval as ExperimentValues['interval'] : '1h'

    cloneApplied.current = true
    form.reset({
      ...form.getValues(),
      name: `${cloneState?.reportName || stringValue(strategy.strategyName) || '策略'} 重跑`,
      taskType: Object.keys(validation).length ? 'validation' : 'backtest',
      strategyMode,
      strategyId,
      sourcePath: local?.path || '',
      scriptName: stringValue(strategy.strategyName) || '历史冻结源码',
      scriptSource: frozenSource || scriptTemplate,
      primarySymbol,
      universe: rawSymbols.filter((item) => item !== primarySymbol).join(', '),
      interval,
      startDate: stringValue(dataset.startTime).slice(0, 10) || isoDate(-7),
      endDate: stringValue(dataset.endTime).slice(0, 10) || isoDate(-1),
      dataSource,
      marketType,
      datasetPath: stringValue(dataset.dataPath || dataset.datasetId),
      l1DatasetPath: stringValue(dataset.dataPath || dataset.datasetId),
      allowIncompleteData: Boolean(dataset.allowIncompleteData),
      initialCapital: numberValue(capital.initialBalance, 10_000),
      makerFee: numberValue(cost.makerFeeRate, 0.001),
      takerFee: numberValue(cost.takerFeeRate, 0.001),
      slippage: numberValue(cost.buySlippageRate, 0.0005),
      maxDrawdown: numberValue(risk.maxDrawdownStopPercent, 0.2),
      leverage: numberValue(futures.leverage ?? strategyParams.leverage, 1),
      submitLatencyMs: numberValue(execution.submitLatencyMs, 0),
      cancelLatencyMs: numberValue(execution.cancelLatencyMs, 0),
      visibleQueueMultiplier: numberValue(execution.visibleQueueMultiplier, 1),
      validationFolds: numberValue(validation.folds, 3),
      validationWindow: validation.window === 'expanding' ? 'expanding' : 'rolling',
      validationPurgeBars: numberValue(validation.purgeBars, 1),
      validationEmbargoBars: numberValue(validation.embargoBars, 0),
      monteCarloIterations: numberValue(validation.monteCarloIterations, 40),
      monteCarloSeed: numberValue(validation.monteCarloSeed, 17),
      pboBlocks: numberValue(validation.pboBlocks, 4),
    })
  }, [cloneSnapshot, cloneState?.reportName, form, localStrategies, localStrategiesQuery.isLoading])

  function selectStrategyMode(mode: ExperimentValues['strategyMode']) {
    form.setValue('strategyMode', mode, { shouldValidate: true })
    if (mode === 'preset' && isL1 && selectedStrategy?.interface !== 'runtime') {
      form.setValue('strategyId', strategies.find((item) => item.interface === 'runtime')?.id || '', { shouldValidate: true })
    }
    if (mode === 'local' && !values.sourcePath && localStrategies[0]) {
      form.setValue('sourcePath', localStrategies[0].path, { shouldValidate: true })
    }
  }

  function selectDataSource(source: ExperimentValues['dataSource']) {
    form.setValue('dataSource', source, { shouldValidate: true })
    if (source === 'local-kline') {
      const dataset = selectedKlineDataset || klineDatasets[0]
      if (dataset) selectKlineDataset(dataset.path)
      return
    }
    if (source !== 'l1-parquet') return
    const firstDataset = l1Datasets[0]
    if (!values.l1DatasetPath && firstDataset) {
      form.setValue('l1DatasetPath', firstDataset.path, { shouldValidate: true })
      if (firstDataset.symbol) form.setValue('primarySymbol', firstDataset.symbol)
    }
    if (values.strategyMode === 'preset' && selectedStrategy?.interface !== 'runtime') {
      form.setValue('strategyId', strategies.find((item) => item.interface === 'runtime')?.id || '', { shouldValidate: true })
    }
  }

  function selectKlineDataset(path: string) {
    const dataset = klineDatasets.find((item) => item.path === path)
    form.setValue('datasetPath', path, { shouldValidate: true })
    form.setValue('universe', '')
    if (dataset?.symbol) form.setValue('primarySymbol', dataset.symbol)
    if (dataset?.interval && ['1m', '5m', '15m', '1h', '4h', '1d'].includes(dataset.interval)) form.setValue('interval', dataset.interval as ExperimentValues['interval'])
    const firstDate = datasetDate(dataset?.firstTime)
    const lastDate = datasetDate(dataset?.lastTime)
    if (firstDate) form.setValue('startDate', firstDate)
    if (lastDate) form.setValue('endDate', lastDate)
  }

  async function next() {
    const groups: Array<Array<keyof ExperimentValues>> = [
      values.strategyMode === 'inline'
        ? ['name', 'taskType', 'strategyMode', 'scriptName', 'scriptSource']
        : values.strategyMode === 'local'
        ? ['name', 'taskType', 'strategyMode', 'sourcePath']
        : ['name', 'taskType', 'strategyMode', 'strategyId'],
      ['primarySymbol', 'universe', 'interval', 'startDate', 'endDate', 'dataSource', 'datasetPath', 'l1DatasetPath', 'allowIncompleteData'],
      ['initialCapital', 'makerFee', 'takerFee', 'slippage', 'maxDrawdown', 'leverage', 'submitLatencyMs', 'cancelLatencyMs', 'visibleQueueMultiplier', 'validationFolds', 'validationWindow', 'validationPurgeBars', 'validationEmbargoBars', 'monteCarloIterations', 'monteCarloSeed', 'pboBlocks'],
    ]
    if (step < 3 && await form.trigger(groups[step])) setStep(step + 1)
  }

  async function submit(data: ExperimentValues) {
    if (submitLock.current) return
    submitLock.current = true
    const configSnapshot = buildExperimentSnapshot(data, selectedStrategy, selectedL1Dataset, selectedLocalStrategy)
    try {
      const task = data.taskType === 'validation'
        ? await createValidation.mutateAsync({ name: data.name, configSnapshot })
        : await createBacktest.mutateAsync({ name: data.name, configSnapshot })
      toast.success(data.taskType === 'validation' ? '稳健性验证任务已创建。' : '回测任务已创建。')
      navigate(`/experiments/${encodeURIComponent(task.backtestId)}`)
    } catch (error) {
      submitLock.current = false
      toast.error(error instanceof Error ? error.message : '实验创建失败。')
    }
  }

  return (
    <WorkspacePage>
      <PageHeader title="新建回测实验" />

      <div className="grid min-w-0 gap-[var(--page-gap)] xl:grid-cols-[13rem_minmax(0,1fr)]">
        <aside className="min-w-0 xl:sticky xl:top-20 xl:self-start" aria-label="实验步骤">
          <p className="mb-2 text-xs font-medium text-muted-foreground xl:hidden">步骤 {step + 1} / {steps.length}</p>
          <ol className="flex gap-2 overflow-x-auto pb-2 xl:block xl:space-y-1 xl:overflow-visible xl:pb-0">
            {steps.map((item, index) => {
              const Icon = item.icon
              const available = index <= step
              return (
                <li key={item.title} className="min-w-[8.5rem] flex-none xl:min-w-0">
                  <button
                    type="button"
                    disabled={!available}
                    onClick={() => setStep(index)}
                    aria-current={index === step ? 'step' : undefined}
                    className={cn('flex h-full w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left transition-colors disabled:cursor-default disabled:opacity-60', index === step ? 'bg-accent text-accent-foreground' : available ? 'text-foreground hover:bg-muted' : 'text-muted-foreground')}
                  >
                    <span className={cn('grid size-7 shrink-0 place-items-center rounded-md border', available && 'border-primary/20 bg-primary/10 text-primary')}><Icon className="size-3.5" /></span>
                    <span className="min-w-0"><strong className="block truncate text-xs font-medium">{item.title}</strong><small className="hidden text-[0.68rem] text-muted-foreground xl:block">{item.description}</small></span>
                  </button>
                </li>
              )
            })}
          </ol>
        </aside>

        <form onSubmit={form.handleSubmit(submit)} className={cn('w-full min-w-0 scroll-mt-20', step === 0 && values.strategyMode === 'inline' ? 'max-w-4xl' : 'max-w-[var(--form-max-width)]')}>
          <Card className="overflow-visible shadow-none">
            <CardHeader className="border-b"><CardTitle className="text-base">{steps[step].title}</CardTitle><CardDescription>{steps[step].description}</CardDescription></CardHeader>
            <CardContent className="space-y-5">
              {step === 0 ? (
                <>
                  {cloneWarning ? (
                    <Alert>
                      <AlertTitle>源码版本已变化</AlertTitle>
                      <AlertDescription>{cloneWarning}</AlertDescription>
                      {cloneFrozenSource ? <Button type="button" variant="outline" size="sm" className="mt-3" onClick={() => { form.setValue('strategyMode', 'inline'); form.setValue('sourcePath', ''); form.setValue('scriptSource', cloneFrozenSource); setCloneWarning('已切换为报告中保存的历史冻结源码。') }}>使用历史冻结源码</Button> : null}
                    </Alert>
                  ) : null}
                  <FormField label="实验名称" htmlFor="name" error={form.formState.errors.name?.message}><Input id="name" {...form.register('name')} /></FormField>
                  <TabField label="任务类型" value={values.taskType} onChange={(value) => form.setValue('taskType', value as ExperimentValues['taskType'], { shouldValidate: true })} options={[['backtest', '标准回测'], ['validation', '稳健性验证']]} />
                  <TabField label="策略来源" value={values.strategyMode} onChange={(value) => selectStrategyMode(value as ExperimentValues['strategyMode'])} options={[['preset', '内置策略'], ['local', '本地文件'], ['inline', '内联源码']]} />

                  {values.strategyMode === 'preset' ? (
                    <FormField label="策略" error={form.formState.errors.strategyId?.message}>
                      <Select value={values.strategyId} onValueChange={(value) => form.setValue('strategyId', value, { shouldValidate: true })}>
                        <SelectTrigger><SelectValue placeholder={strategiesQuery.isLoading ? '正在加载策略…' : '选择策略'} /></SelectTrigger>
                        <SelectContent>{selectableStrategies.map((strategy) => <SelectItem key={strategy.id} value={strategy.id}>{strategy.name}</SelectItem>)}</SelectContent>
                      </Select>
                      {selectedStrategy ? <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground"><Badge variant="outline">{selectedStrategy.market || '通用'}</Badge><Badge variant="secondary">{selectedStrategy.interface || '标准接口'}</Badge><span className="min-w-0 flex-1 truncate">{selectedStrategy.description}</span></div> : null}
                    </FormField>
                  ) : values.strategyMode === 'local' ? (
                    <FormField label="本地策略" error={form.formState.errors.sourcePath?.message}>
                      <Select value={values.sourcePath} onValueChange={(value) => {
                        const strategy = localStrategies.find((item) => item.path === value)
                        form.setValue('sourcePath', value, { shouldValidate: true })
                        const [primary, ...secondary] = strategy?.declaredUniverse ?? []
                        if (primary) form.setValue('primarySymbol', primary)
                        form.setValue('universe', secondary.join(', '))
                      }}>
                        <SelectTrigger><SelectValue placeholder={localStrategiesQuery.isLoading ? '正在扫描本地策略…' : '选择 strategies/ 文件'} /></SelectTrigger>
                        <SelectContent>{localStrategies.filter((strategy) => strategy.syntaxOk).map((strategy) => <SelectItem key={strategy.path} value={strategy.path}>{strategy.name}</SelectItem>)}</SelectContent>
                      </Select>
                      {selectedLocalStrategy ? <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground"><Badge variant="outline" className="font-mono">{selectedLocalStrategy.sourceSha256.slice(0, 8)}</Badge><span className="min-w-0 flex-1 truncate">{selectedLocalStrategy.docstring || selectedLocalStrategy.path}</span></div> : null}
                    </FormField>
                  ) : (
                    <>
                      <FormField label="策略名称" htmlFor="scriptName"><Input id="scriptName" {...form.register('scriptName')} /></FormField>
                      <FormField label="策略源码" htmlFor="scriptSource" error={form.formState.errors.scriptSource?.message}><Textarea id="scriptSource" className="min-h-64 font-mono text-xs leading-5" spellCheck={false} {...form.register('scriptSource')} /></FormField>
                    </>
                  )}
                </>
              ) : null}

              {step === 1 ? (
                <>
                  <FormField label="数据来源" error={form.formState.errors.dataSource?.message}>
                    <Select value={values.dataSource} onValueChange={(value) => selectDataSource(value as ExperimentValues['dataSource'])}>
                      <SelectTrigger><SelectValue /></SelectTrigger>
                      <SelectContent>
                        <SelectItem value="mock">本地确定性模拟数据</SelectItem>
                        <SelectItem value="warehouse">1min 本地仓库（自动补缺）</SelectItem>
                        <SelectItem value="binance-download">交易所适配器 K 线</SelectItem>
                        <SelectItem value="local-kline" disabled={!klineDatasets.length}>已有 K 线 / CSV（{klineDatasets.length}）</SelectItem>
                        <SelectItem value="l1-parquet" disabled={!l1Datasets.length}>本地 L1 观测数据（{l1Datasets.length}）</SelectItem>
                      </SelectContent>
                    </Select>
                  </FormField>

                  {isL1 ? (
                    <>
                      {datasetsQuery.error ? <Alert variant="destructive"><AlertTitle>L1 清单不可用</AlertTitle><AlertDescription>{datasetsQuery.error.message}</AlertDescription></Alert> : null}
                      <FormField label="L1 数据集" error={form.formState.errors.l1DatasetPath?.message}>
                        <Select value={values.l1DatasetPath} onValueChange={(value) => { const dataset = l1Datasets.find((item) => item.path === value); form.setValue('l1DatasetPath', value, { shouldValidate: true }); if (dataset?.symbol) form.setValue('primarySymbol', dataset.symbol) }}>
                          <SelectTrigger><SelectValue placeholder="选择观测数据集" /></SelectTrigger>
                          <SelectContent>{l1Datasets.map((dataset) => <SelectItem key={dataset.path} value={dataset.path}>{dataset.symbol || '未知标的'} · {dataset.name}</SelectItem>)}</SelectContent>
                        </Select>
                        {selectedL1Dataset ? <p className="truncate font-mono text-[0.68rem] text-muted-foreground" title={selectedL1Dataset.path}>{selectedL1Dataset.path}</p> : null}
                      </FormField>
                      <div className="flex items-center justify-between gap-4 rounded-lg border p-3">
                        <div><Label htmlFor="allow-incomplete">允许存在采集断档</Label><p className="mt-1 text-xs text-muted-foreground">默认关闭；只有明确研究不完整数据时才启用。</p></div>
                        <Switch id="allow-incomplete" checked={values.allowIncompleteData} onCheckedChange={(checked) => form.setValue('allowIncompleteData', checked)} />
                      </div>
                    </>
                  ) : values.dataSource === 'local-kline' ? (
                    <>
                      <FormField label="已有数据集" error={form.formState.errors.datasetPath?.message}>
                        <Select value={values.datasetPath} onValueChange={selectKlineDataset}>
                          <SelectTrigger><SelectValue placeholder="选择 K 线或 CSV 数据集" /></SelectTrigger>
                          <SelectContent>{klineDatasets.map((dataset) => <SelectItem key={dataset.path} value={dataset.path}>{dataset.symbol || '未知标的'} · {dataset.interval || '未知周期'} · {dataset.name}</SelectItem>)}</SelectContent>
                        </Select>
                        {selectedKlineDataset ? <p className="truncate font-mono text-[0.68rem] text-muted-foreground" title={selectedKlineDataset.path}>{selectedKlineDataset.path}</p> : null}
                      </FormField>
                      <div className="grid gap-4 sm:grid-cols-2">
                        <FormField label="主标的" htmlFor="primarySymbol"><Input id="primarySymbol" className="font-mono uppercase" readOnly {...form.register('primarySymbol')} /></FormField>
                        <FormField label="时间周期"><Input value={values.interval} readOnly className="font-mono" /></FormField>
                      </div>
                    </>
                  ) : (
                    <>
                      <div className="grid gap-4 sm:grid-cols-2">
                        <FormField label="主标的" htmlFor="primarySymbol" error={form.formState.errors.primarySymbol?.message}><Input id="primarySymbol" className="font-mono uppercase" {...form.register('primarySymbol')} /></FormField>
                        <FormField label="附加标的" htmlFor="universe"><Input id="universe" className="font-mono uppercase" placeholder="ETHUSDT, SOLUSDT" {...form.register('universe')} /></FormField>
                      </div>
                      <FormField label="时间周期">
                        <Select value={values.interval} onValueChange={(value) => form.setValue('interval', value as ExperimentValues['interval'])}><SelectTrigger className="sm:w-48"><SelectValue /></SelectTrigger><SelectContent>{['1m', '5m', '15m', '1h', '4h', '1d'].map((interval) => <SelectItem key={interval} value={interval}>{interval}</SelectItem>)}</SelectContent></Select>
                      </FormField>
                      <FormField label="市场">
                        <Select value={values.marketType} onValueChange={(value) => form.setValue('marketType', value as ExperimentValues['marketType'])}><SelectTrigger className="sm:w-48"><SelectValue /></SelectTrigger><SelectContent><SelectItem value="spot">现货</SelectItem><SelectItem value="futures">合约</SelectItem></SelectContent></Select>
                      </FormField>
                    </>
                  )}

                  <div className="grid gap-4 sm:grid-cols-2">
                    <FormField label="开始日期" htmlFor="startDate"><Input id="startDate" type="date" {...form.register('startDate')} /></FormField>
                    <FormField label="结束日期" htmlFor="endDate" error={form.formState.errors.endDate?.message}><Input id="endDate" type="date" {...form.register('endDate')} /></FormField>
                  </div>
                  <p className="text-xs text-muted-foreground">{isL1 ? `事件数据 · ${selectedL1Dataset?.symbol || values.primarySymbol}` : `数据宇宙 · ${symbols.join(' · ')}`}</p>
                </>
              ) : null}

              {step === 2 ? (
                <>
                  <div className="grid gap-4 sm:grid-cols-2">
                    <FormField label="初始资金" htmlFor="initialCapital" error={form.formState.errors.initialCapital?.message}><Input id="initialCapital" type="number" step="100" {...form.register('initialCapital')} /></FormField>
                    <FormField label="策略杠杆" htmlFor="leverage"><Input id="leverage" type="number" min="1" max="125" disabled={values.marketType !== 'futures' && !isL1} {...form.register('leverage')} /></FormField>
                  </div>
                  <Separator />
                  <div className="grid gap-4 sm:grid-cols-3">
                    <FormField label="Maker 费率" htmlFor="makerFee"><Input id="makerFee" type="number" step="0.0001" {...form.register('makerFee')} /></FormField>
                    <FormField label="Taker 费率" htmlFor="takerFee"><Input id="takerFee" type="number" step="0.0001" {...form.register('takerFee')} /></FormField>
                    <FormField label="滑点比例" htmlFor="slippage"><Input id="slippage" type="number" step="0.0001" disabled={isL1} {...form.register('slippage')} /></FormField>
                  </div>

                  {isL1 ? (
                    <>
                      <Separator />
                      <div><h3 className="text-sm font-medium">L1 撮合参数</h3><p className="mt-1 text-xs text-muted-foreground">使用观测 BBO/成交和可见队列，不施加人工滑点。</p></div>
                      <div className="grid gap-4 sm:grid-cols-3">
                        <FormField label="提交延迟（ms）" htmlFor="submitLatencyMs"><Input id="submitLatencyMs" type="number" min="0" {...form.register('submitLatencyMs')} /></FormField>
                        <FormField label="撤单延迟（ms）" htmlFor="cancelLatencyMs"><Input id="cancelLatencyMs" type="number" min="0" {...form.register('cancelLatencyMs')} /></FormField>
                        <FormField label="可见队列倍数" htmlFor="visibleQueueMultiplier"><Input id="visibleQueueMultiplier" type="number" min="0.1" step="0.1" {...form.register('visibleQueueMultiplier')} /></FormField>
                      </div>
                    </>
                  ) : null}

                  {isValidation ? (
                    <>
                      <Separator />
                      <div><h3 className="text-sm font-medium">稳健性验证配置</h3><p className="mt-1 text-xs text-muted-foreground">Walk-forward、参数敏感性、成本压力、Monte Carlo 与过拟合诊断共用此快照。</p></div>
                      <div className="grid gap-4 sm:grid-cols-3">
                        <FormField label="折数" htmlFor="validationFolds"><Input id="validationFolds" type="number" min="1" max="10" {...form.register('validationFolds')} /></FormField>
                        <FormField label="窗口模式"><Select value={values.validationWindow} onValueChange={(value) => form.setValue('validationWindow', value as ExperimentValues['validationWindow'])}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent><SelectItem value="rolling">滚动窗口</SelectItem><SelectItem value="expanding">扩展窗口</SelectItem></SelectContent></Select></FormField>
                        <FormField label="PBO 分块" htmlFor="pboBlocks"><Input id="pboBlocks" type="number" min="2" max="32" {...form.register('pboBlocks')} /></FormField>
                        <FormField label="Purge bars" htmlFor="validationPurgeBars"><Input id="validationPurgeBars" type="number" min="0" {...form.register('validationPurgeBars')} /></FormField>
                        <FormField label="Embargo bars" htmlFor="validationEmbargoBars"><Input id="validationEmbargoBars" type="number" min="0" {...form.register('validationEmbargoBars')} /></FormField>
                        <FormField label="Monte Carlo 次数" htmlFor="monteCarloIterations"><Input id="monteCarloIterations" type="number" min="2" max="2000" {...form.register('monteCarloIterations')} /></FormField>
                      </div>
                      <FormField label="随机种子" htmlFor="monteCarloSeed"><Input id="monteCarloSeed" className="sm:w-48" type="number" min="0" {...form.register('monteCarloSeed')} /></FormField>
                    </>
                  ) : null}

                  <FormField label="最大回撤停止比例" htmlFor="maxDrawdown"><Input id="maxDrawdown" className="sm:w-48" type="number" min="0" max="1" step="0.01" {...form.register('maxDrawdown')} /><p className="text-xs text-muted-foreground">服务端风险上限仍是最终权威。</p></FormField>
                </>
              ) : null}

              {step === 3 ? (
                <div className="space-y-4">
                  <dl className="divide-y rounded-lg border">
                    <Review label="任务类型" value={isValidation ? '稳健性验证' : '标准回测'} />
                    <Review label="策略" value={values.strategyMode === 'local' ? selectedLocalStrategy?.name || values.sourcePath : values.strategyMode === 'inline' ? values.scriptName : selectedStrategy?.name || values.strategyId || '未选择'} />
                    <Review label="数据" value={isL1 ? `L1 观测 · ${selectedL1Dataset?.name || values.l1DatasetPath}` : values.dataSource === 'local-kline' ? `已有数据 · ${selectedKlineDataset?.name || values.datasetPath}` : `${values.dataSource === 'mock' ? '本地模拟' : values.dataSource === 'warehouse' ? '1min 本地仓库' : '适配器 K 线'} · ${symbols.join(' / ')}`} />
                    <Review label="周期与区间" value={`${isL1 ? 'tick' : values.interval} · ${values.startDate} → ${values.endDate}`} />
                    <Review label="执行模型" value={isL1 ? `观测撮合 · 提交 ${values.submitLatencyMs}ms · 撤单 ${values.cancelLatencyMs}ms` : '当前收盘信号 · 下一开盘成交 · 延迟 1 bar'} />
                    <Review label="资本与成本" value={`${values.initialCapital.toLocaleString('zh-CN')} USDT · Maker ${values.makerFee} · Taker ${values.takerFee}`} />
                    {isValidation ? <Review label="验证" value={`${values.validationFolds} 折 ${values.validationWindow} · MC ${values.monteCarloIterations} 次 · seed ${values.monteCarloSeed}`} /> : null}
                    <Review label="风控" value={`最大回撤 ${values.maxDrawdown} · 杠杆 ${values.leverage}x`} />
                  </dl>
                  <Alert><Check className="size-4" /><AlertTitle>提交后锁定实验快照</AlertTitle><AlertDescription>任务、报告和复现都引用同一组真实参数。</AlertDescription></Alert>
                </div>
              ) : null}
            </CardContent>
            <div data-slot="experiment-actions" className="sticky bottom-0 z-10 flex items-center justify-between border-t bg-card/95 px-[var(--card-padding)] py-3 backdrop-blur-sm">
              <Button type="button" variant="ghost" disabled={step === 0} onClick={() => setStep(step - 1)}><ArrowLeft className="size-4" />上一步</Button>
              {step < 3 ? <Button type="button" onClick={next}>下一步<ArrowRight className="size-4" /></Button> : <Button type="submit" disabled={creating}>{creating ? '创建中…' : isValidation ? '创建验证任务' : '创建回测任务'}<FlaskConical className="size-4" /></Button>}
            </div>
          </Card>
        </form>
      </div>
    </WorkspacePage>
  )
}

function FormField({ children, error, htmlFor, label }: { children: React.ReactNode; error?: string; htmlFor?: string; label: string }) {
  return <div className="grid gap-2"><Label htmlFor={htmlFor}>{label}</Label>{children}<FieldError message={error} /></div>
}

function TabField({ label, onChange, options, value }: { label: string; onChange: (value: string) => void; options: Array<[string, string]>; value: string }) {
  return <div className="grid gap-2"><Label>{label}</Label><Tabs value={value} onValueChange={onChange}><TabsList variant="line">{options.map(([option, text]) => <TabsTrigger key={option} value={option}>{text}</TabsTrigger>)}</TabsList></Tabs></div>
}

function Review({ label, value }: { label: string; value: string }) {
  return <div className="grid gap-1 px-3 py-2.5 sm:grid-cols-[8rem_minmax(0,1fr)] sm:gap-4"><dt className="text-xs text-muted-foreground">{label}</dt><dd className="min-w-0 break-words text-xs font-medium sm:text-right">{value}</dd></div>
}
