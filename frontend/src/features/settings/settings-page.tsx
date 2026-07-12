import {
  ArrowRight,
  Database,
  Info,
  LockKeyhole,
  MonitorCog,
  ShieldCheck,
  SlidersHorizontal,
} from 'lucide-react'
import { useTheme } from 'next-themes'
import { Link } from 'react-router-dom'
import { useThemePreferences } from '@/app/theme-preferences'
import { PageHeader } from '@/components/layout/page-header'
import { WorkspacePage } from '@/components/layout/workspace-page'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { useHealthQuery } from '@/lib/api'

function booleanLabel(value: boolean | undefined) {
  if (value === undefined) return '—'
  return value ? '已就绪' : '未就绪'
}

export function SettingsPage() {
  const { theme, setTheme } = useTheme()
  const preferences = useThemePreferences()
  const health = useHealthQuery()
  const configuredApi = String(import.meta.env.VITE_API_BASE_URL ?? '').trim()
  const serviceDetail = health.data?.detail || (health.isError ? '健康检查请求失败' : '—')

  return (
    <WorkspacePage>
      <PageHeader
        title="系统设置"
        actions={(
          <Button variant="outline" asChild>
            <Link to="/themes">打开主题中心<ArrowRight data-icon="inline-end" /></Link>
          </Button>
        )}
      />

      <Alert>
        <Info className="size-4" />
        <AlertTitle>客户端不保存交易凭据</AlertTitle>
        <AlertDescription>
          API Key、Secret、主网地址与 Live 授权均由服务端和交易所适配层管理。浏览器设置无法开启实盘。
        </AlertDescription>
      </Alert>

      <section className="grid gap-[var(--section-gap)] xl:grid-cols-2">
        <Card className="shadow-none">
          <CardHeader>
            <div className="flex items-center gap-2">
              <MonitorCog className="size-4 text-primary" />
              <CardTitle className="text-base">界面偏好</CardTitle>
            </div>
            <CardDescription>仅保存在当前浏览器中的显示设置</CardDescription>
          </CardHeader>
          <CardContent className="space-y-[var(--section-gap)]">
            <div className="grid max-w-sm gap-2">
              <Label htmlFor="theme">明暗模式</Label>
              <Select value={theme || 'system'} onValueChange={setTheme}>
                <SelectTrigger id="theme"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="system">跟随系统</SelectItem>
                  <SelectItem value="light">亮色</SelectItem>
                  <SelectItem value="dark">暗色</SelectItem>
                </SelectContent>
              </Select>
            </div>
            <div className="flex items-center justify-between gap-5 rounded-xl border p-[var(--card-padding)]">
              <div>
                <Label htmlFor="reduced-motion">减少动画</Label>
                <p className="mt-1 text-xs text-muted-foreground">关闭大部分过渡和循环动画</p>
              </div>
              <Switch
                id="reduced-motion"
                checked={preferences.reduceMotion}
                onCheckedChange={preferences.setReduceMotion}
              />
            </div>
          </CardContent>
        </Card>

        <Card className="shadow-none">
          <CardHeader>
            <div className="flex items-center gap-2">
              <Database className="size-4 text-info" />
              <CardTitle className="text-base">服务连接</CardTitle>
            </div>
            <CardDescription>由部署环境注入的量化服务信息</CardDescription>
          </CardHeader>
          <CardContent>
            <dl className="grid gap-x-6 gap-y-3 text-sm sm:grid-cols-2">
              <ServiceFact label="连接策略" value={configuredApi ? '外部 API Base URL' : '当前同源'} />
              <div className="flex items-center justify-between gap-4 border-b pb-3 sm:col-span-2">
                <dt className="text-muted-foreground">服务状态</dt>
                <dd>
                  <Badge variant={health.data?.status === 'ok' ? 'default' : 'secondary'}>
                    {health.isLoading ? '检查中' : health.data?.status || '不可用'}
                  </Badge>
                </dd>
              </div>
              <ServiceFact label="运行模式" value={health.data?.mode?.toUpperCase() || '—'} />
              <ServiceFact label="部署环境" value={health.data?.environment || '—'} />
              <ServiceFact label="交易所适配器" value={health.data?.venue || '—'} />
              <ServiceFact label="适配器状态" value={booleanLabel(health.data?.adapterReady)} />
              <ServiceFact label="API Key" value={booleanLabel(health.data?.credentials.apiKey)} />
              <ServiceFact label="API Secret" value={booleanLabel(health.data?.credentials.apiSecret)} />
              <ServiceFact label="服务说明" value={serviceDetail} className="sm:col-span-2" />
            </dl>
          </CardContent>
        </Card>

        <Card className="shadow-none xl:col-span-2">
          <CardHeader>
            <div className="flex items-center gap-2">
              <ShieldCheck className="size-4 text-success" />
              <CardTitle className="text-base">安全门</CardTitle>
            </div>
            <CardDescription>浏览器只显示状态，执行授权始终由服务端控制</CardDescription>
          </CardHeader>
          <CardContent className="grid gap-[var(--section-gap)] md:grid-cols-3">
            <SafetyFact icon={LockKeyhole} title="Live 默认关闭" fact="前端无 Live 开关或确认令牌。" />
            <SafetyFact icon={SlidersHorizontal} title="风险限制后端执行" fact="敞口、回撤与熔断不可绕过。" />
            <SafetyFact icon={Database} title="适配器边界可替换" fact="上层界面不绑定单一交易所。" />
          </CardContent>
        </Card>
      </section>
    </WorkspacePage>
  )
}

function ServiceFact({ label, value, className = '' }: { label: string; value: string; className?: string }) {
  return (
    <div className={`flex min-w-0 items-center justify-between gap-4 border-b pb-3 ${className}`}>
      <dt className="shrink-0 text-muted-foreground">{label}</dt>
      <dd className="min-w-0 truncate text-right font-medium" title={value}>{value}</dd>
    </div>
  )
}

function SafetyFact({
  icon: Icon,
  title,
  fact,
}: {
  icon: typeof LockKeyhole
  title: string
  fact: string
}) {
  return (
    <div className="rounded-xl border bg-muted/20 p-[var(--card-padding)]">
      <div className="flex items-center gap-2">
        <Icon className="size-4 text-success" />
        <p className="text-sm font-medium">{title}</p>
      </div>
      <p className="mt-2 text-xs text-muted-foreground">{fact}</p>
    </div>
  )
}
