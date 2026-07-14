import { Activity, CheckCircle2, Database, FileUp, HardDriveDownload, RefreshCw, Save, SearchCheck, ServerCog, XCircle } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { toast } from 'sonner'
import { PageHeader } from '@/components/layout/page-header'
import { StatTile } from '@/components/layout/stat-tile'
import { WorkspacePage } from '@/components/layout/workspace-page'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Progress } from '@/components/ui/progress'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useBacktestStatusQuery, useBarWarehouseSyncMutation, useDatasetsQuery, useL1CollectorQuery, usePrepareDataMutation, useUpdateL1WatchlistMutation, useUploadCsvMutation, useValidateL1DatasetMutation, watchBacktestEvents } from '@/lib/api'
import { formatNumber, statusLabel } from '@/lib/format'
import type { BacktestEvent, BacktestProgressEvent, KlineInterval } from '@/types'
import { CsvImportResult } from './csv-import-result'
import { DatasetInventoryTable, rowsFromDatasetInventory, type DatasetInventoryRow } from './dataset-inventory-table'

export function DataPage() {
  const datasets = useDatasetsQuery()
  const collector = useL1CollectorQuery()
  const upload = useUploadCsvMutation()
  const prepare = usePrepareDataMutation()
  const validateL1 = useValidateL1DatasetMutation()
  const updateWatchlist = useUpdateL1WatchlistMutation()
  const syncWarehouse = useBarWarehouseSyncMutation()
  const [syncTaskId, setSyncTaskId] = useState('')
  const [syncingPath, setSyncingPath] = useState('')
  const [syncProgress, setSyncProgress] = useState<BacktestProgressEvent | null>(null)
  const syncTask = useBacktestStatusQuery(syncTaskId, Boolean(syncTaskId))
  const [csvFile, setCsvFile] = useState<File | null>(null)
  const [csvSymbol, setCsvSymbol] = useState('BTCUSDT')
  const [csvInterval, setCsvInterval] = useState<KlineInterval>('1h')
  const [prepareSymbol, setPrepareSymbol] = useState('BTCUSDT')
  const [prepareInterval, setPrepareInterval] = useState<KlineInterval>('1h')
  const [prepareStart, setPrepareStart] = useState('')
  const [prepareEnd, setPrepareEnd] = useState('')
  const [watchlist, setWatchlist] = useState('')
  const [barSymbol, setBarSymbol] = useState('BTCUSDT')
  const [barMarket, setBarMarket] = useState<'spot' | 'futures'>('spot')
  const [barMode, setBarMode] = useState<'increment' | 'backfill'>('increment')
  const [barStart, setBarStart] = useState('')
  const [barEnd, setBarEnd] = useState('')
  const inventoryRows = useMemo(() => rowsFromDatasetInventory(datasets.data?.inventory), [datasets.data?.inventory])
  const collectorWatchlist = watchlist || collector.data?.watchlist?.join(', ') || ''

  useEffect(() => {
    if (syncTask.data?.status === 'completed') {
      toast.success(syncTask.data.message)
      void datasets.refetch()
      setSyncTaskId('')
      setSyncingPath('')
      setSyncProgress(null)
    } else if (syncTask.data?.status === 'failed' || syncTask.data?.status === 'cancelled') {
      toast.error(syncTask.data.message)
      setSyncTaskId('')
      setSyncingPath('')
      setSyncProgress(null)
    }
  }, [datasets, syncTask.data?.message, syncTask.data?.status])

  useEffect(() => {
    if (!syncTaskId) return
    const controller = new AbortController()
    let terminal = false
    void watchBacktestEvents(syncTaskId, {
      isTerminal: () => terminal,
      onEvent: (event) => {
        if (isProgressEvent(event)) setSyncProgress(event)
        if (event.type === 'completed' || event.type === 'error') {
          terminal = true
          void syncTask.refetch()
        }
      },
      onReconnect: async () => {
        const result = await syncTask.refetch()
        terminal = ['completed', 'failed', 'cancelled'].includes(result.data?.status || '')
        return terminal
      },
    }, controller.signal)
    return () => controller.abort()
  }, [syncTask.refetch, syncTaskId])

  async function startWarehouseSync(request: { symbol: string; startTime: string | number; endTime?: string | number; market: 'spot' | 'futures'; mode: 'increment' | 'backfill' }, path = '') {
    try {
      const task = await syncWarehouse.mutateAsync(request)
      setSyncTaskId(task.backtestId)
      setSyncingPath(path)
      setSyncProgress(null)
      toast.info('Bar 仓库同步任务已创建。')
    } catch (error) {
      setSyncingPath('')
      toast.error(error instanceof Error ? error.message : 'Bar 仓库同步失败。')
    }
  }

  function syncWarehouseRow(row: DatasetInventoryRow) {
    const lastTime = Number(row.item.lastTime || 0)
    if (!lastTime) return toast.error('该仓库条目没有可用的覆盖终点。')
    void startWarehouseSync({
      symbol: row.item.symbol || '',
      startTime: lastTime + 60,
      market: row.item.marketType === 'futures' ? 'futures' : 'spot',
      mode: 'increment',
    }, row.item.path)
  }

  function syncWarehouseRange() {
    if (!barStart || (barMode === 'backfill' && !barEnd)) return toast.error('请选择完整的数据区间。')
    void startWarehouseSync({
      symbol: barSymbol.trim().toUpperCase(),
      startTime: barStart,
      ...(barEnd ? { endTime: barEnd } : {}),
      market: barMarket,
      mode: barMode,
    })
  }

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
    <WorkspacePage>
      <PageHeader title="数据中心" actions={<Button variant="outline" onClick={() => datasets.refetch()} disabled={datasets.isFetching}><RefreshCw className={datasets.isFetching ? 'size-4 animate-spin' : 'size-4'} />刷新清单</Button>} />

      <section className="grid gap-3 sm:grid-cols-3" aria-label="数据摘要">
        <StatTile label="数据集" value={datasets.data?.datasets.length ?? 0} icon={Database} tone="info" />
        <StatTile label="L1 数据集" value={datasets.data?.inventory.l1Datasets.length ?? 0} icon={Activity} tone="violet" />
        <StatTile label="采集状态" value={collector.isError ? '未连接' : statusLabel(collector.data?.status)} icon={ServerCog} tone={collector.isError ? 'destructive' : 'success'} />
      </section>

      <Tabs defaultValue="inventory" className="space-y-[var(--section-gap)]">
        <TabsList><TabsTrigger value="inventory">数据清单</TabsTrigger><TabsTrigger value="import">导入与准备</TabsTrigger><TabsTrigger value="collector">L1 采集</TabsTrigger></TabsList>

        <TabsContent value="inventory" className="space-y-[var(--section-gap)]">
          {datasets.error ? <Alert variant="destructive"><XCircle className="size-4" /><AlertTitle>无法读取数据清单</AlertTitle><AlertDescription>{datasets.error.message}</AlertDescription></Alert> : null}
          <DatasetInventoryTable isLoading={datasets.isLoading} onSyncWarehouse={syncWarehouseRow} rows={inventoryRows} syncingPath={syncingPath} />
        </TabsContent>

        <TabsContent value="import" className="grid gap-[var(--section-gap)] xl:grid-cols-2">
          <Card className="shadow-none"><CardHeader><CardTitle className="flex items-center gap-2 text-base"><FileUp className="size-4 text-info" />导入 CSV</CardTitle><CardDescription>上传本地 K 线数据，文件内容仅发送到配置的量化服务。</CardDescription></CardHeader><CardContent className="space-y-5"><div className="grid gap-2"><Label htmlFor="csv-file">CSV 文件</Label><Input id="csv-file" type="file" accept=".csv,text/csv" onChange={(event) => setCsvFile(event.target.files?.[0] ?? null)} /></div><div className="grid gap-4 sm:grid-cols-2"><div className="grid gap-2"><Label htmlFor="csv-symbol">标的</Label><Input id="csv-symbol" value={csvSymbol} onChange={(event) => setCsvSymbol(event.target.value)} className="font-mono uppercase" /></div><IntervalSelect value={csvInterval} onChange={setCsvInterval} /></div><Button onClick={uploadCsv} disabled={upload.isPending || !csvFile}>{upload.isPending ? '导入中…' : '导入数据集'}<FileUp className="size-4" /></Button></CardContent></Card>
          <Card className="shadow-none"><CardHeader><CardTitle className="flex items-center gap-2 text-base"><HardDriveDownload className="size-4 text-success" />适配器数据准备</CardTitle><CardDescription>请求后端数据适配器准备指定区间，不由浏览器直接访问外部服务。</CardDescription></CardHeader><CardContent className="space-y-5"><div className="grid gap-4 sm:grid-cols-2"><div className="grid gap-2"><Label htmlFor="prepare-symbol">标的</Label><Input id="prepare-symbol" value={prepareSymbol} onChange={(event) => setPrepareSymbol(event.target.value)} className="font-mono uppercase" /></div><IntervalSelect value={prepareInterval} onChange={setPrepareInterval} /></div><div className="grid gap-4 sm:grid-cols-2"><div className="grid gap-2"><Label htmlFor="prepare-start">开始日期</Label><Input id="prepare-start" type="date" value={prepareStart} onChange={(event) => setPrepareStart(event.target.value)} /></div><div className="grid gap-2"><Label htmlFor="prepare-end">结束日期</Label><Input id="prepare-end" type="date" value={prepareEnd} onChange={(event) => setPrepareEnd(event.target.value)} /></div></div><Button onClick={prepareData} disabled={prepare.isPending}>{prepare.isPending ? '准备中…' : '准备数据'}<HardDriveDownload className="size-4" /></Button></CardContent></Card>
          <Card className="shadow-none"><CardHeader><CardTitle className="flex items-center gap-2 text-base"><Database className="size-4 text-info" />1min 仓库同步</CardTitle><CardDescription>按区间回补归档，或通过公共 REST 增量补齐缺口。</CardDescription></CardHeader><CardContent className="space-y-5"><div className="grid gap-4 sm:grid-cols-3"><div className="grid gap-2"><Label htmlFor="bar-symbol">标的</Label><Input id="bar-symbol" value={barSymbol} onChange={(event) => setBarSymbol(event.target.value)} className="font-mono uppercase" /></div><div className="grid gap-2"><Label>市场</Label><Select value={barMarket} onValueChange={(value) => setBarMarket(value as 'spot' | 'futures')}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent><SelectItem value="spot">现货</SelectItem><SelectItem value="futures">U 本位合约</SelectItem></SelectContent></Select></div><div className="grid gap-2"><Label>模式</Label><Select value={barMode} onValueChange={(value) => setBarMode(value as 'increment' | 'backfill')}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent><SelectItem value="increment">增量补缺</SelectItem><SelectItem value="backfill">归档回补</SelectItem></SelectContent></Select></div></div><div className="grid gap-4 sm:grid-cols-2"><div className="grid gap-2"><Label htmlFor="bar-start">开始日期</Label><Input id="bar-start" type="date" value={barStart} onChange={(event) => setBarStart(event.target.value)} /></div><div className="grid gap-2"><Label htmlFor="bar-end">结束日期</Label><Input id="bar-end" type="date" value={barEnd} onChange={(event) => setBarEnd(event.target.value)} /></div></div><Button onClick={syncWarehouseRange} disabled={syncWarehouse.isPending || Boolean(syncTaskId)}><RefreshCw className={syncTaskId ? 'size-4 animate-spin' : 'size-4'} />{syncTaskId ? syncProgress?.message || syncTask.data?.message || '同步中…' : barMode === 'backfill' ? '开始回补' : '开始同步'}</Button>{syncTaskId ? <div className="space-y-2" aria-live="polite"><div className="flex justify-between text-xs text-muted-foreground"><span>{syncProgress?.processedBars ?? syncTask.data?.processedBars ?? 0} / {syncProgress?.totalBars ?? syncTask.data?.totalBars ?? 0}</span><span>{syncProgress?.progress ?? syncTask.data?.progress ?? 0}%</span></div><Progress value={syncProgress?.progress ?? syncTask.data?.progress ?? 0} className="h-2" /></div> : null}</CardContent></Card>
          {upload.data ? <CsvImportResult result={upload.data} /> : null}
        </TabsContent>

        <TabsContent value="collector" className="grid gap-5 xl:grid-cols-[minmax(0,1fr)_22rem]">
          <Card className="shadow-none"><CardHeader><CardTitle className="flex items-center gap-2 text-base"><Activity className="size-4 text-violet" />Collector Watchlist</CardTitle><CardDescription>控制后台采集器的数据订阅集合，不创建任何交易订阅或订单。</CardDescription></CardHeader><CardContent className="space-y-5">{collector.isError ? <Alert variant="destructive"><XCircle className="size-4" /><AlertTitle>Collector 未连接</AlertTitle><AlertDescription>{collector.error.message}</AlertDescription></Alert> : null}<div className="grid gap-2"><Label htmlFor="watchlist">标的列表</Label><Input id="watchlist" value={collectorWatchlist} onChange={(event) => setWatchlist(event.target.value)} placeholder="BTCUSDT, ETHUSDT" className="font-mono uppercase" /></div><div className="flex flex-wrap gap-2"><Button onClick={saveWatchlist} disabled={updateWatchlist.isPending}><Save className="size-4" />保存列表</Button><Button variant="outline" onClick={() => validateL1.mutate({ symbol: collectorWatchlist.split(/[,，\s]+/)[0] || 'BTCUSDT' }, { onSuccess: () => toast.success('L1 数据验证完成。'), onError: (error) => toast.error(error.message) })} disabled={validateL1.isPending}><SearchCheck className="size-4" />验证主标的</Button></div>{validateL1.data ? <Alert><CheckCircle2 className="size-4" /><AlertTitle>验证结果：{validateL1.data.status}</AlertTitle><AlertDescription>{formatNumber(validateL1.data.files, 0)} 个文件 · {formatNumber(validateL1.data.rows, 0)} 行 · {validateL1.data.errors.length} 个错误</AlertDescription></Alert> : null}</CardContent></Card>
          <Card className="shadow-none"><CardHeader><CardTitle className="text-base">采集器状态</CardTitle></CardHeader><CardContent className="space-y-4"><DataRow label="状态" value={statusLabel(collector.data?.status)} /><DataRow label="接收序列" value={formatNumber(collector.data?.receiveSequence, 0)} /><DataRow label="写入队列" value={formatNumber(collector.data?.writerQueueDepth, 0)} /><DataRow label="重连次数" value={formatNumber(collector.data?.reconnects, 0)} /><DataRow label="最近错误" value={collector.data?.lastError || collector.data?.writerError || '无'} /></CardContent></Card>
        </TabsContent>
      </Tabs>
    </WorkspacePage>
  )
}

function DataRow({ label, value }: { label: string; value: string }) { return <div className="flex items-start justify-between gap-4 border-b pb-3 last:border-0 last:pb-0"><span className="text-xs text-muted-foreground">{label}</span><span className="max-w-40 break-words text-right text-xs font-medium">{value}</span></div> }
function IntervalSelect({ value, onChange }: { value: KlineInterval; onChange: (value: KlineInterval) => void }) { return <div className="grid gap-2"><Label>周期</Label><Select value={value} onValueChange={(next) => onChange(next as KlineInterval)}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent>{['1m','5m','15m','1h','4h','1d'].map((item) => <SelectItem key={item} value={item}>{item}</SelectItem>)}</SelectContent></Select></div> }

function isProgressEvent(event: BacktestEvent): event is BacktestProgressEvent {
  return event.type === 'progress'
    && typeof event.message === 'string'
    && typeof event.processedBars === 'number'
    && typeof event.progress === 'number'
    && typeof event.totalBars === 'number'
}
