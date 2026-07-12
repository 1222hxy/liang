import {
  ArrowRight,
  BrainCircuit,
  CheckCircle2,
  Database,
  FlaskConical,
  Layers3,
  ListChecks,
  Server,
  ShieldCheck,
} from 'lucide-react'
import { Link } from 'react-router-dom'
import { PageHeader } from '@/components/layout/page-header'
import { SectionToolbar } from '@/components/layout/section-toolbar'
import { StatTile } from '@/components/layout/stat-tile'
import { WorkspacePage } from '@/components/layout/workspace-page'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { useAnalysisRunsQuery, useBacktestsQuery, useDatasetsQuery, useHealthQuery, useL1CollectorQuery, useStrategiesQuery } from '@/lib/api'
import { formatDateTime, formatPercent, statusLabel } from '@/lib/format'

type SafetyVariant = 'secondary' | 'outline' | 'destructive'

function safetyPosture(modeValue: unknown, adapterReady: boolean | undefined, status: string | undefined): { label: string; variant: SafetyVariant } {
  const mode = String(modeValue || '').toLowerCase()
  if (mode === 'live') {
    return status === 'ok' && adapterReady
      ? { label: '实盘已启用', variant: 'destructive' }
      : { label: '实盘配置异常', variant: 'destructive' }
  }
  if (mode === 'demo') return { label: 'Demo 隔离', variant: 'secondary' }
  if (mode === 'backtest') return { label: '回测隔离', variant: 'outline' }
  return { label: '模式未知', variant: 'secondary' }
}

export function OverviewPage() {
  const health = useHealthQuery()
  const strategies = useStrategiesQuery()
  const runs = useAnalysisRunsQuery()
  const datasets = useDatasetsQuery()
  const tasks = useBacktestsQuery()
  const collector = useL1CollectorQuery()
  const runningTasks = tasks.data?.items.filter((item) => !['completed', 'failed', 'cancelled'].includes(item.status)) ?? []
  const latestRun = runs.data?.runs[0]
  const anyError = health.error || strategies.error || runs.error || datasets.error || tasks.error
  const safety = health.isLoading
    ? { label: '检查中', variant: 'secondary' as const }
    : health.error
      ? { label: '状态不可用', variant: 'destructive' as const }
      : safetyPosture(health.data?.mode, health.data?.adapterReady, health.data?.status)

  return (
    <WorkspacePage>
      <PageHeader
        title="量化总览"
        actions={
          <>
            <Button variant="outline" asChild><Link to="/data">检查数据</Link></Button>
            <Button asChild><Link to="/experiments/new">新建实验<ArrowRight className="size-4" /></Link></Button>
          </>
        }
      />

      {anyError ? (
        <Alert variant="destructive">
          <Server className="size-4" />
          <AlertTitle>部分量化服务暂不可用</AlertTitle>
          <AlertDescription>页面保留可用数据；连接恢复后会自动刷新。{anyError instanceof Error ? ` ${anyError.message}` : ''}</AlertDescription>
        </Alert>
      ) : null}

      <section className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4" aria-label="系统摘要">
        <StatTile icon={BrainCircuit} label="策略能力" value={strategies.isLoading ? '—' : strategies.data?.strategies.length ?? 0} hint="后端已注册策略" tone="violet" />
        <StatTile icon={Database} label="可用数据集" value={datasets.isLoading ? '—' : datasets.data?.datasets.length ?? 0} hint="K 线、CSV 与 L1 数据" tone="info" />
        <StatTile icon={ListChecks} label="运行中任务" value={tasks.isLoading ? '—' : runningTasks.length} hint="自动回测与验证任务" tone="warning" />
        <StatTile icon={Layers3} label="研究报告" value={runs.isLoading ? '—' : runs.data?.runs.length ?? 0} hint="可复现的历史结果" tone="success" />
      </section>

      <section className="grid gap-[var(--section-gap)] xl:grid-cols-[minmax(0,1.6fr)_minmax(20rem,0.7fr)]">
        <Card className="self-start shadow-none">
          <CardHeader>
            <SectionToolbar
              title="最近研究结果"
              description="按生成时间排列"
              actions={<Button variant="ghost" size="sm" asChild><Link to="/reports">查看全部<ArrowRight className="size-4" /></Link></Button>}
            />
          </CardHeader>
          <CardContent>
            {runs.isLoading ? (
              <div className="space-y-2">{Array.from({ length: 4 }, (_, i) => <Skeleton key={i} className="h-11 w-full" />)}</div>
            ) : runs.data?.runs.length ? (
              <div className="divide-y">
                {runs.data.runs.slice(0, 5).map((run) => (
                  <Link key={run.path} to={`/reports/detail?path=${encodeURIComponent(run.path)}`} className="group grid min-h-11 gap-2 py-2 first:pt-0 last:pb-0 sm:grid-cols-[minmax(0,1fr)_8rem_7rem] sm:items-center">
                    <div className="min-w-0"><p className="truncate text-sm font-medium group-hover:text-primary">{run.strategyName || run.name}</p><p className="truncate text-[0.69rem] text-muted-foreground">{run.symbol} · {run.interval} · {formatDateTime(run.modified)}</p></div>
                    <div className="numeric text-sm sm:text-right" data-positive={run.totalReturn >= 0}><span className={run.totalReturn >= 0 ? 'text-success' : 'text-destructive'}>{formatPercent(run.totalReturn)}</span></div>
                    <div className="text-xs text-muted-foreground sm:text-right">回撤 {formatPercent(run.maxDrawdown)}</div>
                  </Link>
                ))}
              </div>
            ) : <div className="rounded-xl border border-dashed py-9 text-center"><FlaskConical className="mx-auto size-5 text-muted-foreground" /><p className="mt-3 text-sm font-medium">还没有研究报告</p><p className="mt-1 text-xs text-muted-foreground">创建第一个回测实验后，结果会出现在这里。</p></div>}
          </CardContent>
        </Card>

        <div className="flex flex-col gap-[var(--section-gap)]">
          <Card className="shadow-none">
            <CardHeader><CardTitle className="text-base">系统姿态</CardTitle></CardHeader>
            <CardContent className="space-y-3">
              <div className="flex items-center justify-between gap-3"><span className="flex items-center gap-2 text-sm"><Server className="size-4 text-muted-foreground" />量化服务</span><Badge variant={health.data?.status === 'ok' ? 'default' : 'secondary'}>{health.isLoading ? '检查中' : statusLabel(health.data?.status)}</Badge></div>
              <div className="flex items-center justify-between gap-3"><span className="flex items-center gap-2 text-sm"><Database className="size-4 text-muted-foreground" />L1 Collector</span><Badge variant="outline">{collector.isLoading ? '检查中' : collector.isError ? '未连接' : statusLabel(collector.data?.status)}</Badge></div>
              <div className="flex items-center justify-between gap-3"><span className="flex items-center gap-2 text-sm"><ShieldCheck className="size-4 text-muted-foreground" />运行隔离</span><Badge variant={safety.variant}>{safety.label}</Badge></div>
            </CardContent>
          </Card>

          <Card className="border-primary/15 bg-primary/[0.045] shadow-none">
            <CardContent>
              <div className="flex items-center gap-2"><CheckCircle2 className="size-4 text-primary" /><p className="text-sm font-semibold">自动化优先</p></div>
              <p className="mt-2 text-xs leading-5 text-muted-foreground">策略产生信号，运行时执行，风控负责门控；前端只负责配置、监控和审计。</p>
              {latestRun ? <p className="mt-3 border-t pt-3 text-xs text-muted-foreground">最近报告：{latestRun.strategyName} · {latestRun.symbol}</p> : null}
            </CardContent>
          </Card>
        </div>
      </section>
    </WorkspacePage>
  )
}
