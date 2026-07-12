import type { LucideIcon } from 'lucide-react'
import type { ReactNode } from 'react'
import { Card, CardContent } from '@/components/ui/card'
import { cn } from '@/lib/utils'

type StatTone = 'neutral' | 'primary' | 'success' | 'destructive' | 'warning' | 'info' | 'violet'

const toneClasses: Record<StatTone, string> = {
  neutral: 'text-muted-foreground',
  primary: 'text-primary',
  success: 'text-success',
  destructive: 'text-destructive',
  warning: 'text-warning',
  info: 'text-info',
  violet: 'text-violet',
}

interface StatTileProps {
  className?: string
  end?: ReactNode
  hint?: string
  icon?: LucideIcon
  label: string
  tone?: StatTone
  value: ReactNode
  valueClassName?: string
}

export function StatTile({ className, end, hint, icon: Icon, label, tone = 'neutral', value, valueClassName }: StatTileProps) {
  return (
    <Card
      data-stat-tile=""
      title={hint}
      className={cn('min-h-[var(--stat-height)] justify-center gap-0 py-0 shadow-none', className)}
    >
      <CardContent className="flex min-h-[var(--stat-height)] items-center justify-between gap-3 px-[var(--card-padding)]">
        <div className="min-w-0">
          <div className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
            {Icon ? <Icon className={cn('size-3.5 shrink-0', toneClasses[tone])} aria-hidden="true" /> : null}
            <span className="truncate">{label}</span>
          </div>
          <p className={cn('numeric mt-1.5 truncate text-2xl font-medium tracking-[-0.035em]', valueClassName)}>{value}</p>
          {hint ? <span className="sr-only">{hint}</span> : null}
        </div>
        {end ? <div className="shrink-0">{end}</div> : null}
      </CardContent>
    </Card>
  )
}
