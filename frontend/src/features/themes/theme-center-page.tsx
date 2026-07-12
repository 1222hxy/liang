import { Check, Monitor, Moon, Palette, RotateCcw, Sparkles, Sun } from 'lucide-react'
import { useTheme } from 'next-themes'
import { PageHeader } from '@/components/layout/page-header'
import { type DensityName, type PaletteName, type RadiusName, useThemePreferences } from '@/app/theme-preferences'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Switch } from '@/components/ui/switch'
import { cn } from '@/lib/utils'

const palettes: Array<{ id: PaletteName; name: string; description: string; colors: string[] }> = [
  { id: 'financial', name: '金融绿', description: '稳健、克制，适合量化研究与风险状态。', colors: ['#0e8b60', '#dff4e9', '#1d2922'] },
  { id: 'graphite', name: '石墨', description: '最接近 OpenAI 官网的纯中性产品语言。', colors: ['#30343b', '#eceeef', '#111318'] },
  { id: 'ocean', name: '海蓝', description: '强调数据、基础设施与运行状态。', colors: ['#3278cf', '#dfeeff', '#1a2a3a'] },
  { id: 'violet', name: '研究紫', description: '强调策略实验、验证和模型分析。', colors: ['#7956c8', '#ede6fb', '#2b2138'] },
  { id: 'amber', name: '琥珀', description: '温暖而理性，适合任务和审计场景。', colors: ['#b77916', '#faedcf', '#342713'] },
]

export function ThemeCenterPage() {
  const { theme, setTheme } = useTheme()
  const preferences = useThemePreferences()

  return (
    <div className="space-y-8">
      <PageHeader eyebrow="Personalization" title="主题中心" description="选择外观模式、语义主色、圆角和界面密度。主题只改变视觉表达，不改变数据含义、安全门或运行行为。" actions={<Button variant="outline" onClick={preferences.reset}><RotateCcw className="size-4" />恢复默认</Button>} />

      <section className="grid gap-5 xl:grid-cols-[minmax(0,1fr)_24rem]">
        <div className="space-y-5">
          <Card className="shadow-none"><CardHeader><CardTitle className="text-base">外观模式</CardTitle><CardDescription>选择亮色、暗色或跟随操作系统</CardDescription></CardHeader><CardContent className="grid gap-3 sm:grid-cols-3">{[
            { id: 'light', name: '亮色', icon: Sun },
            { id: 'dark', name: '暗色', icon: Moon },
            { id: 'system', name: '跟随系统', icon: Monitor },
          ].map((item) => { const Icon = item.icon; const active = (theme || 'system') === item.id; return <button key={item.id} type="button" onClick={() => setTheme(item.id)} className={cn('flex items-center gap-3 rounded-xl border p-4 text-left transition-colors hover:bg-muted/60', active && 'border-primary bg-primary/[0.055] ring-1 ring-primary/20')}><span className="grid size-9 place-items-center rounded-lg bg-muted"><Icon className="size-4" /></span><span className="flex-1 text-sm font-medium">{item.name}</span>{active ? <Check className="size-4 text-primary" /> : null}</button> })}</CardContent></Card>

          <Card className="shadow-none"><CardHeader><CardTitle className="flex items-center gap-2 text-base"><Palette className="size-4 text-primary" />色彩方案</CardTitle><CardDescription>整套替换页面底色、侧栏、卡片、弹层、边框与强调色；盈亏等语义色保持统一含义</CardDescription></CardHeader><CardContent className="grid gap-3 md:grid-cols-2">{palettes.map((item) => { const active = preferences.palette === item.id; return <button key={item.id} type="button" onClick={() => preferences.setPalette(item.id)} className={cn('rounded-xl border p-4 text-left transition-all hover:-translate-y-0.5 hover:bg-muted/40', active && 'border-primary bg-primary/[0.045] ring-1 ring-primary/20')}><div className="flex items-start justify-between gap-4"><div className="flex gap-1.5">{item.colors.map((color) => <span key={color} className="size-5 rounded-full border border-black/10" style={{ backgroundColor: color }} />)}</div>{active ? <Badge className="gap-1"><Check className="size-3" />当前</Badge> : null}</div><p className="mt-4 text-sm font-semibold">{item.name}</p><p className="mt-2 text-xs leading-5 text-muted-foreground">{item.description}</p></button> })}</CardContent></Card>

          <Card className="shadow-none"><CardHeader><CardTitle className="text-base">界面细节</CardTitle><CardDescription>控制圆角、信息密度和动画偏好</CardDescription></CardHeader><CardContent className="space-y-6"><PreferenceGroup label="圆角风格" values={[['precise','精确'],['balanced','平衡'],['soft','柔和']]} active={preferences.radius} onChange={(value) => preferences.setRadius(value as RadiusName)} /><PreferenceGroup label="界面密度" values={[['comfortable','舒适'],['compact','紧凑']]} active={preferences.density} onChange={(value) => preferences.setDensity(value as DensityName)} /><div className="flex items-center justify-between gap-5 rounded-xl border p-4"><div><p className="text-sm font-medium">减少动画</p><p className="mt-1 text-xs text-muted-foreground">关闭大部分过渡和循环动画</p></div><Switch checked={preferences.reduceMotion} onCheckedChange={preferences.setReduceMotion} /></div></CardContent></Card>
        </div>

        <aside className="xl:sticky xl:top-24 xl:self-start">
          <Card className="overflow-hidden shadow-none"><div className="surface-grid border-b bg-muted/25 p-6"><div className="rounded-2xl border bg-card p-5 shadow-sm"><div className="flex items-center justify-between"><span className="grid size-9 place-items-center rounded-xl bg-primary text-primary-foreground"><Sparkles className="size-4" /></span><Badge variant="secondary">Preview</Badge></div><h3 className="mt-8 text-2xl font-medium tracking-[-0.04em]">策略研究</h3><p className="mt-2 text-sm leading-6 text-muted-foreground">干净、克制且以证据为中心的量化界面。</p><div className="mt-6 grid grid-cols-2 gap-3"><div className="rounded-xl border p-3"><p className="text-xs text-muted-foreground">稳健性</p><p className="numeric mt-2 text-lg font-medium text-primary">82.4</p></div><div className="rounded-xl border p-3"><p className="text-xs text-muted-foreground">风险状态</p><p className="mt-2 text-sm font-medium text-success">正常</p></div></div><Button className="mt-5 w-full">创建实验</Button></div></div><CardHeader><CardTitle className="text-base">实时预览</CardTitle><CardDescription>所有修改立即应用并自动保存到当前浏览器。</CardDescription></CardHeader></Card>
        </aside>
      </section>
    </div>
  )
}

function PreferenceGroup({ label, values, active, onChange }: { label: string; values: string[][]; active: string; onChange: (value: string) => void }) { return <div><p className="mb-3 text-sm font-medium">{label}</p><div className="grid gap-2 sm:grid-cols-3">{values.map(([id, name]) => <Button key={id} type="button" variant={active === id ? 'default' : 'outline'} onClick={() => onChange(id)}>{name}</Button>)}</div></div> }
