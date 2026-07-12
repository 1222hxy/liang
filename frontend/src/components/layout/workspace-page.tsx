import type { ComponentProps } from 'react'
import { cn } from '@/lib/utils'

export function WorkspacePage({ className, ...props }: ComponentProps<'div'>) {
  return (
    <div
      data-slot="workspace-page"
      className={cn('flex flex-col gap-[var(--page-gap)]', className)}
      {...props}
    />
  )
}
