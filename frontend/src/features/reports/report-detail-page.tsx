import { ArrowLeft, Download, FileJson, RotateCcw, ShieldCheck, TrendingDown, TrendingUp } from 'lucide-react'
import { lazy, Suspense } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { toast } from 'sonner'
import type { ResearchCandle, ResearchCustomSeries, ResearchMarker } from '@/components/charts/research-candlestick-chart'
import { PageHeader } from '@/components/layout/page-header'
import { StatTile } from '@/components/layout/stat-tile'
import { WorkspacePage } from '@/components/layout/workspace-page'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { saveDownload, useAnalysisRunQuery, useCreateValidationMutation, useExportAnalysisMutation } from '@/lib/api'
import { formatDateTime, formatNumber, formatPercent } from '@/lib/format'
import type { BacktestConfigSnapshot } from '@/types'
import { ReportPerformanceCharts } from './report-performance-charts'
import { TradeAuditTable } from './trade-audit-table'
import { ValidationPanel } from './validation/validation-panel'

type Row = Record<string, unknown>

const ResearchCandlestickChart = lazy(() => import('@/components/charts/research-candlestick-chart').then((module) => ({ default: module.ResearchCandlestickChart })))

function rows(value: unknown): Row[] {
  return Array.isArray(value) ? value.filter((item): item is Row => Boolean(item && typeof item === 'object')) : []
}

function number(value: unknown): number {
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : 0
}

function row(value: unknown): Row | undefined {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Row : undefined
}

export function ReportDetailPage() {
  const [params] = useSearchParams()
  const navigate = useNavigate()
  const path = params.get('path') || ''
  const report = useAnalysisRunQuery(path, Boolean(path))
  const exporter = useExportAnalysisMutation()
  const validationTask = useCreateValidationMutation()
  const data = report.data
  const summary = data?.summary
  const series = data?.series ?? {}
  const equity = rows(series.equity)
  const drawdown = rows(series.drawdown)
  const pnl = rows(series.pnlDistribution)
  const candles = rows(series.price).map((item) => ({ time: number(item.time), open: number(item.open), high: number(item.high), low: number(item.low), close: number(item.close) })).filter((item) => item.time && item.open) as ResearchCandle[]
  const markers = rows(series.markers).map((item) => ({ time: number(item.time), action: String(item.action || ''), label: String(item.label || ''), side: String(item.side || '') })).filter((item) => item.time) as ResearchMarker[]
  const customSeries = Object.entries(series.custom ?? {}).map(([name, points]) => ({ name, points: points.map((point) => ({ time: point.time, value: point.value })) })) as ResearchCustomSeries[]
  const trades = data?.trades ?? []
  const strategyName = String(data?.strategy?.name || data?.strategy?.strategyName || '量化策略报告')
  const sourceSymbol = String(data?.source?.symbol || (Array.isArray(data?.source?.symbols) ? data.source.symbols.join(', ') : ''))
  const validationDisabledReason = l1ValidationReason(row(data?.configSnapshot?.dataset), data?.source)

  async function download(format: 'json' | 'csv') {
    if (!path) return
    try {
      const result = await exporter.mutateAsync({ path, format })
      saveDownload(result, `${data?.reportId || 'report'}.${format}`)
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '导出失败。')
    }
  }

  async function runValidation() {
    if (!data || validationDisabledReason) {
      if (validationDisabledReason) toast.error(validationDisabledReason)
      return
    }
    try {
      const task = await validationTask.mutateAsync({ name: `${strategyName} 稳健性验证`, configSnapshot: data.configSnapshot as BacktestConfigSnapshot })
      toast.success('稳健性验证任务已创建。')
      navigate(`/experiments/${encodeURIComponent(task.backtestId)}`)
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '验证任务创建失败。')
    }
  }

  if (!path) return <Alert variant="destructive"><FileJson className="size-4" /><AlertTitle>缺少报告路径</AlertTitle><AlertDescription>请从报告中心重新打开一份报告。</AlertDescription></Alert>
  if (report.isLoading) return <div className="space-y-[var(--page-gap)]"><Skeleton className="h-16 w-full" /><Skeleton className="h-24 w-full" /><Skeleton className="h-80 w-full" /></div>
  if (report.error || !data || !summary) return <Alert variant="destructive"><FileJson className="size-4" /><AlertTitle>报告加载失败</AlertTitle><AlertDescription>{report.error?.message || '报告内容不可用。'}</AlertDescription></Alert>

  return (
    <WorkspacePage>
      <PageHeader
        title={strategyName}
        meta={`${sourceSymbol || '多标的'} · ${String(data.source?.interval || '—')} · ${formatDateTime(data.generatedAt || data.createdAt)}`}
        actions={(
          <>
            <Button variant="ghost" asChild><Link to="/reports"><ArrowLeft className="size-4" />报告中心</Link></Button>
            <Button variant="outline" onClick={() => navigate('/experiments/new?clone=report', { state: { configSnapshot: data.configSnapshot, reportName: strategyName } })}><RotateCcw className="size-4" />以此配置重跑</Button>
            <Button variant="outline" onClick={runValidation} disabled={validationTask.isPending || Boolean(validationDisabledReason)} title={validationDisabledReason}><ShieldCheck className="size-4" />{validationTask.isPending ? '创建验证…' : '稳健性验证'}</Button>
            <Button variant="outline" onClick={() => download('csv')} disabled={exporter.isPending}><Download className="size-4" />成交 CSV</Button>
            <Button onClick={() => download('json')} disabled={exporter.isPending}><Download className="size-4" />完整 JSON</Button>
          </>
        )}
      />

      <section className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5" aria-label="报告关键指标">
        <StatTile icon={number(summary.totalReturn) >= 0 ? TrendingUp : TrendingDown} label="总收益" value={formatPercent(summary.totalReturn)} tone={number(summary.totalReturn) >= 0 ? 'success' : 'destructive'} valueClassName={number(summary.totalReturn) >= 0 ? 'text-success' : 'text-destructive'} />
        <StatTile label="期末资金" value={formatNumber(summary.finalCapital, 2)} />
        <StatTile icon={TrendingDown} label="最大回撤" value={formatPercent(summary.maxDrawdown)} tone="destructive" valueClassName="text-destructive" />
        <StatTile label="胜率" value={formatPercent(summary.winRate)} />
        <StatTile label="成交笔数" value={formatNumber(summary.tradeCount, 0)} />
      </section>

      <Tabs defaultValue="performance" className="space-y-[var(--section-gap)]">
        <TabsList className="max-w-full justify-start overflow-x-auto"><TabsTrigger value="performance">绩效</TabsTrigger><TabsTrigger value="price">价格与信号</TabsTrigger><TabsTrigger value="trades">成交审计</TabsTrigger><TabsTrigger value="validation">稳健性验证</TabsTrigger><TabsTrigger value="snapshot">参数快照</TabsTrigger></TabsList>
        <TabsContent value="performance"><ReportPerformanceCharts equity={equity} drawdown={drawdown} pnl={pnl} /></TabsContent>
        <TabsContent value="price"><Card className="shadow-none"><CardHeader className="border-b"><CardTitle className="text-sm">回测价格与策略标记</CardTitle><CardDescription>自定义研究序列显示在价格下方独立面板；仅用于只读报告回放。</CardDescription></CardHeader><CardContent>{candles.length ? <Suspense fallback={<div className="h-[390px] animate-pulse rounded-lg bg-muted" />}><ResearchCandlestickChart candles={candles} markers={markers} customSeries={customSeries} /></Suspense> : <Empty text="当前报告没有价格序列。" />}</CardContent></Card></TabsContent>
        <TabsContent value="trades"><TradeAuditTable trades={trades} /></TabsContent>
        <TabsContent value="validation"><ValidationPanel validation={data.validation} onRun={runValidation} isRunning={validationTask.isPending} disabledReason={validationDisabledReason} /></TabsContent>
        <TabsContent value="snapshot"><Card className="shadow-none"><CardHeader className="border-b"><CardTitle className="text-sm">实验参数快照</CardTitle><CardDescription>用于复现本次研究，不包含浏览器凭据。</CardDescription></CardHeader><CardContent><pre className="max-h-[36rem] overflow-auto rounded-lg border bg-muted/35 p-[var(--card-padding)] font-mono text-xs leading-5">{JSON.stringify(data.configSnapshot, null, 2)}</pre></CardContent></Card></TabsContent>
      </Tabs>
    </WorkspacePage>
  )
}

function Empty({ text }: { text: string }) {
  return <div className="py-16 text-center text-sm text-muted-foreground">{text}</div>
}

function l1ValidationReason(dataset: Record<string, unknown> | undefined, source: Record<string, unknown> | undefined) {
  const dataSource = String(dataset?.dataSource || source?.mode || '')
  return dataSource === 'l1-parquet' || dataSource.includes('l1-observed') ? 'L1 观测回放暂不支持基于 K 线的稳健性验证。' : undefined
}

export const reportDetailInternals = { l1ValidationReason }
