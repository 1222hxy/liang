import { render, screen } from '@testing-library/react'
import { Activity } from 'lucide-react'
import { describe, expect, it } from 'vitest'
import themeCss from '@/index.css?raw'
import { PageHeader } from './page-header'
import { SectionToolbar } from './section-toolbar'
import { StatTile } from './stat-tile'
import { WorkspacePage } from './workspace-page'

describe('workspace layout primitives', () => {
  it('renders a compact, accessible page summary', () => {
    const { container } = render(
      <WorkspacePage>
        <PageHeader title="量化总览" meta="本地回测" actions={<button type="button">新建实验</button>} />
        <SectionToolbar title="研究状态" actions={<button type="button">刷新</button>} />
        <StatTile icon={Activity} label="运行任务" value="3" hint="自动回测与验证任务" />
      </WorkspacePage>,
    )

    expect(container.querySelector('[data-slot="workspace-page"]')).toHaveClass('gap-[var(--page-gap)]')
    expect(screen.getByRole('heading', { name: '量化总览' })).toHaveClass('text-xl')
    expect(screen.getByText('本地回测')).toHaveClass('text-xs')
    expect(screen.getByRole('heading', { name: '研究状态' })).toBeInTheDocument()
    expect(container.querySelector('[data-slot="page-header-actions"]')).toHaveClass('w-full', 'sm:w-auto')
    expect(container.querySelector('[data-slot="section-toolbar-actions"]')).toHaveClass('w-full', 'sm:w-auto')
    expect(container.querySelector('[data-stat-tile]')).toHaveClass('min-h-[var(--stat-height)]')
    expect(screen.getByText('自动回测与验证任务')).toHaveClass('sr-only')
  })

  it('defines different comfortable and compact density dimensions', () => {
    const root = themeCss.match(/:root\s*\{([^}]*)\}/)?.[1] ?? ''
    const compact = themeCss.match(/\[data-density="compact"\]\s*\{([^}]*)\}/)?.[1] ?? ''

    expect(root).toContain('--stat-height: 5.5rem')
    expect(root).toContain('--table-row-height: 2.75rem')
    expect(compact).toContain('--stat-height: 4.5rem')
    expect(compact).toContain('--table-row-height: 2.375rem')
    expect(compact).toContain('--card-padding: 0.75rem')
  })
})
