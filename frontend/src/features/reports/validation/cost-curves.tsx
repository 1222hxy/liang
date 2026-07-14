import { CartesianGrid, Legend, Line, LineChart, ReferenceDot, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { ChartFrame } from '@/components/charts/chart-frame'
import { SectionToolbar } from '@/components/layout/section-toolbar'
import { formatNumber, formatPercent } from '@/lib/format'
import type { ValidationCostCurve } from '@/schemas'

export function CostSensitivityCurves({ curves }: { curves: ValidationCostCurve[] }) {
  if (!curves.length) return null
  return (
    <section className="space-y-3">
      <SectionToolbar title="成本敏感性" description="成本倍数变化对 Sharpe 与总收益的真实压力测试；1.0× 是当前基准。" />
      <div className="grid gap-[var(--section-gap)] lg:grid-cols-2">
        {curves.map((curve) => <CostCurve key={curve.axis} curve={curve} />)}
      </div>
    </section>
  )
}

function CostCurve({ curve }: { curve: ValidationCostCurve }) {
  const data = curve.x.map((multiplier, index) => ({ multiplier, maxDrawdown: curve.maxDrawdown[index] ?? null, return: curve.totalReturn[index] ?? null, sharpe: curve.sharpe[index] ?? null, ...curve.cells[index] }))
  const baseline = data.find((item) => item.multiplier === 1) ?? data[0]
  return (
    <ChartFrame title={`${axisLabel(curve.axis)}敏感性曲线`} description="Sharpe 使用左轴，总收益使用右轴；完整成本单元可切换到数据表。" data={data} preferredColumns={['multiplier', 'sharpe', 'return', 'maxDrawdown']}>
      <div className="h-64">
        <ResponsiveContainer width="100%" height="100%"><LineChart data={data} margin={{ left: 2, right: 8 }}><CartesianGrid stroke="var(--border)" strokeDasharray="3 3" vertical={false} /><XAxis dataKey="multiplier" type="number" domain={['dataMin', 'dataMax']} tick={{ fontSize: 10 }} tickFormatter={(value) => `${formatNumber(value, 1)}×`} /><YAxis yAxisId="sharpe" width={46} tick={{ fontSize: 10 }} domain={['auto', 'auto']} /><YAxis yAxisId="return" orientation="right" width={54} tick={{ fontSize: 10 }} domain={['auto', 'auto']} tickFormatter={(value) => formatPercent(value, 1)} /><Tooltip contentStyle={tooltipStyle} labelFormatter={(value) => `${formatNumber(value, 2)}×`} formatter={(value, name) => name === '总收益' ? formatPercent(value) : formatNumber(value, 3)} /><Legend wrapperStyle={{ fontSize: 11 }} /><Line yAxisId="sharpe" name="Sharpe" dataKey="sharpe" stroke="var(--info)" strokeWidth={1.5} dot={{ r: 2 }} isAnimationActive={false} /><Line yAxisId="return" name="总收益" dataKey="return" stroke="var(--success)" strokeWidth={1.5} dot={{ r: 2 }} isAnimationActive={false} />{baseline?.return != null ? <ReferenceDot yAxisId="return" x={baseline.multiplier} y={baseline.return} r={4} fill="var(--warning)" stroke="var(--background)" /> : null}</LineChart></ResponsiveContainer>
      </div>
    </ChartFrame>
  )
}

function axisLabel(axis: string) {
  return ({ fee: '手续费倍数', slippage: '滑点倍数', startShift: '起点偏移', slippageModel: '滑点模型' } as Record<string, string>)[axis] || axis
}

const tooltipStyle = { background: 'var(--popover)', borderColor: 'var(--border)', borderRadius: 8, fontSize: 12 }
