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
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { useAnalysisRunsQuery, useBacktestsQuery, useDatasetsQuery, useHealthQuery, useL1CollectorQuery, useStrategiesQuery } from '@/lib/api'
import { formatDateTime, formatPercent, statusLabel } from '@/lib/format'

function MetricCard({ icon: Icon, label, value, hint, tone }: { icon: typeof BrainCircuit; label: string; value: string | number; hint: string; tone: string }) {
  return (
    <Card className="shadow-none">
      <CardContent className="p-5">
        <div className="flex items-start justify-between gap-4">
          <div>
            <p className="text-xs font-medium text-muted-foreground">{label}</p>
            <p className="numeric mt-3 text-3xl font-medium tracking-[-0.04em]">{value}</p>
            <p className="mt-2 text-xs text-muted-foreground">{hint}</p>
          </div>
          <span className={`grid size-9 place-items-center rounded-xl ${tone}`}><Icon className="size-4" /></span>
        </div>
      </CardContent>
    </Card>
  )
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

  return (
    <div className="space-y-8">
      <PageHeader
        eyebrow="Quantitative system"
        title="从策略假设到可验证的系统证据"
        description="统一管理数据、策略、回测任务和稳健性报告。这里关注自动化研究与风险证据，而不是人工盯盘和手工交易。"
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
        <MetricCard icon={BrainCircuit} label="策略能力" value={strategies.isLoading ? '—' : strategies.data?.strategies.length ?? 0} hint="后端已注册策略" tone="bg-violet/10 text-violet" />
        <MetricCard icon={Database} label="可用数据集" value={datasets.isLoading ? '—' : datasets.data?.datasets.length ?? 0} hint="K 线、CSV 与 L1 数据" tone="bg-info/10 text-info" />
        <MetricCard icon={ListChecks} label="运行中任务" value={tasks.isLoading ? '—' : runningTasks.length} hint="自动回测与验证任务" tone="bg-warning/15 text-warning-foreground" />
        <MetricCard icon={Layers3} label="研究报告" value={runs.isLoading ? '—' : runs.data?.runs.length ?? 0} hint="可复现的历史结果" tone="bg-success/10 text-success" />
      </section>

      <section className="grid gap-5 xl:grid-cols-[minmax(0,1.6fr)_minmax(20rem,0.7fr)]">
        <Card className="shadow-none">
          <CardHeader className="flex-row items-start justify-between gap-4">
            <div><CardTitle className="text-base">最近研究结果</CardTitle><CardDescription>按生成时间排列的回测与验证报告</CardDescription></div>
            <Button variant="ghost" size="sm" asChild><Link to="/reports">查看全部<ArrowRight className="size-4" /></Link></Button>
          </CardHeader>
          <CardContent>
            {runs.isLoading ? (
              <div className="space-y-3">{Array.from({ length: 4 }, (_, i) => <Skeleton key={i} className="h-14 w-full" />)}</div>
            ) : runs.data?.runs.length ? (
              <div className="divide-y">
                {runs.data.runs.slice(0, 5).map((run) => (
                  <Link key={run.path} to={`/reports/detail?path=${encodeURIComponent(run.path)}`} className="group grid gap-2 py-4 first:pt-0 last:pb-0 sm:grid-cols-[minmax(0,1fr)_8rem_7rem] sm:items-center">
                    <div className="min-w-0"><p className="truncate text-sm font-medium group-hover:text-primary">{run.strategyName || run.name}</p><p className="mt-1 truncate text-xs text-muted-foreground">{run.symbol} · {run.interval} · {formatDateTime(run.modified)}</p></div>
                    <div className="numeric text-sm sm:text-right" data-positive={run.totalReturn >= 0}><span className={run.totalReturn >= 0 ? 'text-success' : 'text-destructive'}>{formatPercent(run.totalReturn)}</span></div>
                    <div className="text-xs text-muted-foreground sm:text-right">回撤 {formatPercent(run.maxDrawdown)}</div>
                  </Link>
                ))}
              </div>
            ) : <div className="rounded-xl border border-dashed py-12 text-center"><FlaskConical className="mx-auto size-5 text-muted-foreground" /><p className="mt-3 text-sm font-medium">还没有研究报告</p><p className="mt-1 text-xs text-muted-foreground">创建第一个回测实验后，结果会出现在这里。</p></div>}
          </CardContent>
        </Card>

        <div className="space-y-5">
          <Card className="shadow-none">
            <CardHeader><CardTitle className="text-base">系统姿态</CardTitle><CardDescription>连接、采集与安全门状态</CardDescription></CardHeader>
            <CardContent className="space-y-4">
              <div className="flex items-center justify-between gap-3"><span className="flex items-center gap-2 text-sm"><Server className="size-4 text-muted-foreground" />量化服务</span><Badge variant={health.data?.status === 'ok' ? 'default' : 'secondary'}>{health.isLoading ? '检查中' : statusLabel(health.data?.status)}</Badge></div>
              <div className="flex items-center justify-between gap-3"><span className="flex items-center gap-2 text-sm"><Database className="size-4 text-muted-foreground" />L1 Collector</span><Badge variant="outline">{collector.isLoading ? '检查中' : collector.isError ? '未连接' : statusLabel(collector.data?.status)}</Badge></div>
              <div className="flex items-center justify-between gap-3"><span className="flex items-center gap-2 text-sm"><ShieldCheck className="size-4 text-muted-foreground" />实盘安全门</span><Badge variant="secondary">默认关闭</Badge></div>
            </CardContent>
          </Card>

          <Card className="border-primary/15 bg-primary/[0.045] shadow-none">
            <CardContent className="p-5">
              <CheckCircle2 className="size-5 text-primary" />
              <p className="mt-4 text-sm font-semibold">自动化优先</p>
              <p className="mt-2 text-xs leading-5 text-muted-foreground">策略产生信号，运行时执行，风控负责门控。前端只提供配置、监控和审计，不提供人工下单入口。</p>
              {latestRun ? <p className="mt-4 border-t pt-4 text-xs text-muted-foreground">最近报告：{latestRun.strategyName} · {latestRun.symbol}</p> : null}
            </CardContent>
          </Card>
        </div>
      </section>
    </div>
  )
}
