import { Ban, CheckCircle2, Clock3, FileChartColumn, ListChecks, LoaderCircle, RefreshCw, Trash2, XCircle } from 'lucide-react'
import { Link } from 'react-router-dom'
import { toast } from 'sonner'
import { PageHeader } from '@/components/layout/page-header'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Progress } from '@/components/ui/progress'
import { Skeleton } from '@/components/ui/skeleton'
import { useBacktestsQuery, useCancelBacktestMutation, useDeleteBacktestMutation } from '@/lib/api'
import { formatDateTime, statusLabel } from '@/lib/format'

const terminal = new Set(['completed', 'failed', 'cancelled'])

function TaskIcon({ status }: { status: string }) {
  if (status === 'completed') return <CheckCircle2 className="size-4 text-success" />
  if (status === 'failed') return <XCircle className="size-4 text-destructive" />
  if (status === 'cancelled') return <Ban className="size-4 text-muted-foreground" />
  if (status === 'queued') return <Clock3 className="size-4 text-warning" />
  return <LoaderCircle className="size-4 animate-spin text-primary" />
}

export function TasksPage() {
  const tasks = useBacktestsQuery()
  const cancelTask = useCancelBacktestMutation()
  const deleteTask = useDeleteBacktestMutation()

  async function cancel(id: string) {
    try { await cancelTask.mutateAsync(id); toast.success('已发送取消请求。') } catch (error) { toast.error(error instanceof Error ? error.message : '取消失败。') }
  }
  async function remove(id: string) {
    try { await deleteTask.mutateAsync(id); toast.success('任务记录已删除。') } catch (error) { toast.error(error instanceof Error ? error.message : '删除失败。') }
  }

  return (
    <div className="space-y-8">
      <PageHeader eyebrow="Automation" title="任务中心" description="查看自动回测与验证任务的生命周期、进度和结果。这里管理的是量化计算任务，不是交易所订单。" actions={<><Button variant="outline" onClick={() => tasks.refetch()} disabled={tasks.isFetching}><RefreshCw className={tasks.isFetching ? 'size-4 animate-spin' : 'size-4'} />刷新</Button><Button asChild><Link to="/experiments/new">新建实验</Link></Button></>} />

      {tasks.error ? <Alert variant="destructive"><XCircle className="size-4" /><AlertTitle>任务列表加载失败</AlertTitle><AlertDescription>{tasks.error.message}</AlertDescription></Alert> : null}

      <div className="space-y-3">
        {tasks.isLoading ? Array.from({ length: 5 }, (_, index) => <Skeleton key={index} className="h-28 w-full rounded-xl" />) : null}
        {tasks.data?.items.map((task) => (
          <Card key={task.backtestId} className="shadow-none">
            <CardContent className="grid gap-5 p-5 lg:grid-cols-[minmax(0,1fr)_minmax(14rem,0.65fr)_auto] lg:items-center">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2"><TaskIcon status={task.status} /><p className="truncate font-mono text-sm font-medium">{task.backtestId}</p><Badge variant={task.status === 'failed' ? 'destructive' : task.status === 'completed' ? 'default' : 'secondary'}>{statusLabel(task.status)}</Badge></div>
                <p className="mt-2 truncate text-xs text-muted-foreground">{task.message || '等待任务状态更新'} · {formatDateTime(task.createdAt)}</p>
              </div>
              <div><div className="mb-2 flex items-center justify-between text-xs"><span className="text-muted-foreground">任务进度</span><span className="numeric font-medium">{Math.max(0, Math.min(100, task.progress || 0))}%</span></div><Progress value={task.progress || 0} /></div>
              <div className="flex items-center gap-2 lg:justify-end">
                {task.reportPath ? <Button variant="outline" size="sm" asChild><Link to={`/reports/detail?path=${encodeURIComponent(task.reportPath)}`}><FileChartColumn className="size-4" />报告</Link></Button> : null}
                {!terminal.has(task.status) ? <Button variant="outline" size="sm" onClick={() => cancel(task.backtestId)} disabled={cancelTask.isPending}><Ban className="size-4" />取消</Button> : <Button variant="ghost" size="icon" aria-label="删除任务" onClick={() => remove(task.backtestId)} disabled={deleteTask.isPending}><Trash2 className="size-4" /></Button>}
              </div>
            </CardContent>
          </Card>
        ))}
        {!tasks.isLoading && !tasks.data?.items.length ? <div className="rounded-2xl border border-dashed py-20 text-center"><ListChecks className="mx-auto size-6 text-muted-foreground" /><p className="mt-4 text-sm font-medium">还没有自动任务</p><p className="mt-1 text-xs text-muted-foreground">从回测实验开始一次可追踪的量化计算。</p></div> : null}
      </div>
    </div>
  )
}
