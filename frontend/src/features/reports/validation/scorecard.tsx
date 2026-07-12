import { Info } from 'lucide-react'
import { StatTile } from '@/components/layout/stat-tile'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { formatPercent } from '@/lib/format'
import type { ValidationEvidence } from '@/schemas'

type MetricTone = 'success' | 'warning' | 'destructive'

interface ScoreMetric {
  context: string
  hint: string
  label: string
  tone: MetricTone
  value: number
}

export function ValidationScorecard({ validation }: { validation: ValidationEvidence }) {
  const seed = validation.config.monteCarloSeed ?? validation.monteCarlo?.seed
  const trials = validation.trials ?? validation.overfitting?.trials
  const context = [trials == null ? null : `${trials} trials`, seed == null ? null : `seed ${seed}`].filter(Boolean).join(' · ')
  const candidates: Array<ScoreMetric | null> = [
    metric('DSR', validation.overfitting?.deflatedSharpe, '对多重试验与非正态收益修正后的 Sharpe 可信度；越高越稳健。', scoreHigh, context),
    metric('PBO', validation.overfitting?.pbo, '回测过拟合概率；越低越好，0.5 以上表示选择偏差风险较高。', scoreLow, context),
    metric('OOS 一致性', validation.walkForward?.oosConsistency, '各 walk-forward 折样本外表现保持同方向的比例。', scoreHigh, context),
    metric('参数高原', validation.paramSensitivity?.plateauScore, '最优参数周围仍保持表现的程度；高原比孤立尖峰更可靠。', scoreHigh, context),
  ]
  const metrics = candidates.filter((item): item is ScoreMetric => item !== null)
  if (!metrics.length) return null

  return (
    <section className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4" aria-label="稳健性评分卡">
      {metrics.map((item) => (
        <StatTile
          key={item.label}
          label={item.label}
          value={formatPercent(item.value)}
          tone={item.tone}
          valueClassName={toneClass(item.tone)}
          hint={item.hint}
          end={(
            <div className="flex flex-col items-end gap-1.5">
              <Tooltip><TooltipTrigger asChild><button type="button" className="rounded text-muted-foreground outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring" aria-label={`解释 ${item.label}`}><Info className="size-3.5" /></button></TooltipTrigger><TooltipContent sideOffset={6}>{item.hint}</TooltipContent></Tooltip>
              {item.context ? <span className="text-[0.62rem] text-muted-foreground">{item.context}</span> : null}
            </div>
          )}
        />
      ))}
    </section>
  )
}

function metric(label: string, value: number | null | undefined, hint: string, tone: (value: number) => MetricTone, context: string): ScoreMetric | null {
  return typeof value === 'number' && Number.isFinite(value) ? { context, hint, label, tone: tone(value), value } : null
}

function scoreHigh(value: number): MetricTone {
  return value >= 0.85 ? 'success' : value >= 0.5 ? 'warning' : 'destructive'
}

function scoreLow(value: number): MetricTone {
  return value <= 0.2 ? 'success' : value <= 0.5 ? 'warning' : 'destructive'
}

function toneClass(tone: MetricTone) {
  return tone === 'success' ? 'text-success' : tone === 'warning' ? 'text-warning' : 'text-destructive'
}
