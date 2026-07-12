import { Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { formatNumber, formatPercent } from '@/lib/format'

type ChartRow = Record<string, unknown>

interface ReportPerformanceChartsProps {
  drawdown: ChartRow[]
  equity: ChartRow[]
  pnl: ChartRow[]
}

export function ReportPerformanceCharts({ drawdown, equity, pnl }: ReportPerformanceChartsProps) {
  return (
    <div className="grid gap-[var(--section-gap)] xl:grid-cols-2">
      <ChartCard title="权益曲线" description="使用数据域自适应刻度，保留真实波动细节。">
        {equity.length ? <ResponsiveContainer width="100%" height={280}><LineChart data={equity} margin={{ left: 4, right: 12 }}><CartesianGrid strokeDasharray="3 3" vertical={false} stroke="var(--border)" /><XAxis dataKey="time" type="number" domain={['dataMin', 'dataMax']} minTickGap={42} tick={{ fontSize: 10 }} tickFormatter={formatChartTime} /><YAxis width={70} domain={paddedEquityDomain(equity)} tick={{ fontSize: 10 }} tickFormatter={(value) => formatNumber(value, 0)} /><Tooltip contentStyle={tooltipStyle} labelFormatter={formatChartTime} formatter={(value) => [formatNumber(value, 2), '权益（USDT）']} /><Line type="monotone" dataKey="value" stroke="var(--success)" strokeWidth={2} dot={false} isAnimationActive={false} /></LineChart></ResponsiveContainer> : <ChartEmpty />}
      </ChartCard>
      <ChartCard title="回撤曲线" description="相对于历史权益高点的下行幅度。">
        {drawdown.length ? <ResponsiveContainer width="100%" height={280}><AreaChart data={drawdown} margin={{ left: 4, right: 12 }}><CartesianGrid strokeDasharray="3 3" vertical={false} stroke="var(--border)" /><XAxis dataKey="time" type="number" domain={['dataMin', 'dataMax']} minTickGap={42} tick={{ fontSize: 10 }} tickFormatter={formatChartTime} /><YAxis width={58} domain={['dataMin', 0]} tick={{ fontSize: 10 }} tickFormatter={(value) => formatPercent(value, 1)} /><Tooltip contentStyle={tooltipStyle} labelFormatter={formatChartTime} formatter={(value) => [formatPercent(value), '回撤']} /><Area type="monotone" dataKey="value" stroke="var(--destructive)" fill="var(--destructive)" fillOpacity={0.13} isAnimationActive={false} /></AreaChart></ResponsiveContainer> : <ChartEmpty />}
      </ChartCard>
      <ChartCard title="逐笔盈亏分布" description="每根柱按正收益、负收益和零值使用固定金融语义色。" wide>
        {pnl.length ? <ResponsiveContainer width="100%" height={280}><BarChart data={pnl} margin={{ left: 4, right: 12 }}><CartesianGrid strokeDasharray="3 3" vertical={false} stroke="var(--border)" /><XAxis dataKey="tradeId" minTickGap={28} tick={{ fontSize: 10 }} /><YAxis width={70} domain={['auto', 'auto']} tick={{ fontSize: 10 }} tickFormatter={(value) => formatNumber(value, 0)} /><Tooltip contentStyle={tooltipStyle} labelFormatter={(value) => `成交 ${String(value)}`} formatter={(value) => [formatNumber(value, 2), 'PnL（USDT）']} /><Bar dataKey="pnl" radius={[3, 3, 0, 0]} isAnimationActive={false}>{pnl.map((item, index) => <Cell key={`${String(item.tradeId || index)}-${index}`} fill={pnlSemanticColor(item.pnl)} />)}</Bar></BarChart></ResponsiveContainer> : <ChartEmpty />}
      </ChartCard>
    </div>
  )
}

export function paddedEquityDomain(data: ChartRow[]): [number, number] | ['auto', 'auto'] {
  const values = data.map((item) => Number(item.value)).filter(Number.isFinite)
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

export function formatChartTime(value: unknown) {
  const numeric = Number(value)
  if (!Number.isFinite(numeric)) return String(value ?? '—')
  const timestamp = numeric < 10_000_000_000 ? numeric * 1000 : numeric
  return new Intl.DateTimeFormat('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }).format(timestamp)
}

function ChartCard({ title, description, children, wide }: { title: string; description: string; children: React.ReactNode; wide?: boolean }) {
  return <Card className={`shadow-none ${wide ? 'xl:col-span-2' : ''}`}><CardHeader className="border-b"><CardTitle className="text-sm">{title}</CardTitle><CardDescription>{description}</CardDescription></CardHeader><CardContent>{children}</CardContent></Card>
}

function ChartEmpty() {
  return <div className="grid h-64 place-items-center text-xs text-muted-foreground">当前报告没有对应序列。</div>
}

const tooltipStyle = { background: 'var(--popover)', borderColor: 'var(--border)', borderRadius: 8, fontSize: 12 }
