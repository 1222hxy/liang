import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip as ChartTooltip, XAxis, YAxis } from 'recharts'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { formatNumber } from '@/lib/format'
import type { ValidationParamSensitivity } from '@/schemas'

export function ParameterHeatmap({ sensitivity }: { sensitivity: ValidationParamSensitivity }) {
  if (!sensitivity.grid.length) return null
  const axes = sensitivity.axes
  const maximum = Math.max(...sensitivity.grid.map((cell) => Math.abs(cell.value ?? 0)), 1e-12)

  return (
    <Card className="shadow-none">
      <CardHeader className="border-b">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div><CardTitle className="text-sm">参数敏感性</CardTitle><CardDescription className="mt-1">{axes.length ? axes.join(' × ') : '参数网格'} · 指标 {sensitivity.metric || 'score'}</CardDescription></div>
          {sensitivity.plateauScore == null ? null : <Badge variant="outline">高原评分 {formatNumber(sensitivity.plateauScore, 3)}</Badge>}
        </div>
      </CardHeader>
      <CardContent>
        {axes.length <= 1 ? (
          <div className="h-64" aria-label="单参数敏感性图">
            <ResponsiveContainer width="100%" height="100%"><BarChart data={sensitivity.grid.map((cell) => ({ label: formatParams(cell.params), value: cell.value ?? 0 }))}><CartesianGrid stroke="var(--border)" strokeDasharray="3 3" vertical={false} /><XAxis dataKey="label" tick={{ fontSize: 10 }} /><YAxis width={54} tick={{ fontSize: 10 }} /><ChartTooltip contentStyle={chartTooltipStyle} formatter={(value) => formatNumber(value, 4)} /><Bar dataKey="value" fill="var(--info)" radius={[3, 3, 0, 0]} /></BarChart></ResponsiveContainer>
          </div>
        ) : (
          <div>
            <div
              className="grid gap-1.5"
              style={{ gridTemplateColumns: `repeat(${Math.max(1, sensitivity.shape[1] || uniqueAxisValues(sensitivity, axes[1]).size)}, minmax(2.75rem, 1fr))` }}
              aria-label="双参数敏感性热图"
            >
              {[...sensitivity.grid].sort(compareCoords).map((cell, index) => (
                <Tooltip key={`${cell.coords.join('-')}-${index}`}>
                  <TooltipTrigger asChild>
                    <button
                      type="button"
                      className="min-h-14 rounded-md border p-1.5 text-center outline-none transition-transform hover:-translate-y-0.5 focus-visible:ring-2 focus-visible:ring-ring"
                      style={{ background: heatColor(cell.value ?? 0, maximum) }}
                      aria-label={`${formatParams(cell.params)}，${formatNumber(cell.value, 4)}`}
                    >
                      <span className="block truncate font-mono text-[0.62rem] text-muted-foreground">{compactParams(cell.params)}</span>
                      <strong className="numeric mt-1 block text-xs">{formatNumber(cell.value, 3)}</strong>
                    </button>
                  </TooltipTrigger>
                  <TooltipContent sideOffset={5}>{formatParams(cell.params)} · {formatNumber(cell.value, 5)}</TooltipContent>
                </Tooltip>
              ))}
            </div>
            <div className="mt-3 flex items-center justify-between text-[0.65rem] text-muted-foreground"><span>负值 / 脆弱</span><span>0</span><span>正值 / 稳健</span></div>
          </div>
        )}
      </CardContent>
    </Card>
  )
}

const chartTooltipStyle = { background: 'var(--popover)', borderColor: 'var(--border)', borderRadius: 8, fontSize: 12 }

export function heatColor(value: number, maximum: number) {
  const strength = Math.min(78, 16 + (Math.abs(value) / Math.max(maximum, 1e-12)) * 62)
  if (value > 0) return `color-mix(in oklch, var(--success) ${strength}%, var(--muted))`
  if (value < 0) return `color-mix(in oklch, var(--destructive) ${strength}%, var(--muted))`
  return 'var(--muted)'
}

function compareCoords(left: { coords: number[] }, right: { coords: number[] }) {
  return (left.coords[0] ?? 0) - (right.coords[0] ?? 0) || (left.coords[1] ?? 0) - (right.coords[1] ?? 0)
}

function uniqueAxisValues(sensitivity: ValidationParamSensitivity, axis: string) {
  return new Set(sensitivity.grid.map((cell) => String(cell.params[axis] ?? '')))
}

function formatParams(params: Record<string, unknown>) {
  return Object.entries(params).map(([name, value]) => `${name}=${String(value)}`).join(' · ') || '默认参数'
}

function compactParams(params: Record<string, unknown>) {
  return Object.values(params).map(String).join(' / ') || '—'
}
