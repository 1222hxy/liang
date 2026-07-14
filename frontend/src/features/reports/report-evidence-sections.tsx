import { Braces, CircleDollarSign, ClipboardList, Cpu, FileClock, Logs, PackageCheck, ReceiptText, ScrollText, ShieldCheck, TrendingUp } from 'lucide-react'
import { EvidenceInspector } from '@/components/evidence/evidence-inspector'
import { EvidenceTable, type EvidenceRecord } from '@/components/evidence/evidence-table'
import { MetricGrid, type MetricDefinition } from '@/components/evidence/metric-grid'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'

type ReportRecord = Record<string, unknown>

interface ReportEvidenceData extends ReportRecord {
  configSnapshot?: ReportRecord
  costAudit?: ReportRecord
  engineOrders?: EvidenceRecord[]
  events?: EvidenceRecord[]
  logs?: EvidenceRecord[]
  meta?: ReportRecord
  orderFills?: EvidenceRecord[]
  orderLifecycle?: EvidenceRecord[]
  orders?: EvidenceRecord[]
  positions?: EvidenceRecord[]
  riskCapabilityStatus?: unknown
  riskEnforcementStatus?: unknown
  riskEvidence?: unknown
  riskEvidenceError?: unknown
  runtime?: ReportRecord
  source?: ReportRecord
  strategy?: ReportRecord
  summary?: ReportRecord
  trades?: EvidenceRecord[]
}

const profitability: MetricDefinition[] = [
  metric('initialCapital', '初始资金', 'currency'), metric('finalCapital', '期末资金', 'currency'), metric('netProfit', '净利润', 'currency'),
  metric('totalReturn', '总收益', 'percent'), metric('annualizedReturn', '年化收益', 'percent'), metric('grossReturn', '毛收益', 'percent'),
  metric('afterFeesReturn', '扣费后收益', 'percent'), metric('afterFeesAndSlippageReturn', '扣费与滑点后收益', 'percent'), metric('netReturn', '净收益', 'percent'),
]

const riskMetrics: MetricDefinition[] = [
  metric('maxDrawdown', '最大回撤', 'percent', 'destructive'), metric('maxDrawdownAmount', '最大回撤金额', 'currency', 'destructive'),
  metric('maxDrawdownDurationBars', '最长回撤周期', 'integer'), metric('sharpeRatio', 'Sharpe', 'number'), metric('sortinoRatio', 'Sortino', 'number'),
  metric('calmarRatio', 'Calmar', 'number'), metric('exposure', '平均敞口', 'percent'), metric('maxLeverageUsed', '最大杠杆', 'number'),
  metric('liquidationCount', '清算次数', 'integer', 'destructive'), metric('reliabilityScore', '可靠性', 'percent'),
]

const tradingMetrics: MetricDefinition[] = [
  metric('tradeCount', '成交笔数', 'integer'), metric('winRate', '胜率', 'percent'), metric('profitFactor', '盈利因子', 'number'),
  metric('payoffRatio', '盈亏比', 'number'), metric('expectancy', '单笔期望', 'number'), metric('avgWin', '平均盈利', 'currency'),
  metric('avgLoss', '平均亏损', 'currency'), metric('avgRMultiple', '平均 R 倍数', 'number'), metric('bestTrade', '最佳交易', 'currency', 'success'),
  metric('worstTrade', '最差交易', 'currency', 'destructive'), metric('avgHoldingMinutes', '平均持仓分钟', 'number'),
  metric('maxConsecutiveWins', '最大连续盈利', 'integer'), metric('maxConsecutiveLosses', '最大连续亏损', 'integer'),
  metric('longTrades', '多头交易', 'integer'), metric('shortTrades', '空头交易', 'integer'),
]

const costMetrics: MetricDefinition[] = [
  metric('fees', '手续费', 'currency'), metric('totalFees', '手续费合计', 'currency'), metric('slippage', '滑点', 'currency'),
  metric('totalSlippage', '滑点合计', 'currency'), metric('totalTradingCost', '交易成本合计', 'currency'), metric('totalFunding', '资金费合计', 'currency'),
  metric('turnover', '换手', 'number'), metric('costToProfitRatio', '成本利润比', 'percent'), metric('precisionLoss', '精度损失', 'currency'),
]

export function ReportSummaryEvidence({ summary }: { summary: ReportRecord }) {
  const groups = [profitability, riskMetrics, tradingMetrics, costMetrics]
  const used = new Set(groups.flatMap((group) => group.map((item) => item.key)))
  const extra = Object.fromEntries(Object.entries(summary).filter(([key, value]) => !used.has(key) && (value === null || typeof value !== 'object')))
  return (
    <div className="space-y-[var(--section-gap)]">
      <MetricGrid title="收益与资金" data={pick(summary, profitability)} definitions={profitability} />
      <MetricGrid title="风险与可靠性" data={pick(summary, riskMetrics)} definitions={riskMetrics} />
      <MetricGrid title="交易行为" data={pick(summary, tradingMetrics)} definitions={tradingMetrics} />
      <MetricGrid title="成本与执行" data={pick(summary, costMetrics)} definitions={costMetrics} />
      <MetricGrid title="其他摘要指标" data={extra} />
    </div>
  )
}

export function ReportExecutionEvidence({ report }: { report: ReportEvidenceData }) {
  const blocks = [
    { id: 'trades', label: '成交', icon: ReceiptText, records: report.trades || [], preferred: ['tradeId', 'symbol', 'direction', 'entryTime', 'exitTime', 'quantity', 'pnl'] },
    { id: 'orders', label: '订单', icon: ClipboardList, records: report.orders || [], preferred: ['orderId', 'symbol', 'side', 'orderType', 'status', 'quantity', 'filledTime'] },
    { id: 'engine', label: '引擎订单', icon: PackageCheck, records: report.engineOrders || [], preferred: ['engineOrderId', 'clientOrderId', 'side', 'orderType', 'requestedQuantity', 'quantity', 'rejected'] },
    { id: 'fills', label: '成交填充', icon: CircleDollarSign, records: report.orderFills || [], preferred: ['fillId', 'engineOrderId', 'symbol', 'side', 'quantity', 'price', 'fee'] },
    { id: 'lifecycle', label: '生命周期', icon: FileClock, records: report.orderLifecycle || [], preferred: ['time', 'engineOrderId', 'eventType', 'status', 'side', 'quantity', 'reason'] },
    { id: 'positions', label: '仓位', icon: TrendingUp, records: report.positions || [], preferred: ['time', 'assetQuantity', 'positionValue', 'exposurePercent', 'unrealizedPnl', 'cashBalance', 'totalEquity'] },
    { id: 'logs', label: '日志', icon: Logs, records: report.logs || [], preferred: ['time', 'level', 'message', 'context'] },
    { id: 'events', label: '事件', icon: ScrollText, records: report.events || [], preferred: ['time', 'type', 'symbol', 'message'] },
  ]
  const defaultBlock = blocks.find((block) => block.records.length)?.id || 'trades'
  const total = blocks.reduce((count, block) => count + block.records.length, 0)

  return (
    <div className="space-y-[var(--section-gap)]">
      {report.costAudit ? (
        <div className="space-y-3">
          <MetricGrid title="成本审计" description="费用、滑点、资金费与压力敏感性均来自报告。" data={report.costAudit} exclude={['warnings', 'feeSensitivity', 'slippageSensitivity']} />
          {(Array.isArray(report.costAudit.warnings) && report.costAudit.warnings.length) || report.costAudit.feeSensitivity || report.costAudit.slippageSensitivity ? <EvidenceInspector data={report.costAudit} label="完整成本审计" defaultExpandedDepth={2} /> : null}
        </div>
      ) : null}
      {total ? (
        <Tabs defaultValue={defaultBlock} className="space-y-3">
          <TabsList className="max-w-full justify-start overflow-x-auto" variant="line">
            {blocks.map((block) => { const Icon = block.icon; return <TabsTrigger key={block.id} value={block.id}><Icon className="size-3.5" />{block.label}<span className="numeric text-[0.65rem] text-muted-foreground">{block.records.length}</span></TabsTrigger> })}
          </TabsList>
          {blocks.map((block) => <TabsContent key={block.id} value={block.id}><EvidenceTable title={`${block.label}审计`} records={block.records} preferredColumns={block.preferred} /></TabsContent>)}
        </Tabs>
      ) : <Alert><Braces className="size-4" /><AlertTitle>没有执行明细</AlertTitle><AlertDescription>当前报告没有成交、订单、仓位、日志或事件记录。</AlertDescription></Alert>}
    </div>
  )
}

export function ReportReproductionEvidence({ report }: { report: ReportEvidenceData }) {
  const riskEvidence = {
    riskCapabilityStatus: report.riskCapabilityStatus,
    riskEnforcementStatus: report.riskEnforcementStatus,
    riskEvidenceError: report.riskEvidenceError,
    riskEvidence: report.riskEvidence,
  }
  return (
    <Tabs defaultValue="snapshot" className="space-y-3">
      <TabsList className="max-w-full justify-start overflow-x-auto" variant="line">
        <TabsTrigger value="snapshot">参数快照</TabsTrigger>
        <TabsTrigger value="source">数据来源</TabsTrigger>
        <TabsTrigger value="strategy">策略定义</TabsTrigger>
        <TabsTrigger value="runtime"><Cpu className="size-3.5" />运行契约</TabsTrigger>
        <TabsTrigger value="risk"><ShieldCheck className="size-3.5" />风险证据</TabsTrigger>
        <TabsTrigger value="meta">报告元数据</TabsTrigger>
        <TabsTrigger value="raw">完整报告</TabsTrigger>
      </TabsList>
      <TabsContent value="snapshot"><EvidenceInspector data={report.configSnapshot || {}} label="不可变参数快照" defaultExpandedDepth={2} /></TabsContent>
      <TabsContent value="source"><EvidenceInspector data={report.source || {}} label="数据来源证据" defaultExpandedDepth={2} /></TabsContent>
      <TabsContent value="strategy"><EvidenceInspector data={report.strategy || {}} label="策略定义证据" defaultExpandedDepth={2} /></TabsContent>
      <TabsContent value="runtime"><EvidenceInspector data={report.runtime || {}} label="统一运行契约" defaultExpandedDepth={3} /></TabsContent>
      <TabsContent value="risk"><EvidenceInspector data={riskEvidence} label="规范风险证据" defaultExpandedDepth={2} /></TabsContent>
      <TabsContent value="meta"><EvidenceInspector data={report.meta || {}} label="报告元数据" defaultExpandedDepth={2} /></TabsContent>
      <TabsContent value="raw"><EvidenceInspector data={report} label="完整后端报告" defaultExpandedDepth={1} /></TabsContent>
    </Tabs>
  )
}

function metric(key: string, label: string, format: MetricDefinition['format'], tone?: MetricDefinition['tone']): MetricDefinition {
  return { key, label, format, tone }
}

function pick(data: ReportRecord, definitions: MetricDefinition[]) {
  return Object.fromEntries(definitions.filter((item) => item.key in data).map((item) => [item.key, data[item.key]]))
}
