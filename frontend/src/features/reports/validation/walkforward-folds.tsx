import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { formatNumber, formatPercent } from '@/lib/format'
import type { ValidationWalkForward } from './validation-types'

export function WalkForwardFolds({ walkForward }: { walkForward: ValidationWalkForward }) {
  const folds = walkForward.folds
  if (!folds.length) return null
  const metricName = walkForward.isMetric || 'sharpeRatio'
  const chartData = folds.map((fold) => ({
    fold: `Fold ${fold.foldIndex + 1}`,
    is: metricValue(fold.is[metricName]),
    oos: metricValue(fold.oos[metricName]),
  }))

  return (
    <Card className="shadow-none">
      <CardHeader className="border-b">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div><CardTitle className="text-sm">Walk-forward 折验证</CardTitle><CardDescription className="mt-1">{walkForward.window || 'rolling'} 窗口 · 比较样本内与样本外 {metricName}</CardDescription></div>
          {walkForward.oosConsistency == null ? null : <Badge variant="outline">OOS 一致性 {formatPercent(walkForward.oosConsistency)}</Badge>}
        </div>
      </CardHeader>
      <CardContent className="space-y-5">
        <div className="grid gap-2" style={{ gridTemplateColumns: `repeat(${Math.min(folds.length, 6)}, minmax(0, 1fr))` }} aria-label="Walk-forward 时间轴">
          {folds.slice(0, 6).map((fold) => (
            <div key={fold.foldIndex} className="min-w-0" title={`${formatRange(fold.isRange)} / ${formatRange(fold.oosRange)}`}>
              <div className="flex h-2 overflow-hidden rounded-full bg-muted"><span className="basis-3/5 bg-info" /><span className="w-1 bg-warning" /><span className="flex-1 bg-success" /></div>
              <p className="mt-1 truncate text-center text-[0.62rem] text-muted-foreground">F{fold.foldIndex + 1}</p>
            </div>
          ))}
        </div>
        <div className="flex flex-wrap gap-3 text-[0.68rem] text-muted-foreground"><span><i className="mr-1 inline-block size-2 rounded-full bg-info" />IS</span><span><i className="mr-1 inline-block size-2 rounded-full bg-warning" />Purge</span><span><i className="mr-1 inline-block size-2 rounded-full bg-success" />OOS</span></div>

        <div className="h-64" aria-label="样本内外指标对比">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={chartData} margin={{ left: 4, right: 8 }}>
              <CartesianGrid stroke="var(--border)" strokeDasharray="3 3" vertical={false} />
              <XAxis dataKey="fold" tick={{ fontSize: 10 }} />
              <YAxis width={54} tick={{ fontSize: 10 }} />
              <Tooltip contentStyle={tooltipStyle} formatter={(value) => formatMetric(metricName, value)} />
              <Legend wrapperStyle={{ fontSize: 11 }} />
              <Bar name="IS" dataKey="is" fill="var(--info)" radius={[3, 3, 0, 0]} />
              <Bar name="OOS" dataKey="oos" fill="var(--success)" radius={[3, 3, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </div>

        <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
          {folds.map((fold) => <div key={fold.foldIndex} className="rounded-lg border px-3 py-2 text-xs"><div className="flex items-center justify-between gap-2"><span className="font-medium">Fold {fold.foldIndex + 1}</span><span className="font-mono text-muted-foreground">OOS {formatMetric(metricName, fold.oos[metricName])}</span></div><p className="mt-1 truncate font-mono text-[0.65rem] text-muted-foreground" title={formatParams(fold.params)}>{formatParams(fold.params)}</p></div>)}
        </div>
      </CardContent>
    </Card>
  )
}

const tooltipStyle = { background: 'var(--popover)', borderColor: 'var(--border)', borderRadius: 8, fontSize: 12 }

function metricValue(value: number | null | undefined) {
  return typeof value === 'number' && Number.isFinite(value) ? value : 0
}

function formatMetric(name: string, value: unknown) {
  return /return|rate|drawdown/i.test(name) ? formatPercent(value) : formatNumber(value, 3)
}

function formatRange(range: [number, number] | undefined) {
  return range ? `${formatTime(range[0])} → ${formatTime(range[1])}` : '区间未提供'
}

function formatTime(value: number) {
  const timestamp = value < 10_000_000_000 ? value * 1000 : value
  return new Intl.DateTimeFormat('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit' }).format(timestamp)
}

function formatParams(params: Record<string, unknown>) {
  const entries = Object.entries(params)
  return entries.length ? entries.map(([name, value]) => `${name}=${String(value)}`).join(' · ') : '默认参数'
}
