import { ChevronLeft, ChevronRight, Search } from 'lucide-react'
import { useMemo, useState } from 'react'
import { SectionToolbar } from '@/components/layout/section-toolbar'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { formatNumber } from '@/lib/format'

type TradeRow = Record<string, unknown>
export const tradePageSize = 50

export function TradeAuditTable({ trades }: { trades: TradeRow[] }) {
  const [direction, setDirection] = useState('all')
  const [reason, setReason] = useState('')
  const [page, setPage] = useState(0)
  const directions = useMemo(() => [...new Set(trades.map(tradeDirection).filter((item) => item !== '—'))].sort(), [trades])
  const filtered = useMemo(() => {
    const reasonFilter = reason.trim().toLocaleLowerCase()
    return trades.filter((trade) => (direction === 'all' || tradeDirection(trade) === direction) && (!reasonFilter || String(trade.exitReason || '').toLocaleLowerCase().includes(reasonFilter)))
  }, [direction, reason, trades])
  const pageCount = Math.max(1, Math.ceil(filtered.length / tradePageSize))
  const activePage = Math.min(page, pageCount - 1)
  const visible = filtered.slice(activePage * tradePageSize, (activePage + 1) * tradePageSize)

  return (
    <div className="space-y-[var(--section-gap)]">
      <SectionToolbar
        title="成交审计"
        description={`${filtered.length} / ${trades.length} 笔 · 第 ${activePage + 1} / ${pageCount} 页`}
        actions={(
          <>
            <Select value={direction} onValueChange={(value) => { setDirection(value); setPage(0) }}><SelectTrigger className="w-full sm:w-36" aria-label="按成交方向筛选"><SelectValue /></SelectTrigger><SelectContent><SelectItem value="all">全部方向</SelectItem>{directions.map((item) => <SelectItem key={item} value={item}>{item}</SelectItem>)}</SelectContent></Select>
            <div className="relative w-full sm:w-56"><Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground" /><Input value={reason} onChange={(event) => { setReason(event.target.value); setPage(0) }} placeholder="筛选退出原因" className="pl-8" aria-label="筛选退出原因" /></div>
          </>
        )}
      />
      <Card className="overflow-hidden shadow-none">
        <CardContent className="p-0">
          {visible.length ? (
            <Table className="min-w-[52rem]" aria-label="成交审计表">
              <TableHeader><TableRow className="hover:bg-transparent"><TableHead>编号</TableHead><TableHead>方向</TableHead><TableHead>入场</TableHead><TableHead>退出</TableHead><TableHead className="text-right">数量</TableHead><TableHead className="text-right">PnL</TableHead><TableHead>退出原因</TableHead></TableRow></TableHeader>
              <TableBody>{visible.map((trade, index) => {
                const pnl = Number(trade.pnl ?? trade.netPnl ?? 0)
                const absoluteIndex = activePage * tradePageSize + index
                return <TableRow key={`${String(trade.tradeId || absoluteIndex)}-${absoluteIndex}`}><TableCell className="font-mono text-xs">{String(trade.tradeId || absoluteIndex + 1)}</TableCell><TableCell><Badge variant="outline">{tradeDirection(trade)}</Badge></TableCell><TableCell className="numeric">{formatNumber(trade.entryPrice, 4)}</TableCell><TableCell className="numeric">{formatNumber(trade.exitPrice, 4)}</TableCell><TableCell className="numeric text-right">{formatNumber(trade.quantity, 6)}</TableCell><TableCell className={`numeric text-right ${pnl >= 0 ? 'text-success' : 'text-destructive'}`}>{formatNumber(pnl, 2)}</TableCell><TableCell className="max-w-60 truncate text-xs text-muted-foreground" title={String(trade.exitReason || '—')}>{String(trade.exitReason || '—')}</TableCell></TableRow>
              })}</TableBody>
            </Table>
          ) : <div className="py-16 text-center text-xs text-muted-foreground">当前筛选下没有成交记录。</div>}
        </CardContent>
      </Card>
      {filtered.length > tradePageSize ? <div className="flex items-center justify-end gap-2"><Button variant="outline" size="sm" onClick={() => setPage(Math.max(0, activePage - 1))} disabled={activePage === 0}><ChevronLeft className="size-3.5" />上一页</Button><Button variant="outline" size="sm" onClick={() => setPage(Math.min(pageCount - 1, activePage + 1))} disabled={activePage >= pageCount - 1}>下一页<ChevronRight className="size-3.5" /></Button></div> : null}
    </div>
  )
}

function tradeDirection(trade: TradeRow) {
  return String(trade.direction || trade.side || '—').toUpperCase()
}
