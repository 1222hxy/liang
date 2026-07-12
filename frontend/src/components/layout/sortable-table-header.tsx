import type { Column } from '@tanstack/react-table'
import { ArrowDown, ArrowUp, ArrowUpDown } from 'lucide-react'
import type { AriaAttributes } from 'react'
import { Button } from '@/components/ui/button'

interface SortableTableHeaderProps<TData, TValue> {
  align?: 'left' | 'right'
  column: Column<TData, TValue>
  label: string
}

export function SortableTableHeader<TData, TValue>({ column, label, align = 'left' }: SortableTableHeaderProps<TData, TValue>) {
  const sorted = column.getIsSorted()
  const Icon = sorted === 'asc' ? ArrowUp : sorted === 'desc' ? ArrowDown : ArrowUpDown
  return (
    <Button
      variant="ghost"
      size="xs"
      className={align === 'right' ? '-mr-2 ml-auto flex' : '-ml-2'}
      onClick={() => column.toggleSorting(sorted === 'asc')}
    >
      {label}<Icon className={sorted ? 'size-3 text-foreground' : 'size-3 text-muted-foreground'} aria-hidden="true" />
    </Button>
  )
}

export function columnAriaSort<TData, TValue>(column: Column<TData, TValue>): AriaAttributes['aria-sort'] {
  const sorted = column.getIsSorted()
  return sorted === 'asc' ? 'ascending' : sorted === 'desc' ? 'descending' : 'none'
}
