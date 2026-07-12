import { FileChartColumn, RefreshCw, TrendingUp } from 'lucide-react'
import { useCallback } from 'react'
import { toast } from 'sonner'
import { PageHeader } from '@/components/layout/page-header'
import { StatTile } from '@/components/layout/stat-tile'
import { WorkspacePage } from '@/components/layout/workspace-page'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { saveDownload, useAnalysisRunsQuery, useDeleteAnalysisRunMutation, useExportAnalysisMutation } from '@/lib/api'
import { formatPercent } from '@/lib/format'
import type { AnalysisExportFormat, AnalysisRunSummary } from '@/types'
import { ReportsTable } from './reports-table'

export function ReportsPage() {
  const runs = useAnalysisRunsQuery()
  const deleteRun = useDeleteAnalysisRunMutation()
  const exportRun = useExportAnalysisMutation()

  const remove = useCallback(async (run: AnalysisRunSummary) => {
    try {
      await deleteRun.mutateAsync(run.path)
      toast.success('报告已删除。')
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '删除失败。')
    }
  }, [deleteRun])

  const exportFile = useCallback(async (run: AnalysisRunSummary, format: AnalysisExportFormat) => {
    try {
      const result = await exportRun.mutateAsync({ path: run.path, format })
      saveDownload(result, `${run.name}.${format}`)
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '导出失败。')
    }
  }, [exportRun])

  const reportItems = runs.data?.runs ?? []
  const positive = reportItems.filter((item) => item.totalReturn > 0).length
  const averageReturn = reportItems.length ? reportItems.reduce((sum, item) => sum + item.totalReturn, 0) / reportItems.length : 0

  return (
    <WorkspacePage>
      <PageHeader title="报告中心" actions={<Button variant="outline" onClick={() => runs.refetch()} disabled={runs.isFetching}><RefreshCw className={runs.isFetching ? 'size-4 animate-spin' : 'size-4'} />刷新报告</Button>} />
      <section className="grid gap-3 sm:grid-cols-3" aria-label="报告摘要">
        <StatTile icon={FileChartColumn} label="报告数量" value={String(reportItems.length)} hint="可复现历史实验" tone="info" />
        <StatTile icon={TrendingUp} label="正收益报告" value={String(positive)} hint="仅描述回测样本" tone="success" />
        <StatTile label="平均收益" value={formatPercent(averageReturn)} hint="跨当前报告集合" valueClassName={averageReturn >= 0 ? 'text-success' : 'text-destructive'} tone={averageReturn >= 0 ? 'success' : 'destructive'} />
      </section>
      {runs.error ? <Alert variant="destructive"><FileChartColumn className="size-4" /><AlertTitle>报告清单加载失败</AlertTitle><AlertDescription>{runs.error.message}</AlertDescription></Alert> : null}
      <ReportsTable
        isDeleting={deleteRun.isPending}
        isExporting={exportRun.isPending}
        isLoading={runs.isLoading}
        onDelete={remove}
        onExport={exportFile}
        runs={reportItems}
      />
    </WorkspacePage>
  )
}
