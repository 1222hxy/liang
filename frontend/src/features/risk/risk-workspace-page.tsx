import {
  Activity,
  AlertTriangle,
  Ban,
  CircleGauge,
  FileSearch,
  History,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Split,
  WalletCards,
} from 'lucide-react'
import { Link } from 'react-router-dom'
import { PageHeader } from '@/components/layout/page-header'
import { SectionToolbar } from '@/components/layout/section-toolbar'
import { StatTile } from '@/components/layout/stat-tile'
import { WorkspacePage } from '@/components/layout/workspace-page'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useRiskReportsQuery, useRiskWorkspaceQuery } from '@/lib/api'
import { formatDateTime, formatNumber, formatPercent } from '@/lib/format'
import type { RiskDecisionView, RiskWorkspaceReport } from '@/schemas/risk'

export function RiskWorkspacePage() {
  const workspace = useRiskWorkspaceQuery()
  const reports = useRiskReportsQuery()
  const latestReport = reports.data?.reports[0]

  if (workspace.isLoading) return <RiskWorkspaceLoading />

  return (
    <WorkspacePage>
      <PageHeader
        title="风险工作区"
        meta={workspace.data?.report ? `报告 ${workspace.data.report.reportId} · ${formatDateTime(workspace.data.report.generatedAtMs)}` : undefined}
        actions={<>{latestReport ? <Button variant="outline" asChild><Link to={`/risk/reports/detail?path=${encodeURIComponent(latestReport.path)}`}><FileSearch className="size-4" />完整风险报告</Link></Button> : null}<Button variant="outline" size="icon" onClick={() => { void workspace.refetch(); void reports.refetch() }} disabled={workspace.isFetching || reports.isFetching} aria-label="刷新风险证据" title="刷新风险证据"><RefreshCw className={workspace.isFetching || reports.isFetching ? 'size-4 animate-spin' : 'size-4'} /></Button></>}
      />

      {workspace.error ? (
        <Alert variant="destructive"><ShieldAlert className="size-4" /><AlertTitle>风险证据不可用</AlertTitle><AlertDescription>{workspace.error.message}</AlertDescription></Alert>
      ) : null}

      {!workspace.data?.available || !workspace.data.report ? (
        <RiskWorkspaceEmpty />
      ) : (
        <RiskWorkspaceContent report={workspace.data.report} activationStatus={workspace.data.activationStatus} />
      )}
      {reports.data?.reports.length ? <RiskReportArchive reports={reports.data.reports} /> : null}
    </WorkspacePage>
  )
}

function RiskReportArchive({ reports }: { reports: Array<{ activationStatus: 'active' | 'staged'; clipCount: number; generatedAtMs: number; path: string; rejectCount: number; reportId: string; runId: string; totalDecisions: number }> }) {
  return (
    <section className="min-w-0 space-y-3">
      <SectionToolbar title="风险证据档案" description={`${reports.length} 份不可变报告`} actions={<History className="size-4 text-muted-foreground" />} />
      <div className="overflow-hidden rounded-lg border bg-card">
        <Table aria-label="风险证据档案">
          <TableHeader><TableRow className="hover:bg-transparent"><TableHead>报告 / 运行</TableHead><TableHead>生成时间</TableHead><TableHead>阶段</TableHead><TableHead className="text-right">决定</TableHead><TableHead className="text-right">缩量 / 拒绝</TableHead><TableHead className="w-12" /></TableRow></TableHeader>
          <TableBody>{reports.map((report) => <TableRow key={report.path}><TableCell><p className="font-mono text-xs font-medium">{report.reportId}</p><p className="mt-0.5 font-mono text-[0.65rem] text-muted-foreground">{report.runId}</p></TableCell><TableCell className="numeric text-xs">{formatDateTime(report.generatedAtMs)}</TableCell><TableCell><Badge variant={report.activationStatus === 'active' ? 'default' : 'outline'}>{report.activationStatus === 'active' ? '已激活' : '验证中'}</Badge></TableCell><TableCell className="numeric text-right">{report.totalDecisions}</TableCell><TableCell className="numeric text-right">{report.clipCount} / {report.rejectCount}</TableCell><TableCell><Button variant="ghost" size="icon-sm" asChild><Link to={`/risk/reports/detail?path=${encodeURIComponent(report.path)}`} aria-label={`打开风险报告 ${report.reportId}`}><FileSearch className="size-3.5" /></Link></Button></TableCell></TableRow>)}</TableBody>
        </Table>
      </div>
    </section>
  )
}

function RiskWorkspaceContent({ report, activationStatus }: { report: RiskWorkspaceReport; activationStatus: 'staged' | 'active' }) {
  const summary = report.summary
  const currency = report.policy.riskCurrency
  const state = report.state

  return (
    <>
      <Alert className={activationStatus === 'staged' ? 'border-warning/45 bg-warning/5' : 'border-success/45 bg-success/5'}>
        {activationStatus === 'staged' ? <AlertTriangle className="size-4 text-warning" /> : <ShieldCheck className="size-4 text-success" />}
        <AlertTitle>{activationStatus === 'staged' ? '独立验证阶段' : '统一风险 Gate 已接管'}</AlertTitle>
        <AlertDescription>{activationStatus === 'staged' ? '订单权威仍为当前 Runtime Gate；本页显示新版 Gate 的离线证据。' : `运行 ${report.runId} 正在使用统一风险决定。`}</AlertDescription>
      </Alert>

      <section className="grid gap-3 sm:grid-cols-2 xl:grid-cols-6" aria-label="风险摘要">
        <StatTile label="动态状态" value={dynamicLevelLabel(state?.dynamicLevel)} icon={Activity} tone={dynamicStateTone(state?.dynamicLevel)} />
        <StatTile label="灾难状态" value={disasterStateLabel(state?.disasterState)} icon={state?.disasterState === 'HALTED' ? Ban : ShieldCheck} tone={state?.disasterState === 'HALTED' ? 'destructive' : 'success'} />
        <StatTile label="决定总数" value={summary.totalDecisions} icon={CircleGauge} tone="info" />
        <StatTile label="缩量决定率" value={formatPercent(summary.decisionClipRatio)} icon={Split} tone="warning" />
        <StatTile label={`开放风险 · ${currency}`} value={formatNumber(summary.currentOpenRiskAmount)} icon={WalletCards} tone="violet" />
        <StatTile label={`剩余风险 · ${currency}`} value={formatNumber(summary.currentRemainingRiskAmount)} icon={ShieldCheck} tone="success" />
      </section>

      <section className="grid gap-[var(--section-gap)] xl:grid-cols-[minmax(0,1.35fr)_minmax(19rem,0.65fr)]">
        <BudgetPanel report={report} />
        <StatePanel report={report} />
      </section>

      <DecisionPanel decisions={report.decisions} />

      <section className="grid gap-[var(--section-gap)] xl:grid-cols-3">
        <FrequencyPanel report={report} />
        <ContributionPanel title="策略贡献" rows={summary.strategyContributions} />
        <ContributionPanel title="品种贡献" rows={summary.symbolContributions} />
      </section>
    </>
  )
}

function BudgetPanel({ report }: { report: RiskWorkspaceReport }) {
  return (
    <section className="min-w-0 space-y-3">
      <SectionToolbar title="预算与预占" description={`${report.budgets.length} 个作用域 · ${report.policy.riskCurrency}`} />
      <Card className="overflow-hidden shadow-none">
        <CardContent className="p-0">
          <div className="overflow-x-auto">
            <Table className="min-w-[42rem]" aria-label="风险预算表">
              <TableHeader><TableRow className="hover:bg-transparent"><TableHead>作用域</TableHead><TableHead>对象</TableHead><TableHead className="text-right">已用</TableHead><TableHead className="text-right">预占</TableHead><TableHead className="text-right">未保护</TableHead><TableHead className="text-right">剩余</TableHead><TableHead className="text-right">动态上限</TableHead></TableRow></TableHeader>
              <TableBody>{report.budgets.map((budget) => (
                <TableRow key={`${budget.scope}-${budget.strategyId || ''}-${budget.symbol || ''}-${budget.orderId || ''}`}>
                  <TableCell><Badge variant="outline">{scopeLabel(budget.scope)}</Badge></TableCell>
                  <TableCell className="font-mono text-xs">{budget.orderId || budget.symbol || budget.strategyId || budget.accountId}</TableCell>
                  <TableCell className="numeric text-right">{formatNumber(budget.usedRiskAmount)}</TableCell>
                  <TableCell className="numeric text-right">{formatNumber(budget.reservedRiskAmount)}</TableCell>
                  <TableCell className="numeric text-right text-warning">{formatNumber(budget.unprotectedRiskAmount)}</TableCell>
                  <TableCell className="numeric text-right">{formatNumber(budget.remainingRiskAmount)}</TableCell>
                  <TableCell className="numeric text-right text-muted-foreground">{formatNumber(budget.dynamicRiskLimitAmount)}</TableCell>
                </TableRow>
              ))}</TableBody>
            </Table>
          </div>
        </CardContent>
      </Card>
    </section>
  )
}

function StatePanel({ report }: { report: RiskWorkspaceReport }) {
  return (
    <section className="min-w-0 space-y-3">
      <SectionToolbar title="状态与策略模式" description={`${report.backend} · ${report.latestSnapshotId}`} />
      <div className="divide-y rounded-lg border bg-card">
        {report.strategies.map((strategy) => (
          <div key={strategy.strategyId} className="flex items-start justify-between gap-4 px-4 py-3">
            <div className="min-w-0"><p className="truncate text-sm font-medium">{strategy.strategyId}</p><p className="mt-1 text-xs text-muted-foreground">{clipPolicyLabel(strategy.clipPolicy)}</p></div>
            <Badge variant={strategy.riskMode === 'dynamic' ? 'default' : 'outline'}>{riskModeLabel(strategy.riskMode)}</Badge>
          </div>
        ))}
        {report.stateEvents.map((event) => (
          <div key={event.sequence} className="px-4 py-3">
            <div className="flex items-center justify-between gap-3"><span className="text-sm font-medium">{dynamicLevelLabel(event.dynamicLevel)}</span><span className="numeric text-xs text-muted-foreground">{formatDateTime(event.occurredAtMs)}</span></div>
            <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-muted-foreground"><span>倍率 {formatNumber(event.dynamicMultiplier, 3)}</span><span>·</span><span>{disasterStateLabel(event.disasterState)}</span></div>
            {event.reasonCodes.length ? <p className="mt-2 break-all font-mono text-[0.68rem] text-warning" title={event.reasonCodes.join(', ')}>{event.reasonCodes.join(', ')}</p> : null}
          </div>
        ))}
      </div>
      {report.backendApproximations.length ? <p className="break-words text-xs text-muted-foreground">近似：{report.backendApproximations.join(' · ')}</p> : null}
    </section>
  )
}

function DecisionPanel({ decisions }: { decisions: RiskDecisionView[] }) {
  return (
    <section className="min-w-0 space-y-3">
      <SectionToolbar title="决定审计" description={`${decisions.length} 条不可变决定`} />
      <Tabs defaultValue="all">
        <TabsList><TabsTrigger value="all">全部</TabsTrigger><TabsTrigger value="clip">缩量</TabsTrigger><TabsTrigger value="reject">拒绝</TabsTrigger></TabsList>
        <TabsContent value="all"><DecisionTable decisions={decisions} /></TabsContent>
        <TabsContent value="clip"><DecisionTable decisions={decisions.filter((item) => item.outcome === 'CLIP')} /></TabsContent>
        <TabsContent value="reject"><DecisionTable decisions={decisions.filter((item) => item.outcome === 'REJECT')} /></TabsContent>
      </Tabs>
    </section>
  )
}

function DecisionTable({ decisions }: { decisions: RiskDecisionView[] }) {
  return (
    <Card className="mt-3 overflow-hidden shadow-none">
      <CardContent className="p-0">
        {decisions.length ? (
          <>
            <DecisionCards decisions={decisions} />
            <div className="hidden overflow-x-auto md:block"><Table className="min-w-[68rem]" aria-label="风险决定审计表">
              <TableHeader><TableRow className="hover:bg-transparent"><TableHead>时间 / 决定</TableHead><TableHead>策略 / 品种</TableHead><TableHead>结果</TableHead><TableHead>路径</TableHead><TableHead className="text-right">请求 → 批准</TableHead><TableHead className="text-right">批准风险</TableHead><TableHead>决定原因</TableHead></TableRow></TableHeader>
              <TableBody>{decisions.map((decision) => <TableRow key={decision.decisionId}>
                <TableCell><p className="numeric text-xs">{formatDateTime(decision.decidedAtMs)}</p><p className="mt-1 max-w-44 truncate font-mono text-[0.68rem] text-muted-foreground" title={decision.decisionId}>{decision.decisionId}</p></TableCell>
                <TableCell><p className="text-xs font-medium">{decision.strategyId}</p><p className="mt-1 font-mono text-xs text-muted-foreground">{decision.symbol}</p></TableCell>
                <TableCell><OutcomeBadge outcome={decision.outcome} /></TableCell>
                <TableCell><Badge variant="outline">{exposurePathLabel(decision.exposurePath)}</Badge></TableCell>
                <TableCell className="numeric text-right font-medium">{formatNumber(decision.requestedQuantity, 6)} → {formatNumber(decision.approvedQuantity, 6)}</TableCell>
                <TableCell className="numeric text-right">{formatNumber(decision.approvedRiskAmount)}</TableCell>
                <TableCell className="max-w-72"><p className="truncate text-xs" title={decision.auditReason}>{decision.auditReason}</p><p className="mt-1 truncate font-mono text-[0.68rem] text-muted-foreground" title={decision.reasonCodes.join(', ')}>{decision.reasonCodes.map(reasonLabel).join(' · ') || '—'}</p></TableCell>
              </TableRow>)}</TableBody>
            </Table></div>
          </>
        ) : <div className="py-14 text-center text-xs text-muted-foreground">没有对应的风险决定。</div>}
      </CardContent>
    </Card>
  )
}

function DecisionCards({ decisions }: { decisions: RiskDecisionView[] }) {
  return (
    <div className="divide-y md:hidden" aria-label="风险决定审计记录">
      {decisions.map((decision) => (
        <article key={decision.decisionId} className="space-y-3 p-4">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <p className="numeric text-xs">{formatDateTime(decision.decidedAtMs)}</p>
              <p className="mt-1 truncate font-mono text-[0.68rem] text-muted-foreground" title={decision.decisionId}>{decision.decisionId}</p>
            </div>
            <OutcomeBadge outcome={decision.outcome} />
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-medium">{decision.strategyId}</span>
            <span className="font-mono text-xs text-muted-foreground">{decision.symbol}</span>
            <Badge variant="outline">{exposurePathLabel(decision.exposurePath)}</Badge>
          </div>
          <div className="grid grid-cols-2 gap-3 text-xs">
            <div><p className="text-muted-foreground">请求 → 批准</p><p className="numeric mt-1 font-medium">{formatNumber(decision.requestedQuantity, 6)} → {formatNumber(decision.approvedQuantity, 6)}</p></div>
            <div><p className="text-muted-foreground">批准风险</p><p className="numeric mt-1 font-medium">{formatNumber(decision.approvedRiskAmount)}</p></div>
          </div>
          <div className="min-w-0 text-xs">
            <p className="break-words">{decision.auditReason}</p>
            <p className="mt-1 break-words font-mono text-[0.68rem] text-muted-foreground">{decision.reasonCodes.map(reasonLabel).join(' · ') || '—'}</p>
          </div>
        </article>
      ))}
    </div>
  )
}

function FrequencyPanel({ report }: { report: RiskWorkspaceReport }) {
  const summary = report.summary
  return (
    <section className="min-w-0 space-y-3">
      <SectionToolbar title="原因与保护" description={`${summary.protectedDecisions} 受保护 · ${summary.unprotectedDecisions} 未保护`} />
      <div className="divide-y rounded-lg border bg-card">
        {summary.reasonFrequencies.length ? summary.reasonFrequencies.map((item) => <div key={item.reasonCode} className="flex items-center justify-between gap-3 px-4 py-3"><span className="min-w-0 truncate text-xs" title={item.reasonCode}>{reasonLabel(item.reasonCode)}</span><Badge variant="outline">{item.count}</Badge></div>) : <div className="px-4 py-8 text-center text-xs text-muted-foreground">没有触发原因。</div>}
        <div className="grid grid-cols-2 gap-3 px-4 py-3 text-xs"><span className="text-muted-foreground">无效保护回退</span><span className="numeric text-right font-medium">{summary.invalidProtectionFallbacks}</span><span className="text-muted-foreground">保护覆盖缩量</span><span className="numeric text-right font-medium">{summary.protectionCoverageClips}</span></div>
      </div>
    </section>
  )
}

function ContributionPanel({ title, rows }: { title: string; rows: RiskWorkspaceReport['summary']['strategyContributions'] }) {
  return (
    <section className="min-w-0 space-y-3">
      <SectionToolbar title={title} description={`${rows.length} 个对象`} />
      <div className="divide-y rounded-lg border bg-card">{rows.length ? rows.map((row) => <div key={row.key} className="px-4 py-3"><div className="flex items-center justify-between gap-3"><span className="min-w-0 truncate font-mono text-xs font-medium">{row.key}</span><span className="numeric text-xs text-muted-foreground">{row.decisions} 次</span></div><div className="mt-2 grid grid-cols-3 gap-2 text-xs"><div><p className="text-muted-foreground">请求</p><p className="numeric mt-1 font-medium">{formatNumber(row.requestedRiskAmount)}</p></div><div><p className="text-muted-foreground">批准</p><p className="numeric mt-1 font-medium">{formatNumber(row.approvedRiskAmount)}</p></div><div><p className="text-muted-foreground">预占</p><p className="numeric mt-1 font-medium">{formatNumber(row.reservedRiskAmount)}</p></div></div></div>) : <div className="px-4 py-8 text-center text-xs text-muted-foreground">暂无贡献记录。</div>}</div>
    </section>
  )
}

function OutcomeBadge({ outcome }: { outcome: RiskDecisionView['outcome'] }) {
  if (outcome === 'REJECT') return <Badge variant="destructive">拒绝</Badge>
  if (outcome === 'CLIP') return <Badge variant="outline" className="border-warning/50 text-warning">缩量</Badge>
  return <Badge variant="outline" className="border-success/50 text-success">通过</Badge>
}

function RiskWorkspaceEmpty() {
  return <section className="grid min-h-[20rem] place-items-center rounded-lg border border-dashed"><div className="max-w-sm px-6 text-center"><ShieldCheck className="mx-auto size-9 text-muted-foreground" /><h2 className="mt-4 text-base font-semibold">暂无风险证据</h2><p className="mt-2 text-sm text-muted-foreground">当前没有可读取的风险报告。</p></div></section>
}

function RiskWorkspaceLoading() {
  return <WorkspacePage><PageHeader title="风险工作区" /><section className="grid gap-3 sm:grid-cols-2 xl:grid-cols-6">{Array.from({ length: 6 }, (_, index) => <Skeleton key={index} className="h-[var(--stat-height)] rounded-lg" />)}</section><Skeleton className="h-72 rounded-lg" /></WorkspacePage>
}

function dynamicLevelLabel(value?: string) { return ({ NORMAL: '正常', CAUTION: '谨慎', DELEVERAGE: '去杠杆', LOCKED: '锁定' } as Record<string, string>)[value || ''] || value || '—' }
function disasterStateLabel(value?: string) { return value === 'HALTED' ? '灾难停机' : value === 'CLEAR' ? '清除' : '—' }
function dynamicStateTone(value?: string): 'success' | 'warning' | 'destructive' | 'neutral' { return value === 'NORMAL' ? 'success' : value === 'CAUTION' ? 'warning' : value ? 'destructive' : 'neutral' }
function riskModeLabel(value: string) { return value === 'dynamic' ? '动态模型' : '仅硬门槛' }
function clipPolicyLabel(value: string) { return value === 'auto' ? '自动安全缩量' : '全量或拒绝' }
function scopeLabel(value: string) { return ({ ACCOUNT: '账户', STRATEGY: '策略', SYMBOL: '品种', ORDER: '订单' } as Record<string, string>)[value] || value }
function exposurePathLabel(value: string) { return ({ PROTECTED: '受保护', UNPROTECTED: '未保护', REDUCING: '减仓' } as Record<string, string>)[value] || value }
function reasonLabel(value: string) { const labels: Record<string, string> = { 'risk.gate.dynamic_budget_limit': '动态预算', 'risk.gate.unprotected_budget_limit': '未保护预算', 'risk.gate.max_order_notional': '单笔名义额', 'risk.gate.max_symbol_gross': '品种毛敞口', 'risk.gate.max_account_gross': '账户毛敞口', 'risk.gate.margin_room': '保证金空间', 'risk.gate.liquidity_room': '流动性空间', 'risk.gate.protection_coverage': '保护覆盖', 'risk.gate.protection_invalid_fallback': '无效保护回退', 'risk.gate.hard_rule_blocked': '硬规则阻断', 'risk.gate.all_or_none': '全量或拒绝' }; return labels[value] || value }
