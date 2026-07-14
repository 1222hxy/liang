import { BarChart3, Table2 } from 'lucide-react'
import { type ReactNode, useMemo, useState } from 'react'
import { Button } from '@/components/ui/button'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { evidenceLabel, formatEvidenceCell } from '@/components/evidence/evidence-table'

type ChartRow = Record<string, unknown>

interface ChartFrameProps {
  children: ReactNode
  data?: ChartRow[]
  description?: string
  emptyText?: string
  preferredColumns?: string[]
  title: string
}

export function ChartFrame({ children, data = [], description, emptyText = '当前报告没有对应序列。', preferredColumns = [], title }: ChartFrameProps) {
  const [mode, setMode] = useState<'chart' | 'table'>('chart')
  const columns = useMemo(() => {
    const keys = [...new Set(data.flatMap((row) => Object.keys(row)))]
    return [...new Set([...preferredColumns.filter((key) => keys.includes(key)), ...keys])]
  }, [data, preferredColumns])

  return (
    <section className="min-w-0 overflow-hidden rounded-lg border bg-card" aria-label={title}>
      <header className="flex min-h-14 flex-col gap-2 border-b px-[var(--card-padding)] py-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="min-w-0">
          <h3 className="truncate text-sm font-semibold">{title}</h3>
          {description ? <p className="mt-0.5 text-xs text-muted-foreground">{description}</p> : null}
        </div>
        {data.length ? (
          <div className="flex shrink-0 self-start rounded-lg border bg-muted/35 p-0.5 sm:self-auto" aria-label="图表显示模式">
            <Button type="button" size="icon-sm" variant={mode === 'chart' ? 'secondary' : 'ghost'} aria-label="图表视图" title="图表视图" onClick={() => setMode('chart')}><BarChart3 className="size-3.5" /></Button>
            <Button type="button" size="icon-sm" variant={mode === 'table' ? 'secondary' : 'ghost'} aria-label="数据表视图" title="数据表视图" onClick={() => setMode('table')}><Table2 className="size-3.5" /></Button>
          </div>
        ) : null}
      </header>
      {data.length ? mode === 'chart' ? <div className="p-[var(--card-padding)]">{children}</div> : <ChartTable data={data} columns={columns} title={title} /> : <div className="grid h-64 place-items-center px-6 text-center text-xs text-muted-foreground">{emptyText}</div>}
    </section>
  )
}

function ChartTable({ columns, data, title }: { columns: string[]; data: ChartRow[]; title: string }) {
  const [page, setPage] = useState(0)
  const pageSize = 50
  const pageCount = Math.max(1, Math.ceil(data.length / pageSize))
  const activePage = Math.min(page, pageCount - 1)
  const visible = data.slice(activePage * pageSize, (activePage + 1) * pageSize)
  return (
    <div>
      <Table className="min-w-[36rem]" aria-label={`${title}数据表`}>
        <TableHeader><TableRow className="hover:bg-transparent">{columns.map((column) => <TableHead key={column}>{evidenceLabel(column)}</TableHead>)}</TableRow></TableHeader>
        <TableBody>{visible.map((row, index) => <TableRow key={activePage * pageSize + index}>{columns.map((column) => <TableCell key={column} className="numeric max-w-64 truncate text-xs" title={String(row[column] ?? '')}>{formatEvidenceCell(column, row[column])}</TableCell>)}</TableRow>)}</TableBody>
      </Table>
      {data.length > pageSize ? <div className="flex items-center justify-end gap-2 border-t px-[var(--card-padding)] py-2"><span className="numeric text-xs text-muted-foreground">{activePage + 1} / {pageCount}</span><Button type="button" variant="outline" size="xs" disabled={activePage === 0} onClick={() => setPage(activePage - 1)}>上一页</Button><Button type="button" variant="outline" size="xs" disabled={activePage >= pageCount - 1} onClick={() => setPage(activePage + 1)}>下一页</Button></div> : null}
    </div>
  )
}
