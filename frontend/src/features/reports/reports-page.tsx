import { ArrowRight, Download, FileChartColumn, RefreshCw, Search, Trash2, TrendingDown, TrendingUp } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { toast } from 'sonner'
import { PageHeader } from '@/components/layout/page-header'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { saveDownload, useAnalysisRunsQuery, useDeleteAnalysisRunMutation, useExportAnalysisMutation } from '@/lib/api'
import { formatBytes, formatDateTime, formatNumber, formatPercent } from '@/lib/format'

export function ReportsPage() {
  const runs = useAnalysisRunsQuery()
  const deleteRun = useDeleteAnalysisRunMutation()
  const exportRun = useExportAnalysisMutation()
  const [search, setSearch] = useState('')
  const filtered = useMemo(() => (runs.data?.runs ?? []).filter((run) => `${run.name} ${run.strategyName} ${run.symbol} ${run.interval}`.toLowerCase().includes(search.trim().toLowerCase())), [runs.data, search])

  async function remove(path: string) {
    try { await deleteRun.mutateAsync(path); toast.success('报告已删除。') } catch (error) { toast.error(error instanceof Error ? error.message : '删除失败。') }
  }
  async function exportJson(path: string, name: string) {
    try { const result = await exportRun.mutateAsync({ path, format: 'json' }); saveDownload(result, `${name}.json`) } catch (error) { toast.error(error instanceof Error ? error.message : '导出失败。') }
  }

  const positive = runs.data?.runs.filter((item) => item.totalReturn > 0).length ?? 0
  const averageReturn = runs.data?.runs.length ? runs.data.runs.reduce((sum, item) => sum + item.totalReturn, 0) / runs.data.runs.length : 0

  return (
    <div className="space-y-8">
      <PageHeader eyebrow="Evidence & audit" title="报告中心" description="比较策略绩效、成本、风险和稳健性证据。报告是自动任务的只读审计结果，不提供任何人工交易操作。" actions={<Button variant="outline" onClick={() => runs.refetch()} disabled={runs.isFetching}><RefreshCw className={runs.isFetching ? 'size-4 animate-spin' : 'size-4'} />刷新报告</Button>} />
      <section className="grid gap-4 sm:grid-cols-3"><Metric label="报告数量" value={String(runs.data?.runs.length ?? 0)} hint="可复现历史实验" /><Metric label="正收益报告" value={String(positive)} hint="仅描述回测样本" /><Metric label="平均收益" value={formatPercent(averageReturn)} hint="跨当前报告集合" /></section>
      <div className="relative max-w-md"><Search className="absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" /><Input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="搜索策略、标的或周期" className="pl-9" /></div>
      {runs.error ? <Alert variant="destructive"><FileChartColumn className="size-4" /><AlertTitle>报告清单加载失败</AlertTitle><AlertDescription>{runs.error.message}</AlertDescription></Alert> : null}
      <Card className="overflow-hidden shadow-none"><CardContent className="p-0">
        {runs.isLoading ? <div className="space-y-3 p-5">{Array.from({ length: 6 }, (_, index) => <Skeleton key={index} className="h-12 w-full" />)}</div> : <Table><TableHeader><TableRow><TableHead>策略 / 标的</TableHead><TableHead>区间</TableHead><TableHead className="text-right">收益</TableHead><TableHead className="text-right">最大回撤</TableHead><TableHead className="text-right">交易</TableHead><TableHead className="text-right">成本</TableHead><TableHead className="w-32" /></TableRow></TableHeader><TableBody>{filtered.map((run) => <TableRow key={run.path}><TableCell><div className="flex items-center gap-3"><span className={`grid size-8 place-items-center rounded-lg ${run.totalReturn >= 0 ? 'bg-success/10 text-success' : 'bg-destructive/10 text-destructive'}`}>{run.totalReturn >= 0 ? <TrendingUp className="size-4" /> : <TrendingDown className="size-4" />}</span><div><Link to={`/reports/detail?path=${encodeURIComponent(run.path)}`} className="font-medium hover:text-primary">{run.strategyName || run.name}</Link><p className="mt-1 font-mono text-xs text-muted-foreground">{run.symbol} · {run.interval}</p></div></div></TableCell><TableCell className="text-xs text-muted-foreground">{formatDateTime(run.modified)}</TableCell><TableCell className={`numeric text-right font-medium ${run.totalReturn >= 0 ? 'text-success' : 'text-destructive'}`}>{formatPercent(run.totalReturn)}</TableCell><TableCell className="numeric text-right">{formatPercent(run.maxDrawdown)}</TableCell><TableCell className="numeric text-right">{formatNumber(run.tradeCount, 0)}</TableCell><TableCell className="numeric text-right text-muted-foreground">{formatNumber(run.totalTradingCost, 2)}</TableCell><TableCell><div className="flex justify-end"><Button variant="ghost" size="icon" onClick={() => exportJson(run.path, run.name)} aria-label="导出 JSON"><Download className="size-4" /></Button><Button variant="ghost" size="icon" onClick={() => remove(run.path)} aria-label="删除报告"><Trash2 className="size-4" /></Button><Button variant="ghost" size="icon" asChild><Link to={`/reports/detail?path=${encodeURIComponent(run.path)}`} aria-label="打开报告"><ArrowRight className="size-4" /></Link></Button></div></TableCell></TableRow>)}</TableBody></Table>}
        {!runs.isLoading && !filtered.length ? <div className="py-20 text-center"><FileChartColumn className="mx-auto size-6 text-muted-foreground" /><p className="mt-4 text-sm font-medium">没有符合条件的报告</p><p className="mt-1 text-xs text-muted-foreground">运行一次回测实验，或调整当前搜索条件。</p></div> : null}
      </CardContent></Card>
      <p className="text-xs text-muted-foreground">清单总文件体积：{formatBytes(runs.data?.runs.reduce((sum, item) => sum + item.bytes, 0))}</p>
    </div>
  )
}

function Metric({ label, value, hint }: { label: string; value: string; hint: string }) { return <Card className="shadow-none"><CardContent className="p-5"><p className="text-xs text-muted-foreground">{label}</p><p className="numeric mt-2 text-2xl font-medium tracking-[-0.03em]">{value}</p><p className="mt-2 text-xs text-muted-foreground">{hint}</p></CardContent></Card> }
