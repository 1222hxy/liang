import { Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { ChartFrame } from '@/components/charts/chart-frame'
import { formatNumber, formatPercent } from '@/lib/format'

type ChartRow = Record<string, unknown>

interface ReportPerformanceChartsProps {
  drawdown?: ChartRow[]
  equity?: ChartRow[]
  pnl?: ChartRow[]
  series?: Record<string, unknown>
}

const equitySeries = [
  ['netEquity', '净权益', 'var(--success)'],
  ['grossEquity', '毛权益', 'var(--chart-2)'],
  ['benchmarkEquity', '基准权益', 'var(--chart-3)'],
] as const

export function ReportPerformanceCharts({ drawdown = [], equity = [], pnl = [], series = {} }: ReportPerformanceChartsProps) {
  const equityRows = rows(series.equity).length ? rows(series.equity) : equity
  const drawdownRows = rows(series.drawdown).length ? rows(series.drawdown) : drawdown
  const pnlRows = rows(series.pnlDistribution).length ? rows(series.pnlDistribution) : pnl
  const comparison = rows(series.equityComparison)
  const monthly = rows(series.monthlyReturns)
  const exposure = rows(series.exposure)
  const leverage = rows(series.leverage)
  const riskRows = mergeTimedSeries(exposure, leverage)
  const funding = rows(series.funding)
  const indicators = indicatorRows(series.indicators)
  const liquidations = rows(series.liquidations)
  const mainEquity = comparison.length ? comparison : equityRows
  const activeEquitySeries = comparison.length ? equitySeries.filter(([key]) => comparison.some((item) => finite(item[key]) !== null)) : [['value', '权益', 'var(--success)'] as const]

  return (
    <div className="grid gap-[var(--section-gap)] xl:grid-cols-2">
      <ChartFrame title="权益曲线" description={comparison.length ? '净权益、毛权益与基准权益使用同一真实数据域。' : '使用真实数据域与 8% 边距，保留实际波动细节。'} data={mainEquity} preferredColumns={['time', ...activeEquitySeries.map(([key]) => key)]}>
        <ResponsiveContainer width="100%" height={280}>
          <LineChart data={mainEquity} margin={{ left: 4, right: 12 }}>
            <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="var(--border)" />
            <XAxis dataKey="time" type="number" domain={['dataMin', 'dataMax']} minTickGap={42} tick={{ fontSize: 10 }} tickFormatter={formatChartTime} />
            <YAxis width={70} domain={paddedSeriesDomain(mainEquity, activeEquitySeries.map(([key]) => key))} tick={{ fontSize: 10 }} tickFormatter={(value) => formatNumber(value, 0)} />
            <Tooltip contentStyle={tooltipStyle} labelFormatter={formatChartTime} formatter={(value, name) => [formatNumber(value, 2), name]} />
            {activeEquitySeries.length > 1 ? <Legend wrapperStyle={{ fontSize: 11 }} /> : null}
            {activeEquitySeries.map(([key, name, color]) => <Line key={key} type="monotone" name={name} dataKey={key} stroke={color} strokeWidth={key === 'netEquity' || key === 'value' ? 2 : 1.5} dot={false} isAnimationActive={false} />)}
          </LineChart>
        </ResponsiveContainer>
      </ChartFrame>

      <ChartFrame title="回撤曲线" description="相对于历史权益高点的下行幅度；金额字段保留在数据表中。" data={drawdownRows} preferredColumns={['time', 'value', 'amount']}>
        <ResponsiveContainer width="100%" height={280}>
          <AreaChart data={drawdownRows} margin={{ left: 4, right: 12 }}>
            <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="var(--border)" />
            <XAxis dataKey="time" type="number" domain={['dataMin', 'dataMax']} minTickGap={42} tick={{ fontSize: 10 }} tickFormatter={formatChartTime} />
            <YAxis width={58} domain={['dataMin', 0]} tick={{ fontSize: 10 }} tickFormatter={(value) => formatPercent(value, 1)} />
            <Tooltip contentStyle={tooltipStyle} labelFormatter={formatChartTime} formatter={(value) => [formatPercent(value), '回撤']} />
            <Area type="monotone" dataKey="value" stroke="var(--destructive)" fill="var(--destructive)" fillOpacity={0.13} isAnimationActive={false} />
          </AreaChart>
        </ResponsiveContainer>
      </ChartFrame>

      <div className="xl:col-span-2">
        <ChartFrame title="逐笔盈亏分布" description="每根柱按盈利、亏损和零值使用固定金融语义色。" data={pnlRows} preferredColumns={['tradeId', 'pnl', 'returnPct', 'exitReason']}>
          <ResponsiveContainer width="100%" height={280}>
            <BarChart data={pnlRows} margin={{ left: 4, right: 12 }}>
              <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="var(--border)" />
              <XAxis dataKey="tradeId" minTickGap={28} tick={{ fontSize: 10 }} />
              <YAxis width={70} domain={['auto', 'auto']} tick={{ fontSize: 10 }} tickFormatter={(value) => formatNumber(value, 0)} />
              <Tooltip contentStyle={tooltipStyle} labelFormatter={(value) => `成交 ${String(value)}`} formatter={(value) => [formatNumber(value, 2), 'PnL']} />
              <Bar dataKey="pnl" radius={[3, 3, 0, 0]} isAnimationActive={false}>{pnlRows.map((item, index) => <Cell key={`${String(item.tradeId || index)}-${index}`} fill={pnlSemanticColor(item.pnl)} />)}</Bar>
            </BarChart>
          </ResponsiveContainer>
        </ChartFrame>
      </div>

      {monthly.length ? <MonthlyReturnsChart data={monthly} /> : null}
      {riskRows.length ? <RiskUsageChart data={riskRows} /> : null}
      {funding.length ? <GenericTimeSeries title="资金费序列" description="资金费的逐时点变化；所有附加字段可在数据表查看。" data={funding} /> : null}
      {indicators.length ? <GenericTimeSeries title="研究指标序列" description="策略写入报告的结构化研究指标。" data={indicators} /> : null}
      {liquidations.length ? <GenericTimeSeries title="清算证据" description="清算相关数值与发生时间。" data={liquidations} /> : null}
    </div>
  )
}

function MonthlyReturnsChart({ data }: { data: ChartRow[] }) {
  const maximum = Math.max(...data.map((item) => Math.abs(Number(item.returnPct) || 0)), 1e-12)
  return (
    <ChartFrame title="月度收益" description="按月份展示收益方向和强度；资金起止值保留在数据表中。" data={data} preferredColumns={['month', 'returnPct', 'startEquity', 'endEquity', 'startTime', 'endTime']}>
      <div className="grid min-h-64 content-center gap-2 sm:grid-cols-3 lg:grid-cols-4">
        {data.map((item, index) => {
          const value = Number(item.returnPct) || 0
          return <div key={`${String(item.month || index)}-${index}`} className="min-w-0 rounded-lg border p-3" style={{ background: returnHeatColor(value, maximum) }}><p className="truncate text-xs text-muted-foreground">{String(item.month || `#${index + 1}`)}</p><p className={`numeric mt-2 text-lg font-semibold ${value >= 0 ? 'text-success' : 'text-destructive'}`}>{formatPercent(value)}</p></div>
        })}
      </div>
    </ChartFrame>
  )
}

function RiskUsageChart({ data }: { data: ChartRow[] }) {
  return (
    <ChartFrame title="敞口与杠杆" description="组合敞口和实际杠杆随时间的变化。" data={data} preferredColumns={['time', 'exposure', 'leverage']}>
      <ResponsiveContainer width="100%" height={280}>
        <LineChart data={data} margin={{ left: 4, right: 12 }}>
          <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="var(--border)" />
          <XAxis dataKey="time" type="number" domain={['dataMin', 'dataMax']} minTickGap={42} tick={{ fontSize: 10 }} tickFormatter={formatChartTime} />
          <YAxis yAxisId="exposure" width={54} tick={{ fontSize: 10 }} tickFormatter={(value) => formatPercent(value, 0)} />
          <YAxis yAxisId="leverage" orientation="right" width={46} tick={{ fontSize: 10 }} tickFormatter={(value) => `${formatNumber(value, 1)}×`} />
          <Tooltip contentStyle={tooltipStyle} labelFormatter={formatChartTime} formatter={(value, name) => [name === '敞口' ? formatPercent(value) : `${formatNumber(value, 2)}×`, name]} />
          <Legend wrapperStyle={{ fontSize: 11 }} />
          <Line yAxisId="exposure" name="敞口" dataKey="exposure" stroke="var(--chart-2)" strokeWidth={1.5} dot={false} isAnimationActive={false} />
          <Line yAxisId="leverage" name="杠杆" dataKey="leverage" stroke="var(--chart-4)" strokeWidth={1.5} dot={false} isAnimationActive={false} />
        </LineChart>
      </ResponsiveContainer>
    </ChartFrame>
  )
}

function GenericTimeSeries({ data, description, title }: { data: ChartRow[]; description: string; title: string }) {
  const keys = numericSeriesKeys(data)
  return (
    <ChartFrame title={title} description={description} data={data} preferredColumns={['time', ...keys]}>
      <ResponsiveContainer width="100%" height={280}>
        <LineChart data={data} margin={{ left: 4, right: 12 }}>
          <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="var(--border)" />
          <XAxis dataKey="time" type="number" domain={['dataMin', 'dataMax']} minTickGap={42} tick={{ fontSize: 10 }} tickFormatter={formatChartTime} />
          <YAxis width={64} domain={['auto', 'auto']} tick={{ fontSize: 10 }} tickFormatter={(value) => formatNumber(value, 2)} />
          <Tooltip contentStyle={tooltipStyle} labelFormatter={formatChartTime} formatter={(value, name) => [formatNumber(value, 4), name]} />
          {keys.length > 1 ? <Legend wrapperStyle={{ fontSize: 11 }} /> : null}
          {keys.map((key, index) => <Line key={key} name={key} dataKey={key} stroke={`var(--chart-${index % 5 + 1})`} strokeWidth={1.5} dot={false} isAnimationActive={false} />)}
        </LineChart>
      </ResponsiveContainer>
    </ChartFrame>
  )
}

function rows(value: unknown): ChartRow[] {
  return Array.isArray(value) ? value.filter((item): item is ChartRow => Boolean(item && typeof item === 'object' && !Array.isArray(item))) : []
}

function indicatorRows(value: unknown): ChartRow[] {
  const directRows = rows(value)
  if (directRows.length || !value || typeof value !== 'object' || Array.isArray(value)) return directRows
  const merged = new Map<unknown, ChartRow>()
  for (const [name, points] of Object.entries(value)) {
    for (const point of rows(points)) {
      const time = point.time
      merged.set(time, { ...(merged.get(time) || { time }), [name]: point.value })
    }
  }
  return [...merged.values()].sort((left, right) => Number(left.time) - Number(right.time))
}

function mergeTimedSeries(exposure: ChartRow[], leverage: ChartRow[]) {
  const merged = new Map<unknown, ChartRow>()
  for (const item of exposure) merged.set(item.time, { time: item.time, exposure: item.value })
  for (const item of leverage) merged.set(item.time, { ...(merged.get(item.time) || { time: item.time }), leverage: item.value })
  return [...merged.values()].sort((left, right) => Number(left.time) - Number(right.time))
}

function numericSeriesKeys(data: ChartRow[]) {
  return [...new Set(data.flatMap(Object.keys))].filter((key) => key !== 'time' && data.some((item) => finite(item[key]) !== null)).slice(0, 5)
}

function finite(value: unknown) {
  const number = Number(value)
  return Number.isFinite(number) ? number : null
}

export function paddedEquityDomain(data: ChartRow[]): [number, number] | ['auto', 'auto'] {
  return paddedSeriesDomain(data, ['value'])
}

export function paddedSeriesDomain(data: ChartRow[], keys: string[]): [number, number] | ['auto', 'auto'] {
  const values = data.flatMap((item) => keys.map((key) => finite(item[key]))).filter((value): value is number => value !== null)
  if (!values.length) return ['auto', 'auto']
  const minimum = Math.min(...values)
  const maximum = Math.max(...values)
  const span = maximum - minimum
  const padding = span > 0 ? span * 0.08 : Math.max(Math.abs(maximum) * 0.01, 1)
  return [minimum - padding, maximum + padding]
}

export function pnlSemanticColor(value: unknown) {
  const numeric = Number(value)
  if (numeric > 0) return 'var(--success)'
  if (numeric < 0) return 'var(--destructive)'
  return 'var(--muted-foreground)'
}

export function returnHeatColor(value: number, maximum: number) {
  const strength = Math.min(30, 6 + Math.abs(value) / Math.max(maximum, 1e-12) * 24)
  return `color-mix(in oklch, var(--${value >= 0 ? 'success' : 'destructive'}) ${strength}%, var(--card))`
}

export function formatChartTime(value: unknown) {
  const numeric = Number(value)
  if (!Number.isFinite(numeric)) return String(value ?? '—')
  const timestamp = numeric < 10_000_000_000 ? numeric * 1000 : numeric
  return new Intl.DateTimeFormat('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }).format(timestamp)
}

const tooltipStyle = { background: 'var(--popover)', borderColor: 'var(--border)', borderRadius: 8, fontSize: 12 }
