import { Activity, CheckCircle2, Database, FileUp, HardDriveDownload, RefreshCw, Save, SearchCheck, ServerCog, XCircle } from 'lucide-react'
import { useMemo, useState } from 'react'
import { toast } from 'sonner'
import { PageHeader } from '@/components/layout/page-header'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useDatasetsQuery, useL1CollectorQuery, usePrepareDataMutation, useUpdateL1WatchlistMutation, useUploadCsvMutation, useValidateL1DatasetMutation } from '@/lib/api'
import { formatBytes, formatDateTime, formatNumber, statusLabel } from '@/lib/format'
import type { DatasetItem, KlineInterval } from '@/types'

function datasetStatus(item: DatasetItem) {
  const status = String(item.status || (item.error ? 'Error' : 'Ready'))
  return <Badge variant={status.toLowerCase() === 'ready' ? 'default' : status.toLowerCase() === 'error' ? 'destructive' : 'secondary'}>{status}</Badge>
}

export function DataPage() {
  const datasets = useDatasetsQuery()
  const collector = useL1CollectorQuery()
  const upload = useUploadCsvMutation()
  const prepare = usePrepareDataMutation()
  const validateL1 = useValidateL1DatasetMutation()
  const updateWatchlist = useUpdateL1WatchlistMutation()
  const [search, setSearch] = useState('')
  const [csvFile, setCsvFile] = useState<File | null>(null)
  const [csvSymbol, setCsvSymbol] = useState('BTCUSDT')
  const [csvInterval, setCsvInterval] = useState<KlineInterval>('1h')
  const [prepareSymbol, setPrepareSymbol] = useState('BTCUSDT')
  const [prepareInterval, setPrepareInterval] = useState<KlineInterval>('1h')
  const [prepareStart, setPrepareStart] = useState('')
  const [prepareEnd, setPrepareEnd] = useState('')
  const [watchlist, setWatchlist] = useState('')
  const filtered = useMemo(() => (datasets.data?.datasets ?? []).filter((item) => `${item.name} ${item.symbol} ${item.interval} ${item.kind}`.toLowerCase().includes(search.trim().toLowerCase())), [datasets.data, search])
  const collectorWatchlist = watchlist || collector.data?.watchlist?.join(', ') || ''

  async function uploadCsv() {
    if (!csvFile) return toast.error('请先选择 CSV 文件。')
    try {
      const content = await csvFile.text()
      await upload.mutateAsync({ fileName: csvFile.name, content, symbol: csvSymbol.trim().toUpperCase(), interval: csvInterval, exchange: 'Custom', marketType: 'Research' })
      toast.success('CSV 数据集已导入。')
      setCsvFile(null)
    } catch (error) { toast.error(error instanceof Error ? error.message : 'CSV 导入失败。') }
  }

  async function prepareData() {
    if (!prepareStart || !prepareEnd) return toast.error('请选择完整的数据区间。')
    try { await prepare.mutateAsync({ symbol: prepareSymbol.trim().toUpperCase(), interval: prepareInterval, startDate: prepareStart, endDate: prepareEnd }); toast.success('数据准备任务已完成。') } catch (error) { toast.error(error instanceof Error ? error.message : '数据准备失败。') }
  }

  async function saveWatchlist() {
    const symbols = collectorWatchlist.split(/[,，\s]+/).map((item) => item.trim().toUpperCase()).filter(Boolean)
    try { await updateWatchlist.mutateAsync({ symbols: [...new Set(symbols)] }); toast.success('采集列表已更新。'); setWatchlist(symbols.join(', ')) } catch (error) { toast.error(error instanceof Error ? error.message : '更新失败。') }
  }

  return (
    <div className="space-y-8">
      <PageHeader eyebrow="Data foundation" title="数据中心" description="管理研究数据集、质量检查与 L1 采集状态。数据提供者通过后端适配器接入，浏览器不直接访问交易所。" actions={<Button variant="outline" onClick={() => datasets.refetch()} disabled={datasets.isFetching}><RefreshCw className={datasets.isFetching ? 'size-4 animate-spin' : 'size-4'} />刷新清单</Button>} />

      <section className="grid gap-4 sm:grid-cols-3">
        <Summary label="数据集" value={datasets.data?.datasets.length ?? 0} icon={Database} tone="bg-info/10 text-info" />
        <Summary label="L1 数据集" value={datasets.data?.inventory.l1Datasets.length ?? 0} icon={Activity} tone="bg-violet/10 text-violet" />
        <Summary label="采集状态" value={collector.isError ? '未连接' : statusLabel(collector.data?.status)} icon={ServerCog} tone="bg-success/10 text-success" />
      </section>

      <Tabs defaultValue="inventory" className="space-y-5">
        <TabsList><TabsTrigger value="inventory">数据清单</TabsTrigger><TabsTrigger value="import">导入与准备</TabsTrigger><TabsTrigger value="collector">L1 采集</TabsTrigger></TabsList>

        <TabsContent value="inventory" className="space-y-4">
          <div className="relative max-w-md"><SearchCheck className="absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" /><Input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="搜索标的、周期或数据类型" className="pl-9" /></div>
          {datasets.error ? <Alert variant="destructive"><XCircle className="size-4" /><AlertTitle>无法读取数据清单</AlertTitle><AlertDescription>{datasets.error.message}</AlertDescription></Alert> : null}
          <div className="grid gap-4 lg:grid-cols-2 2xl:grid-cols-3">
            {datasets.isLoading ? Array.from({ length: 6 }, (_, index) => <Skeleton key={index} className="h-44 rounded-xl" />) : filtered.map((item) => <Card key={item.path} className="shadow-none"><CardHeader className="pb-3"><div className="flex items-start justify-between gap-3"><div className="min-w-0"><CardTitle className="truncate text-base">{item.name}</CardTitle><CardDescription className="mt-1 truncate font-mono text-[0.68rem]">{item.path}</CardDescription></div>{datasetStatus(item)}</div></CardHeader><CardContent className="grid grid-cols-2 gap-3 text-xs"><DataFact label="标的" value={item.symbol || '—'} /><DataFact label="周期" value={item.interval || item.kind || '—'} /><DataFact label="数据量" value={formatNumber(item.rows ?? item.bars, 0)} /><DataFact label="文件大小" value={formatBytes(item.bytes)} /><DataFact label="质量分" value={item.qualityScore == null ? '—' : formatNumber(item.qualityScore, 1)} /><DataFact label="更新时间" value={formatDateTime(item.modified)} /></CardContent></Card>)}
          </div>
          {!datasets.isLoading && !filtered.length ? <div className="rounded-xl border border-dashed py-16 text-center text-sm text-muted-foreground">没有符合条件的数据集。</div> : null}
        </TabsContent>

        <TabsContent value="import" className="grid gap-5 xl:grid-cols-2">
          <Card className="shadow-none"><CardHeader><CardTitle className="flex items-center gap-2 text-base"><FileUp className="size-4 text-info" />导入 CSV</CardTitle><CardDescription>上传本地 K 线数据，文件内容仅发送到配置的量化服务。</CardDescription></CardHeader><CardContent className="space-y-5"><div className="grid gap-2"><Label htmlFor="csv-file">CSV 文件</Label><Input id="csv-file" type="file" accept=".csv,text/csv" onChange={(event) => setCsvFile(event.target.files?.[0] ?? null)} /></div><div className="grid gap-4 sm:grid-cols-2"><div className="grid gap-2"><Label htmlFor="csv-symbol">标的</Label><Input id="csv-symbol" value={csvSymbol} onChange={(event) => setCsvSymbol(event.target.value)} className="font-mono uppercase" /></div><IntervalSelect value={csvInterval} onChange={setCsvInterval} /></div><Button onClick={uploadCsv} disabled={upload.isPending || !csvFile}>{upload.isPending ? '导入中…' : '导入数据集'}<FileUp className="size-4" /></Button></CardContent></Card>
          <Card className="shadow-none"><CardHeader><CardTitle className="flex items-center gap-2 text-base"><HardDriveDownload className="size-4 text-success" />适配器数据准备</CardTitle><CardDescription>请求后端数据适配器准备指定区间，不由浏览器直接访问外部服务。</CardDescription></CardHeader><CardContent className="space-y-5"><div className="grid gap-4 sm:grid-cols-2"><div className="grid gap-2"><Label htmlFor="prepare-symbol">标的</Label><Input id="prepare-symbol" value={prepareSymbol} onChange={(event) => setPrepareSymbol(event.target.value)} className="font-mono uppercase" /></div><IntervalSelect value={prepareInterval} onChange={setPrepareInterval} /></div><div className="grid gap-4 sm:grid-cols-2"><div className="grid gap-2"><Label htmlFor="prepare-start">开始日期</Label><Input id="prepare-start" type="date" value={prepareStart} onChange={(event) => setPrepareStart(event.target.value)} /></div><div className="grid gap-2"><Label htmlFor="prepare-end">结束日期</Label><Input id="prepare-end" type="date" value={prepareEnd} onChange={(event) => setPrepareEnd(event.target.value)} /></div></div><Button onClick={prepareData} disabled={prepare.isPending}>{prepare.isPending ? '准备中…' : '准备数据'}<HardDriveDownload className="size-4" /></Button></CardContent></Card>
        </TabsContent>

        <TabsContent value="collector" className="grid gap-5 xl:grid-cols-[minmax(0,1fr)_22rem]">
          <Card className="shadow-none"><CardHeader><CardTitle className="flex items-center gap-2 text-base"><Activity className="size-4 text-violet" />Collector Watchlist</CardTitle><CardDescription>控制后台采集器的数据订阅集合，不创建任何交易订阅或订单。</CardDescription></CardHeader><CardContent className="space-y-5">{collector.isError ? <Alert variant="destructive"><XCircle className="size-4" /><AlertTitle>Collector 未连接</AlertTitle><AlertDescription>{collector.error.message}</AlertDescription></Alert> : null}<div className="grid gap-2"><Label htmlFor="watchlist">标的列表</Label><Input id="watchlist" value={collectorWatchlist} onChange={(event) => setWatchlist(event.target.value)} placeholder="BTCUSDT, ETHUSDT" className="font-mono uppercase" /></div><div className="flex flex-wrap gap-2"><Button onClick={saveWatchlist} disabled={updateWatchlist.isPending}><Save className="size-4" />保存列表</Button><Button variant="outline" onClick={() => validateL1.mutate({ symbol: collectorWatchlist.split(/[,，\s]+/)[0] || 'BTCUSDT' }, { onSuccess: () => toast.success('L1 数据验证完成。'), onError: (error) => toast.error(error.message) })} disabled={validateL1.isPending}><SearchCheck className="size-4" />验证主标的</Button></div>{validateL1.data ? <Alert><CheckCircle2 className="size-4" /><AlertTitle>验证结果：{validateL1.data.status}</AlertTitle><AlertDescription>{formatNumber(validateL1.data.files, 0)} 个文件 · {formatNumber(validateL1.data.rows, 0)} 行 · {validateL1.data.errors.length} 个错误</AlertDescription></Alert> : null}</CardContent></Card>
          <Card className="shadow-none"><CardHeader><CardTitle className="text-base">采集器状态</CardTitle></CardHeader><CardContent className="space-y-4"><DataRow label="状态" value={statusLabel(collector.data?.status)} /><DataRow label="接收序列" value={formatNumber(collector.data?.receiveSequence, 0)} /><DataRow label="写入队列" value={formatNumber(collector.data?.writerQueueDepth, 0)} /><DataRow label="重连次数" value={formatNumber(collector.data?.reconnects, 0)} /><DataRow label="最近错误" value={collector.data?.lastError || collector.data?.writerError || '无'} /></CardContent></Card>
        </TabsContent>
      </Tabs>
    </div>
  )
}

function Summary({ label, value, icon: Icon, tone }: { label: string; value: string | number; icon: typeof Database; tone: string }) { return <Card className="shadow-none"><CardContent className="flex items-center justify-between p-5"><div><p className="text-xs text-muted-foreground">{label}</p><p className="numeric mt-2 text-2xl font-medium tracking-[-0.03em]">{value}</p></div><span className={`grid size-9 place-items-center rounded-xl ${tone}`}><Icon className="size-4" /></span></CardContent></Card> }
function DataFact({ label, value }: { label: string; value: string }) { return <div className="rounded-lg bg-muted/40 p-3"><p className="text-muted-foreground">{label}</p><p className="numeric mt-1 truncate font-medium">{value}</p></div> }
function DataRow({ label, value }: { label: string; value: string }) { return <div className="flex items-start justify-between gap-4 border-b pb-3 last:border-0 last:pb-0"><span className="text-xs text-muted-foreground">{label}</span><span className="max-w-40 break-words text-right text-xs font-medium">{value}</span></div> }
function IntervalSelect({ value, onChange }: { value: KlineInterval; onChange: (value: KlineInterval) => void }) { return <div className="grid gap-2"><Label>周期</Label><Select value={value} onValueChange={(next) => onChange(next as KlineInterval)}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent>{['1m','5m','15m','1h','4h','1d'].map((item) => <SelectItem key={item} value={item}>{item}</SelectItem>)}</SelectContent></Select></div> }
