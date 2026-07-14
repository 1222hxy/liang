import { Bar, BarChart, CartesianGrid, Cell, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { ChartFrame } from '@/components/charts/chart-frame'
import { formatNumber } from '@/lib/format'

type RiskRecord = Record<string, unknown>

export function RiskEvidenceCharts({ budgets, summary }: { budgets: RiskRecord[]; summary: RiskRecord }) {
  const outcomes = [
    { key: 'PASS', label: '通过', value: Number(summary.passCount || 0), color: 'var(--success)' },
    { key: 'CLIP', label: '缩量', value: Number(summary.clipCount || 0), color: 'var(--warning)' },
    { key: 'REJECT', label: '拒绝', value: Number(summary.rejectCount || 0), color: 'var(--destructive)' },
  ]
  const budgetRows = budgets.map((budget, index) => ({
    label: String(budget.orderId || budget.symbol || budget.strategyId || budget.accountId || `${budget.scope || 'scope'}-${index + 1}`),
    remaining: numeric(budget.remainingRiskAmount),
    reserved: numeric(budget.reservedRiskAmount),
    scope: budget.scope,
    unprotected: numeric(budget.unprotectedRiskAmount),
    used: numeric(budget.usedRiskAmount),
  }))
  const durations = Array.isArray(summary.stateDurations) ? summary.stateDurations.filter(isRecord).map((item) => ({
    durationMs: numeric(item.durationMs),
    state: `${String(item.dynamicLevel || '—')} / ${String(item.disasterState || '—')}`,
  })) : []

  return (
    <div className="grid gap-[var(--section-gap)] xl:grid-cols-2">
      <ChartFrame title="风险决定结果" description="通过、缩量与拒绝决定的数量分布。" data={outcomes} preferredColumns={['label', 'value']}>
        <ResponsiveContainer width="100%" height={260}><BarChart data={outcomes}><CartesianGrid stroke="var(--border)" strokeDasharray="3 3" vertical={false} /><XAxis dataKey="label" tick={{ fontSize: 11 }} /><YAxis allowDecimals={false} width={42} tick={{ fontSize: 10 }} /><Tooltip contentStyle={tooltipStyle} formatter={(value) => [formatNumber(value, 0), '决定']} /><Bar dataKey="value" radius={[3, 3, 0, 0]} isAnimationActive={false}>{outcomes.map((item) => <Cell key={item.key} fill={item.color} />)}</Bar></BarChart></ResponsiveContainer>
      </ChartFrame>
      <ChartFrame title="风险预算构成" description="各作用域的已用、预占、未保护与剩余额度。" data={budgetRows} preferredColumns={['scope', 'label', 'used', 'reserved', 'unprotected', 'remaining']}>
        <ResponsiveContainer width="100%" height={260}><BarChart data={budgetRows} margin={{ left: 4, right: 8 }}><CartesianGrid stroke="var(--border)" strokeDasharray="3 3" vertical={false} /><XAxis dataKey="label" tick={{ fontSize: 10 }} /><YAxis width={58} tick={{ fontSize: 10 }} tickFormatter={(value) => formatNumber(value, 0)} /><Tooltip contentStyle={tooltipStyle} formatter={(value, name) => [formatNumber(value, 2), name]} /><Legend wrapperStyle={{ fontSize: 11 }} /><Bar name="已用" dataKey="used" stackId="budget" fill="var(--chart-2)" isAnimationActive={false} /><Bar name="预占" dataKey="reserved" stackId="budget" fill="var(--chart-3)" isAnimationActive={false} /><Bar name="未保护" dataKey="unprotected" stackId="budget" fill="var(--warning)" isAnimationActive={false} /><Bar name="剩余" dataKey="remaining" stackId="budget" fill="var(--success)" radius={[3, 3, 0, 0]} isAnimationActive={false} /></BarChart></ResponsiveContainer>
      </ChartFrame>
      {durations.length ? <div className="xl:col-span-2"><ChartFrame title="风险状态持续时间" description="每种动态/灾难状态在报告窗口内的持续时长。" data={durations} preferredColumns={['state', 'durationMs']}><ResponsiveContainer width="100%" height={260}><BarChart data={durations}><CartesianGrid stroke="var(--border)" strokeDasharray="3 3" vertical={false} /><XAxis dataKey="state" tick={{ fontSize: 10 }} /><YAxis width={64} tick={{ fontSize: 10 }} tickFormatter={formatDuration} /><Tooltip contentStyle={tooltipStyle} formatter={(value) => [formatDuration(value), '持续时间']} /><Bar dataKey="durationMs" fill="var(--chart-4)" radius={[3, 3, 0, 0]} isAnimationActive={false} /></BarChart></ResponsiveContainer></ChartFrame></div> : null}
    </div>
  )
}

function numeric(value: unknown) {
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : 0
}

function isRecord(value: unknown): value is RiskRecord {
  return Boolean(value && typeof value === 'object' && !Array.isArray(value))
}

function formatDuration(value: unknown) {
  const milliseconds = numeric(value)
  if (milliseconds < 1_000) return `${formatNumber(milliseconds, 0)}ms`
  if (milliseconds < 60_000) return `${formatNumber(milliseconds / 1_000, 1)}s`
  if (milliseconds < 3_600_000) return `${formatNumber(milliseconds / 60_000, 1)}m`
  return `${formatNumber(milliseconds / 3_600_000, 1)}h`
}

const tooltipStyle = { background: 'var(--popover)', borderColor: 'var(--border)', borderRadius: 8, fontSize: 12 }
