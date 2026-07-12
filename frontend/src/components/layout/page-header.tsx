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
    <header className={cn('flex min-h-8 flex-col gap-2 sm:flex-row sm:items-start sm:justify-between', className)}>
      <div className="flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-1">
        <h1 className="min-w-0 break-words text-xl font-semibold tracking-[-0.025em]">{title}</h1>
        {meta ? <p className="min-w-0 break-words text-xs text-muted-foreground sm:truncate">{meta}</p> : null}
      </div>
      {actions ? <div data-slot="page-header-actions" className="flex w-full min-w-0 flex-wrap items-center gap-2 sm:w-auto sm:shrink-0 sm:justify-end">{actions}</div> : null}
    </header>
  )
}
