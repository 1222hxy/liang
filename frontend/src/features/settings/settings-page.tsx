import { Database, Info, LockKeyhole, MonitorCog, ShieldCheck, SlidersHorizontal } from 'lucide-react'
import { useTheme } from 'next-themes'
import { PageHeader } from '@/components/layout/page-header'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { useHealthQuery } from '@/lib/api'

export function SettingsPage() {
  const { theme, setTheme } = useTheme()
  const health = useHealthQuery()
  const configuredApi = String(import.meta.env.VITE_API_BASE_URL ?? '').trim()

  return (
    <div className="space-y-8">
      <PageHeader eyebrow="Preferences & safety" title="系统设置" description="管理本地显示偏好，检查服务连接和安全状态。主机与端口完全由外部运行配置决定，不在前端固化。" />

      <Alert><Info className="size-4" /><AlertTitle>客户端不保存交易凭据</AlertTitle><AlertDescription>API Key、Secret、主网地址与 Live 授权均由服务端和交换所适配层管理。浏览器设置无法开启实盘。</AlertDescription></Alert>

      <section className="grid gap-5 xl:grid-cols-2">
        <Card className="shadow-none"><CardHeader><div className="flex items-center gap-2"><MonitorCog className="size-4 text-primary" /><CardTitle className="text-base">界面偏好</CardTitle></div><CardDescription>仅保存在当前浏览器中的显示设置</CardDescription></CardHeader><CardContent className="space-y-6">
          <div className="grid gap-2"><Label htmlFor="theme">主题</Label><Select value={theme || 'system'} onValueChange={setTheme}><SelectTrigger id="theme"><SelectValue /></SelectTrigger><SelectContent><SelectItem value="system">跟随系统</SelectItem><SelectItem value="light">亮色</SelectItem><SelectItem value="dark">暗色</SelectItem></SelectContent></Select></div>
          <div className="grid gap-2"><Label htmlFor="number-format">数字格式</Label><Select defaultValue="zh-CN"><SelectTrigger id="number-format"><SelectValue /></SelectTrigger><SelectContent><SelectItem value="zh-CN">中文分组格式</SelectItem><SelectItem value="en-US">国际数字格式</SelectItem></SelectContent></Select></div>
          <div className="flex items-center justify-between gap-5 rounded-xl border p-4"><div><Label htmlFor="reduced-motion">减少动画</Label><p className="mt-1 text-xs text-muted-foreground">降低进度和页面切换动画</p></div><Switch id="reduced-motion" /></div>
        </CardContent></Card>

        <Card className="shadow-none"><CardHeader><div className="flex items-center gap-2"><Database className="size-4 text-info" /><CardTitle className="text-base">服务连接</CardTitle></div><CardDescription>由部署环境注入的量化服务信息</CardDescription></CardHeader><CardContent className="space-y-4">
          <div className="flex items-center justify-between gap-4 border-b pb-4"><span className="text-sm text-muted-foreground">连接策略</span><span className="text-sm font-medium">{configuredApi ? '外部 API Base URL' : '当前同源'}</span></div>
          <div className="flex items-center justify-between gap-4 border-b pb-4"><span className="text-sm text-muted-foreground">服务状态</span><Badge variant={health.data?.status === 'ok' ? 'default' : 'secondary'}>{health.isLoading ? '检查中' : health.data?.status || '不可用'}</Badge></div>
          <div className="flex items-center justify-between gap-4 border-b pb-4"><span className="text-sm text-muted-foreground">运行模式</span><span className="text-sm font-medium uppercase">{health.data?.mode || '—'}</span></div>
          <div className="flex items-center justify-between gap-4"><span className="text-sm text-muted-foreground">适配器</span><span className="text-sm font-medium">{health.data?.venue || '—'}</span></div>
        </CardContent></Card>

        <Card className="shadow-none xl:col-span-2"><CardHeader><div className="flex items-center gap-2"><ShieldCheck className="size-4 text-success" /><CardTitle className="text-base">安全门</CardTitle></div><CardDescription>自动化运行能力必须由服务端授权</CardDescription></CardHeader><CardContent className="grid gap-4 md:grid-cols-3">
          <div className="rounded-xl border bg-muted/20 p-4"><LockKeyhole className="size-4 text-success" /><p className="mt-3 text-sm font-medium">Live 默认关闭</p><p className="mt-2 text-xs leading-5 text-muted-foreground">前端没有主网开关，也不能生成 Live 确认令牌。</p></div>
          <div className="rounded-xl border bg-muted/20 p-4"><SlidersHorizontal className="size-4 text-violet" /><p className="mt-3 text-sm font-medium">风险参数由后端执行</p><p className="mt-2 text-xs leading-5 text-muted-foreground">敞口、回撤、频率和熔断限制不能由浏览器绕过。</p></div>
          <div className="rounded-xl border bg-muted/20 p-4"><Database className="size-4 text-info" /><p className="mt-3 text-sm font-medium">适配器可替换</p><p className="mt-2 text-xs leading-5 text-muted-foreground">上层页面只消费通用能力与元数据，不把某个交易所固化为产品结构。</p></div>
        </CardContent></Card>
      </section>
    </div>
  )
}
