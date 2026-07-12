import { ArrowLeft, Download, FileJson, ShieldCheck, TrendingDown, TrendingUp } from 'lucide-react'
import { lazy, Suspense } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { Area, AreaChart, Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { toast } from 'sonner'
import type { ResearchCandle, ResearchCustomSeries, ResearchMarker } from '@/components/charts/research-candlestick-chart'
import { PageHeader } from '@/components/layout/page-header'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { saveDownload, useAnalysisRunQuery, useExportAnalysisMutation } from '@/lib/api'
import { formatDateTime, formatNumber, formatPercent } from '@/lib/format'

type Row = Record<string, unknown>

const ResearchCandlestickChart = lazy(() => import('@/components/charts/research-candlestick-chart').then((module) => ({ default: module.ResearchCandlestickChart })))

function rows(value: unknown): Row[] { return Array.isArray(value) ? value.filter((item): item is Row => Boolean(item && typeof item === 'object')) : [] }
function number(value: unknown): number { const parsed = Number(value); return Number.isFinite(parsed) ? parsed : 0 }

export function ReportDetailPage() {
  const [params] = useSearchParams()
  const path = params.get('path') || ''
  const report = useAnalysisRunQuery(path, Boolean(path))
  const exporter = useExportAnalysisMutation()
  const data = report.data
  const summary = data?.summary
  const series = data?.series ?? {}
  const equity = rows(series.equity)
  const drawdown = rows(series.drawdown)
  const pnl = rows(series.pnlDistribution)
  const candles = rows(series.price).map((item) => ({ time: number(item.time), open: number(item.open), high: number(item.high), low: number(item.low), close: number(item.close) })).filter((item) => item.time && item.open) as ResearchCandle[]
  const markers = rows(series.markers).map((item) => ({ time: number(item.time), action: String(item.action || ''), label: String(item.label || ''), side: String(item.side || '') })).filter((item) => item.time) as ResearchMarker[]
  const customSeries = Object.entries(series.custom ?? {}).map(([name, points]) => ({
    name,
    points: points.map((point) => ({ time: point.time, value: point.value })),
  })) as ResearchCustomSeries[]
  const trades = data?.trades ?? []
  const strategyName = String(data?.strategy?.name || data?.strategy?.strategyName || '量化策略报告')
  const sourceSymbol = String(data?.source?.symbol || (Array.isArray(data?.source?.symbols) ? data.source.symbols.join(', ') : ''))

  async function download(format: 'json' | 'csv') {
    if (!path) return
    try { const result = await exporter.mutateAsync({ path, format }); saveDownload(result, `${data?.reportId || 'report'}.${format}`) } catch (error) { toast.error(error instanceof Error ? error.message : '导出失败。') }
  }

  if (!path) return <Alert variant="destructive"><FileJson className="size-4" /><AlertTitle>缺少报告路径</AlertTitle><AlertDescription>请从报告中心重新打开一份报告。</AlertDescription></Alert>
  if (report.isLoading) return <div className="space-y-5"><Skeleton className="h-28 w-full" /><Skeleton className="h-32 w-full" /><Skeleton className="h-96 w-full" /></div>
  if (report.error || !data || !summary) return <Alert variant="destructive"><FileJson className="size-4" /><AlertTitle>报告加载失败</AlertTitle><AlertDescription>{report.error?.message || '报告内容不可用。'}</AlertDescription></Alert>

  return (
    <div className="space-y-8">
      <PageHeader eyebrow="Research report" title={strategyName} description={`${sourceSymbol || '多标的'} · ${String(data.source?.interval || '—')} · ${formatDateTime(data.generatedAt || data.createdAt)}`} actions={<><Button variant="ghost" asChild><Link to="/reports"><ArrowLeft className="size-4" />报告中心</Link></Button><Button variant="outline" onClick={() => download('csv')}><Download className="size-4" />成交 CSV</Button><Button onClick={() => download('json')}><Download className="size-4" />完整 JSON</Button></>} />

      <section className="grid gap-4 sm:grid-cols-2 xl:grid-cols-5"><Kpi label="总收益" value={formatPercent(summary.totalReturn)} positive={number(summary.totalReturn) >= 0} /><Kpi label="期末资金" value={formatNumber(summary.finalCapital, 2)} /><Kpi label="最大回撤" value={formatPercent(summary.maxDrawdown)} negative /><Kpi label="胜率" value={formatPercent(summary.winRate)} /><Kpi label="成交笔数" value={formatNumber(summary.tradeCount, 0)} /></section>

      <Tabs defaultValue="performance" className="space-y-5"><TabsList className="max-w-full justify-start overflow-x-auto"><TabsTrigger value="performance">绩效</TabsTrigger><TabsTrigger value="price">价格与信号</TabsTrigger><TabsTrigger value="trades">成交审计</TabsTrigger><TabsTrigger value="validation">稳健性验证</TabsTrigger><TabsTrigger value="snapshot">参数快照</TabsTrigger></TabsList>
        <TabsContent value="performance" className="grid gap-5 xl:grid-cols-2">
          <ChartCard title="权益曲线" description="策略净权益随时间的变化"><ResponsiveContainer width="100%" height={300}><LineChart data={equity}><CartesianGrid strokeDasharray="3 3" vertical={false} stroke="var(--border)" /><XAxis dataKey="time" hide /><YAxis width={70} tick={{ fontSize: 11 }} /><Tooltip contentStyle={{ background: 'var(--popover)', borderColor: 'var(--border)', borderRadius: 10 }} /><Line type="monotone" dataKey="value" stroke="var(--chart-1)" strokeWidth={2} dot={false} /></LineChart></ResponsiveContainer></ChartCard>
          <ChartCard title="回撤曲线" description="相对于历史权益高点的下行幅度"><ResponsiveContainer width="100%" height={300}><AreaChart data={drawdown}><CartesianGrid strokeDasharray="3 3" vertical={false} stroke="var(--border)" /><XAxis dataKey="time" hide /><YAxis width={70} tick={{ fontSize: 11 }} /><Tooltip contentStyle={{ background: 'var(--popover)', borderColor: 'var(--border)', borderRadius: 10 }} /><Area type="monotone" dataKey="value" stroke="var(--chart-5)" fill="var(--chart-5)" fillOpacity={0.13} /></AreaChart></ResponsiveContainer></ChartCard>
          <ChartCard title="逐笔盈亏分布" description="策略成交结果的离散分布" wide><ResponsiveContainer width="100%" height={300}><BarChart data={pnl}><CartesianGrid strokeDasharray="3 3" vertical={false} stroke="var(--border)" /><XAxis dataKey="tradeId" tick={{ fontSize: 10 }} /><YAxis width={70} tick={{ fontSize: 11 }} /><Tooltip contentStyle={{ background: 'var(--popover)', borderColor: 'var(--border)', borderRadius: 10 }} /><Bar dataKey="pnl" fill="var(--chart-3)" radius={[4, 4, 0, 0]} /></BarChart></ResponsiveContainer></ChartCard>
        </TabsContent>
        <TabsContent value="price"><Card className="shadow-none"><CardHeader><CardTitle className="text-base">回测价格与策略标记</CardTitle><CardDescription>自定义研究序列显示在价格下方的独立面板；仅用于报告回放。</CardDescription></CardHeader><CardContent>{candles.length ? <Suspense fallback={<div className="h-[390px] animate-pulse rounded-xl bg-muted" />}><ResearchCandlestickChart candles={candles} markers={markers} customSeries={customSeries} /></Suspense> : <Empty text="当前报告没有价格序列。" />}</CardContent></Card></TabsContent>
        <TabsContent value="trades"><Card className="overflow-hidden shadow-none"><CardHeader><CardTitle className="text-base">成交审计</CardTitle><CardDescription>只读展示策略运行产生的成交、成本和退出原因。</CardDescription></CardHeader><CardContent className="p-0">{trades.length ? <Table><TableHeader><TableRow><TableHead>编号</TableHead><TableHead>方向</TableHead><TableHead>入场</TableHead><TableHead>退出</TableHead><TableHead className="text-right">数量</TableHead><TableHead className="text-right">PnL</TableHead><TableHead>退出原因</TableHead></TableRow></TableHeader><TableBody>{trades.slice(0, 200).map((trade, index) => <TableRow key={String(trade.tradeId || index)}><TableCell className="font-mono text-xs">{String(trade.tradeId || index + 1)}</TableCell><TableCell><Badge variant="outline">{String(trade.direction || '—')}</Badge></TableCell><TableCell className="numeric">{formatNumber(trade.entryPrice, 4)}</TableCell><TableCell className="numeric">{formatNumber(trade.exitPrice, 4)}</TableCell><TableCell className="numeric text-right">{formatNumber(trade.quantity, 6)}</TableCell><TableCell className={`numeric text-right ${number(trade.pnl) >= 0 ? 'text-success' : 'text-destructive'}`}>{formatNumber(trade.pnl, 2)}</TableCell><TableCell className="max-w-60 truncate text-xs text-muted-foreground">{String(trade.exitReason || '—')}</TableCell></TableRow>)}</TableBody></Table> : <Empty text="当前报告没有成交记录。" />}</CardContent></Card></TabsContent>
        <TabsContent value="validation"><ValidationPanel validation={data.validation} /></TabsContent>
        <TabsContent value="snapshot"><Card className="shadow-none"><CardHeader><CardTitle className="text-base">实验参数快照</CardTitle><CardDescription>用于复现本次研究，不包含浏览器凭据。</CardDescription></CardHeader><CardContent><pre className="max-h-[36rem] overflow-auto rounded-xl border bg-muted/35 p-5 font-mono text-xs leading-6">{JSON.stringify(data.configSnapshot, null, 2)}</pre></CardContent></Card></TabsContent>
      </Tabs>
    </div>
  )
}

function Kpi({ label, value, positive, negative }: { label: string; value: string; positive?: boolean; negative?: boolean }) { return <Card className="shadow-none"><CardContent className="p-5"><div className="flex items-center justify-between"><p className="text-xs text-muted-foreground">{label}</p>{positive === true ? <TrendingUp className="size-4 text-success" /> : negative ? <TrendingDown className="size-4 text-destructive" /> : null}</div><p className={`numeric mt-3 text-2xl font-medium tracking-[-0.03em] ${positive === true ? 'text-success' : positive === false ? 'text-destructive' : ''}`}>{value}</p></CardContent></Card> }
function ChartCard({ title, description, children, wide }: { title: string; description: string; children: React.ReactNode; wide?: boolean }) { return <Card className={`shadow-none ${wide ? 'xl:col-span-2' : ''}`}><CardHeader><CardTitle className="text-base">{title}</CardTitle><CardDescription>{description}</CardDescription></CardHeader><CardContent>{children}</CardContent></Card> }
function Empty({ text }: { text: string }) { return <div className="py-20 text-center text-sm text-muted-foreground">{text}</div> }
function ValidationPanel({ validation }: { validation: unknown }) { const value = validation && typeof validation === 'object' ? validation as Row : null; return <Card className="shadow-none"><CardHeader><CardTitle className="flex items-center gap-2 text-base"><ShieldCheck className="size-4 text-violet" />稳健性验证</CardTitle><CardDescription>Walk-forward、参数敏感度、Monte Carlo 与过拟合风险证据。</CardDescription></CardHeader><CardContent>{value ? <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">{Object.entries(value).slice(0, 12).map(([key, item]) => <div key={key} className="rounded-xl border bg-muted/20 p-4"><p className="truncate font-mono text-xs text-muted-foreground">{key}</p><p className="mt-2 truncate text-sm font-medium">{typeof item === 'object' ? '查看完整 JSON' : String(item)}</p></div>)}</div> : <Alert><ShieldCheck className="size-4" /><AlertTitle>尚未运行验证套件</AlertTitle><AlertDescription>从报告操作或回测实验创建验证任务后，这里将展示稳健性证据。</AlertDescription></Alert>}</CardContent></Card> }
