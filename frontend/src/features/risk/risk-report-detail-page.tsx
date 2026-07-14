import { ArrowLeft, FileJson, ShieldCheck } from 'lucide-react'
import { Link, useSearchParams } from 'react-router-dom'
import { EvidenceInspector } from '@/components/evidence/evidence-inspector'
import { EvidenceTable, type EvidenceRecord } from '@/components/evidence/evidence-table'
import { MetricGrid, type MetricDefinition } from '@/components/evidence/metric-grid'
import { PageHeader } from '@/components/layout/page-header'
import { StatTile } from '@/components/layout/stat-tile'
import { WorkspacePage } from '@/components/layout/workspace-page'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useRiskReportQuery } from '@/lib/api'
import { formatDateTime, formatNumber, formatPercent } from '@/lib/format'
import type { RawRiskReport } from '@/schemas'
import { RiskEvidenceCharts } from './risk-evidence-charts'

type RiskRecord = Record<string, unknown>

const summaryDefinitions: MetricDefinition[] = [
  { key: 'totalDecisions', label: '决定总数', format: 'integer' }, { key: 'passCount', label: '通过', format: 'integer', tone: 'success' },
  { key: 'clipCount', label: '缩量', format: 'integer', tone: 'warning' }, { key: 'rejectCount', label: '拒绝', format: 'integer', tone: 'destructive' },
  { key: 'decisionClipRatio', label: '缩量决定率', format: 'percent' }, { key: 'approvalReductionRatio', label: '批准缩减率', format: 'percent' },
  { key: 'requestedQuantity', label: '请求数量', format: 'number' }, { key: 'approvedQuantity', label: '批准数量', format: 'number' },
  { key: 'requestedRiskAmount', label: '请求风险', format: 'currency' }, { key: 'approvedRiskAmount', label: '批准风险', format: 'currency' },
  { key: 'reservedRiskAmount', label: '预占风险', format: 'currency' }, { key: 'peakReservedRiskAmount', label: '峰值预占', format: 'currency' },
  { key: 'peakUnprotectedRiskAmount', label: '峰值未保护', format: 'currency' }, { key: 'currentOpenRiskAmount', label: '当前开放风险', format: 'currency' },
  { key: 'currentRemainingRiskAmount', label: '当前剩余风险', format: 'currency' }, { key: 'activeReservations', label: '活跃预占', format: 'integer' },
  { key: 'unknownReservations', label: '未知预占', format: 'integer' }, { key: 'protectedDecisions', label: '受保护决定', format: 'integer' },
  { key: 'unprotectedDecisions', label: '未保护决定', format: 'integer' }, { key: 'invalidProtectionFallbacks', label: '无效保护回退', format: 'integer' },
  { key: 'protectionCoverageClips', label: '保护覆盖缩量', format: 'integer' },
]

export function RiskReportDetailPage() {
  const [params] = useSearchParams()
  const path = params.get('path') || ''
  const report = useRiskReportQuery(path, Boolean(path))
  const data = report.data

  if (!path) return <Alert variant="destructive"><FileJson className="size-4" /><AlertTitle>缺少风险报告路径</AlertTitle><AlertDescription>请从风险工作区重新打开报告。</AlertDescription></Alert>
  if (report.isLoading) return <WorkspacePage><PageHeader title="风险证据报告" /><Skeleton className="h-24" /><Skeleton className="h-80" /></WorkspacePage>
  if (report.error || !data) return <Alert variant="destructive"><FileJson className="size-4" /><AlertTitle>风险报告加载失败</AlertTitle><AlertDescription>{report.error?.message || '报告不可用。'}</AlertDescription></Alert>

  const currency = policyPayload(data).risk_currency || '风险币种'
  const summary = data.summary
  return (
    <WorkspacePage>
      <PageHeader title="风险证据报告" meta={`${data.reportId} · ${formatDateTime(data.generatedAtMs)}`} actions={<Button variant="outline" asChild><Link to="/risk"><ArrowLeft className="size-4" />风险工作区</Link></Button>} />
      <Alert className={data.activationStatus === 'active' ? 'border-success/45 bg-success/5' : 'border-warning/45 bg-warning/5'}><ShieldCheck className={data.activationStatus === 'active' ? 'size-4 text-success' : 'size-4 text-warning'} /><AlertTitle>{data.activationStatus === 'active' ? '统一风险 Gate 已激活' : '独立验证证据'}</AlertTitle><AlertDescription>运行 {data.runId} · schema {data.schemaVersion} · {String(currency)}</AlertDescription></Alert>

      <section className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5" aria-label="风险报告关键指标">
        <StatTile label="决定总数" value={formatNumber(summary.totalDecisions, 0)} />
        <StatTile label="通过" value={formatNumber(summary.passCount, 0)} tone="success" valueClassName="text-success" />
        <StatTile label="缩量" value={formatNumber(summary.clipCount, 0)} tone="warning" valueClassName="text-warning" />
        <StatTile label="拒绝" value={formatNumber(summary.rejectCount, 0)} tone="destructive" valueClassName="text-destructive" />
        <StatTile label="批准缩减率" value={formatPercent(summary.approvalReductionRatio)} />
      </section>

      <Tabs defaultValue="overview" className="space-y-[var(--section-gap)]">
        <TabsList variant="line" className="max-w-full justify-start overflow-x-auto"><TabsTrigger value="overview">摘要与图表</TabsTrigger><TabsTrigger value="decisions">决定与规则</TabsTrigger><TabsTrigger value="budgets">预算与快照</TabsTrigger><TabsTrigger value="ledger">预占与账本</TabsTrigger><TabsTrigger value="raw">完整原始报告</TabsTrigger></TabsList>
        <TabsContent value="overview"><RiskOverview report={data} /></TabsContent>
        <TabsContent value="decisions"><RiskDecisions report={data} /></TabsContent>
        <TabsContent value="budgets"><RiskBudgets report={data} /></TabsContent>
        <TabsContent value="ledger"><RiskLedger report={data} /></TabsContent>
        <TabsContent value="raw"><EvidenceInspector data={data} label="完整风险报告" defaultExpandedDepth={1} /></TabsContent>
      </Tabs>
    </WorkspacePage>
  )
}

function RiskOverview({ report }: { report: RawRiskReport }) {
  const summary = report.summary
  return <div className="space-y-[var(--section-gap)]"><MetricGrid title="完整风险摘要" data={summary} definitions={summaryDefinitions} exclude={['reasonFrequencies', 'strategyContributions', 'symbolContributions', 'stateDurations']} /><RiskEvidenceCharts summary={summary} budgets={report.budgetSnapshots} /><div className="grid gap-[var(--section-gap)] xl:grid-cols-2"><EvidenceTable title="策略贡献" records={records(summary.strategyContributions)} preferredColumns={['key', 'decisions', 'requestedRiskAmount', 'approvedRiskAmount', 'reservedRiskAmount']} /><EvidenceTable title="品种贡献" records={records(summary.symbolContributions)} preferredColumns={['key', 'decisions', 'requestedRiskAmount', 'approvedRiskAmount', 'reservedRiskAmount']} /></div><div className="grid gap-[var(--section-gap)] xl:grid-cols-2"><EvidenceTable title="触发原因频次" records={records(summary.reasonFrequencies)} preferredColumns={['reasonCode', 'count']} /><EvidenceTable title="状态持续时间" records={records(summary.stateDurations)} preferredColumns={['dynamicLevel', 'disasterState', 'durationMs']} /></div>{report.backendApproximations.length ? <div className="flex flex-wrap gap-2">{report.backendApproximations.map((item) => <Badge key={item} variant="outline" className="font-mono text-[0.65rem]">{item}</Badge>)}</div> : null}</div>
}

function RiskDecisions({ report }: { report: RawRiskReport }) {
  return <div className="space-y-[var(--section-gap)]"><EvidenceTable title="风险决定与规则" records={report.decisions.map(projectDecision)} preferredColumns={['sequence', 'decidedAtMs', 'decisionId', 'strategyId', 'symbol', 'outcome', 'decisiveRuleId']} /><EvidenceTable title="状态迁移事件" records={report.stateEvents} preferredColumns={['sequence', 'occurredAtMs', 'previousDynamicLevel', 'dynamicLevel', 'disasterState', 'dynamicMultiplier']} /></div>
}

function RiskBudgets({ report }: { report: RawRiskReport }) {
  return <div className="space-y-[var(--section-gap)]"><EvidenceTable title="风险预算快照" records={report.budgetSnapshots} preferredColumns={['scope', 'accountId', 'strategyId', 'symbol', 'usedRiskAmount', 'reservedRiskAmount', 'remainingRiskAmount']} /><EvidenceTable title="风险运行快照" records={report.riskSnapshots.map(projectContract)} preferredColumns={['snapshot_id', 'backend', 'generated_at_ms', 'recovery_epoch', 'reconciliation_id']} /><EvidenceInspector data={report.policySnapshot} label="风险策略快照" defaultExpandedDepth={3} /></div>
}

function RiskLedger({ report }: { report: RawRiskReport }) {
  return <div className="space-y-[var(--section-gap)]"><EvidenceTable title="风险预占" records={report.reservations.map(projectContract)} preferredColumns={['reservation_id', 'decision_id', 'engine_order_id', 'status', 'held_risk_amount', 'remaining_quantity', 'updated_at_ms']} /><EvidenceTable title="风险账本事件" records={report.ledgerEvents.map(projectLedger)} preferredColumns={['ledgerSequence', 'occurredAtMs', 'eventType', 'eventId', 'recordType', 'decisionId']} /></div>
}

function projectDecision(item: RiskRecord): EvidenceRecord {
  const decision = object(object(item.decision).payload)
  const intent = object(item.intent)
  return { sequence: item.sequence, decidedAtMs: decision.decided_at_ms, decisionId: decision.decision_id, strategyId: decision.strategy_id, symbol: decision.symbol, outcome: decision.outcome, decisiveRuleId: decision.decisive_rule_id, auditReason: intent.auditReason, requestedQuantity: decision.requested_quantity, approvedQuantity: decision.approved_quantity, ruleResults: decision.rule_results, raw: item }
}

function projectContract(item: RiskRecord): EvidenceRecord {
  return { ...object(item.payload), contractType: item.contract_type, schema: item.schema, schemaVersion: item.schema_version, raw: item }
}

function projectLedger(item: RiskRecord): EvidenceRecord {
  const decision = object(object(item.decision).payload)
  return { ledgerSequence: item.ledgerSequence, occurredAtMs: item.occurredAtMs, eventType: item.eventType, eventId: item.eventId, recordType: item.recordType, decisionId: decision.decision_id, raw: item }
}

function policyPayload(report: RawRiskReport) { return object(report.policySnapshot.payload) }
function object(value: unknown): RiskRecord { return value && typeof value === 'object' && !Array.isArray(value) ? value as RiskRecord : {} }
function records(value: unknown): RiskRecord[] { return Array.isArray(value) ? value.filter((item): item is RiskRecord => Boolean(item && typeof item === 'object' && !Array.isArray(item))) : [] }
