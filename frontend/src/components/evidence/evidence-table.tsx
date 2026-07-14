import { ChevronLeft, ChevronRight, Eye, Search } from 'lucide-react'
import { useMemo, useState } from 'react'
import { SectionToolbar } from '@/components/layout/section-toolbar'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { formatDateTime, formatNumber } from '@/lib/format'
import { EvidenceInspector } from './evidence-inspector'

export type EvidenceRecord = Record<string, unknown>

interface EvidenceTableProps {
  description?: string
  emptyText?: string
  pageSize?: number
  preferredColumns?: string[]
  records: EvidenceRecord[]
  title: string
}

export function EvidenceTable({ description, emptyText = '没有对应记录。', pageSize = 50, preferredColumns = [], records, title }: EvidenceTableProps) {
  const [query, setQuery] = useState('')
  const [page, setPage] = useState(0)
  const allColumns = useMemo(() => [...new Set(records.flatMap((record) => Object.keys(record)))], [records])
  const primitiveColumns = allColumns.filter((key) => records.some((record) => !isContainer(record[key])))
  const columns = [...new Set([...preferredColumns.filter((key) => allColumns.includes(key)), ...primitiveColumns])].slice(0, 7)
  const normalized = query.trim().toLocaleLowerCase()
  const filtered = useMemo(() => normalized ? records.filter((record) => searchableRecord(record).includes(normalized)) : records, [normalized, records])
  const pageCount = Math.max(1, Math.ceil(filtered.length / pageSize))
  const activePage = Math.min(page, pageCount - 1)
  const visible = filtered.slice(activePage * pageSize, (activePage + 1) * pageSize)

  return (
    <section className="min-w-0 space-y-3">
      <SectionToolbar
        title={title}
        description={`${filtered.length} / ${records.length} 条${description ? ` · ${description}` : ''}`}
        actions={records.length ? (
          <div className="relative w-full sm:w-64">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground" />
            <Input value={query} onChange={(event) => { setQuery(event.target.value); setPage(0) }} className="pl-8" placeholder={`搜索${title}`} aria-label={`搜索${title}`} />
          </div>
        ) : undefined}
      />
      <div className="overflow-hidden rounded-lg border bg-card">
        {visible.length ? (
          <Table className="min-w-[48rem]" aria-label={title}>
            <TableHeader><TableRow className="hover:bg-transparent">{columns.map((column) => <TableHead key={column}>{evidenceLabel(column)}</TableHead>)}<TableHead className="w-12 text-right">详情</TableHead></TableRow></TableHeader>
            <TableBody>{visible.map((record, index) => {
              const absoluteIndex = activePage * pageSize + index
              return (
                <TableRow key={recordKey(record, absoluteIndex)}>
                  {columns.map((column) => <TableCell key={column} className="max-w-64"><EvidenceCell name={column} value={record[column]} /></TableCell>)}
                  <TableCell className="text-right"><RecordDialog record={record} title={`${title} · ${recordKey(record, absoluteIndex)}`} /></TableCell>
                </TableRow>
              )
            })}</TableBody>
          </Table>
        ) : <div className="px-6 py-14 text-center text-xs text-muted-foreground">{normalized ? '当前搜索没有匹配记录。' : emptyText}</div>}
      </div>
      {filtered.length > pageSize ? (
        <div className="flex items-center justify-end gap-2">
          <span className="numeric text-xs text-muted-foreground">{activePage + 1} / {pageCount}</span>
          <Button type="button" variant="outline" size="icon-sm" aria-label="上一页" disabled={activePage === 0} onClick={() => setPage(activePage - 1)}><ChevronLeft /></Button>
          <Button type="button" variant="outline" size="icon-sm" aria-label="下一页" disabled={activePage >= pageCount - 1} onClick={() => setPage(activePage + 1)}><ChevronRight /></Button>
        </div>
      ) : null}
    </section>
  )
}

function RecordDialog({ record, title }: { record: EvidenceRecord; title: string }) {
  return (
    <Dialog>
      <DialogTrigger asChild><Button type="button" variant="ghost" size="icon-sm" aria-label={`查看 ${title}`} title={`查看 ${title}`}><Eye className="size-3.5" /></Button></DialogTrigger>
      <DialogContent className="max-h-[90vh] overflow-hidden sm:max-w-4xl">
        <DialogHeader><DialogTitle>{title}</DialogTitle><DialogDescription>该记录的全部后端字段；嵌套结构可以逐层展开。</DialogDescription></DialogHeader>
        <div className="min-h-0 overflow-auto"><EvidenceInspector data={record} label="记录原始证据" defaultExpandedDepth={2} /></div>
      </DialogContent>
    </Dialog>
  )
}

function EvidenceCell({ name, value }: { name: string; value: unknown }) {
  if (isContainer(value)) return <span className="font-mono text-xs text-muted-foreground">{Array.isArray(value) ? `[${value.length}]` : `{${Object.keys(value).length}}`}</span>
  const rendered = formatEvidenceCell(name, value)
  return <span className="block truncate text-xs" title={rendered}>{rendered}</span>
}

function isContainer(value: unknown): value is Record<string, unknown> | unknown[] {
  return value !== null && typeof value === 'object'
}

function searchableRecord(record: EvidenceRecord) {
  try { return JSON.stringify(record).toLocaleLowerCase() } catch { return Object.keys(record).join(' ').toLocaleLowerCase() }
}

function recordKey(record: EvidenceRecord, index: number) {
  const key = record.engineOrderId ?? record.clientOrderId ?? record.orderId ?? record.fillId ?? record.tradeId ?? record.decisionId ?? record.eventId ?? record.id ?? record.sequence
  return String(key ?? index + 1)
}

export function formatEvidenceCell(name: string, value: unknown) {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (/(?:^|_)(?:time|timestamp|createdAt|updatedAt|occurredAtMs|decidedAtMs)$/i.test(name)) return formatDateTime(value)
  if (typeof value === 'number') return formatNumber(value, 6)
  return String(value)
}

export function evidenceLabel(key: string) {
  const labels: Record<string, string> = {
    accountId: '账户', approvedQuantity: '批准数量', approvedRiskAmount: '批准风险', assetQuantity: '资产数量', auditReason: '审计原因',
    backtestId: '任务 ID', cashBalance: '现金余额', clientOrderId: '客户端订单', context: '上下文', count: '次数', createdAt: '创建时间',
    decidedAtMs: '决定时间', decisionId: '决定 ID', decisions: '决定数', decisiveRuleId: '决定规则', direction: '方向', disasterState: '灾难状态',
    durationMs: '持续时间（ms）', dynamicLevel: '动态状态', engineOrderId: '引擎订单', entryPrice: '入场价', entryTime: '入场时间',
    eventId: '事件 ID', eventType: '事件类型', exitPrice: '退出价', exitReason: '退出原因', exitTime: '退出时间', exposurePercent: '敞口比例',
    fee: '手续费', fillId: '成交填充 ID', filledTime: '成交时间', grossNotionalAmount: '毛名义额', held_risk_amount: '持有风险',
    key: '对象', label: '对象', ledgerSequence: '账本序号', level: '级别', message: '消息', orderId: '订单 ID', orderType: '订单类型',
    outcome: '结果', positionValue: '仓位价值', previousDynamicLevel: '前一动态状态', price: '价格', progress: '进度', quantity: '数量',
    reason: '原因', reasonCode: '原因代码', reconciliation_id: '对账 ID', recovery_epoch: '恢复轮次', rejected: '已拒绝', remaining: '剩余',
    remainingRiskAmount: '剩余风险', remaining_quantity: '剩余数量', requestedQuantity: '请求数量', requestedRiskAmount: '请求风险', reservation_id: '预占 ID',
    reserved: '预占', reservedRiskAmount: '预占风险', ruleResults: '规则结果', scope: '作用域', sequence: '序号', sharpe: 'Sharpe', side: '方向',
    snapshot_id: '快照 ID', state: '状态', status: '状态', strategyId: '策略', summary: '摘要', symbol: '品种', time: '时间', timestamp: '时间',
    totalEquity: '总权益', tradeId: '成交 ID', type: '类型', unprotected: '未保护', unrealizedPnl: '未实现盈亏', updatedAtMs: '更新时间',
    used: '已用', usedRiskAmount: '已用风险', value: '数值',
  }
  return labels[key] || key.replace(/([a-z0-9])([A-Z])/g, '$1 $2').replace(/_/g, ' ').replace(/^./, (letter) => letter.toUpperCase())
}
