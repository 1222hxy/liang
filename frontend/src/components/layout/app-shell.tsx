import { Menu, ShieldCheck } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link, NavLink, Outlet, useLocation } from 'react-router-dom'
import { isNavigationItemActive, navigationForPath, navigationItems, navigationSections } from '@/app/navigation'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { ScrollArea } from '@/components/ui/scroll-area'
import { Sheet, SheetContent, SheetTitle, SheetTrigger } from '@/components/ui/sheet'
import { cn } from '@/lib/utils'
import { ThemeToggle } from './theme-toggle'

function Brand() {
  return (
    <NavLink to="/overview" className="flex items-center gap-3 rounded-xl focus-visible:outline-2 focus-visible:outline-ring">
      <span className="relative grid size-9 place-items-center overflow-hidden rounded-xl bg-primary text-primary-foreground shadow-sm shadow-primary/25">
        <span className="absolute size-5 rotate-45 rounded-[0.3rem] border border-current/50" />
        <span className="absolute size-2 rounded-full bg-current" />
      </span>
      <span className="min-w-0">
        <strong className="block text-[0.94rem] leading-5 font-semibold tracking-[-0.02em]">LiangQuant</strong>
        <small className="block truncate text-[0.69rem] text-muted-foreground">Quant Research Workbench</small>
      </span>
    </NavLink>
  )
}

function Navigation({ onNavigate }: { onNavigate?: () => void }) {
  const location = useLocation()

  return (
    <nav className="space-y-5" aria-label="主导航">
      {navigationSections.map((section) => (
        <div key={section.id}>
          <p className="px-3 pb-1.5 text-[0.65rem] font-semibold text-muted-foreground uppercase">{section.label}</p>
          <div className="space-y-1">
            {navigationItems.filter((item) => item.section === section.id).map((item) => {
              const Icon = item.icon
              const active = isNavigationItemActive(item, location.pathname)
              return (
                <Link
                  key={item.path}
                  to={item.path}
                  onClick={onNavigate}
                  aria-current={active ? 'page' : undefined}
                  className={cn(
                    'group flex min-h-10 items-center gap-3 rounded-lg px-3 text-sm font-medium transition-colors',
                    'text-sidebar-foreground/65 hover:bg-sidebar-accent/65 hover:text-sidebar-accent-foreground',
                    active && 'bg-sidebar-accent text-sidebar-accent-foreground ring-1 ring-sidebar-border',
                  )}
                >
                  <Icon className={cn('size-[1.05rem] shrink-0', active ? 'text-primary' : 'text-muted-foreground')} />
                  <span className="flex-1">{item.title}</span>
                  {active ? <span className="size-1.5 rounded-full bg-primary" aria-hidden="true" /> : null}
                </Link>
              )
            })}
          </div>
        </div>
      ))}
    </nav>
  )
}

function SidebarContent({ onNavigate }: { onNavigate?: () => void }) {
  return (
    <div className="flex h-full flex-col">
      <div className="px-5 py-5"><Brand /></div>
      <ScrollArea className="min-h-0 flex-1 px-3 pt-2">
        <Navigation onNavigate={onNavigate} />
      </ScrollArea>
      <div className="mx-4 mb-4 border-t border-sidebar-border pt-4">
        <div className="flex items-center gap-2 text-xs">
          <ShieldCheck className="size-4 text-primary" />
          <span className="font-medium">Demo</span>
          <span className="ml-auto text-muted-foreground">实盘关闭</span>
        </div>
      </div>
    </div>
  )
}

export function AppShell() {
  const location = useLocation()
  const page = navigationForPath(location.pathname)
  const [mobileOpen, setMobileOpen] = useState(false)

  useEffect(() => {
    window.scrollTo({ top: 0, behavior: 'instant' })
  }, [location.pathname])

  return (
    <div className="min-h-screen bg-background text-foreground">
      <aside className="fixed inset-y-0 left-0 z-30 hidden w-64 border-r border-sidebar-border bg-sidebar/95 backdrop-blur-xl lg:block">
        <SidebarContent />
      </aside>

      <div className="min-h-screen lg:pl-64">
        <header className="sticky top-0 z-20 flex h-16 items-center gap-3 border-b bg-background/82 px-4 backdrop-blur-xl sm:px-6 lg:px-8">
          <Sheet open={mobileOpen} onOpenChange={setMobileOpen}>
            <SheetTrigger asChild>
              <Button variant="ghost" size="icon" className="lg:hidden" aria-label="打开导航"><Menu className="size-5" /></Button>
            </SheetTrigger>
            <SheetContent side="left" className="w-[min(19rem,88vw)] border-sidebar-border bg-sidebar p-0">
              <SheetTitle className="sr-only">主导航</SheetTitle>
              <SidebarContent onNavigate={() => setMobileOpen(false)} />
            </SheetContent>
          </Sheet>

          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-semibold tracking-[-0.015em]">{page.title}</p>
            <p className="hidden truncate text-[0.69rem] text-muted-foreground sm:block">{page.description}</p>
          </div>

          <Badge variant="outline" className="hidden gap-1.5 font-normal sm:inline-flex">
            <span className="size-1.5 rounded-full bg-warning" />自动化研究
          </Badge>
          <ThemeToggle />
        </header>

        <main className="mx-auto w-full max-w-[104rem] px-4 py-4 sm:px-6 sm:py-5 lg:px-9 lg:py-6">
          <Outlet />
        </main>
      </div>
    </div>
  )
}
