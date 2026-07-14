import { SectionToolbar } from '@/components/layout/section-toolbar'
import { formatDateTime, formatNumber, formatPercent } from '@/lib/format'
import { evidenceLabel } from './evidence-table'

export type MetricFormat = 'currency' | 'date' | 'duration' | 'integer' | 'number' | 'percent' | 'text'

export interface MetricDefinition {
  format?: MetricFormat
  key: string
  label: string
  tone?: 'destructive' | 'success' | 'warning'
}

interface MetricGridProps {
  data: Record<string, unknown> | null | undefined
  definitions?: MetricDefinition[]
  description?: string
  exclude?: string[]
  title: string
}

export function MetricGrid({ data, definitions = [], description, exclude = [], title }: MetricGridProps) {
  if (!data) return null
  const definitionMap = new Map(definitions.map((item) => [item.key, item]))
  const ordered = [...definitions.map((item) => item.key), ...Object.keys(data).filter((key) => !definitionMap.has(key))]
  const keys = [...new Set(ordered)].filter((key) => key in data && !exclude.includes(key) && isPrimitive(data[key]))
  if (!keys.length) return null

  return (
    <section className="min-w-0 space-y-3">
      <SectionToolbar title={title} description={description || `${keys.length} 项后端指标`} />
      <dl className="grid overflow-hidden rounded-lg border bg-card sm:grid-cols-2 xl:grid-cols-4">
        {keys.map((key) => {
          const definition = definitionMap.get(key)
          return (
            <div key={key} className="min-w-0 border-b px-[var(--card-padding)] py-3 last:border-b-0 sm:border-r xl:[&:nth-child(4n)]:border-r-0">
              <dt className="truncate text-xs text-muted-foreground" title={key}>{definition?.label || evidenceLabel(key)}</dt>
              <dd className={`numeric mt-1.5 truncate text-base font-medium ${toneClass(definition?.tone)}`} title={String(data[key] ?? '')}>{formatMetricValue(key, data[key], definition?.format)}</dd>
            </div>
          )
        })}
      </dl>
    </section>
  )
}

function isPrimitive(value: unknown) {
  return value === null || typeof value !== 'object'
}

function toneClass(tone: MetricDefinition['tone']) {
  if (tone === 'success') return 'text-success'
  if (tone === 'destructive') return 'text-destructive'
  if (tone === 'warning') return 'text-warning'
  return ''
}

export function formatMetricValue(key: string, value: unknown, format?: MetricFormat) {
  if (value === null || value === undefined || value === '') return '—'
  if (format === 'percent') return formatPercent(value)
  if (format === 'date') return formatDateTime(value)
  if (format === 'duration') return `${formatNumber(Number(value) / 60, 1)} 小时`
  if (format === 'integer') return formatNumber(value, 0)
  if (format === 'currency') return formatNumber(value, 2)
  if (format === 'number') return formatNumber(value, 4)
  if (format === 'text') return String(value)
  if (/(return|drawdown|winRate|exposure|precisionLoss|reliabilityScore)$/i.test(key)) return formatPercent(value)
  if (/(count|trades|tradeCount|liquidationCount|Bars)$/i.test(key)) return formatNumber(value, 0)
  if (typeof value === 'number' || /^-?\d+(?:\.\d+)?$/.test(String(value))) return formatNumber(value, 4)
  return String(value)
}
