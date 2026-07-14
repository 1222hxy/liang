import { ArrowLeft, Ban, CheckCircle2, FileChartColumn, LoaderCircle, Radio, WifiOff, XCircle } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { Line, LineChart, ResponsiveContainer, Tooltip, YAxis } from 'recharts'
import { toast } from 'sonner'
import { ChartFrame } from '@/components/charts/chart-frame'
import { EvidenceInspector } from '@/components/evidence/evidence-inspector'
import { EvidenceTable } from '@/components/evidence/evidence-table'
import { PageHeader } from '@/components/layout/page-header'
import { SectionToolbar } from '@/components/layout/section-toolbar'
import { WorkspacePage } from '@/components/layout/workspace-page'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Progress } from '@/components/ui/progress'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { backtestEventKey, watchBacktestEvents, useBacktestStatusQuery, useCancelBacktestMutation } from '@/lib/api'
import type { BacktestStreamState } from '@/lib/api'
import { formatNumber, formatPercent, statusLabel } from '@/lib/format'
import type { BacktestEvent, BacktestMetricEvent } from '@/types'

const terminal = new Set(['completed', 'failed', 'cancelled'])
const maxEvents = 200
const maxMetricPoints = 120

type ConnectionState = BacktestStreamState | { attempt: 0; phase: 'idle' }

export function appendCapped<T>(items: T[], item: T, limit: number): T[] {
  return [...items.slice(-Math.max(0, limit - 1)), item]
}

export function ExperimentTaskPage() {
  const { taskId = '' } = useParams()
  const { data: current, error: statusError, refetch } = useBacktestStatusQuery(taskId)
  const cancelTask = useCancelBacktestMutation()
  const [events, setEvents] = useState<BacktestEvent[]>([])
  const [metrics, setMetrics] = useState<BacktestMetricEvent[]>([])
  const [receivedEvents, setReceivedEvents] = useState(0)
  const [connection, setConnection] = useState<ConnectionState>({ attempt: 0, phase: 'idle' })
  const statusRef = useRef(current?.status)

  useEffect(() => { statusRef.current = current?.status }, [current?.status])

  useEffect(() => {
    if (!taskId) return
    const controller = new AbortController()
    setEvents([])
    setMetrics([])
    setReceivedEvents(0)
    void watchBacktestEvents(taskId, {
      isTerminal: () => terminal.has(statusRef.current || ''),
      onEvent: (event) => {
        setReceivedEvents((count) => count + 1)
        setEvents((items) => appendCapped(items, event, maxEvents))
        if (isMetricEvent(event)) setMetrics((items) => appendCapped(items, event, maxMetricPoints))
        if (event.type === 'completed' || event.type === 'error') void refetch()
      },
      onReconnect: async () => {
        const result = await refetch()
        statusRef.current = result.data?.status
        return terminal.has(result.data?.status || '')
      },
      onStateChange: setConnection,
    }, controller.signal)
    return () => controller.abort()
  }, [refetch, taskId])

  async function cancel() {
    try {
      await cancelTask.mutateAsync(taskId)
      toast.success('已发送取消请求。')
      await refetch()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '取消失败。')
    }
  }

  const isTerminal = terminal.has(current?.status || '')
  const progress = Math.max(0, Math.min(100, current?.progress ?? 0))
  const connectionPresentation = streamPresentation(connection, isTerminal)
  const droppedEvents = Math.max(0, receivedEvents - events.length)

  return (
    <WorkspacePage>
      <PageHeader
        title="实验运行"
        meta={taskId}
        actions={(
          <>
            <Button variant="outline" asChild><Link to="/tasks"><ArrowLeft className="size-4" />任务中心</Link></Button>
            {current && !isTerminal ? <Button variant="outline" onClick={cancel} disabled={cancelTask.isPending}><Ban className="size-4" />取消任务</Button> : null}
            {isTerminal && current?.reportPath ? <Button asChild><Link to={`/reports/detail?path=${encodeURIComponent(current.reportPath)}`}><FileChartColumn className="size-4" />打开报告</Link></Button> : null}
          </>
        )}
      />

      {statusError ? <Alert variant="destructive"><XCircle className="size-4" /><AlertTitle>无法读取任务</AlertTitle><AlertDescription>{statusError.message}</AlertDescription></Alert> : null}
      {connection.phase === 'offline' || connection.phase === 'reconnecting' ? (
        <Alert aria-live="polite"><WifiOff className="size-4" /><AlertTitle>{connection.phase === 'offline' ? '浏览器当前离线' : `事件流正在重连（第 ${connection.attempt} 次）`}</AlertTitle><AlertDescription>{connection.error?.message || '任务状态仍会从服务端补读；恢复后不会重复插入已接收事件。'}</AlertDescription></Alert>
      ) : null}

      <section className="grid gap-[var(--section-gap)] lg:grid-cols-[minmax(0,1fr)_18rem]">
        <Card className="shadow-none">
          <CardHeader className="border-b"><div className="flex items-center justify-between gap-4"><div><CardTitle className="flex items-center gap-2 text-base">{isTerminal ? current?.status === 'completed' ? <CheckCircle2 className="size-4 text-success" /> : <XCircle className="size-4 text-destructive" /> : <LoaderCircle className="size-4 animate-spin text-primary" />}任务状态</CardTitle><CardDescription className="mt-1 font-mono">{taskId}</CardDescription></div><Badge variant={current?.status === 'completed' ? 'default' : current?.status === 'failed' ? 'destructive' : 'secondary'}>{statusLabel(current?.status)}</Badge></div></CardHeader>
          <CardContent className="space-y-4">
            <div><div className="mb-2 flex justify-between text-xs"><span className="text-muted-foreground">总体进度</span><span className="numeric font-medium">{progress}%</span></div><Progress value={progress} className="h-2" /></div>
            <p className="text-sm leading-5 text-muted-foreground">{current?.message || '正在等待量化服务返回任务状态。'}</p>
            <dl className="grid divide-y rounded-lg border sm:grid-cols-2 sm:divide-x sm:divide-y-0">
              <TaskFact label="已处理数据" value={formatNumber(current?.processedBars, 0)} />
              <TaskFact label="总数据量" value={formatNumber(current?.totalBars, 0)} />
            </dl>
          </CardContent>
        </Card>

        <Card className="shadow-none">
          <CardHeader className="border-b"><CardTitle className="flex items-center gap-2 text-sm"><Radio className="size-4 text-primary" />事件连接</CardTitle></CardHeader>
          <CardContent className="space-y-3 text-xs">
            <div className="flex items-center justify-between gap-3"><span className="text-muted-foreground">状态</span><Badge variant="outline" className={connectionPresentation.className}>{connectionPresentation.label}</Badge></div>
            <div className="flex items-center justify-between gap-3"><span className="text-muted-foreground">重连次数</span><span className="numeric font-medium">{connection.attempt}</span></div>
            <div className="flex items-center justify-between gap-3"><span className="text-muted-foreground">接收事件</span><span className="numeric font-medium">{receivedEvents}</span></div>
            <div className="flex items-center justify-between gap-3"><span className="text-muted-foreground">保留事件</span><span className="numeric font-medium">{events.length} / {maxEvents}</span></div>
            <div className="flex items-center justify-between gap-3"><span className="text-muted-foreground">已截断</span><span className={`numeric font-medium ${droppedEvents ? 'text-warning' : ''}`}>{droppedEvents}</span></div>
            <p className="border-t pt-3 leading-5 text-muted-foreground">断流后指数退避重连，并先补读服务端任务状态。</p>
          </CardContent>
        </Card>
      </section>

      <section className="space-y-3">
        <SectionToolbar title="实时研究指标" description={`最近 ${maxMetricPoints} 个 metric 事件；权益与回撤分别自适应刻度。`} />
        {metrics.length ? <MetricSparklines metrics={metrics} /> : <div className="grid h-40 place-items-center rounded-lg border border-dashed text-xs text-muted-foreground">等待服务端发送权益与回撤指标…</div>}
      </section>

      {droppedEvents ? <Alert className="border-warning/45 bg-warning/5"><WifiOff className="size-4 text-warning" /><AlertTitle>任务事件已截断</AlertTitle><AlertDescription>本次页面会话已接收 {receivedEvents} 条事件，当前保留最近 {events.length} 条，共 {droppedEvents} 条较早事件不再驻留浏览器内存。</AlertDescription></Alert> : null}

      <Tabs defaultValue="events" className="space-y-3">
        <TabsList variant="line"><TabsTrigger value="events">结构化事件</TabsTrigger><TabsTrigger value="status">原始任务状态</TabsTrigger></TabsList>
        <TabsContent value="events"><EvidenceTable title="任务事件" description="去重后的 SSE 日志、进度、成交与指标事件；最新事件优先" records={events.slice().reverse().map((event) => ({ ...event, summary: 'message' in event ? undefined : eventMessage(event), eventKey: backtestEventKey(event) }))} preferredColumns={['timestamp', 'type', 'message', 'summary', 'progress', 'equity']} /></TabsContent>
        <TabsContent value="status"><EvidenceInspector data={current || { backtestId: taskId, status: 'unknown' }} label="任务状态响应" defaultExpandedDepth={2} /></TabsContent>
      </Tabs>
    </WorkspacePage>
  )
}

function TaskFact({ label, value }: { label: string; value: string }) {
  return <div className="px-3 py-2.5"><dt className="text-xs text-muted-foreground">{label}</dt><dd className="numeric mt-1 text-base font-medium">{value}</dd></div>
}

function MetricSparklines({ metrics }: { metrics: BacktestMetricEvent[] }) {
  const data = metrics.map((metric, index) => ({ ...metric, index }))
  const latest = metrics.at(-1)
  return (
    <div className="grid gap-[var(--section-gap)] sm:grid-cols-2">
      <MetricSparkline data={data} dataKey="equity" color="var(--success)" label="权益" value={formatNumber(latest?.equity, 2)} />
      <MetricSparkline data={data} dataKey="maxDrawdownPercent" color="var(--destructive)" label="最大回撤" value={formatPercent(latest?.maxDrawdownPercent)} />
    </div>
  )
}

function MetricSparkline({ color, data, dataKey, label, value }: { color: string; data: Array<Record<string, number | string | null | undefined>>; dataKey: string; label: string; value: string }) {
  return (
    <ChartFrame title={`${label}实时曲线`} description={`当前值 ${value}`} data={data} preferredColumns={['timestamp', dataKey]}>
      <ResponsiveContainer width="100%" height={160}><LineChart data={data}><YAxis hide domain={['auto', 'auto']} /><Tooltip formatter={(number) => formatNumber(number, 4)} labelFormatter={() => label} /><Line type="monotone" dataKey={dataKey} stroke={color} strokeWidth={1.5} dot={false} isAnimationActive={false} /></LineChart></ResponsiveContainer>
    </ChartFrame>
  )
}

function eventMessage(event: BacktestEvent): string {
  if ('message' in event) return String(event.message)
  if (isMetricEvent(event)) return `权益 ${formatNumber(event.equity, 2)} · 收益 ${formatPercent(event.returnPercent)} · 回撤 ${formatPercent(event.maxDrawdownPercent)}`
  if (event.type === 'trade') return `${event.symbol} · ${event.side} · ${formatNumber(event.quantity, 8)} @ ${formatNumber(event.fillPrice, 4)}`
  if (event.type === 'completed') return `报告 ${event.reportPath}`
  return JSON.stringify(event)
}

function isMetricEvent(event: BacktestEvent): event is BacktestMetricEvent {
  return event.type === 'metric' && typeof event.equity === 'number' && typeof event.maxDrawdownPercent === 'number' && typeof event.returnPercent === 'number'
}

function streamPresentation(connection: ConnectionState, isTerminal: boolean) {
  if (isTerminal || connection.phase === 'closed') return { label: '已结束', className: 'text-muted-foreground' }
  if (connection.phase === 'open') return { label: '实时', className: 'border-success/30 text-success' }
  if (connection.phase === 'offline') return { label: '离线', className: 'border-warning/30 text-warning' }
  if (connection.phase === 'reconnecting') return { label: '重连中', className: 'border-warning/30 text-warning' }
  return { label: '连接中', className: 'text-info' }
}
