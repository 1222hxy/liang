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
import { ArrowRight, CheckCircle2, FileCode2, Search, ShieldAlert, ShieldCheck, XCircle } from 'lucide-react'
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
  return [
    strategy.name,
    strategy.docstring,
    strategy.path,
    strategy.strategyId,
    strategy.bundlePath,
    strategy.sourceKind,
    ...strategy.declaredUniverse,
    ...(strategy.diagnostics || []).map((item) => String(item.message || item.code || '')),
  ]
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
      cell: ({ row }) => {
        const strategy = row.original
        const isBundle = strategy.sourceKind === 'bundle'
        const routeId = isBundle ? strategy.strategyId || strategy.id : strategy.id
        return (
          <div className="max-w-96 space-y-1">
            <div className="flex min-w-0 items-center gap-2">
              <Link to={`/strategies/${encodeURIComponent(routeId)}`} className="truncate text-sm font-medium hover:text-primary">{strategy.name}</Link>
              <Badge variant="outline" className="shrink-0 text-[0.65rem]">{isBundle ? 'Bundle' : 'Legacy'}</Badge>
            </div>
            <p className="truncate text-xs text-muted-foreground" title={strategy.docstring || strategy.path}>
              {strategy.docstring || strategy.path}
            </p>
            <p className="truncate font-mono text-[0.65rem] text-muted-foreground" title={strategy.strategyId || strategy.path}>
              {isBundle ? `${strategy.strategyId} · ${strategy.bundlePath}` : `legacy · ${strategy.path}`}
            </p>
          </div>
        )
      },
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
          <p className="mt-0.5 font-mono text-[0.65rem] text-muted-foreground">{formatBytes(row.original.sizeBytes)} · {(row.original.bundleSha256 || row.original.sourceSha256).slice(0, 8)}</p>
        </div>
      ),
    },
    {
      id: 'syntax',
      accessorFn: (strategy) => strategy.syntaxOk && strategy.ready !== false ? 1 : 0,
      header: ({ column }) => <SortableTableHeader column={column} label="状态" />,
      cell: ({ row }) => {
        const strategy = row.original
        const firstError = strategy.diagnostics?.find((item) => item.severity === 'error')
        if (!strategy.syntaxOk || strategy.ready === false) {
          const message = String(firstError?.message || strategy.syntaxError?.message || 'Bundle 未通过校验')
          return (
            <span className="inline-flex max-w-64 items-center gap-1.5 text-xs text-destructive" title={message}>
              <XCircle className="size-3.5 shrink-0" />
              <span className="truncate">{message}</span>
            </span>
          )
        }
        const enforcement = strategy.manifest?.risk.enforcementStatus
        return (
          <div className="space-y-1">
            <span className="inline-flex items-center gap-1.5 text-xs text-success"><CheckCircle2 className="size-3.5" />可运行</span>
            {strategy.sourceKind === 'bundle' && enforcement === 'declared-only' ? (
              <span className="flex items-center gap-1 text-[0.65rem] text-amber-600 dark:text-amber-400"><ShieldAlert className="size-3" />风险仅声明</span>
            ) : strategy.sourceKind === 'bundle' && enforcement === 'enforced' ? (
              <span className="flex items-center gap-1 text-[0.65rem] text-success"><ShieldCheck className="size-3" />风险已执行</span>
            ) : null}
          </div>
        )
      },
    },
    {
      id: 'actions',
      enableSorting: false,
      header: () => <span className="sr-only">策略操作</span>,
      cell: ({ row }) => row.original.syntaxOk && row.original.ready !== false ? (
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
    getRowId: (strategy) => strategy.strategyId || strategy.path,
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
        description={`${rows.length} / ${strategies.length} 个策略`}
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
                  <TableRow className="hover:bg-transparent"><TableCell colSpan={columns.length} className="h-40 text-center"><FileCode2 className="mx-auto size-5 text-muted-foreground" /><p className="mt-3 text-sm font-medium">暂无本地策略</p><p className="mt-1 text-xs text-muted-foreground">strategies/ 目录中没有可显示的 Bundle 或兼容文件。</p></TableCell></TableRow>
                ) : null}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </div>
  )
}

export function createLocalExperimentPath(strategy: Pick<LocalStrategy, 'id' | 'path' | 'sourceKind' | 'strategyId'>) {
  if (strategy.sourceKind === 'bundle') return `/strategies/${encodeURIComponent(strategy.strategyId || strategy.id)}`
  return `/experiments/new?sourcePath=${encodeURIComponent(strategy.path)}&step=data`
}
