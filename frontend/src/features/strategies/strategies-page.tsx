import { useEffect, useMemo, useState } from "react"
import {
  ArrowRight,
  Bot,
  Braces,
  CheckCircle2,
  CircleGauge,
  Layers3,
  RefreshCw,
  Search,
  Sparkles,
} from "lucide-react"
import { Link } from "react-router-dom"

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardAction,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"

import { loadStrategies as defaultLoader } from "./api"
import type {
  StrategyDefinition,
  StrategyLoader,
  StrategyMarket,
} from "./types"

type MarketFilter = "all" | "spot" | "futures" | "runtime"

export interface StrategiesPageProps {
  loader?: StrategyLoader
  createExperimentPath?: (strategy: StrategyDefinition) => string
}

const marketPresentation: Record<
  string,
  { label: string; className: string }
> = {
  spot: {
    label: "现货数据",
    className:
      "border-emerald-500/20 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
  },
  futures: {
    label: "衍生品数据",
    className:
      "border-violet-500/20 bg-violet-500/10 text-violet-700 dark:text-violet-300",
  },
}

function presentationForMarket(market: StrategyMarket | undefined) {
  return marketPresentation[market ?? "spot"] ?? {
    label: market || "通用数据",
    className:
      "border-blue-500/20 bg-blue-500/10 text-blue-700 dark:text-blue-300",
  }
}

function formatParameterValue(value: unknown): string {
  if (typeof value === "boolean") return value ? "是" : "否"
  if (typeof value === "number") return new Intl.NumberFormat("zh-CN", {
    maximumFractionDigits: 8,
  }).format(value)
  if (typeof value === "string") return value
  if (value === null || value === undefined) return "—"
  return JSON.stringify(value)
}

function StrategySkeletons() {
  return (
    <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
      {Array.from({ length: 6 }, (_, index) => (
        <Card key={index} className="min-h-64">
          <CardHeader>
            <Skeleton className="size-10 rounded-xl" />
            <Skeleton className="mt-3 h-5 w-40" />
            <Skeleton className="h-4 w-full" />
          </CardHeader>
          <CardContent className="space-y-3">
            <Skeleton className="h-4 w-2/3" />
            <Skeleton className="h-4 w-1/2" />
          </CardContent>
        </Card>
      ))}
    </div>
  )
}

function StrategyDetails({ strategy }: { strategy: StrategyDefinition }) {
  const parameters = Object.entries(strategy.parameters ?? {})
  const market = presentationForMarket(strategy.market)

  return (
    <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-2xl">
      <DialogHeader className="pr-8">
        <div className="mb-1 flex flex-wrap items-center gap-2">
          <Badge variant="outline" className={market.className}>
            {market.label}
          </Badge>
          {strategy.interface && (
            <Badge variant="secondary">{strategy.interface} 接口</Badge>
          )}
        </div>
        <DialogTitle className="text-xl">{strategy.name}</DialogTitle>
        <DialogDescription className="leading-6">
          {strategy.description || "暂无策略说明。"}
        </DialogDescription>
      </DialogHeader>

      <div className="grid gap-3 rounded-xl border bg-muted/25 p-4 sm:grid-cols-3">
        <div>
          <p className="text-xs text-muted-foreground">策略标识</p>
          <p className="mt-1 font-mono text-xs font-medium">{strategy.id}</p>
        </div>
        <div>
          <p className="text-xs text-muted-foreground">参数方案</p>
          <p className="mt-1 font-medium">
            {strategy.parameterLabel || strategy.parameterSetId || "默认"}
          </p>
        </div>
        <div>
          <p className="text-xs text-muted-foreground">运行接口</p>
          <p className="mt-1 font-medium">{strategy.interface || "标准回测"}</p>
        </div>
      </div>

      <section aria-labelledby={`parameters-${strategy.id}`}>
        <div className="mb-3 flex items-center gap-2">
          <Braces className="size-4 text-primary" aria-hidden="true" />
          <h3 id={`parameters-${strategy.id}`} className="font-medium">
            默认参数
          </h3>
        </div>
        {parameters.length > 0 ? (
          <dl className="grid overflow-hidden rounded-xl border sm:grid-cols-2">
            {parameters.map(([name, value]) => (
              <div
                key={name}
                className="flex items-center justify-between gap-4 border-b px-3 py-2.5 last:border-b-0 sm:[&:nth-last-child(-n+2)]:border-b-0 sm:[&:nth-child(odd)]:border-r"
              >
                <dt className="truncate font-mono text-xs text-muted-foreground">
                  {name}
                </dt>
                <dd className="max-w-40 truncate text-right font-mono text-xs font-medium">
                  {formatParameterValue(value)}
                </dd>
              </div>
            ))}
          </dl>
        ) : (
          <div className="rounded-xl border border-dashed p-4 text-sm text-muted-foreground">
            当前 API 仅提供参数方案元数据。进入实验向导后可查看并调整完整参数；
            接口补充 <code className="font-mono text-xs">parameters</code> 字段后，
            此处会自动显示默认值。
          </div>
        )}
      </section>

      <DialogFooter>
        <Button asChild>
          <Link to={`/experiments/new?strategy=${encodeURIComponent(strategy.id)}`}>
            用此策略创建实验
            <ArrowRight data-icon="inline-end" />
          </Link>
        </Button>
      </DialogFooter>
    </DialogContent>
  )
}

function StrategyCard({
  strategy,
  createPath,
}: {
  strategy: StrategyDefinition
  createPath: (strategy: StrategyDefinition) => string
}) {
  const market = presentationForMarket(strategy.market)
  const parameterCount = Object.keys(strategy.parameters ?? {}).length
  const isRuntime = strategy.interface === "runtime"

  return (
    <Card className="group min-h-64 transition-all hover:-translate-y-0.5 hover:shadow-md">
      <CardHeader>
        <div
          className={`mb-3 flex size-10 items-center justify-center rounded-xl ${
            isRuntime
              ? "bg-violet-500/10 text-violet-600 dark:text-violet-300"
              : "bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
          }`}
        >
          {isRuntime ? <Bot className="size-5" /> : <CircleGauge className="size-5" />}
        </div>
        <CardAction>
          <Badge variant="outline" className={market.className}>
            {market.label}
          </Badge>
        </CardAction>
        <CardTitle className="text-lg">{strategy.name}</CardTitle>
        <CardDescription className="line-clamp-3 min-h-15 leading-5">
          {strategy.description || "由后端策略目录提供的自动化量化策略。"}
        </CardDescription>
      </CardHeader>
      <CardContent className="mt-auto grid grid-cols-2 gap-3">
        <div className="rounded-lg bg-muted/50 px-3 py-2">
          <p className="text-xs text-muted-foreground">参数方案</p>
          <p className="mt-0.5 truncate font-medium">
            {strategy.parameterLabel || strategy.parameterSetId || "默认"}
          </p>
        </div>
        <div className="rounded-lg bg-muted/50 px-3 py-2">
          <p className="text-xs text-muted-foreground">参数项</p>
          <p className="mt-0.5 font-medium">
            {parameterCount > 0 ? `${parameterCount} 项` : "向导中配置"}
          </p>
        </div>
      </CardContent>
      <CardFooter className="justify-between gap-2 bg-transparent">
        <Dialog>
          <DialogTrigger asChild>
            <Button variant="ghost">查看详情</Button>
          </DialogTrigger>
          <StrategyDetails strategy={strategy} />
        </Dialog>
        <Button asChild>
          <Link to={createPath(strategy)}>
            创建实验
            <ArrowRight data-icon="inline-end" />
          </Link>
        </Button>
      </CardFooter>
    </Card>
  )
}

function defaultCreatePath(strategy: StrategyDefinition) {
  return `/experiments/new?strategy=${encodeURIComponent(strategy.id)}`
}

export function StrategiesPage({
  loader = defaultLoader,
  createExperimentPath = defaultCreatePath,
}: StrategiesPageProps) {
  const [strategies, setStrategies] = useState<StrategyDefinition[]>([])
  const [search, setSearch] = useState("")
  const [marketFilter, setMarketFilter] = useState<MarketFilter>("all")
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [reloadKey, setReloadKey] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    setLoading(true)
    setError(null)
    loader(controller.signal)
      .then(setStrategies)
      .catch((reason: unknown) => {
        if (controller.signal.aborted) return
        setError(reason instanceof Error ? reason.message : "无法加载策略目录。")
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false)
      })
    return () => controller.abort()
  }, [loader, reloadKey])

  const filteredStrategies = useMemo(() => {
    const keyword = search.trim().toLocaleLowerCase()
    return strategies.filter((strategy) => {
      const matchesKeyword =
        !keyword ||
        `${strategy.name} ${strategy.description} ${strategy.id}`
          .toLocaleLowerCase()
          .includes(keyword)
      const matchesMarket =
        marketFilter === "all" ||
        (marketFilter === "runtime"
          ? strategy.interface === "runtime"
          : (strategy.market ?? "spot") === marketFilter)
      return matchesKeyword && matchesMarket
    })
  }, [marketFilter, search, strategies])

  const runtimeCount = strategies.filter(
    (strategy) => strategy.interface === "runtime",
  ).length
  const parameterSetCount = new Set(
    strategies.map((strategy) => strategy.parameterSetId).filter(Boolean),
  ).size

  return (
    <div className="space-y-8">
      <header className="flex flex-col gap-5 lg:flex-row lg:items-end lg:justify-between">
        <div className="max-w-3xl">
          <div className="mb-3 flex items-center gap-2 text-sm font-medium text-primary">
            <Sparkles className="size-4" aria-hidden="true" />
            策略目录
          </div>
          <h1 className="text-3xl font-semibold tracking-tight sm:text-4xl">
            从策略假设开始，而不是从订单开始
          </h1>
          <p className="mt-3 max-w-2xl text-base leading-7 text-muted-foreground">
            浏览后端注册的自动化策略，核对数据适用范围和参数方案，然后创建可复现的量化实验。
          </p>
        </div>
        <Button asChild size="lg">
          <Link to="/experiments/new">
            新建空白实验
            <ArrowRight data-icon="inline-end" />
          </Link>
        </Button>
      </header>

      {!loading && !error && (
        <section className="grid gap-3 sm:grid-cols-3" aria-label="策略目录摘要">
          <Card size="sm">
            <CardContent className="flex items-center gap-3">
              <div className="rounded-lg bg-emerald-500/10 p-2 text-emerald-700 dark:text-emerald-300">
                <Layers3 className="size-4" />
              </div>
              <div>
                <p className="text-xs text-muted-foreground">可用策略</p>
                <p className="text-xl font-semibold tabular-nums">{strategies.length}</p>
              </div>
            </CardContent>
          </Card>
          <Card size="sm">
            <CardContent className="flex items-center gap-3">
              <div className="rounded-lg bg-violet-500/10 p-2 text-violet-700 dark:text-violet-300">
                <Bot className="size-4" />
              </div>
              <div>
                <p className="text-xs text-muted-foreground">运行时策略</p>
                <p className="text-xl font-semibold tabular-nums">{runtimeCount}</p>
              </div>
            </CardContent>
          </Card>
          <Card size="sm">
            <CardContent className="flex items-center gap-3">
              <div className="rounded-lg bg-blue-500/10 p-2 text-blue-700 dark:text-blue-300">
                <CheckCircle2 className="size-4" />
              </div>
              <div>
                <p className="text-xs text-muted-foreground">参数方案</p>
                <p className="text-xl font-semibold tabular-nums">{parameterSetCount}</p>
              </div>
            </CardContent>
          </Card>
        </section>
      )}

      <section className="flex flex-col gap-3 sm:flex-row" aria-label="筛选策略">
        <div className="relative flex-1">
          <Search
            className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
            aria-hidden="true"
          />
          <Label htmlFor="strategy-search" className="sr-only">
            搜索策略
          </Label>
          <Input
            id="strategy-search"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="搜索名称、说明或策略标识…"
            className="pl-8"
          />
        </div>
        <Select
          value={marketFilter}
          onValueChange={(value) => setMarketFilter(value as MarketFilter)}
        >
          <SelectTrigger className="w-full sm:w-48" aria-label="按数据类型筛选">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">全部策略</SelectItem>
            <SelectItem value="spot">现货数据策略</SelectItem>
            <SelectItem value="futures">衍生品数据策略</SelectItem>
            <SelectItem value="runtime">运行时接口</SelectItem>
          </SelectContent>
        </Select>
      </section>

      {error && (
        <Alert variant="destructive">
          <AlertTitle>策略目录暂时不可用</AlertTitle>
          <AlertDescription>{error}</AlertDescription>
          <Button
            variant="outline"
            size="sm"
            className="mt-3 w-fit"
            onClick={() => setReloadKey((key) => key + 1)}
          >
            <RefreshCw />
            重新加载
          </Button>
        </Alert>
      )}

      {loading ? (
        <StrategySkeletons />
      ) : filteredStrategies.length > 0 ? (
        <section className="grid gap-4 md:grid-cols-2 xl:grid-cols-3" aria-live="polite">
          {filteredStrategies.map((strategy) => (
            <StrategyCard
              key={strategy.id}
              strategy={strategy}
              createPath={createExperimentPath}
            />
          ))}
        </section>
      ) : !error ? (
        <div className="rounded-2xl border border-dashed px-6 py-16 text-center">
          <Search className="mx-auto size-8 text-muted-foreground" />
          <h2 className="mt-4 font-medium">没有符合条件的策略</h2>
          <p className="mt-1 text-sm text-muted-foreground">
            调整关键词或数据类型筛选后再试。
          </p>
          <Button
            variant="outline"
            className="mt-5"
            onClick={() => {
              setSearch("")
              setMarketFilter("all")
            }}
          >
            清除筛选
          </Button>
        </div>
      ) : null}
    </div>
  )
}
