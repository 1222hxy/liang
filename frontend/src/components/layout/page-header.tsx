import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'

interface PageHeaderProps {
  actions?: ReactNode
  className?: string
  meta?: ReactNode
  title: string
}

export function PageHeader({ actions, className, meta, title }: PageHeaderProps) {
  return (
    <header className={cn('flex min-h-8 flex-col gap-2 sm:flex-row sm:items-center sm:justify-between', className)}>
      <div className="flex min-w-0 items-baseline gap-3">
        <h1 className="shrink-0 text-xl font-semibold tracking-[-0.025em]">{title}</h1>
        {meta ? <p className="min-w-0 truncate text-xs text-muted-foreground">{meta}</p> : null}
      </div>
      {actions ? <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div> : null}
    </header>
  )
}
