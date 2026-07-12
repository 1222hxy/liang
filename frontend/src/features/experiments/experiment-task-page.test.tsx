import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ExperimentTaskPage } from './experiment-task-page'

const mocks = vi.hoisted(() => ({
  refetch: vi.fn(),
  useBacktestStatusQuery: vi.fn(),
  useCancelBacktestMutation: vi.fn(),
  watchBacktestEvents: vi.fn(),
}))

vi.mock('@/lib/api', () => ({
  backtestEventKey: (event: { type: string; timestamp: string }) => `${event.type}:${event.timestamp}`,
  useBacktestStatusQuery: mocks.useBacktestStatusQuery,
  useCancelBacktestMutation: mocks.useCancelBacktestMutation,
  watchBacktestEvents: mocks.watchBacktestEvents,
}))

vi.mock('recharts', () => ({
  Line: () => null,
  LineChart: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  ResponsiveContainer: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  Tooltip: () => null,
  YAxis: () => null,
}))

describe('ExperimentTaskPage', () => {
  beforeEach(() => {
    mocks.refetch.mockReset().mockResolvedValue({ data: { status: 'simulating' } })
    mocks.useBacktestStatusQuery.mockReturnValue({
      data: { backtestId: 'bt_test', message: 'simulating', processedBars: 45, progress: 45, reportPath: '', status: 'simulating', totalBars: 100 },
      error: null,
      refetch: mocks.refetch,
    })
    mocks.useCancelBacktestMutation.mockReturnValue({ isPending: false, mutateAsync: vi.fn() })
    mocks.watchBacktestEvents.mockImplementation(async (_taskId: string, options: { onEvent: (event: unknown) => void; onStateChange: (state: unknown) => void }) => {
      options.onStateChange({ attempt: 0, phase: 'open' })
      for (let index = 0; index < 205; index += 1) {
        options.onEvent({ backtestId: 'bt_test', level: 'info', message: `event ${index}`, timestamp: `2026-07-12T10:${String(index).padStart(3, '0')}:00Z`, type: 'log' })
      }
    })
  })

  it('caps retained events and keeps the task-center return path', async () => {
    render(<MemoryRouter initialEntries={['/experiments/bt_test']}><Routes><Route path="/experiments/:taskId" element={<ExperimentTaskPage />} /></Routes></MemoryRouter>)

    expect(await screen.findByText('200 / 200')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '任务中心' })).toHaveAttribute('href', '/tasks')
    expect(mocks.watchBacktestEvents).toHaveBeenCalledTimes(1)
    expect(screen.queryByText('event 0')).not.toBeInTheDocument()
    expect(screen.getByText('event 204')).toBeInTheDocument()
  })
})
