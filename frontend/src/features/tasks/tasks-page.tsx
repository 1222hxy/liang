import { Ban, CheckCircle2, Clock3, Eye, FileChartColumn, ListChecks, LoaderCircle, RefreshCw, Trash2, XCircle } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { toast } from 'sonner'
import { PageHeader } from '@/components/layout/page-header'
import { SectionToolbar } from '@/components/layout/section-toolbar'
import { WorkspacePage } from '@/components/layout/workspace-page'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogMedia,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Progress } from '@/components/ui/progress'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { useBacktestsQuery, useCancelBacktestMutation, useDeleteBacktestMutation } from '@/lib/api'
import { formatDateTime, statusLabel } from '@/lib/format'
import type { BacktestTaskSummary } from '@/types'

const terminal = new Set(['completed', 'failed', 'cancelled'])

function TaskIcon({ status }: { status: string }) {
  if (status === 'completed') return <CheckCircle2 className="size-4 text-success" />
  if (status === 'failed') return <XCircle className="size-4 text-destructive" />
  if (status === 'cancelled') return <Ban className="size-4 text-muted-foreground" />
  if (status === 'queued') return <Clock3 className="size-4 text-warning" />
  return <LoaderCircle className="size-4 animate-spin text-primary" />
}

function taskBadgeVariant(status: string): 'default' | 'destructive' | 'secondary' {
  if (status === 'completed') return 'default'
  if (status === 'failed') return 'destructive'
  return 'secondary'
}

export function TasksPage() {
  const tasksQuery = useBacktestsQuery()
  const cancelTask = useCancelBacktestMutation()
  const deleteTask = useDeleteBacktestMutation()
  const [deleteTarget, setDeleteTarget] = useState<BacktestTaskSummary | null>(null)
  const tasks = tasksQuery.data?.items ?? []

  async function cancel(id: string) {
    try {
      await cancelTask.mutateAsync(id)
      toast.success('已发送取消请求。')
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '取消失败。')
    }
  }

  async function remove(id: string) {
    try {
      await deleteTask.mutateAsync(id)
      toast.success('任务记录已删除。')
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '删除失败。')
    }
  }

  return (
    <WorkspacePage>
      <PageHeader title="任务中心" actions={<><Button variant="outline" onClick={() => tasksQuery.refetch()} disabled={tasksQuery.isFetching}><RefreshCw className={tasksQuery.isFetching ? 'size-4 animate-spin' : 'size-4'} />刷新</Button><Button asChild><Link to="/experiments/new">新建实验</Link></Button></>} />

      {tasksQuery.error ? <Alert variant="destructive"><XCircle className="size-4" /><AlertTitle>任务列表加载失败</AlertTitle><AlertDescription>{tasksQuery.error.message}</AlertDescription></Alert> : null}

      <div className="space-y-[var(--section-gap)]">
        <SectionToolbar title="自动任务" description={`${tasks.length} 个任务 · 活跃任务每 5 秒同步`} />
        <Card className="overflow-hidden shadow-none">
          <CardContent className="p-0">
            {tasksQuery.isLoading ? (
              <div className="space-y-2 p-3" aria-label="正在加载任务列表">{Array.from({ length: 6 }, (_, index) => <Skeleton key={index} className="h-[var(--table-row-height)] w-full" />)}</div>
            ) : (
              <Table className="min-w-[54rem]" aria-label="自动任务列表">
                <TableHeader><TableRow className="hover:bg-transparent"><TableHead>任务 / 状态</TableHead><TableHead>消息 / 创建时间</TableHead><TableHead className="w-56">进度</TableHead><TableHead>报告</TableHead><TableHead className="w-24"><span className="sr-only">任务操作</span></TableHead></TableRow></TableHeader>
                <TableBody>
                  {tasks.map((task) => {
                    const progress = Math.max(0, Math.min(100, task.progress || 0))
                    const isTerminal = terminal.has(task.status)
                    return (
                      <TableRow key={task.backtestId}>
                        <TableCell>
                          <div className="flex items-center gap-2">
                            <TaskIcon status={task.status} />
                            <div className="min-w-0"><Link to={`/experiments/${encodeURIComponent(task.backtestId)}`} className="block max-w-64 truncate font-mono text-xs font-medium hover:text-primary">{task.backtestId}</Link><Badge variant={taskBadgeVariant(task.status)} className="mt-1">{statusLabel(task.status)}</Badge></div>
                          </div>
                        </TableCell>
                        <TableCell><p className="max-w-80 truncate text-xs">{task.message || '等待任务状态更新'}</p><p className="mt-0.5 text-[0.68rem] text-muted-foreground">{formatDateTime(task.createdAt)}</p></TableCell>
                        <TableCell><div className="flex items-center gap-2"><Progress value={progress} className="h-1.5 flex-1" aria-label={`${task.backtestId} 进度`} /><span className="numeric w-9 text-right text-xs">{progress}%</span></div></TableCell>
                        <TableCell>{task.reportPath ? <Button variant="ghost" size="sm" asChild><Link to={`/reports/detail?path=${encodeURIComponent(task.reportPath)}`}><FileChartColumn className="size-3.5" />报告</Link></Button> : <span className="text-xs text-muted-foreground">—</span>}</TableCell>
                        <TableCell>
                          <div className="flex justify-end gap-1">
                            <Button variant="ghost" size="icon-sm" asChild><Link to={`/experiments/${encodeURIComponent(task.backtestId)}`} aria-label={`查看任务 ${task.backtestId}`}><Eye className="size-4" /></Link></Button>
                            {!isTerminal ? (
                              <Button variant="ghost" size="icon-sm" onClick={() => cancel(task.backtestId)} disabled={cancelTask.isPending} aria-label={`取消任务 ${task.backtestId}`}><Ban className="size-4" /></Button>
                            ) : (
                              <Button variant="ghost" size="icon-sm" onClick={() => setDeleteTarget(task)} disabled={deleteTask.isPending} aria-label={`删除任务 ${task.backtestId}`}><Trash2 className="size-4" /></Button>
                            )}
                          </div>
                        </TableCell>
                      </TableRow>
                    )
                  })}
                  {!tasks.length ? <TableRow className="hover:bg-transparent"><TableCell colSpan={5} className="h-36 text-center"><ListChecks className="mx-auto size-5 text-muted-foreground" /><p className="mt-3 text-sm font-medium">还没有自动任务</p><p className="mt-1 text-xs text-muted-foreground">从回测实验开始一次可追踪的量化计算。</p></TableCell></TableRow> : null}
                </TableBody>
              </Table>
            )}
          </CardContent>
        </Card>
      </div>

      <AlertDialog open={Boolean(deleteTarget)} onOpenChange={(open) => { if (!open) setDeleteTarget(null) }}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogMedia className="bg-destructive/10 text-destructive"><Trash2 className="size-5" /></AlertDialogMedia>
            <AlertDialogTitle>删除任务记录？</AlertDialogTitle>
            <AlertDialogDescription>
              将删除任务 {deleteTarget?.backtestId}（{statusLabel(deleteTarget?.status)}）。{deleteTarget?.reportPath ? '关联报告不会随任务记录一并删除。' : ''} 此操作不可恢复。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={deleteTask.isPending}>取消</AlertDialogCancel>
            <AlertDialogAction variant="destructive" disabled={deleteTask.isPending} onClick={() => { if (deleteTarget) void remove(deleteTarget.backtestId) }}>{deleteTask.isPending ? '删除中…' : '确认删除'}</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </WorkspacePage>
  )
}
