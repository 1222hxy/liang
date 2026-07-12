import { zodResolver } from '@hookform/resolvers/zod'
import { ArrowLeft, ArrowRight, Braces, Check, Database, FlaskConical, Settings2 } from 'lucide-react'
import { useMemo, useState } from 'react'
import { type Resolver, useForm } from 'react-hook-form'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { toast } from 'sonner'
import { z } from 'zod'
import { PageHeader } from '@/components/layout/page-header'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Separator } from '@/components/ui/separator'
import { Textarea } from '@/components/ui/textarea'
import { useCreateBacktestMutation, useStrategiesQuery } from '@/lib/api'
import type { BacktestConfigSnapshot } from '@/types'
import { cn } from '@/lib/utils'

const experimentSchema = z.object({
  name: z.string().trim().min(2, '请输入实验名称。').max(80),
  strategyMode: z.enum(['preset', 'script']),
  strategyId: z.string().trim().min(1, '请选择策略。'),
  scriptName: z.string(),
  scriptSource: z.string(),
  primarySymbol: z.string().trim().min(2).transform((value) => value.toUpperCase()),
  universe: z.string(),
  interval: z.enum(['1m', '5m', '15m', '1h', '4h', '1d']),
  startDate: z.string().min(1, '请选择开始日期。'),
  endDate: z.string().min(1, '请选择结束日期。'),
  dataSource: z.enum(['mock', 'binance-download']),
  initialCapital: z.coerce.number().positive('初始资金必须大于 0。'),
  makerFee: z.coerce.number().min(0).max(0.1),
  takerFee: z.coerce.number().min(0).max(0.1),
  slippage: z.coerce.number().min(0).max(0.1),
  maxDrawdown: z.coerce.number().min(0).max(1),
  leverage: z.coerce.number().min(1).max(125),
}).superRefine((values, context) => {
  if (new Date(values.endDate) < new Date(values.startDate)) context.addIssue({ code: 'custom', path: ['endDate'], message: '结束日期不能早于开始日期。' })
  if (values.strategyMode === 'script' && !values.scriptSource.includes('handle_data')) context.addIssue({ code: 'custom', path: ['scriptSource'], message: '脚本需要定义 handle_data。' })
})

type ExperimentValues = z.infer<typeof experimentSchema>

const steps = [
  { title: '策略', description: '选择决策逻辑', icon: FlaskConical },
  { title: '数据', description: '定义样本空间', icon: Database },
  { title: '执行与风险', description: '设置成本和门控', icon: Settings2 },
  { title: '确认', description: '检查实验快照', icon: Check },
]

function isoDate(offsetDays = 0) {
  const date = new Date()
  date.setDate(date.getDate() + offsetDays)
  return date.toISOString().slice(0, 10)
}

const scriptTemplate = `def initialize(context):
    set_universe(["BTCUSDT"])

def handle_data(context, data):
    # 在这里编写策略决策；运行时负责订单、风控与审计。
    pass
`

function FieldError({ message }: { message?: string }) {
  return message ? <p className="text-xs text-destructive">{message}</p> : null
}

export function ExperimentPage() {
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const strategies = useStrategiesQuery()
  const createTask = useCreateBacktestMutation()
  const [step, setStep] = useState(0)
  const form = useForm<ExperimentValues>({
    resolver: zodResolver(experimentSchema) as Resolver<ExperimentValues>,
    defaultValues: {
      name: '策略研究实验',
      strategyMode: 'preset',
      strategyId: params.get('strategy') || '',
      scriptName: '脚本策略',
      scriptSource: scriptTemplate,
      primarySymbol: 'BTCUSDT',
      universe: '',
      interval: '1h',
      startDate: isoDate(-7),
      endDate: isoDate(-1),
      dataSource: 'mock',
      initialCapital: 10000,
      makerFee: 0.001,
      takerFee: 0.001,
      slippage: 0.0005,
      maxDrawdown: 0.2,
      leverage: 1,
    },
  })
  const values = form.watch()
  const selectedStrategy = strategies.data?.strategies.find((item) => item.id === values.strategyId)
  const symbols = useMemo(() => {
    const secondary = values.universe.split(/[,，\s]+/).map((item) => item.trim().toUpperCase()).filter(Boolean)
    return [...new Set([values.primarySymbol.trim().toUpperCase(), ...secondary])].filter(Boolean)
  }, [values.primarySymbol, values.universe])

  async function next() {
    const groups: Array<Array<keyof ExperimentValues>> = [
      values.strategyMode === 'script' ? ['name', 'strategyMode', 'scriptName', 'scriptSource'] : ['name', 'strategyMode', 'strategyId'],
      ['primarySymbol', 'universe', 'interval', 'startDate', 'endDate', 'dataSource'],
      ['initialCapital', 'makerFee', 'takerFee', 'slippage', 'maxDrawdown', 'leverage'],
    ]
    if (step < 3 && await form.trigger(groups[step])) setStep(step + 1)
  }

  async function submit(data: ExperimentValues) {
    const strategyName = data.strategyMode === 'script' ? data.scriptName : selectedStrategy?.name || data.strategyId
    const configSnapshot: BacktestConfigSnapshot = {
      strategy: data.strategyMode === 'script'
        ? { strategyId: 'script-strategy', strategyName, interface: 'script', params: { sourceCode: data.scriptSource, leverage: data.leverage, interface: 'script' } }
        : { strategyId: data.strategyId, strategyName, strategyVersion: 'v1', params: {} },
      dataset: {
        symbol: data.primarySymbol,
        symbols,
        timeframe: data.interval,
        startTime: data.startDate,
        endTime: data.endDate,
        dataSource: data.dataSource,
        allowIncompleteData: false,
      },
      capital: { initialBalance: data.initialCapital, quoteCurrency: 'USDT', maxTotalExposurePercent: 100 },
      cost: { makerFeeRate: data.makerFee, takerFeeRate: data.takerFee, slippageModel: 'fixed', buySlippageRate: data.slippage, sellSlippageRate: data.slippage },
      execution: { signalPriceModel: 'current_close', fillPriceModel: 'next_open', executionDelayBars: 1, orderType: 'market', allowPartialFill: false },
      risk: { maxDrawdownStopPercent: data.maxDrawdown },
      futures: { leverage: data.leverage },
    }
    try {
      const task = await createTask.mutateAsync({ name: data.name, configSnapshot })
      toast.success('实验任务已创建。')
      navigate(`/experiments/${encodeURIComponent(task.backtestId)}`)
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '实验创建失败。')
    }
  }

  return (
    <div className="space-y-8">
      <PageHeader eyebrow="Reproducible experiment" title="新建回测实验" description="将策略、数据、成本、执行模型和风险参数组合成可复现快照，由自动任务运行并生成审计报告。" />

      <div className="grid gap-6 xl:grid-cols-[17rem_minmax(0,1fr)]">
        <aside className="space-y-2">
          {steps.map((item, index) => { const Icon = item.icon; return <button key={item.title} type="button" onClick={() => index <= step && setStep(index)} className={cn('flex w-full items-center gap-3 rounded-xl px-3 py-3 text-left transition-colors', index === step ? 'bg-accent text-accent-foreground' : index < step ? 'text-foreground hover:bg-muted' : 'cursor-default text-muted-foreground')}><span className={cn('grid size-8 place-items-center rounded-lg border', index <= step && 'border-primary/20 bg-primary/10 text-primary')}><Icon className="size-4" /></span><span><strong className="block text-sm font-medium">{item.title}</strong><small className="text-xs text-muted-foreground">{item.description}</small></span></button> })}
          <Alert className="mt-5"><Braces className="size-4" /><AlertTitle>自动执行边界</AlertTitle><AlertDescription>前端只提交实验快照，不产生人工交易指令。</AlertDescription></Alert>
        </aside>

        <form onSubmit={form.handleSubmit(submit)}>
          <Card className="shadow-none">
            <CardHeader><CardTitle>{steps[step].title}</CardTitle><CardDescription>{steps[step].description}</CardDescription></CardHeader>
            <CardContent className="space-y-6">
              {step === 0 ? <>
                <div className="grid gap-2"><Label htmlFor="name">实验名称</Label><Input id="name" {...form.register('name')} /><FieldError message={form.formState.errors.name?.message} /></div>
                <div className="grid grid-cols-2 gap-2 rounded-xl bg-muted p-1"><Button type="button" variant={values.strategyMode === 'preset' ? 'default' : 'ghost'} onClick={() => form.setValue('strategyMode', 'preset')}>策略目录</Button><Button type="button" variant={values.strategyMode === 'script' ? 'default' : 'ghost'} onClick={() => form.setValue('strategyMode', 'script')}>脚本策略</Button></div>
                {values.strategyMode === 'preset' ? <div className="grid gap-2"><Label>策略</Label><Select value={values.strategyId} onValueChange={(value) => form.setValue('strategyId', value, { shouldValidate: true })}><SelectTrigger><SelectValue placeholder={strategies.isLoading ? '正在加载策略…' : '选择策略'} /></SelectTrigger><SelectContent>{strategies.data?.strategies.map((strategy) => <SelectItem key={strategy.id} value={strategy.id}>{strategy.name}</SelectItem>)}</SelectContent></Select><FieldError message={form.formState.errors.strategyId?.message} />{selectedStrategy ? <div className="rounded-xl border bg-muted/20 p-4"><div className="flex flex-wrap gap-2"><Badge variant="outline">{selectedStrategy.market || '通用'}</Badge><Badge variant="secondary">{selectedStrategy.interface || '标准接口'}</Badge></div><p className="mt-3 text-sm leading-6 text-muted-foreground">{selectedStrategy.description}</p></div> : null}</div> : <><div className="grid gap-2"><Label htmlFor="scriptName">策略名称</Label><Input id="scriptName" {...form.register('scriptName')} /></div><div className="grid gap-2"><Label htmlFor="scriptSource">策略源码</Label><Textarea id="scriptSource" className="min-h-72 font-mono text-xs leading-5" spellCheck={false} {...form.register('scriptSource')} /><FieldError message={form.formState.errors.scriptSource?.message} /></div></>}
              </> : null}

              {step === 1 ? <>
                <div className="grid gap-5 sm:grid-cols-2"><div className="grid gap-2"><Label htmlFor="primarySymbol">主标的</Label><Input id="primarySymbol" className="font-mono uppercase" {...form.register('primarySymbol')} /><FieldError message={form.formState.errors.primarySymbol?.message} /></div><div className="grid gap-2"><Label htmlFor="universe">附加标的</Label><Input id="universe" className="font-mono uppercase" placeholder="ETHUSDT, SOLUSDT" {...form.register('universe')} /><p className="text-xs text-muted-foreground">逗号分隔；会作为多标的数据宇宙提交。</p></div></div>
                <div className="grid gap-5 sm:grid-cols-2"><div className="grid gap-2"><Label>时间周期</Label><Select value={values.interval} onValueChange={(value) => form.setValue('interval', value as ExperimentValues['interval'])}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent>{['1m','5m','15m','1h','4h','1d'].map((interval) => <SelectItem key={interval} value={interval}>{interval}</SelectItem>)}</SelectContent></Select></div><div className="grid gap-2"><Label>数据来源</Label><Select value={values.dataSource} onValueChange={(value) => form.setValue('dataSource', value as ExperimentValues['dataSource'])}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent><SelectItem value="mock">本地模拟数据</SelectItem><SelectItem value="binance-download">交换所适配器下载</SelectItem></SelectContent></Select></div></div>
                <div className="grid gap-5 sm:grid-cols-2"><div className="grid gap-2"><Label htmlFor="startDate">开始日期</Label><Input id="startDate" type="date" {...form.register('startDate')} /></div><div className="grid gap-2"><Label htmlFor="endDate">结束日期</Label><Input id="endDate" type="date" {...form.register('endDate')} /><FieldError message={form.formState.errors.endDate?.message} /></div></div>
                <div className="rounded-xl border bg-muted/20 p-4"><p className="text-xs font-medium text-muted-foreground">数据宇宙</p><div className="mt-3 flex flex-wrap gap-2">{symbols.map((symbol) => <Badge key={symbol} variant="secondary" className="font-mono">{symbol}</Badge>)}</div></div>
              </> : null}

              {step === 2 ? <>
                <div className="grid gap-5 sm:grid-cols-2"><div className="grid gap-2"><Label htmlFor="initialCapital">初始资金</Label><Input id="initialCapital" type="number" step="100" {...form.register('initialCapital')} /><FieldError message={form.formState.errors.initialCapital?.message} /></div><div className="grid gap-2"><Label htmlFor="leverage">策略杠杆</Label><Input id="leverage" type="number" min="1" max="125" {...form.register('leverage')} /></div></div>
                <Separator />
                <div className="grid gap-5 sm:grid-cols-3"><div className="grid gap-2"><Label htmlFor="makerFee">Maker 费率</Label><Input id="makerFee" type="number" step="0.0001" {...form.register('makerFee')} /></div><div className="grid gap-2"><Label htmlFor="takerFee">Taker 费率</Label><Input id="takerFee" type="number" step="0.0001" {...form.register('takerFee')} /></div><div className="grid gap-2"><Label htmlFor="slippage">固定滑点</Label><Input id="slippage" type="number" step="0.0001" {...form.register('slippage')} /></div></div>
                <div className="grid gap-2"><Label htmlFor="maxDrawdown">最大回撤停止比例</Label><Input id="maxDrawdown" type="number" min="0" max="1" step="0.01" {...form.register('maxDrawdown')} /><p className="text-xs text-muted-foreground">风控由运行时执行；前端无法覆盖服务端安全上限。</p></div>
              </> : null}

              {step === 3 ? <div className="space-y-5">
                <div className="grid gap-4 sm:grid-cols-2"><Review label="策略" value={values.strategyMode === 'script' ? values.scriptName : selectedStrategy?.name || values.strategyId || '未选择'} /><Review label="数据宇宙" value={symbols.join(' · ')} /><Review label="周期与区间" value={`${values.interval} · ${values.startDate} → ${values.endDate}`} /><Review label="初始资金" value={`${values.initialCapital.toLocaleString('zh-CN')} USDT`} /><Review label="手续费" value={`Maker ${values.makerFee} · Taker ${values.takerFee}`} /><Review label="风控" value={`最大回撤 ${values.maxDrawdown} · 杠杆 ${values.leverage}x`} /></div>
                <Alert><Check className="size-4" /><AlertTitle>提交后生成不可变实验快照</AlertTitle><AlertDescription>任务运行、报告和重新运行都引用同一组参数，便于审计和复现。</AlertDescription></Alert>
              </div> : null}
            </CardContent>
            <div className="flex items-center justify-between border-t px-6 py-4"><Button type="button" variant="ghost" disabled={step === 0} onClick={() => setStep(step - 1)}><ArrowLeft className="size-4" />上一步</Button>{step < 3 ? <Button type="button" onClick={next}>下一步<ArrowRight className="size-4" /></Button> : <Button type="submit" disabled={createTask.isPending}>{createTask.isPending ? '创建中…' : '创建自动任务'}<FlaskConical className="size-4" /></Button>}</div>
          </Card>
        </form>
      </div>
    </div>
  )
}

function Review({ label, value }: { label: string; value: string }) {
  return <div className="rounded-xl border bg-muted/20 p-4"><p className="text-xs text-muted-foreground">{label}</p><p className="mt-2 text-sm font-medium">{value}</p></div>
}
