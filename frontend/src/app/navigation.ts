import {
  BarChart3,
  BrainCircuit,
  Database,
  FlaskConical,
  LayoutDashboard,
  ListChecks,
  Palette,
  Settings2,
  ShieldCheck,
  type LucideIcon,
} from 'lucide-react'

export interface NavigationItem {
  title: string
  description: string
  path: string
  icon: LucideIcon
  accent: 'green' | 'blue' | 'violet' | 'amber' | 'neutral'
  section: 'research' | 'system'
}

export const navigationItems: NavigationItem[] = [
  {
    title: '量化总览',
    description: '系统健康、研究进度与最近结果',
    path: '/overview',
    icon: LayoutDashboard,
    accent: 'green',
    section: 'research',
  },
  {
    title: '策略中心',
    description: '策略能力、参数与实验入口',
    path: '/strategies',
    icon: BrainCircuit,
    accent: 'violet',
    section: 'research',
  },
  {
    title: '回测实验',
    description: '配置并运行可复现的量化实验',
    path: '/experiments/new',
    icon: FlaskConical,
    accent: 'green',
    section: 'research',
  },
  {
    title: '数据中心',
    description: '数据集、质量与采集状态',
    path: '/data',
    icon: Database,
    accent: 'blue',
    section: 'research',
  },
  {
    title: '任务中心',
    description: '自动任务、进度、日志与结果',
    path: '/tasks',
    icon: ListChecks,
    accent: 'amber',
    section: 'research',
  },
  {
    title: '报告中心',
    description: '绩效、风险、验证与执行审计',
    path: '/reports',
    icon: BarChart3,
    accent: 'blue',
    section: 'research',
  },
  {
    title: '风险工作区',
    description: '状态、预算、决定与保护审计',
    path: '/risk',
    icon: ShieldCheck,
    accent: 'amber',
    section: 'research',
  },
  {
    title: '系统设置',
    description: '显示偏好、连接与安全状态',
    path: '/settings',
    icon: Settings2,
    accent: 'neutral',
    section: 'system',
  },
  {
    title: '主题中心',
    description: '外观模式、色彩与界面密度',
    path: '/themes',
    icon: Palette,
    accent: 'violet',
    section: 'system',
  },
]

export const navigationSections = [
  { id: 'research', label: '研究' },
  { id: 'system', label: '系统' },
] as const

export function isNavigationItemActive(item: NavigationItem, pathname: string): boolean {
  const routePath = pathname.split(/[?#]/, 1)[0].replace(/\/+$/, '') || '/'
  if (item.path === '/experiments/new') {
    return routePath.startsWith('/experiments/')
  }
  return routePath === item.path || routePath.startsWith(`${item.path}/`)
}

export function navigationForPath(pathname: string): NavigationItem {
  return navigationItems.find((item) => isNavigationItemActive(item, pathname)) ?? navigationItems[0]
}
