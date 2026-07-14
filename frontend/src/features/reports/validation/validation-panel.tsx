import { RefreshCw, ShieldCheck } from 'lucide-react'
import { EvidenceInspector } from '@/components/evidence/evidence-inspector'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { validationSchema } from '@/schemas'
import { CostSensitivityCurves } from './cost-curves'
import { MonteCarloDistribution } from './montecarlo-distribution'
import { ParameterHeatmap } from './param-heatmap'
import { ValidationScorecard } from './scorecard'
import { WalkForwardFolds } from './walkforward-folds'

interface ValidationPanelProps {
  disabledReason?: string
  isRunning?: boolean
  onRun?: () => void
  validation: unknown
}

export function ValidationPanel({ disabledReason, isRunning = false, onRun, validation }: ValidationPanelProps) {
  if (validation === null || validation === undefined) {
    return (
      <Card className="shadow-none">
        <CardHeader><CardTitle className="flex items-center gap-2 text-base"><ShieldCheck className="size-4 text-violet" />稳健性验证</CardTitle><CardDescription>Walk-forward、参数敏感性、Monte Carlo、成本压力与过拟合证据。</CardDescription></CardHeader>
        <CardContent><Alert><ShieldCheck className="size-4" /><AlertTitle>尚未运行验证套件</AlertTitle><AlertDescription>{disabledReason || '使用当前报告的不可变实验快照创建验证任务；进度仍进入统一任务中心。'}</AlertDescription>{onRun ? <Button size="sm" className="mt-3 w-fit" onClick={onRun} disabled={isRunning || Boolean(disabledReason)}>{isRunning ? '创建中…' : '运行稳健性验证'}</Button> : null}</Alert></CardContent>
      </Card>
    )
  }

  const parsed = validationSchema.safeParse(validation)
  if (!parsed.success) {
    return <Alert variant="destructive"><ShieldCheck className="size-4" /><AlertTitle>验证证据无法解析</AlertTitle><AlertDescription>报告主体仍可使用；请导出 JSON 检查 validation 契约，或重新运行验证。</AlertDescription>{onRun ? <Button variant="outline" size="sm" className="mt-3 w-fit" onClick={onRun} disabled={isRunning || Boolean(disabledReason)}><RefreshCw className="size-3.5" />重新运行</Button> : null}</Alert>
  }

  const evidence = parsed.data
  const hasSections = Boolean(evidence.walkForward?.folds.length || evidence.paramSensitivity?.grid.length || evidence.monteCarlo && Object.keys(evidence.monteCarlo.methods).length || evidence.costSensitivity?.curves.length || evidence.overfitting)
  return (
    <div className="space-y-[var(--section-gap)]">
      <Card className="shadow-none">
        <CardHeader>
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div><CardTitle className="flex items-center gap-2 text-base"><ShieldCheck className="size-4 text-violet" />稳健性验证证据</CardTitle><CardDescription className="mt-1">所有数值直接来自报告 validation 块，前端不重新计算研究结论。</CardDescription></div>
            <div className="flex flex-wrap items-center gap-2">{evidence.method ? <Badge variant="outline" className="font-mono text-[0.62rem]">{evidence.method}</Badge> : null}{evidence.trials == null ? null : <Badge variant="secondary">{evidence.trials} trials</Badge>}{onRun ? <Button variant="outline" size="sm" onClick={onRun} disabled={isRunning || Boolean(disabledReason)}><RefreshCw className={isRunning ? 'size-3.5 animate-spin' : 'size-3.5'} />重新运行</Button> : null}</div>
          </div>
        </CardHeader>
      </Card>

      <ValidationScorecard validation={evidence} />
      {evidence.walkForward ? <WalkForwardFolds walkForward={evidence.walkForward} /> : null}
      {evidence.paramSensitivity ? <ParameterHeatmap sensitivity={evidence.paramSensitivity} /> : null}
      {evidence.monteCarlo ? <MonteCarloDistribution monteCarlo={evidence.monteCarlo} /> : null}
      {evidence.costSensitivity ? <CostSensitivityCurves curves={evidence.costSensitivity.curves} /> : null}
      {!hasSections ? <Alert><ShieldCheck className="size-4" /><AlertTitle>验证结果为部分态</AlertTitle><AlertDescription>当前报告没有可识别的证据区块；未知增量字段已安全保留，不影响报告其他内容。</AlertDescription></Alert> : null}
      <EvidenceInspector data={validation} label="完整验证证据" defaultExpandedDepth={2} />
    </div>
  )
}
