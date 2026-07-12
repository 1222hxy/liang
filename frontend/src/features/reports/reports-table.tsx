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
import { ArrowRight, Download, FileChartColumn, MoreHorizontal, Search, Trash2 } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { SectionToolbar } from '@/components/layout/section-toolbar'
import { SortableTableHeader, columnAriaSort } from '@/components/layout/sortable-table-header'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogMedia,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { formatBytes, formatNumber, formatPercent } from '@/lib/format'
import type { AnalysisExportFormat, AnalysisRunSummary } from '@/types'

interface ReportsTableProps {
  isDeleting?: boolean
  isExporting?: boolean
  isLoading: boolean
  onDelete: (run: AnalysisRunSummary) => void
  onExport: (run: AnalysisRunSummary, format: AnalysisExportFormat) => void
  runs: AnalysisRunSummary[]
}

const reportsGlobalFilter: FilterFn<AnalysisRunSummary> = (row, _columnId, filterValue) => {
  const keyword = String(filterValue ?? '').trim().toLocaleLowerCase()
  if (!keyword) return true
  const run = row.original
  return [run.name, run.strategyName, run.strategyId, run.symbol, run.interval, run.parameterLabel, run.mode]
    .filter(Boolean)
    .join(' ')
    .toLocaleLowerCase()
    .includes(keyword)
}

export function ReportsTable({ isDeleting = false, isExporting = false, isLoading, onDelete, onExport, runs }: ReportsTableProps) {
  const [globalFilter, setGlobalFilter] = useState('')
  const [sorting, setSorting] = useState<SortingState>([{ id: 'range', desc: true }])
  const [deleteTarget, setDeleteTarget] = useState<AnalysisRunSummary | null>(null)

  const columns = useMemo<ColumnDef<AnalysisRunSummary>[]>(() => [
    {
      id: 'strategy',
      accessorFn: (run) => (run.strategyName || run.name).toLocaleLowerCase(),
      header: ({ column }) => <SortableTableHeader column={column} label="策略 / 标的" />,
      cell: ({ row }) => {
        const run = row.original
        return (
          <div className="max-w-72">
            <Link to={reportPath(run.path)} className="block truncate text-sm font-medium hover:text-primary">{run.strategyName || run.name}</Link>
            <p className="mt-0.5 truncate font-mono text-[0.68rem] text-muted-foreground">
              {run.symbol} · {run.interval}{run.reliabilityScore == null ? '' : ` · 可信 ${formatNumber(run.reliabilityScore, 0)}`}
            </p>
          </div>
        )
      },
    },
    {
      id: 'range',
      accessorFn: (run) => reportTimestamp(run.timeRange.start),
      header: ({ column }) => <SortableTableHeader column={column} label="回测区间" />,
      cell: ({ row }) => <span className="font-mono text-[0.68rem] text-muted-foreground">{formatReportTimeRange(row.original)}</span>,
    },
    {
      id: 'return',
      accessorFn: (run) => run.totalReturn,
      header: ({ column }) => <SortableTableHeader column={column} label="收益" align="right" />,
      cell: ({ row }) => <span className={`numeric block text-right font-medium ${row.original.totalReturn >= 0 ? 'text-success' : 'text-destructive'}`}>{formatPercent(row.original.totalReturn)}</span>,
    },
    {
      id: 'drawdown',
      accessorFn: (run) => run.maxDrawdown,
      header: ({ column }) => <SortableTableHeader column={column} label="最大回撤" align="right" />,
      cell: ({ row }) => <span className="numeric block text-right text-destructive">{formatPercent(row.original.maxDrawdown)}</span>,
    },
    {
      id: 'sharpe',
      accessorFn: (run) => run.sharpeRatio ?? Number.NEGATIVE_INFINITY,
      header: ({ column }) => <SortableTableHeader column={column} label="Sharpe" align="right" />,
      cell: ({ row }) => {
        const value = row.original.sharpeRatio
        return <span className={`numeric block text-right ${value == null ? 'text-muted-foreground' : value >= 0 ? 'text-success' : 'text-destructive'}`}>{formatNumber(value, 2)}</span>
      },
    },
    {
      id: 'winRate',
      accessorFn: (run) => run.winRate ?? Number.NEGATIVE_INFINITY,
      header: ({ column }) => <SortableTableHeader column={column} label="胜率" align="right" />,
      cell: ({ row }) => <span className="numeric block text-right">{formatPercent(row.original.winRate)}</span>,
    },
    {
      id: 'trades',
      accessorFn: (run) => run.tradeCount,
      header: ({ column }) => <SortableTableHeader column={column} label="交易" align="right" />,
      cell: ({ row }) => <span className="numeric block text-right">{formatNumber(row.original.tradeCount, 0)}</span>,
    },
    {
      id: 'cost',
      accessorFn: (run) => run.totalTradingCost,
      header: ({ column }) => <SortableTableHeader column={column} label="成本" align="right" />,
      cell: ({ row }) => <span className="numeric block text-right text-muted-foreground">{formatNumber(row.original.totalTradingCost, 2)}</span>,
    },
    {
      id: 'actions',
      enableSorting: false,
      header: () => <span className="sr-only">报告操作</span>,
      cell: ({ row }) => {
        const run = row.original
        return (
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="icon-sm" aria-label={`${run.strategyName || run.name} 报告操作`}><MoreHorizontal className="size-4" /></Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-40">
              <DropdownMenuItem asChild><Link to={reportPath(run.path)}><ArrowRight className="size-4" />打开报告</Link></DropdownMenuItem>
              <DropdownMenuItem disabled={isExporting} onSelect={() => onExport(run, 'json')}><Download className="size-4" />导出 JSON</DropdownMenuItem>
              <DropdownMenuItem disabled={isExporting} onSelect={() => onExport(run, 'csv')}><Download className="size-4" />导出 CSV</DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem variant="destructive" onSelect={() => setDeleteTarget(run)}><Trash2 className="size-4" />删除报告</DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        )
      },
    },
  ], [isExporting, onExport])

  const table = useReactTable({
    columns,
    data: runs,
    getCoreRowModel: getCoreRowModel(),
    getFilteredRowModel: getFilteredRowModel(),
    getRowId: (run) => run.path,
    getSortedRowModel: getSortedRowModel(),
    globalFilterFn: reportsGlobalFilter,
    onGlobalFilterChange: setGlobalFilter,
    onSortingChange: setSorting,
    state: { globalFilter, sorting },
  })
  const visibleRows = table.getRowModel().rows
  const totalSize = runs.reduce((sum, run) => sum + run.bytes, 0)

  return (
    <div className="space-y-[var(--section-gap)]">
      <SectionToolbar
        title="研究报告"
        description={`${visibleRows.length} / ${runs.length} 份报告 · ${formatBytes(totalSize)}`}
        actions={(
          <div className="relative w-full sm:w-72">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
            <Input value={globalFilter} onChange={(event) => setGlobalFilter(event.target.value)} placeholder="搜索策略、标的、周期或模式" className="pl-8" aria-label="搜索报告" />
          </div>
        )}
      />

      <Card className="overflow-hidden shadow-none">
        <CardContent className="p-0">
          {isLoading ? (
            <div className="space-y-2 p-3" aria-label="正在加载报告清单">{Array.from({ length: 7 }, (_, index) => <Skeleton key={index} className="h-[var(--table-row-height)] w-full" />)}</div>
          ) : (
            <Table className="min-w-[62rem]" aria-label="研究报告清单">
              <TableHeader>
                {table.getHeaderGroups().map((headerGroup) => (
                  <TableRow key={headerGroup.id} className="hover:bg-transparent">
                    {headerGroup.headers.map((header) => (
                      <TableHead key={header.id} aria-sort={header.column.getCanSort() ? columnAriaSort(header.column) : undefined} className={reportColumnClassName(header.column.id)}>
                        {header.isPlaceholder ? null : flexRender(header.column.columnDef.header, header.getContext())}
                      </TableHead>
                    ))}
                  </TableRow>
                ))}
              </TableHeader>
              <TableBody>
                {visibleRows.map((row) => (
                  <TableRow key={row.id}>
                    {row.getVisibleCells().map((cell) => <TableCell key={cell.id} className={reportColumnClassName(cell.column.id)}>{flexRender(cell.column.columnDef.cell, cell.getContext())}</TableCell>)}
                  </TableRow>
                ))}
                {!visibleRows.length ? (
                  <TableRow className="hover:bg-transparent"><TableCell colSpan={columns.length} className="h-36 text-center"><FileChartColumn className="mx-auto size-5 text-muted-foreground" /><p className="mt-3 text-sm font-medium">没有符合条件的报告</p><p className="mt-1 text-xs text-muted-foreground">运行一次回测实验，或调整当前搜索条件。</p></TableCell></TableRow>
                ) : null}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>

      <AlertDialog open={Boolean(deleteTarget)} onOpenChange={(open) => { if (!open) setDeleteTarget(null) }}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogMedia className="bg-destructive/10 text-destructive"><Trash2 className="size-5" /></AlertDialogMedia>
            <AlertDialogTitle>删除研究报告？</AlertDialogTitle>
            <AlertDialogDescription>
              将永久删除“{deleteTarget?.strategyName || deleteTarget?.name}”的 {deleteTarget ? `${deleteTarget.symbol} · ${formatReportTimeRange(deleteTarget)}` : ''} 报告文件。此操作不可恢复。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={isDeleting}>取消</AlertDialogCancel>
            <AlertDialogAction variant="destructive" disabled={isDeleting} onClick={() => { if (deleteTarget) onDelete(deleteTarget) }}>{isDeleting ? '删除中…' : '确认删除'}</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}

function reportPath(path: string) {
  return `/reports/detail?path=${encodeURIComponent(path)}`
}

function reportColumnClassName(columnId: string): string | undefined {
  if (columnId === 'sharpe') return 'hidden lg:table-cell text-right'
  if (columnId === 'winRate') return 'hidden xl:table-cell text-right'
  if (columnId === 'cost') return 'hidden 2xl:table-cell text-right'
  if (['return', 'drawdown', 'trades'].includes(columnId)) return 'text-right'
  if (columnId === 'actions') return 'w-12 text-right'
  return undefined
}

function reportTimestamp(value: unknown): number {
  if (value === null || value === undefined || value === '') return 0
  const numeric = Number(value)
  if (Number.isFinite(numeric)) return numeric < 10_000_000_000 ? numeric * 1000 : numeric
  const timestamp = new Date(String(value)).getTime()
  return Number.isFinite(timestamp) ? timestamp : 0
}

function reportDate(value: unknown): string {
  const timestamp = reportTimestamp(value)
  if (!timestamp) return String(value || '—')
  const parts = new Intl.DateTimeFormat('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(timestamp)
  const part = (type: Intl.DateTimeFormatPartTypes) => parts.find((item) => item.type === type)?.value || ''
  return `${part('year')}-${part('month')}-${part('day')}`
}

export function formatReportTimeRange(run: Pick<AnalysisRunSummary, 'timeRange'>): string {
  return `${reportDate(run.timeRange.start)} → ${reportDate(run.timeRange.end)}`
}
