import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'

interface SectionToolbarProps {
  actions?: ReactNode
  className?: string
  description?: string
  title: string
}

export function SectionToolbar({ actions, className, description, title }: SectionToolbarProps) {
  return (
    <header
      data-slot="section-toolbar"
      className={cn('flex min-h-9 flex-col gap-2 sm:flex-row sm:items-center sm:justify-between', className)}
    >
      <div className="min-w-0">
        <h2 className="truncate text-sm font-semibold tracking-[-0.01em]">{title}</h2>
        {description ? <p className="mt-0.5 text-xs text-muted-foreground">{description}</p> : null}
      </div>
      {actions ? <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div> : null}
    </header>
  )
}
