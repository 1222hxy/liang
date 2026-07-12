import { ArrowRight, Bot, CheckCircle2, FileCode2, RefreshCw, Search } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { PageHeader } from '@/components/layout/page-header'
import { SectionToolbar } from '@/components/layout/section-toolbar'
import { StatTile } from '@/components/layout/stat-tile'
import { WorkspacePage } from '@/components/layout/workspace-page'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardDescription, CardFooter, CardHeader } from '@/components/ui/card'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useLocalStrategiesQuery, useStrategiesQuery } from '@/lib/api'
import type { BacktestStrategy } from '@/types'
import { LocalStrategiesTable } from './local-strategies-table'

type MarketFilter = 'all' | 'spot' | 'futures' | 'runtime'

const marketPresentation: Record<string, { label: string; className: string }> = {
  spot: {
    label: '现货数据',
    className: 'border-emerald-500/20 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300',
  },
  futures: {
    label: '衍生品数据',
    className: 'border-violet-500/20 bg-violet-500/10 text-violet-700 dark:text-violet-300',
  },
}

function presentationForMarket(market: string | undefined) {
  return marketPresentation[market ?? 'spot'] ?? {
    label: market || '通用数据',
    className: 'border-blue-500/20 bg-blue-500/10 text-blue-700 dark:text-blue-300',
  }
}

function StrategySkeletons() {
  return (
    <div className="grid gap-[var(--section-gap)] md:grid-cols-2 xl:grid-cols-3" aria-label="正在加载策略目录">
      {Array.from({ length: 6 }, (_, index) => (
        <Card key={index} size="sm" className="min-h-48 shadow-none">
          <CardHeader className="space-y-2"><Skeleton className="h-5 w-40" /><Skeleton className="h-4 w-full" /><Skeleton className="h-4 w-4/5" /><Skeleton className="h-3 w-28" /></CardHeader>
          <CardFooter className="mt-auto justify-end"><Skeleton className="h-7 w-24" /></CardFooter>
        </Card>
      ))}
    </div>
  )
}

function StrategyDetails({ strategy }: { strategy: BacktestStrategy }) {
  const market = presentationForMarket(strategy.market)
  return (
    <DialogContent className="sm:max-w-xl">
      <DialogHeader className="pr-8">
        <div className="mb-1 flex flex-wrap items-center gap-2">
          <Badge variant="outline" className={market.className}>{market.label}</Badge>
          {strategy.interface ? <Badge variant="secondary">{strategy.interface} 接口</Badge> : null}
        </div>
        <DialogTitle className="text-xl">{strategy.name}</DialogTitle>
        <DialogDescription className="leading-6">{strategy.description || '暂无策略说明。'}</DialogDescription>
      </DialogHeader>
      <dl className="grid gap-4 rounded-lg border bg-muted/25 p-4 sm:grid-cols-3">
        <StrategyFact label="策略标识" value={strategy.id} mono />
        <StrategyFact label="参数方案" value={strategy.parameterLabel || strategy.parameterSetId || '默认'} />
        <StrategyFact label="运行接口" value={strategy.interface || '标准回测'} />
      </dl>
      <DialogFooter>
        <Button asChild><Link to={createExperimentPath(strategy)}>用此策略创建实验<ArrowRight data-icon="inline-end" /></Link></Button>
      </DialogFooter>
    </DialogContent>
  )
}

function StrategyFact({ label, value, mono = false }: { label: string; value: string; mono?: boolean }) {
  return <div className="min-w-0"><dt className="text-xs text-muted-foreground">{label}</dt><dd className={`mt-1 truncate text-xs font-medium ${mono ? 'font-mono' : ''}`} title={value}>{value}</dd></div>
}

function StrategyCard({ strategy }: { strategy: BacktestStrategy }) {
  const market = presentationForMarket(strategy.market)
  return (
    <Card size="sm" className="min-h-48 shadow-none transition-colors hover:ring-primary/25">
      <CardHeader className="gap-2">
        <div className="flex min-w-0 items-start justify-between gap-3">
          <Dialog>
            <DialogTrigger className="min-w-0 truncate text-left text-base font-medium outline-none transition-colors hover:text-primary focus-visible:rounded-sm focus-visible:ring-2 focus-visible:ring-ring/50">
              {strategy.name}
            </DialogTrigger>
            <StrategyDetails strategy={strategy} />
          </Dialog>
          <div className="flex shrink-0 flex-wrap justify-end gap-1">
            <Badge variant="outline" className={market.className}>{market.label}</Badge>
            {strategy.interface === 'runtime' ? <Badge variant="secondary">运行时</Badge> : null}
          </div>
        </div>
        <CardDescription className="line-clamp-2 min-h-10 leading-5">{strategy.description || '由后端策略目录提供的自动化量化策略。'}</CardDescription>
        <p className="truncate text-xs text-muted-foreground">
          <span>{strategy.parameterLabel || strategy.parameterSetId || '默认参数'}</span>
          <span aria-hidden="true"> · </span>
          <span className="font-mono">{strategy.id}</span>
        </p>
      </CardHeader>
      <CardFooter className="mt-auto justify-end bg-muted/20">
        <Button size="sm" asChild><Link to={createExperimentPath(strategy)}>创建实验<ArrowRight data-icon="inline-end" /></Link></Button>
      </CardFooter>
    </Card>
  )
}

function createExperimentPath(strategy: BacktestStrategy) {
  return `/experiments/new?strategy=${encodeURIComponent(strategy.id)}`
}

export function StrategiesPage() {
  const strategiesQuery = useStrategiesQuery()
  const localStrategiesQuery = useLocalStrategiesQuery()
  const [catalogTab, setCatalogTab] = useState('local')
  const [search, setSearch] = useState('')
  const [marketFilter, setMarketFilter] = useState<MarketFilter>('all')
  const strategies = useMemo(() => strategiesQuery.data?.strategies ?? [], [strategiesQuery.data?.strategies])
  const filteredStrategies = useMemo(() => {
    const keyword = search.trim().toLocaleLowerCase()
    return strategies.filter((strategy) => {
      const matchesKeyword = !keyword || `${strategy.name} ${strategy.description} ${strategy.id}`.toLocaleLowerCase().includes(keyword)
      const matchesMarket = marketFilter === 'all' || (marketFilter === 'runtime' ? strategy.interface === 'runtime' : (strategy.market || 'spot') === marketFilter)
      return matchesKeyword && matchesMarket
    })
  }, [marketFilter, search, strategies])

  const runtimeCount = strategies.filter((strategy) => strategy.interface === 'runtime').length
  const localStrategies = localStrategiesQuery.data?.strategies ?? []
  const validLocalCount = localStrategies.filter((strategy) => strategy.syntaxOk).length

  return (
    <WorkspacePage>
      <PageHeader title="策略中心" actions={<Button asChild><Link to="/experiments/new">新建空白实验<ArrowRight data-icon="inline-end" /></Link></Button>} />

      {!localStrategiesQuery.isLoading && !localStrategiesQuery.error && !strategiesQuery.isLoading && !strategiesQuery.error ? (
        <section className="grid gap-3 sm:grid-cols-3" aria-label="策略目录摘要">
          <StatTile icon={FileCode2} label="本地策略" value={localStrategies.length} tone="info" />
          <StatTile icon={CheckCircle2} label="语法通过" value={validLocalCount} tone="success" />
          <StatTile icon={Bot} label="内置策略" value={strategies.length} tone="violet" />
        </section>
      ) : null}

      <Tabs value={catalogTab} onValueChange={setCatalogTab}>
        <TabsList><TabsTrigger value="local">本地策略</TabsTrigger><TabsTrigger value="builtin">内置策略</TabsTrigger></TabsList>

        <TabsContent value="local" className="space-y-[var(--section-gap)]">
          {localStrategiesQuery.error ? (
            <Alert variant="destructive">
              <AlertTitle>本地策略暂时不可用</AlertTitle>
              <AlertDescription>{localStrategiesQuery.error.message}</AlertDescription>
              <Button variant="outline" size="sm" className="mt-3 w-fit" onClick={() => localStrategiesQuery.refetch()} disabled={localStrategiesQuery.isFetching}><RefreshCw className={localStrategiesQuery.isFetching ? 'animate-spin' : ''} />重新加载</Button>
            </Alert>
          ) : <LocalStrategiesTable isLoading={localStrategiesQuery.isLoading} strategies={localStrategies} />}
        </TabsContent>

        <TabsContent value="builtin" className="space-y-[var(--section-gap)]">
          <SectionToolbar
            title="内置策略"
            description={`${filteredStrategies.length} / ${strategies.length} 个策略 · ${runtimeCount} 个运行时接口`}
            actions={(
              <>
                <div className="relative w-full sm:w-72">
                  <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
                  <Label htmlFor="strategy-search" className="sr-only">搜索策略</Label>
                  <Input id="strategy-search" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="搜索名称、说明或策略标识" className="pl-8" />
                </div>
                <Select value={marketFilter} onValueChange={(value) => setMarketFilter(value as MarketFilter)}>
                  <SelectTrigger className="w-full sm:w-44" aria-label="按数据类型筛选"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">全部策略</SelectItem>
                    <SelectItem value="spot">现货数据策略</SelectItem>
                    <SelectItem value="futures">衍生品数据策略</SelectItem>
                    <SelectItem value="runtime">运行时接口</SelectItem>
                  </SelectContent>
                </Select>
              </>
            )}
          />

          {strategiesQuery.error ? (
        <Alert variant="destructive">
          <AlertTitle>策略目录暂时不可用</AlertTitle>
          <AlertDescription>{strategiesQuery.error.message}</AlertDescription>
          <Button variant="outline" size="sm" className="mt-3 w-fit" onClick={() => strategiesQuery.refetch()} disabled={strategiesQuery.isFetching}><RefreshCw className={strategiesQuery.isFetching ? 'animate-spin' : ''} />重新加载</Button>
        </Alert>
          ) : null}

          {strategiesQuery.isLoading ? (
        <StrategySkeletons />
      ) : filteredStrategies.length ? (
        <section className="grid gap-[var(--section-gap)] md:grid-cols-2 xl:grid-cols-3" aria-live="polite">
          {filteredStrategies.map((strategy) => <StrategyCard key={strategy.id} strategy={strategy} />)}
        </section>
      ) : !strategiesQuery.error ? (
        <div className="rounded-xl border border-dashed px-6 py-12 text-center">
          <Search className="mx-auto size-6 text-muted-foreground" />
          <h2 className="mt-3 text-sm font-medium">没有符合条件的策略</h2>
          <p className="mt-1 text-xs text-muted-foreground">调整关键词或数据类型筛选后再试。</p>
          <Button variant="outline" size="sm" className="mt-4" onClick={() => { setSearch(''); setMarketFilter('all') }}>清除筛选</Button>
        </div>
          ) : null}
        </TabsContent>
      </Tabs>
    </WorkspacePage>
  )
}
