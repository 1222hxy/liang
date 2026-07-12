import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { TasksPage } from './tasks-page'

const mocks = vi.hoisted(() => ({
  cancel: vi.fn(),
  delete: vi.fn(),
  useBacktestsQuery: vi.fn(),
  useCancelBacktestMutation: vi.fn(),
  useDeleteBacktestMutation: vi.fn(),
}))

vi.mock('@/lib/api', () => ({
  useBacktestsQuery: mocks.useBacktestsQuery,
  useCancelBacktestMutation: mocks.useCancelBacktestMutation,
  useDeleteBacktestMutation: mocks.useDeleteBacktestMutation,
}))

describe('TasksPage', () => {
  beforeEach(() => {
    mocks.cancel.mockReset().mockResolvedValue({})
    mocks.delete.mockReset().mockResolvedValue({})
    mocks.useBacktestsQuery.mockReturnValue({
      data: {
        items: [
          { backtestId: 'bt_running', createdAt: 1_700_000_000, message: 'simulating', progress: 45, reportPath: '', status: 'simulating' },
          { backtestId: 'bt_complete', createdAt: 1_700_000_100, message: 'completed', progress: 100, reportPath: 'report.json', status: 'completed' },
        ],
      },
      error: null,
      isFetching: false,
      isLoading: false,
      refetch: vi.fn(),
    })
    mocks.useCancelBacktestMutation.mockReturnValue({ isPending: false, mutateAsync: mocks.cancel })
    mocks.useDeleteBacktestMutation.mockReturnValue({ isPending: false, mutateAsync: mocks.delete })
  })

  it('links every task to monitoring and keeps cancel separate from confirmed deletion', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter><TasksPage /></MemoryRouter>)

    expect(screen.getByRole('link', { name: 'bt_running' })).toHaveAttribute('href', '/experiments/bt_running')
    expect(screen.getByRole('link', { name: 'bt_complete' })).toHaveAttribute('href', '/experiments/bt_complete')

    await user.click(screen.getByRole('button', { name: '取消任务 bt_running' }))
    expect(mocks.cancel).toHaveBeenCalledWith('bt_running')
    expect(mocks.delete).not.toHaveBeenCalled()

    await user.click(screen.getByRole('button', { name: '删除任务 bt_complete' }))
    expect(await screen.findByRole('alertdialog')).toHaveTextContent('关联报告不会随任务记录一并删除')
    await user.click(screen.getByRole('button', { name: '取消' }))
    expect(mocks.delete).not.toHaveBeenCalled()

    await user.click(screen.getByRole('button', { name: '删除任务 bt_complete' }))
    await user.click(screen.getByRole('button', { name: '确认删除' }))
    expect(mocks.delete).toHaveBeenCalledTimes(1)
    expect(mocks.delete).toHaveBeenCalledWith('bt_complete')
  })
})
