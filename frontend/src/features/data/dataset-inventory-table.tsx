import {
  type ColumnDef,
  type ColumnFiltersState,
  type FilterFn,
  type SortingState,
  flexRender,
  getCoreRowModel,
  getFilteredRowModel,
  getSortedRowModel,
  useReactTable,
} from '@tanstack/react-table'
import { ArrowRight, Eye, RefreshCw, Search } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { SectionToolbar } from '@/components/layout/section-toolbar'
import { SortableTableHeader, columnAriaSort } from '@/components/layout/sortable-table-header'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { formatBytes, formatDateTime, formatNumber } from '@/lib/format'
import type { DatasetInventory, DatasetItem } from '@/types'

type DatasetCategoryKey = keyof DatasetInventory

interface DatasetCategory {
  key: DatasetCategoryKey
  label: string
}

export interface DatasetInventoryRow {
  category: DatasetCategoryKey
  categoryLabel: string
  item: DatasetItem
}

const datasetCategories: readonly DatasetCategory[] = [
  { key: 'warehouseBars', label: '1min 仓库' },
  { key: 'binanceKlines', label: '交易所 K 线' },
  { key: 'csvKlines', label: 'CSV K 线' },
  { key: 'l1Datasets', label: 'L1 盘口' },
  { key: 'rawFeeds', label: '原始行情' },
  { key: 'hftDatasets', label: 'HFT 归档' },
]

const datasetGlobalFilter: FilterFn<DatasetInventoryRow> = (row, _columnId, filterValue) => {
  const keyword = String(filterValue ?? '').trim().toLocaleLowerCase()
  if (!keyword) return true
  const { categoryLabel, item } = row.original
  return [item.name, item.path, item.symbol, item.interval, item.kind, item.exchange, item.marketType, item.source, categoryLabel]
    .filter(Boolean)
    .join(' ')
    .toLocaleLowerCase()
    .includes(keyword)
}

export function rowsFromDatasetInventory(inventory: DatasetInventory | undefined): DatasetInventoryRow[] {
  if (!inventory) return []
  return datasetCategories.flatMap(({ key, label }) => inventory[key].map((item) => ({ category: key, categoryLabel: label, item })))
}

interface DatasetInventoryTableProps {
  isLoading: boolean
  onSyncWarehouse?: (row: DatasetInventoryRow) => void
  rows: DatasetInventoryRow[]
  syncingPath?: string
}

export function DatasetInventoryTable({ isLoading, onSyncWarehouse, rows, syncingPath }: DatasetInventoryTableProps) {
  const [globalFilter, setGlobalFilter] = useState('')
  const [sorting, setSorting] = useState<SortingState>([{ id: 'freshness', desc: true }])
  const [columnFilters, setColumnFilters] = useState<ColumnFiltersState>([])
  const [selected, setSelected] = useState<DatasetInventoryRow | null>(null)

  const columns = useMemo<ColumnDef<DatasetInventoryRow>[]>(() => [
    {
      id: 'name',
      accessorFn: (row) => row.item.name.toLocaleLowerCase(),
      header: ({ column }) => <SortableTableHeader column={column} label="名称 / 路径" />,
      cell: ({ row }) => (
        <div className="max-w-72">
          <p className="truncate font-mono text-xs font-medium" title={row.original.item.name}>{row.original.item.name}</p>
          <p className="mt-0.5 truncate font-mono text-[0.65rem] text-muted-foreground" title={row.original.item.path}>{row.original.item.path}</p>
        </div>
      ),
    },
    {
      id: 'category',
      accessorFn: (row) => row.category,
      filterFn: 'equalsString',
      header: ({ column }) => <SortableTableHeader column={column} label="分类" />,
      cell: ({ row }) => <Badge variant="outline" className="font-normal">{row.original.categoryLabel}</Badge>,
    },
    {
      id: 'symbol',
      accessorFn: (row) => row.item.symbol?.toLocaleUpperCase() ?? '',
      header: ({ column }) => <SortableTableHeader column={column} label="标的" />,
      cell: ({ row }) => <span className="font-mono text-xs">{row.original.item.symbol || '—'}</span>,
    },
    {
      id: 'interval',
      accessorFn: (row) => row.item.interval ?? row.item.kind ?? '',
      header: ({ column }) => <SortableTableHeader column={column} label="周期 / 类型" />,
      cell: ({ row }) => <span className="font-mono text-xs">{row.original.item.interval || row.original.item.kind || '—'}</span>,
    },
    {
      id: 'volume',
      accessorFn: (row) => row.item.rows ?? row.item.bars ?? -1,
      header: ({ column }) => <SortableTableHeader column={column} label="数据量" align="right" />,
      cell: ({ row }) => <span className="numeric block text-right">{formatNumber(row.original.item.rows ?? row.original.item.bars, 0)}</span>,
    },
    {
      id: 'bytes',
      accessorFn: (row) => row.item.bytes ?? -1,
      header: ({ column }) => <SortableTableHeader column={column} label="大小" align="right" />,
      cell: ({ row }) => <span className="numeric block text-right text-muted-foreground">{formatBytes(row.original.item.bytes)}</span>,
    },
    {
      id: 'quality',
      accessorFn: (row) => row.item.qualityScore ?? (datasetState(row.item).kind === 'error' ? -1 : 0),
      header: ({ column }) => <SortableTableHeader column={column} label="质量 / 状态" align="right" />,
      cell: ({ row }) => <DatasetStatus item={row.original.item} />,
    },
    {
      id: 'freshness',
      accessorFn: (row) => datasetTimestamp(row.item.lastTime ?? row.item.endNs ?? row.item.modified),
      header: ({ column }) => <SortableTableHeader column={column} label="覆盖 / 更新" />,
      cell: ({ row }) => <span className="text-xs text-muted-foreground">{datasetCoverage(row.original.item)}</span>,
    },
    {
      id: 'actions',
      enableSorting: false,
      header: () => <span className="sr-only">数据集操作</span>,
      cell: ({ row }) => (
        <div className="flex justify-end gap-1">
          {row.original.category === 'warehouseBars' && onSyncWarehouse ? <Button variant="ghost" size="icon-sm" onClick={() => onSyncWarehouse(row.original)} disabled={syncingPath === row.original.item.path} title="增量同步" aria-label={`同步 ${row.original.item.name}`}><RefreshCw className={syncingPath === row.original.item.path ? 'size-4 animate-spin' : 'size-4'} /></Button> : null}
          {isExperimentDataset(row.original) ? <Button variant="outline" size="sm" asChild><Link to={createDatasetExperimentPath(row.original)}>建实验<ArrowRight data-icon="inline-end" /></Link></Button> : null}
          <Button variant="ghost" size="icon-sm" onClick={() => setSelected(row.original)} aria-label={`查看 ${row.original.item.name} 详情`}><Eye className="size-4" /></Button>
        </div>
      ),
    },
  ], [onSyncWarehouse, syncingPath])

  const table = useReactTable({
    columns,
    data: rows,
    getCoreRowModel: getCoreRowModel(),
    getFilteredRowModel: getFilteredRowModel(),
    getRowId: (row) => `${row.category}:${row.item.path}`,
    getSortedRowModel: getSortedRowModel(),
    globalFilterFn: datasetGlobalFilter,
    onColumnFiltersChange: setColumnFilters,
    onGlobalFilterChange: setGlobalFilter,
    onSortingChange: setSorting,
    state: { columnFilters, globalFilter, sorting },
  })

  const categoryValue = String(table.getColumn('category')?.getFilterValue() ?? 'all')
  const visibleRows = table.getRowModel().rows

  return (
    <div className="space-y-[var(--section-gap)]">
      <SectionToolbar
        title="数据清单"
        description={`${visibleRows.length} / ${rows.length} 个文件 · 单击表头可排序`}
        actions={(
          <>
            <div className="relative w-full sm:w-72">
              <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
              <Input value={globalFilter} onChange={(event) => setGlobalFilter(event.target.value)} placeholder="搜索名称、路径、标的或来源" className="pl-8" aria-label="搜索数据集" />
            </div>
            <Select value={categoryValue} onValueChange={(value) => table.getColumn('category')?.setFilterValue(value === 'all' ? undefined : value)}>
              <SelectTrigger className="w-full sm:w-44" aria-label="按数据分类筛选"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="all">全部分类（{rows.length}）</SelectItem>
                {datasetCategories.map(({ key, label }) => <SelectItem key={key} value={key}>{label}（{rows.filter((row) => row.category === key).length}）</SelectItem>)}
              </SelectContent>
            </Select>
          </>
        )}
      />

      <Card className="overflow-hidden shadow-none [&_[data-slot=table-container]]:max-h-[36rem] [&_[data-slot=table-container]]:overflow-auto">
        <CardContent className="p-0">
          {isLoading ? (
            <div className="space-y-2 p-3" aria-label="正在加载数据清单">
              {Array.from({ length: 8 }, (_, index) => <Skeleton key={index} className="h-[var(--table-row-height)] w-full" />)}
            </div>
          ) : (
            <Table className="min-w-[58rem]" aria-label="数据集清单">
              <TableHeader className="sticky top-0 z-10 bg-card shadow-[0_1px_0_var(--border)]">
                {table.getHeaderGroups().map((headerGroup) => (
                  <TableRow key={headerGroup.id} className="hover:bg-card">
                    {headerGroup.headers.map((header) => (
                      <TableHead
                        key={header.id}
                        aria-sort={header.column.getCanSort() ? columnAriaSort(header.column) : undefined}
                        className={columnClassName(header.column.id)}
                      >
                        {header.isPlaceholder ? null : flexRender(header.column.columnDef.header, header.getContext())}
                      </TableHead>
                    ))}
                  </TableRow>
                ))}
              </TableHeader>
              <TableBody>
                {visibleRows.map((row) => (
                  <TableRow key={row.id}>
                    {row.getVisibleCells().map((cell) => (
                      <TableCell key={cell.id} className={columnClassName(cell.column.id)}>
                        {flexRender(cell.column.columnDef.cell, cell.getContext())}
                      </TableCell>
                    ))}
                  </TableRow>
                ))}
                {!visibleRows.length ? (
                  <TableRow className="hover:bg-transparent">
                    <TableCell colSpan={columns.length} className="h-32 text-center text-sm text-muted-foreground">没有符合当前筛选条件的数据集。</TableCell>
                  </TableRow>
                ) : null}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>

      <DatasetDetailsDialog dataset={selected} onClose={() => setSelected(null)} />
    </div>
  )
}

function columnClassName(columnId: string): string | undefined {
  if (columnId === 'category') return 'hidden lg:table-cell'
  if (columnId === 'bytes') return 'hidden md:table-cell text-right'
  if (columnId === 'freshness') return 'hidden xl:table-cell'
  if (columnId === 'volume' || columnId === 'quality') return 'text-right'
  if (columnId === 'actions') return 'w-36 text-right'
  return undefined
}

function isExperimentDataset(row: DatasetInventoryRow) {
  return row.category === 'warehouseBars' || row.category === 'binanceKlines' || row.category === 'csvKlines'
}

export function createDatasetExperimentPath(row: DatasetInventoryRow) {
  if (row.category === 'warehouseBars') {
    const params = new URLSearchParams({
      dataSource: 'warehouse',
      symbol: row.item.symbol || '',
      interval: '1h',
      startDate: compactInputDate(row.item.firstTime),
      endDate: compactInputDate(row.item.lastTime),
      step: 'data',
    })
    return `/experiments/new?${params}`
  }
  return `/experiments/new?datasetPath=${encodeURIComponent(row.item.path)}`
}

function compactInputDate(value: unknown): string {
  const timestamp = datasetTimestamp(value)
  return timestamp ? new Date(timestamp).toISOString().slice(0, 10) : ''
}

function datasetState(item: DatasetItem) {
  const rawStatus = String(item.status || (item.error ? 'Error' : 'Ready'))
  const status = rawStatus.toLocaleLowerCase()
  if (status === 'ready') return { kind: 'ready' as const, label: '就绪', variant: 'default' as const }
  if (status === 'error') return { kind: 'error' as const, label: '错误', variant: 'destructive' as const }
  if (status === 'incomplete') return { kind: 'warning' as const, label: '不完整', variant: 'secondary' as const }
  return { kind: 'neutral' as const, label: rawStatus, variant: 'secondary' as const }
}

function DatasetStatus({ item }: { item: DatasetItem }) {
  const state = datasetState(item)
  return (
    <div className="flex items-center justify-end gap-1.5">
      {item.qualityScore == null ? null : <span className="numeric text-xs text-muted-foreground">{formatNumber(item.qualityScore, 1)}</span>}
      <Badge variant={state.variant}>{state.label}</Badge>
    </div>
  )
}

function datasetTimestamp(value: unknown): number {
  if (value === null || value === undefined || value === '') return 0
  const numeric = Number(value)
  if (Number.isFinite(numeric)) {
    if (numeric > 1_000_000_000_000_000) return numeric / 1_000_000
    if (numeric < 10_000_000_000) return numeric * 1000
    return numeric
  }
  const parsed = new Date(String(value)).getTime()
  return Number.isFinite(parsed) ? parsed : 0
}

function compactDate(value: unknown): string {
  const timestamp = datasetTimestamp(value)
  if (!timestamp) return '—'
  return new Intl.DateTimeFormat('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit' }).format(timestamp)
}

function datasetCoverage(item: DatasetItem): string {
  const start = item.firstTime ?? item.startNs
  const end = item.lastTime ?? item.endNs
  if (start !== null && start !== undefined && end !== null && end !== undefined) return `${compactDate(start)} → ${compactDate(end)}`
  return formatDateTime(item.modified)
}

function DatasetDetailsDialog({ dataset, onClose }: { dataset: DatasetInventoryRow | null; onClose: () => void }) {
  const item = dataset?.item
  return (
    <Dialog open={Boolean(dataset)} onOpenChange={(open) => { if (!open) onClose() }}>
      <DialogContent className="sm:max-w-2xl">
        <DialogHeader>
          <div className="flex flex-wrap items-center gap-2 pr-8">
            <DialogTitle className="break-all font-mono">{item?.name || '数据集详情'}</DialogTitle>
            {dataset ? <Badge variant="outline">{dataset.categoryLabel}</Badge> : null}
          </div>
          <DialogDescription>数据清单为只读视图；文件生命周期由后端数据适配器管理。</DialogDescription>
        </DialogHeader>
        {item ? (
          <div className="space-y-4">
            <div className="rounded-lg border bg-muted/25 p-3">
              <p className="text-xs text-muted-foreground">路径</p>
              <p className="mt-1 break-all font-mono text-xs">{item.path}</p>
            </div>
            <dl className="grid gap-x-6 gap-y-3 sm:grid-cols-3">
              <DatasetDetail label="标的" value={item.symbol || '—'} />
              <DatasetDetail label="周期 / 类型" value={item.interval || item.kind || '—'} />
              <DatasetDetail label="来源适配器" value={item.exchange || item.source || '—'} />
              <DatasetDetail label="数据量" value={formatNumber(item.rows ?? item.bars, 0)} />
              <DatasetDetail label="文件大小" value={formatBytes(item.bytes)} />
              <DatasetDetail label="质量分" value={formatNumber(item.qualityScore, 1)} />
              <DatasetDetail label="覆盖开始" value={compactDate(item.firstTime ?? item.startNs)} />
              <DatasetDetail label="覆盖结束" value={compactDate(item.lastTime ?? item.endNs)} />
              <DatasetDetail label="更新时间" value={formatDateTime(item.modified)} />
              <DatasetDetail label="缺失" value={formatNumber(item.missingBars, 0)} />
              <DatasetDetail label="重复" value={formatNumber(item.duplicateBars, 0)} />
              <DatasetDetail label="断档" value={formatNumber(item.gapCount, 0)} />
            </dl>
            {item.error ? <p className="rounded-lg bg-destructive/10 p-3 text-xs text-destructive">{item.error}</p> : null}
          </div>
        ) : null}
      </DialogContent>
    </Dialog>
  )
}

function DatasetDetail({ label, value }: { label: string; value: string }) {
  return <div className="min-w-0"><dt className="text-xs text-muted-foreground">{label}</dt><dd className="numeric mt-1 truncate text-xs font-medium" title={value}>{value}</dd></div>
}
