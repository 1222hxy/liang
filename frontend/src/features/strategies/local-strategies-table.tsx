import {
  type ColumnDef,
  type FilterFn,
  type SortingState,
  flexRender,
  getCoreRowModel,
  getFilteredRowModel,
  getSortedRowModel,
  useReactTable,
} from '@tanstack/react-table'
import { ArrowRight, CheckCircle2, FileCode2, Search, XCircle } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { SectionToolbar } from '@/components/layout/section-toolbar'
import { SortableTableHeader, columnAriaSort } from '@/components/layout/sortable-table-header'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { formatBytes, formatDateTime } from '@/lib/format'
import type { LocalStrategy } from '@/types'

interface LocalStrategiesTableProps {
  isLoading: boolean
  strategies: LocalStrategy[]
}

const localStrategyFilter: FilterFn<LocalStrategy> = (row, _columnId, filterValue) => {
  const keyword = String(filterValue ?? '').trim().toLocaleLowerCase()
  if (!keyword) return true
  const strategy = row.original
  return [strategy.name, strategy.docstring, strategy.path, ...strategy.declaredUniverse]
    .join(' ')
    .toLocaleLowerCase()
    .includes(keyword)
}

export function LocalStrategiesTable({ isLoading, strategies }: LocalStrategiesTableProps) {
  const [globalFilter, setGlobalFilter] = useState('')
  const [sorting, setSorting] = useState<SortingState>([{ id: 'modified', desc: true }])
  const columns = useMemo<ColumnDef<LocalStrategy>[]>(() => [
    {
      id: 'strategy',
      accessorFn: (strategy) => strategy.name.toLocaleLowerCase(),
      header: ({ column }) => <SortableTableHeader column={column} label="策略" />,
      cell: ({ row }) => (
        <div className="max-w-96">
          <Link to={`/strategies/${encodeURIComponent(row.original.id)}`} className="truncate text-sm font-medium hover:text-primary">{row.original.name}</Link>
          <p className="mt-0.5 truncate text-xs text-muted-foreground" title={row.original.docstring || row.original.path}>
            {row.original.docstring || row.original.path}
          </p>
        </div>
      ),
    },
    {
      id: 'universe',
      accessorFn: (strategy) => strategy.declaredUniverse.join(' '),
      header: ({ column }) => <SortableTableHeader column={column} label="标的" />,
      cell: ({ row }) => row.original.declaredUniverse.length ? (
        <div className="flex max-w-72 flex-wrap gap-1">
          {row.original.declaredUniverse.map((symbol) => <Badge key={symbol} variant="outline" className="font-mono text-[0.65rem]">{symbol}</Badge>)}
        </div>
      ) : <span className="text-xs text-muted-foreground">未声明</span>,
    },
    {
      id: 'modified',
      accessorFn: (strategy) => strategy.modifiedAt ? new Date(strategy.modifiedAt).getTime() : 0,
      header: ({ column }) => <SortableTableHeader column={column} label="修改时间" />,
      cell: ({ row }) => (
        <div>
          <p className="whitespace-nowrap text-xs">{formatDateTime(row.original.modifiedAt)}</p>
          <p className="mt-0.5 font-mono text-[0.65rem] text-muted-foreground">{formatBytes(row.original.sizeBytes)} · {row.original.sourceSha256.slice(0, 8)}</p>
        </div>
      ),
    },
    {
      id: 'syntax',
      accessorFn: (strategy) => strategy.syntaxOk ? 1 : 0,
      header: ({ column }) => <SortableTableHeader column={column} label="语法" />,
      cell: ({ row }) => row.original.syntaxOk ? (
        <span className="inline-flex items-center gap-1.5 text-xs text-success"><CheckCircle2 className="size-3.5" />通过</span>
      ) : (
        <span className="inline-flex max-w-64 items-center gap-1.5 text-xs text-destructive" title={row.original.syntaxError?.message}>
          <XCircle className="size-3.5 shrink-0" />
          <span className="truncate">{row.original.syntaxError?.line ? `第 ${row.original.syntaxError.line} 行` : '读取失败'} · {row.original.syntaxError?.message}</span>
        </span>
      ),
    },
    {
      id: 'actions',
      enableSorting: false,
      header: () => <span className="sr-only">策略操作</span>,
      cell: ({ row }) => row.original.syntaxOk ? (
        <Button size="sm" variant="outline" asChild>
          <Link to={createLocalExperimentPath(row.original)}>正式回测<ArrowRight data-icon="inline-end" /></Link>
        </Button>
      ) : <Button size="sm" variant="outline" disabled>正式回测</Button>,
    },
  ], [])

  const table = useReactTable({
    columns,
    data: strategies,
    getCoreRowModel: getCoreRowModel(),
    getFilteredRowModel: getFilteredRowModel(),
    getRowId: (strategy) => strategy.path,
    getSortedRowModel: getSortedRowModel(),
    globalFilterFn: localStrategyFilter,
    onGlobalFilterChange: setGlobalFilter,
    onSortingChange: setSorting,
    state: { globalFilter, sorting },
  })
  const rows = table.getRowModel().rows

  return (
    <div className="space-y-[var(--section-gap)]">
      <SectionToolbar
        title="本地策略"
        description={`${rows.length} / ${strategies.length} 个文件`}
        actions={(
          <div className="relative w-full sm:w-72">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
            <Input value={globalFilter} onChange={(event) => setGlobalFilter(event.target.value)} placeholder="搜索文件、说明或标的" className="pl-8" aria-label="搜索本地策略" />
          </div>
        )}
      />

      <Card className="overflow-hidden shadow-none">
        <CardContent className="p-0">
          {isLoading ? (
            <div className="space-y-2 p-3" aria-label="正在加载本地策略">{Array.from({ length: 5 }, (_, index) => <Skeleton key={index} className="h-[var(--table-row-height)] w-full" />)}</div>
          ) : (
            <Table className="min-w-[52rem]" aria-label="本地策略清单">
              <TableHeader>{table.getHeaderGroups().map((group) => (
                <TableRow key={group.id} className="hover:bg-transparent">{group.headers.map((header) => (
                  <TableHead key={header.id} aria-sort={header.column.getCanSort() ? columnAriaSort(header.column) : undefined} className={header.column.id === 'actions' ? 'w-32 text-right' : undefined}>
                    {header.isPlaceholder ? null : flexRender(header.column.columnDef.header, header.getContext())}
                  </TableHead>
                ))}</TableRow>
              ))}</TableHeader>
              <TableBody>
                {rows.map((row) => <TableRow key={row.id}>{row.getVisibleCells().map((cell) => <TableCell key={cell.id} className={cell.column.id === 'actions' ? 'text-right' : undefined}>{flexRender(cell.column.columnDef.cell, cell.getContext())}</TableCell>)}</TableRow>)}
                {!rows.length ? (
                  <TableRow className="hover:bg-transparent"><TableCell colSpan={columns.length} className="h-40 text-center"><FileCode2 className="mx-auto size-5 text-muted-foreground" /><p className="mt-3 text-sm font-medium">暂无本地策略</p><p className="mt-1 text-xs text-muted-foreground">strategies/ 目录中没有可显示的 Python 文件。</p></TableCell></TableRow>
                ) : null}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </div>
  )
}

export function createLocalExperimentPath(strategy: Pick<LocalStrategy, 'path'>) {
  return `/experiments/new?sourcePath=${encodeURIComponent(strategy.path)}&step=data`
}
