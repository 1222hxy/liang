import { useState } from 'react'
import { Bar, BarChart, CartesianGrid, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { formatNumber, formatPercent } from '@/lib/format'
import { validationQuantilesSchema } from '@/schemas'
import type { ValidationEvidence, ValidationMonteCarloMethod } from '@/schemas'

export function MonteCarloDistribution({ monteCarlo }: { monteCarlo: NonNullable<ValidationEvidence['monteCarlo']> }) {
  const methodNames = Object.keys(monteCarlo.methods)
  const [methodName, setMethodName] = useState(methodNames[0] || '')
  const method = monteCarlo.methods[methodName] ?? monteCarlo.methods[methodNames[0]]
  const metricNames = method ? distributionMetrics(method) : []
  const [metricName, setMetricName] = useState(metricNames[0] || '')
  const activeMetric = metricNames.includes(metricName) ? metricName : metricNames[0] || ''
  if (!method || !activeMetric) return null
  const quantiles = validationQuantilesSchema.safeParse(method[activeMetric])
  const histogram = method.histograms[activeMetric]
  const chartData = histogram ? histogram.counts.map((count, index) => ({
    count,
    value: histogram.bins[index + 1] == null ? histogram.bins[index] : (histogram.bins[index] + histogram.bins[index + 1]) / 2,
  })) : []

  return (
    <Card className="shadow-none">
      <CardHeader className="border-b">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div><CardTitle className="text-sm">Monte Carlo 分布</CardTitle><CardDescription className="mt-1">重采样结果只展示后端返回的真实分位数与直方图。</CardDescription></div>
          <div className="flex flex-wrap gap-2"><Badge variant="outline">seed {monteCarlo.seed ?? '—'}</Badge><Badge variant="outline">{monteCarlo.iterations ?? '—'} 次</Badge></div>
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-col gap-2 sm:flex-row">
          <Select value={methodName} onValueChange={(value) => { setMethodName(value); setMetricName(distributionMetrics(monteCarlo.methods[value])[0] || '') }}><SelectTrigger className="sm:w-56" aria-label="Monte Carlo 方法"><SelectValue /></SelectTrigger><SelectContent>{methodNames.map((name) => <SelectItem key={name} value={name}>{methodLabel(name)}</SelectItem>)}</SelectContent></Select>
          <Select value={activeMetric} onValueChange={setMetricName}><SelectTrigger className="sm:w-48" aria-label="Monte Carlo 指标"><SelectValue /></SelectTrigger><SelectContent>{metricNames.map((name) => <SelectItem key={name} value={name}>{metricLabel(name)}</SelectItem>)}</SelectContent></Select>
        </div>

        {quantiles.success ? (
          <dl className="grid grid-cols-3 divide-x rounded-lg border">
            <Quantile label="P05" value={formatDistributionMetric(activeMetric, quantiles.data.p05)} />
            <Quantile label="P50" value={formatDistributionMetric(activeMetric, quantiles.data.p50)} />
            <Quantile label="P95" value={formatDistributionMetric(activeMetric, quantiles.data.p95)} />
          </dl>
        ) : null}

        {chartData.length ? (
          <div className="h-64" aria-label="Monte Carlo 直方图">
            <ResponsiveContainer width="100%" height="100%"><BarChart data={chartData}><CartesianGrid stroke="var(--border)" strokeDasharray="3 3" vertical={false} /><XAxis dataKey="value" type="number" domain={['dataMin', 'dataMax']} tick={{ fontSize: 10 }} tickFormatter={(value) => formatDistributionMetric(activeMetric, value)} /><YAxis allowDecimals={false} width={42} tick={{ fontSize: 10 }} /><Tooltip contentStyle={tooltipStyle} labelFormatter={(value) => formatDistributionMetric(activeMetric, value)} formatter={(value) => [formatNumber(value, 0), '样本数']} /><Bar dataKey="count" fill="var(--info)" radius={[3, 3, 0, 0]} />{quantiles.success && quantiles.data.p05 != null ? <ReferenceLine x={quantiles.data.p05} stroke="var(--warning)" strokeDasharray="3 3" /> : null}{quantiles.success && quantiles.data.p50 != null ? <ReferenceLine x={quantiles.data.p50} stroke="var(--foreground)" /> : null}{quantiles.success && quantiles.data.p95 != null ? <ReferenceLine x={quantiles.data.p95} stroke="var(--success)" strokeDasharray="3 3" /> : null}</BarChart></ResponsiveContainer>
          </div>
        ) : <p className="py-8 text-center text-xs text-muted-foreground">当前方法没有返回 {metricLabel(activeMetric)} 直方图。</p>}
      </CardContent>
    </Card>
  )
}

function distributionMetrics(method: ValidationMonteCarloMethod | undefined) {
  if (!method) return []
  return Object.keys(method).filter((name) => name !== 'histograms' && validationQuantilesSchema.safeParse(method[name]).success)
}

function Quantile({ label, value }: { label: string; value: string }) {
  return <div className="p-3 text-center"><dt className="text-[0.65rem] text-muted-foreground">{label}</dt><dd className="numeric mt-1 text-sm font-medium">{value}</dd></div>
}

function methodLabel(name: string) {
  return ({ tradeOrderShuffle: '成交顺序打乱', blockBootstrap: '区块自助法', tradeResample: '成交重采样' } as Record<string, string>)[name] || name
}

function metricLabel(name: string) {
  return ({ expectedReturn: '期望收益', maxDrawdown: '最大回撤', sharpeRatio: 'Sharpe', totalReturn: '总收益' } as Record<string, string>)[name] || name
}

function formatDistributionMetric(name: string, value: unknown) {
  return /return|drawdown/i.test(name) ? formatPercent(value) : formatNumber(value, 3)
}

const tooltipStyle = { background: 'var(--popover)', borderColor: 'var(--border)', borderRadius: 8, fontSize: 12 }
