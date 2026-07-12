import { Ban, CheckCircle2, FileChartColumn, LoaderCircle, Radio, TerminalSquare, XCircle } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { toast } from 'sonner'
import { PageHeader } from '@/components/layout/page-header'
import { WorkspacePage } from '@/components/layout/workspace-page'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Progress } from '@/components/ui/progress'
import { ScrollArea } from '@/components/ui/scroll-area'
import { streamBacktestEvents, useBacktestStatusQuery, useCancelBacktestMutation } from '@/lib/api'
import { statusLabel } from '@/lib/format'
import type { BacktestEvent } from '@/types'

const terminal = new Set(['completed', 'failed', 'cancelled'])

export function ExperimentTaskPage() {
  const { taskId = '' } = useParams()
  const { data: current, error: statusError, refetch } = useBacktestStatusQuery(taskId)
  const cancelTask = useCancelBacktestMutation()
  const [events, setEvents] = useState<BacktestEvent[]>([])
  const seen = useRef(new Set<string>())

  useEffect(() => {
    if (!taskId || terminal.has(current?.status || '')) return
    const controller = new AbortController()
    streamBacktestEvents(taskId, (event) => {
      const key = `${event.type}:${event.timestamp}:${'message' in event ? String(event.message) : ''}`
      if (seen.current.has(key)) return
      seen.current.add(key)
      setEvents((current) => [...current.slice(-199), event])
      if (event.type === 'completed' || event.type === 'error') void refetch()
    }, controller.signal).catch((error) => {
      if (!controller.signal.aborted) toast.error(error instanceof Error ? error.message : '任务事件流中断。')
    })
    return () => controller.abort()
  }, [current?.status, refetch, taskId])

  async function cancel() {
    try { await cancelTask.mutateAsync(taskId); toast.success('已发送取消请求。'); await refetch() } catch (error) { toast.error(error instanceof Error ? error.message : '取消失败。') }
  }

  const isTerminal = terminal.has(current?.status || '')

  return (
    <WorkspacePage>
      <PageHeader title="实验运行" meta={taskId} actions={!isTerminal ? <Button variant="outline" onClick={cancel} disabled={cancelTask.isPending}><Ban className="size-4" />取消任务</Button> : current?.reportPath ? <Button asChild><Link to={`/reports/detail?path=${encodeURIComponent(current.reportPath)}`}><FileChartColumn className="size-4" />打开报告</Link></Button> : undefined} />

      {statusError ? <Alert variant="destructive"><XCircle className="size-4" /><AlertTitle>无法读取任务</AlertTitle><AlertDescription>{statusError.message}</AlertDescription></Alert> : null}

      <section className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_22rem]">
        <Card className="shadow-none"><CardHeader><div className="flex items-center justify-between gap-4"><div><CardTitle className="flex items-center gap-2 text-base">{isTerminal ? current?.status === 'completed' ? <CheckCircle2 className="size-4 text-success" /> : <XCircle className="size-4 text-destructive" /> : <LoaderCircle className="size-4 animate-spin text-primary" />}任务状态</CardTitle><CardDescription className="mt-1 font-mono">{taskId}</CardDescription></div><Badge variant={current?.status === 'completed' ? 'default' : current?.status === 'failed' ? 'destructive' : 'secondary'}>{statusLabel(current?.status)}</Badge></div></CardHeader><CardContent className="space-y-5"><div><div className="mb-2 flex justify-between text-xs"><span className="text-muted-foreground">总体进度</span><span className="numeric font-medium">{current?.progress ?? 0}%</span></div><Progress value={current?.progress ?? 0} className="h-2" /></div><p className="text-sm leading-6 text-muted-foreground">{current?.message || '正在等待量化服务返回任务状态。'}</p><div className="grid gap-3 sm:grid-cols-2"><div className="rounded-xl border bg-muted/20 p-4"><p className="text-xs text-muted-foreground">已处理数据</p><p className="numeric mt-2 text-lg font-medium">{current?.processedBars ?? 0}</p></div><div className="rounded-xl border bg-muted/20 p-4"><p className="text-xs text-muted-foreground">总数据量</p><p className="numeric mt-2 text-lg font-medium">{current?.totalBars ?? 0}</p></div></div></CardContent></Card>

        <Card className="shadow-none"><CardHeader><CardTitle className="flex items-center gap-2 text-base"><Radio className="size-4 text-primary" />运行原则</CardTitle></CardHeader><CardContent className="space-y-4 text-xs leading-5 text-muted-foreground"><p>策略生成决策，运行时完成撮合、成本与风险约束。</p><p>取消操作只停止当前自动任务，不会产生任何人工交易指令。</p><p>报告完成后保留参数快照、成交审计和验证证据。</p></CardContent></Card>
      </section>

      <Card className="overflow-hidden border-code-foreground/10 bg-code-surface text-code-foreground shadow-none"><CardHeader className="border-b border-code-foreground/10"><CardTitle className="flex items-center gap-2 text-sm text-inherit"><TerminalSquare className="size-4 text-code-accent" />任务事件</CardTitle><CardDescription className="text-code-muted">SSE 日志与进度事件</CardDescription></CardHeader><CardContent className="p-0"><ScrollArea className="h-80"><div className="space-y-1 p-5 font-mono text-xs leading-5">{events.length ? events.map((event, index) => <div key={`${event.timestamp}-${index}`} className="grid grid-cols-[5rem_5.5rem_minmax(0,1fr)] gap-3"><span className="text-code-muted/70">{String(event.timestamp || '').slice(11, 19) || '—'}</span><span className="text-code-accent">{event.type}</span><span className="break-words text-code-foreground/80">{'message' in event ? String(event.message) : event.type === 'metric' ? `权益 ${event.equity} · 收益 ${event.returnPercent}%` : JSON.stringify(event)}</span></div>) : <p className="text-code-muted">等待任务事件…</p>}</div></ScrollArea></CardContent></Card>
    </WorkspacePage>
  )
}
