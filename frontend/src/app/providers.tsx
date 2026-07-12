import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ThemeProvider, useTheme } from 'next-themes'
import { type PropsWithChildren, useEffect, useState } from 'react'
import { Toaster } from '@/components/ui/sonner'
import { TooltipProvider } from '@/components/ui/tooltip'
import { ThemePreferencesProvider, useThemePreferences } from './theme-preferences'

function BrowserThemeColor() {
  const { resolvedTheme } = useTheme()
  const { palette } = useThemePreferences()

  useEffect(() => {
    const frame = window.requestAnimationFrame(() => {
      const meta = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]')
      const background = window.getComputedStyle(document.documentElement).getPropertyValue('--background').trim()
      if (meta && background) meta.content = background
    })
    return () => window.cancelAnimationFrame(frame)
  }, [palette, resolvedTheme])

  return null
}

export function AppProviders({ children }: PropsWithChildren) {
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            staleTime: 30_000,
            retry: (failureCount, error) => {
              const status = error instanceof Error && 'status' in error ? Number(error.status) : 0
              if (status >= 400 && status < 500) return false
              return failureCount < 2
            },
            refetchOnWindowFocus: false,
          },
          mutations: { retry: false },
        },
      }),
  )

  return (
    <ThemeProvider attribute="class" defaultTheme="system" enableSystem disableTransitionOnChange>
      <ThemePreferencesProvider>
        <BrowserThemeColor />
        <QueryClientProvider client={queryClient}>
          <TooltipProvider delayDuration={300}>
            {children}
            <Toaster richColors position="top-right" />
          </TooltipProvider>
        </QueryClientProvider>
      </ThemePreferencesProvider>
    </ThemeProvider>
  )
}
