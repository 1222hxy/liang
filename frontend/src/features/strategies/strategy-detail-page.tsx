import { useEffect, useRef, useState } from 'react'
import { Area, AreaChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { ArrowLeft, FileChartColumn, FlaskConical, Play, Square } from 'lucide-react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { toast } from 'sonner'
import { PageHeader } from '@/components/layout/page-header'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Switch } from '@/components/ui/switch'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { formatDateTime, formatNumber, formatPercent } from '@/lib/format'
import { backtestsApi, useCancelBacktestMutation, useCreateBacktestMutation, useLocalStrategiesQuery, usePlaygroundDefaultsQuery, useStrategyRunsQuery, watchBacktestEvents } from '@/lib/api'
import type { AnalysisReport, BacktestConfigSnapshot, BacktestErrorEvent, JsonValue, KlineInterval, LocalStrategy, StrategyRunAttempt } from '@/types'

type Market = 'spot' | 'futures'

interface PlaygroundValues {
  capital: number
  endDate: string
  interval: KlineInterval
  leverage: number
  market: Market
  params?: Record<string, JsonValue>
  startDate: string
  symbol: string
}

export function StrategyDetailPage() {
  const { strategyId = '' } = useParams()
  const navigate = useNavigate()
  const strategiesQuery = useLocalStrategiesQuery()
  const strategy = strategiesQuery.data?.strategies.find(
    (item) => item.id === strategyId || item.strategyId === strategyId,
  )
  const [values, setValues] = useState<PlaygroundValues>(() => defaultValues())
  const strategyConfig = normalizedStrategyConfig(strategy)
  const defaultsQuery = usePlaygroundDefaultsQuery(values.market)
  const runsQuery = useStrategyRunsQuery(
    strategy?.sourceKind === 'bundle' ? strategy.strategyId || strategy.id : strategy?.path || '',
    strategy?.sourceKind === 'bundle',
  )
  const refetchRuns = runsQuery.refetch
  const createBacktest = useCreateBacktestMutation()
  const cancelBacktest = useCancelBacktestMutation()
  const [taskId, setTaskId] = useState('')
  const [progress, setProgress] = useState(0)
  const [result, setResult] = useState<AnalysisReport | null>(null)
  const [runError, setRunError] = useState<BacktestErrorEvent | null>(null)
  const [confirmOpen, setConfirmOpen] = useState(false)
  const terminal = useRef(false)
  const submitLock = useRef(false)
  const [runStatus, setRunStatus] = useState<'idle' | 'creating' | 'running' | 'completed' | 'failed' | 'cancelled'>('idle')
  const initializedStrategy = useRef('')

  useEffect(() => {
    const identity = strategy?.strategyId || strategy?.path
    if (!strategy || initializedStrategy.current === identity) return
    const config = normalizedStrategyConfig(strategy)
    initializedStrategy.current = identity || strategy.path
    setValues((current) => ({
      ...current,
      interval: (strategy.manifest?.timeframes.default as KlineInterval | undefined) || current.interval,
      leverage: config.leverage,
      market: strategy.manifest?.market.default || config.market,
      params: Object.fromEntries(
        Object.entries(strategy.manifest?.parameters || {}).map(([name, spec]) => [name, spec.default]),
      ),
      symbol: strategy.declaredUniverse[0] || '',
    }))
  }, [strategy])

  useEffect(() => {
    if (!taskId) return
    const controller = new AbortController()
    terminal.current = false
    const finish = async (status: string) => {
      terminal.current = true
      setRunStatus(status === 'completed' ? 'completed' : status === 'cancelled' ? 'cancelled' : 'failed')
      if (status === 'completed') {
        try { setResult(await backtestsApi.result(taskId) as AnalysisReport) } catch (error) { toast.error(error instanceof Error ? error.message : '无法读取回测结果。') }
      }
      void refetchRuns()
    }
    void watchBacktestEvents(taskId, {
      isTerminal: () => terminal.current,
      onEvent: (event) => {
        if (event.type === 'progress') setProgress(Number(event.progress || 0))
        if (event.type === 'completed') void finish('completed')
        if (event.type === 'error') {
          setRunError(event as BacktestErrorEvent)
          void finish(event.message === 'Backtest cancelled' ? 'cancelled' : 'failed')
        }
      },
      onReconnect: async () => {
        const status = await backtestsApi.status(taskId)
        if (['completed', 'failed', 'cancelled'].includes(status.status)) {
          if (status.status !== 'completed') {
            setRunError({
              backtestId: taskId, timestamp: new Date().toISOString(), type: 'error',
              errorType: status.status === 'cancelled' ? 'Cancelled' : 'BacktestError',
              message: status.message,
            })
          }
          await finish(status.status)
          return true
        }
        setProgress(status.progress)
        return false
      },
    }, controller.signal)
    return () => controller.abort()
  }, [refetchRuns, taskId])

  const running = runStatus === 'creating' || runStatus === 'running'
  const snapshot = strategy ? buildPlaygroundSnapshot(strategy, values, false) : undefined

  async function startRun(quick: boolean) {
    if (!strategy || !defaultsQuery.data || submitLock.current) return
    const runSnapshot = buildPlaygroundSnapshot(strategy, values, quick)
    submitLock.current = true
    setRunStatus('creating')
    setRunError(null)
    setResult(null)
    setTaskId('')
    setProgress(0)
    try {
      const task = await createBacktest.mutateAsync({
        name: `${strategy.name} ${quick ? 'Quick Test' : '正式回测'}`,
        configSnapshot: runSnapshot,
        defaultsProfile: defaultsQuery.data.profile,
        quick,
      })
      setTaskId(task.backtestId)
      terminal.current = false
      setRunStatus('running')
      if (!quick) toast.success('正式回测任务已创建。')
    } catch (error) {
      setRunStatus('idle')
      toast.error(error instanceof Error ? error.message : '无法创建回测任务。')
    } finally {
      submitLock.current = false
    }
  }

  function openAdvancedWizard() {
    if (!strategy || !snapshot) return
    navigate('/experiments/new?clone=playground', { state: { configSnapshot: snapshot, reportName: strategy.name } })
  }

  if (strategiesQuery.isLoading) return <div className="space-y-4"><Skeleton className="h-9 w-64" /><Skeleton className="h-96 w-full" /></div>
  if (!strategy) return <div className="space-y-4"><PageHeader title="策略不存在" /><p className="text-sm text-muted-foreground">本地策略可能已被重命名或删除。</p><Button variant="outline" asChild><Link to="/strategies"><ArrowLeft />返回策略中心</Link></Button></div>

  const isBundle = strategy.sourceKind === 'bundle'
  const supportedMarkets = strategy.manifest?.market.supported || ['spot', 'futures']
  const supportedIntervals = (defaultsQuery.data?.intervals || ['1m', '5m', '15m', '1h', '4h', '1d'])
    .filter((interval) => !strategy.manifest || strategy.manifest.timeframes.supported.includes(interval))
  const bundleParamsValid = !strategy.manifest || Object.entries(strategy.manifest.parameters).every(
    ([name, spec]) => bundleParameterValueIsValid(spec, (values.params || {})[name]),
  )
  const errors = (strategy.diagnostics || []).filter((item) => item.severity === 'error')
  const canRun = strategy.syntaxOk
    && strategy.ready !== false
    && errors.length === 0
    && strategy.declaredUniverse.length > 0
    && Boolean(values.symbol)
    && Boolean(defaultsQuery.data)
    && Boolean(values.startDate)
    && values.startDate <= values.endDate
    && values.endDate <= utcDate(-1)
    && Number.isFinite(values.capital)
    && values.capital > 0
    && supportedMarkets.includes(values.market)
    && supportedIntervals.includes(values.interval)
    && bundleParamsValid
    && (values.market === 'spot' || (Number.isFinite(values.leverage) && values.leverage >= 1 && values.leverage <= 125))
  return (
    <div className="space-y-[var(--page-gap)]">
      <PageHeader
        title={strategy.name}
        meta={strategy.docstring || strategy.manifest?.description || strategy.path}
        actions={<Button variant="outline" size="sm" asChild><Link to="/strategies"><ArrowLeft />策略中心</Link></Button>}
      />
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        <Badge variant={strategy.syntaxOk && strategy.ready !== false ? 'outline' : 'destructive'}>{strategy.syntaxOk && strategy.ready !== false ? '校验通过' : `第 ${strategy.syntaxError?.line || '?'} 行错误`}</Badge>
        <Badge variant="outline">{isBundle ? 'Bundle · ctx-v1' : 'Legacy · facade'}</Badge>
        {isBundle ? <Badge variant="outline" className={strategy.manifest?.risk.enforcementStatus === 'enforced' ? 'text-success' : 'text-amber-600 dark:text-amber-400'}>{strategy.manifest?.risk.enforcementStatus === 'enforced' ? '风险已执行' : '风险仅声明'}</Badge> : null}
        {strategy.declaredUniverse.map((symbol) => <Badge key={symbol} variant="outline" className="font-mono">{symbol}</Badge>)}
        {isBundle ? <span className="font-mono">ID {strategy.strategyId}</span> : null}
        <span className="font-mono">{(strategy.bundleSha256 || strategy.sourceSha256).slice(0, 12)}</span>
        <span>{formatDateTime(strategy.modifiedAt)}</span>
      </div>
      {errors.length ? (
        <div className="border-y border-destructive/30 py-3 text-sm text-destructive" role="alert">
          {errors.map((item, index) => <p key={`${String(item.code || 'error')}-${index}`}>{String(item.code || 'BUNDLE_INVALID')}: {String(item.message || 'Bundle 未通过校验')}</p>)}
        </div>
      ) : null}

      <Tabs defaultValue="playground">
        <TabsList><TabsTrigger value="playground">Playground</TabsTrigger><TabsTrigger value="progress">策略进步</TabsTrigger></TabsList>
        <TabsContent value="playground" className="space-y-[var(--section-gap)]">
          <Card className="shadow-none">
            <CardHeader className="border-b"><CardTitle className="text-sm">Quick Test</CardTitle><CardDescription>使用完整 UTC 日期与真实仓库数据。参数修改后手动运行。</CardDescription></CardHeader>
            <CardContent className="space-y-4">
              <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-6">
                <Field label="开始日期"><Input type="date" value={values.startDate} max={values.endDate} onChange={(event) => setValues({ ...values, startDate: event.target.value })} /></Field>
                <Field label="结束日期"><Input type="date" value={values.endDate} min={values.startDate} max={utcDate(-1)} onChange={(event) => setValues({ ...values, endDate: event.target.value })} /></Field>
                <Field label="Bar 周期"><Select value={values.interval} onValueChange={(interval) => setValues({ ...values, interval: interval as KlineInterval })}><SelectTrigger className="w-full"><SelectValue /></SelectTrigger><SelectContent>{supportedIntervals.map((interval) => <SelectItem key={interval} value={interval}>{interval}</SelectItem>)}</SelectContent></Select></Field>
                <Field label="初始资金"><Input type="number" min="1" value={values.capital} onChange={(event) => setValues({ ...values, capital: Number(event.target.value) })} /></Field>
                <Field label="Quick Test 标的"><Select value={values.symbol} onValueChange={(symbol) => setValues({ ...values, symbol })}><SelectTrigger className="w-full font-mono"><SelectValue /></SelectTrigger><SelectContent>{strategy.declaredUniverse.map((symbol) => <SelectItem key={symbol} value={symbol}>{symbol}</SelectItem>)}</SelectContent></Select></Field>
                <Field label="市场"><div className="grid h-[var(--control-height)] grid-cols-2 rounded-lg border p-0.5"><Button type="button" size="sm" disabled={!supportedMarkets.includes('spot')} variant={values.market === 'spot' ? 'secondary' : 'ghost'} onClick={() => setValues({ ...values, market: 'spot', leverage: 1 })}>现货</Button><Button type="button" size="sm" disabled={!supportedMarkets.includes('futures')} variant={values.market === 'futures' ? 'secondary' : 'ghost'} onClick={() => setValues({ ...values, market: 'futures', leverage: Math.max(1, strategyConfig.leverage) })}>合约</Button></div></Field>
              </div>
              {values.market === 'futures' ? <div className="max-w-56"><Field label="合约杠杆"><Input type="number" min="1" max="125" value={values.leverage} onChange={(event) => setValues({ ...values, leverage: Number(event.target.value) })} /></Field></div> : null}
              {strategy.manifest && Object.keys(strategy.manifest.parameters).length ? (
                <div className="grid gap-3 border-t pt-4 sm:grid-cols-2 xl:grid-cols-3">
                  {Object.entries(strategy.manifest.parameters).map(([name, spec]) => (
                    <BundleParameterField
                      key={name}
                      name={name}
                      spec={spec}
                      value={(values.params || {})[name]}
                      onChange={(value) => setValues({ ...values, params: { ...values.params, [name]: value } })}
                    />
                  ))}
                </div>
              ) : null}
              <div className="flex flex-wrap gap-x-5 gap-y-2 border-y py-3 text-xs">
                <span><span className="text-muted-foreground">策略默认</span> {strategyConfig.market === 'futures' ? `合约 ${strategyConfig.leverage}x` : '现货'}</span>
                <span><span className="text-muted-foreground">单标的上限</span> {formatPercent(strategyConfig.maxPositionFraction)}</span>
                <span><span className="text-muted-foreground">总敞口上限</span> {formatPercent(strategyConfig.maxTotalExposure)}</span>
                <span><span className="text-muted-foreground">正式组合</span> {strategy.declaredUniverse.join(' / ')}</span>
              </div>
              {!strategy.syntaxOk ? <p className="text-sm text-destructive">{strategy.syntaxError?.message || '策略语法错误，无法运行。'}</p> : null}
              {!strategy.declaredUniverse.length ? <p className="text-sm text-destructive">策略必须在 manifest 中声明至少一个标的。</p> : null}
              {!bundleParamsValid ? <p className="text-sm text-destructive">Bundle 参数超出 manifest 声明的类型或边界。</p> : null}
              <div className="flex flex-wrap items-center gap-2">
                {running && taskId ? <Button variant="destructive" disabled={cancelBacktest.isPending} onClick={() => void cancelBacktest.mutateAsync(taskId).catch((error) => toast.error(error instanceof Error ? error.message : '取消失败。'))}><Square />取消</Button> : <Button disabled={!canRun || createBacktest.isPending} onClick={() => void startRun(true)}><Play />运行 Quick Test</Button>}
                <Button variant="outline" disabled={!canRun || running || createBacktest.isPending} onClick={() => setConfirmOpen(true)}><FileChartColumn />运行正式回测</Button>
                <Button variant="ghost" disabled={!strategy.syntaxOk} onClick={openAdvancedWizard}><FlaskConical />高级向导</Button>
                {taskId ? <span className="text-xs text-muted-foreground">{progress}% · {taskId}</span> : null}
              </div>
            </CardContent>
          </Card>
          {result || runError ? <PlaygroundResult result={result} error={runError} /> : null}
        </TabsContent>
        <TabsContent value="progress"><ProgressViewer runs={runsQuery.data?.runs || []} loading={runsQuery.isLoading} /></TabsContent>
      </Tabs>

      <Dialog open={confirmOpen} onOpenChange={setConfirmOpen}>
        <DialogContent className="sm:max-w-xl">
          <DialogHeader><DialogTitle>确认正式回测</DialogTitle><DialogDescription>将生成非 draft 报告并进入报告中心。</DialogDescription></DialogHeader>
          <div className="grid gap-2 text-sm sm:grid-cols-2">
            <Summary label="数据" value={`${values.market === 'futures' ? '合约' : '现货'} · ${strategy.declaredUniverse.join(' / ')} · ${values.interval}`} />
            <Summary label="区间" value={`${values.startDate} 至 ${values.endDate}`} />
            <Summary label="资金" value={`${values.capital.toLocaleString('zh-CN')} USDT${values.market === 'futures' ? ` · ${values.leverage}x` : ''}`} />
            <Summary label="成本" value={`Maker ${defaultsQuery.data?.cost.makerFeeRate ?? '—'} · Taker ${defaultsQuery.data?.cost.takerFeeRate ?? '—'}`} />
            <Summary label="执行" value="当前收盘信号 · 下一根开盘成交" />
            <Summary label="风控" value={`最大回撤 ${formatPercent(defaultsQuery.data?.risk.maxDrawdownStopPercent)}`} />
          </div>
          <DialogFooter><Button variant="outline" onClick={() => setConfirmOpen(false)}>返回</Button><Button disabled={createBacktest.isPending} onClick={() => { setConfirmOpen(false); void startRun(false) }}><Play />确认运行</Button></DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}

export function buildPlaygroundSnapshot(strategy: LocalStrategy, values: PlaygroundValues, quick = true): BacktestConfigSnapshot {
  const config = normalizedStrategyConfig(strategy)
  const symbols = strategy.manifest && !strategy.manifest.universe.configurable
    ? strategy.declaredUniverse
    : quick ? [values.symbol] : strategy.declaredUniverse
  const primarySymbol = quick ? values.symbol : strategy.declaredUniverse[0] || values.symbol
  return {
    strategy: strategy.sourceKind === 'bundle'
      ? { strategyId: strategy.strategyId || strategy.id, strategyName: strategy.name, interface: 'ctx-v1', expectedBundleSha256: strategy.bundleSha256 || strategy.sourceSha256, market: values.market, params: values.params || {} }
      : { strategyId: `local-${strategy.id}`, strategyName: strategy.name, interface: 'script', market: values.market, params: { sourcePath: strategy.path, interface: 'script', ...strategy.strategyConfig } },
    dataset: { dataSource: 'warehouse', marketType: values.market, symbol: primarySymbol, symbols, timeframe: values.interval, startTime: values.startDate, endTime: values.endDate },
    capital: { initialBalance: values.capital, quoteCurrency: 'USDT' },
    futures: values.market === 'futures' ? { leverage: values.leverage, marginMode: config.marginMode } : {},
  }
}

export function PlaygroundResult({ result, error }: { result: AnalysisReport | null; error: BacktestErrorEvent | null }) {
  if (error) return <Card className="border-destructive/30 shadow-none"><CardHeader><CardTitle className="text-sm text-destructive">{error.errorType || '运行失败'}</CardTitle><CardDescription>{error.message}</CardDescription></CardHeader><CardContent>{error.missingRanges?.length ? <p className="mb-3 font-mono text-xs">缺口：{JSON.stringify(error.missingRanges)}</p> : null}{error.traceback ? <details><summary className="cursor-pointer text-xs text-muted-foreground">完整 traceback</summary><pre className="mt-3 max-h-80 overflow-auto rounded-md border bg-muted/30 p-3 font-mono text-xs whitespace-pre-wrap">{error.traceback}</pre></details> : null}</CardContent></Card>
  if (!result) return null
  const equity = arrayRows(result.series?.equity)
  const drawdown = arrayRows(result.series?.drawdown)
  const origin = String((result.meta as Record<string, unknown> | undefined)?.dataOrigin || (result.source as Record<string, unknown>).mode || '')
  const positions = positionBreakdown(result)
  const configEvents = arrayRows(result.events).filter((event) => event.type === 'position_config')
  return (
    <div className="space-y-[var(--section-gap)]">
      <div className="grid gap-3 sm:grid-cols-3"><Kpi label="总收益" value={formatPercent(result.summary.totalReturn)} /><Kpi label="最大回撤" value={formatPercent(result.summary.maxDrawdown)} /><Kpi label="交易数" value={formatNumber(result.summary.tradeCount, 0)} /></div>
      <Badge variant="outline">{originLabel(origin)}</Badge>
      {positions.length ? (
        <section className="overflow-hidden border-y">
          <div className="px-3 py-2"><h3 className="text-sm font-medium">组合仓位结果</h3></div>
          <Table className="min-w-[42rem]">
            <TableHeader><TableRow><TableHead>标的</TableHead><TableHead>已平交易</TableHead><TableHead>多 / 空</TableHead><TableHead>最高有效杠杆</TableHead><TableHead className="text-right">已实现 PnL</TableHead></TableRow></TableHeader>
            <TableBody>{positions.map((position) => <TableRow key={position.symbol}><TableCell className="font-mono">{position.symbol}</TableCell><TableCell>{position.tradeCount}</TableCell><TableCell>{position.longCount} / {position.shortCount}</TableCell><TableCell className="font-mono">{formatNumber(position.maxLeverage, 2)}x</TableCell><TableCell className="text-right font-mono">{formatNumber(position.pnl, 2)} USDT</TableCell></TableRow>)}</TableBody>
          </Table>
        </section>
      ) : null}
      {configEvents.length ? (
        <section className="border-y px-3 py-3">
          <h3 className="mb-2 text-sm font-medium">动态杠杆记录</h3>
          <div className="flex flex-wrap gap-2">{configEvents.map((event, index) => <Badge key={`${String(event.symbol)}-${String(event.time)}-${index}`} variant="outline" className="font-mono">{String(event.symbol || '—')} {formatNumber(finiteNumber(event.previous), 2)}x → {formatNumber(finiteNumber(event.value), 2)}x · {formatDateTime(finiteNumber(event.time))}</Badge>)}</div>
        </section>
      ) : null}
      <div className="grid gap-3 xl:grid-cols-2"><MiniChart title="权益曲线" data={equity} kind="line" /><MiniChart title="回撤曲线" data={drawdown} kind="area" /></div>
    </div>
  )
}

export function ProgressViewer({ runs, loading }: { runs: StrategyRunAttempt[]; loading: boolean }) {
  const successful = runs.filter((run) => run.status === 'completed' && run.summary && run.scenarioKey)
  const scenarios = [...new Set(successful.map((run) => run.scenarioKey))]
  const [selected, setSelected] = useState('')
  const active = selected || scenarios[0] || ''
  const chart = successful.filter((run) => run.scenarioKey === active).slice().reverse().map((run) => ({ time: new Date(run.createdAt).getTime(), value: Number(run.summary?.totalReturn || 0), hash: run.sourceSha256.slice(0, 8) }))
  if (loading) return <Skeleton className="h-80 w-full" />
  return <div className="space-y-[var(--section-gap)]"><Card className="shadow-none"><CardHeader className="border-b"><CardTitle className="text-sm">同场景收益演化</CardTitle><CardDescription>只有市场、标的、周期、区间、资金、杠杆和默认模型一致的运行才会连线。</CardDescription></CardHeader><CardContent className="space-y-3">{scenarios.length ? <Select value={active} onValueChange={setSelected}><SelectTrigger className="w-full max-w-xl"><SelectValue /></SelectTrigger><SelectContent>{scenarios.map((key) => { const run = successful.find((item) => item.scenarioKey === key)!; return <SelectItem key={key} value={key}>{run.marketType} · {run.symbol} · {run.interval} · {run.range.start} 至 {run.range.end} · {key.slice(0, 8)}</SelectItem> })}</SelectContent></Select> : null}{chart.length ? <ResponsiveContainer width="100%" height={260}><LineChart data={chart}><CartesianGrid stroke="var(--border)" strokeDasharray="3 3" vertical={false} /><XAxis dataKey="time" type="number" domain={['dataMin', 'dataMax']} tickFormatter={(value) => new Date(value).toLocaleDateString('zh-CN')} /><YAxis tickFormatter={(value) => formatPercent(value)} /><Tooltip labelFormatter={(value) => formatDateTime(value)} formatter={(value) => [formatPercent(value), '总收益']} /><Line dataKey="value" stroke="var(--info)" dot isAnimationActive={false} /></LineChart></ResponsiveContainer> : <div className="grid h-48 place-items-center text-sm text-muted-foreground">暂无可比较的成功运行。</div>}</CardContent></Card><Card className="overflow-hidden shadow-none"><CardHeader className="border-b"><CardTitle className="text-sm">运行时间线</CardTitle><CardDescription>成功、失败和取消都会保留；失败不进入绩效曲线。</CardDescription></CardHeader><CardContent className="p-0"><Table className="min-w-[52rem]"><TableHeader><TableRow><TableHead>时间</TableHead><TableHead>版本</TableHead><TableHead>场景</TableHead><TableHead>状态</TableHead><TableHead>收益 / 回撤 / 交易</TableHead><TableHead className="text-right">报告</TableHead></TableRow></TableHeader><TableBody>{runs.map((run) => <TableRow key={run.runId}><TableCell className="whitespace-nowrap text-xs">{formatDateTime(run.createdAt)}</TableCell><TableCell className="font-mono text-xs">{run.sourceSha256.slice(0, 8)}</TableCell><TableCell className="text-xs">{run.marketType} · {run.symbol} · {run.interval}</TableCell><TableCell><Badge variant={run.status === 'failed' ? 'destructive' : 'outline'}>{run.status}</Badge>{run.error?.message ? <p className="mt-1 max-w-64 truncate text-xs text-destructive" title={run.error.message}>{run.error.message}</p> : null}</TableCell><TableCell className="text-xs">{run.summary ? `${formatPercent(run.summary.totalReturn)} / ${formatPercent(run.summary.maxDrawdown)} / ${run.summary.tradeCount}` : '—'}</TableCell><TableCell className="text-right">{run.reportPath ? <Button variant="ghost" size="sm" asChild><Link to={`/reports/detail?path=${encodeURIComponent(run.reportPath)}`}><FileChartColumn />打开</Link></Button> : '—'}</TableCell></TableRow>)}{!runs.length ? <TableRow><TableCell colSpan={6} className="h-32 text-center text-sm text-muted-foreground">还没有运行记录。</TableCell></TableRow> : null}</TableBody></Table></CardContent></Card></div>
}

function MiniChart({ title, data, kind }: { title: string; data: Record<string, unknown>[]; kind: 'line' | 'area' }) { return <Card className="shadow-none"><CardHeader><CardTitle className="text-sm">{title}</CardTitle></CardHeader><CardContent>{data.length ? <ResponsiveContainer width="100%" height={230}>{kind === 'line' ? <LineChart data={data}><CartesianGrid stroke="var(--border)" strokeDasharray="3 3" vertical={false} /><XAxis dataKey="time" hide /><YAxis domain={['auto', 'auto']} width={64} /><Tooltip /><Line dataKey="value" stroke="var(--success)" dot={false} isAnimationActive={false} /></LineChart> : <AreaChart data={data}><CartesianGrid stroke="var(--border)" strokeDasharray="3 3" vertical={false} /><XAxis dataKey="time" hide /><YAxis domain={['dataMin', 0]} width={64} /><Tooltip /><Area dataKey="value" stroke="var(--destructive)" fill="var(--destructive)" fillOpacity={0.12} isAnimationActive={false} /></AreaChart>}</ResponsiveContainer> : <div className="grid h-56 place-items-center text-xs text-muted-foreground">暂无序列</div>}</CardContent></Card> }
function Field({ label, children }: { label: string; children: React.ReactNode }) { return <label className="space-y-1.5"><span className="text-xs font-medium">{label}</span>{children}</label> }
function BundleParameterField({ name, onChange, spec, value }: { name: string; onChange: (value: JsonValue) => void; spec: NonNullable<LocalStrategy['manifest']>['parameters'][string]; value: JsonValue | undefined }) {
  if (spec.type === 'boolean') return <Field label={spec.title}><div className="flex h-[var(--control-height)] items-center gap-2"><Switch checked={Boolean(value)} onCheckedChange={onChange} /><span className="font-mono text-xs text-muted-foreground">{name}</span></div></Field>
  if (spec.type === 'enum') return <Field label={spec.title}><Select value={String(value ?? '')} onValueChange={onChange}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent>{(spec.choices || []).map((choice) => <SelectItem key={choice} value={choice}>{choice}</SelectItem>)}</SelectContent></Select></Field>
  return <Field label={spec.title}><Input type={spec.type === 'integer' || spec.type === 'number' ? 'number' : 'text'} min={spec.minimum} max={spec.maximum} step={spec.step} minLength={spec.minLength} maxLength={spec.maxLength} value={String(value ?? '')} onChange={(event) => onChange(spec.type === 'integer' || spec.type === 'number' ? Number(event.target.value) : event.target.value)} title={spec.description} /></Field>
}
function bundleParameterValueIsValid(spec: NonNullable<LocalStrategy['manifest']>['parameters'][string], value: JsonValue | undefined) {
  if (spec.type === 'boolean') return typeof value === 'boolean'
  if (spec.type === 'enum') return typeof value === 'string' && Boolean(spec.choices?.includes(value))
  if (spec.type === 'string') return typeof value === 'string' && (spec.minLength === undefined || value.length >= spec.minLength) && (spec.maxLength === undefined || value.length <= spec.maxLength)
  if (typeof value !== 'number' || !Number.isFinite(value)) return false
  if (spec.type === 'integer' && !Number.isInteger(value)) return false
  return (spec.minimum === undefined || value >= spec.minimum) && (spec.maximum === undefined || value <= spec.maximum)
}
function Summary({ label, value }: { label: string; value: string }) { return <div className="rounded-md border p-3"><p className="text-xs text-muted-foreground">{label}</p><p className="mt-1">{value}</p></div> }
function Kpi({ label, value }: { label: string; value: string }) { return <Card className="shadow-none"><CardContent><p className="text-xs text-muted-foreground">{label}</p><p className="mt-1 font-mono text-xl font-semibold">{value}</p></CardContent></Card> }
function arrayRows(value: unknown) { return Array.isArray(value) ? value.filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === 'object') : [] }
function finiteNumber(value: unknown) { const number = Number(value); return Number.isFinite(number) ? number : 0 }
function positionBreakdown(result: AnalysisReport) {
  const dataset = result.configSnapshot.dataset as Record<string, unknown> | undefined
  const fallbackSymbol = String(dataset?.symbol || (result.source as Record<string, unknown>).symbol || 'UNKNOWN')
  const rows = new Map<string, { symbol: string; tradeCount: number; longCount: number; shortCount: number; maxLeverage: number; pnl: number }>()
  for (const trade of result.trades || []) {
    const symbol = String(trade.symbol || fallbackSymbol).toUpperCase()
    const row = rows.get(symbol) || { symbol, tradeCount: 0, longCount: 0, shortCount: 0, maxLeverage: 0, pnl: 0 }
    const direction = String(trade.direction || trade.positionSide || '').toUpperCase()
    row.tradeCount += 1
    row.longCount += direction === 'LONG' ? 1 : 0
    row.shortCount += direction === 'SHORT' ? 1 : 0
    row.maxLeverage = Math.max(row.maxLeverage, finiteNumber(trade.leverage))
    row.pnl += finiteNumber(trade.pnl)
    rows.set(symbol, row)
  }
  return [...rows.values()].sort((left, right) => left.symbol.localeCompare(right.symbol))
}
function originLabel(origin: string) { return origin === 'warehouse-fetched' ? '真实数据 · 本次已补齐' : origin === 'warehouse' ? '真实数据 · 本地仓库' : origin || '数据来源未知' }
function utcDate(offsetDays: number) { const value = new Date(); value.setUTCHours(0, 0, 0, 0); value.setUTCDate(value.getUTCDate() + offsetDays); return value.toISOString().slice(0, 10) }
function normalizedStrategyConfig(strategy?: LocalStrategy) {
  const raw = strategy?.strategyConfig || {}
  const market = strategy?.manifest?.market.default || (raw.market === 'futures' ? 'futures' : 'spot')
  const leverage = market === 'spot' ? 1 : Number(raw.leverage || 1)
  return {
    market: market as Market,
    leverage,
    marginMode: String(raw.marginMode || 'cross'),
    maxPositionFraction: Number(raw.capitalFraction || 1),
    maxTotalExposure: Number(raw.maxTotalExposure || leverage),
  }
}
function defaultValues(): PlaygroundValues { return { capital: 10_000, endDate: utcDate(-1), interval: '1h', leverage: 1, market: 'spot', params: {}, startDate: utcDate(-30), symbol: '' } }
