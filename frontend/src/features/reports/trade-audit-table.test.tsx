import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { TradeAuditTable, tradePageSize } from './trade-audit-table'

describe('TradeAuditTable', () => {
  it('paginates large audits and resets paging when filters change', async () => {
    const user = userEvent.setup()
    const trades = Array.from({ length: 121 }, (_, index) => ({
      direction: index % 2 ? 'SHORT' : 'LONG',
      entryPrice: 100 + index,
      exitPrice: 101 + index,
      exitReason: index % 2 ? 'Target reached' : 'Stop loss',
      pnl: index % 2 ? 5 : -3,
      quantity: 1,
      tradeId: index + 1,
    }))
    render(<TradeAuditTable trades={trades} />)

    const table = screen.getByRole('table', { name: '成交审计表' })
    const firstPageRows = within(table).getAllByRole('row').slice(1)
    expect(firstPageRows).toHaveLength(tradePageSize)
    expect(within(firstPageRows[0]).getAllByRole('cell')[0]).toHaveTextContent('1')
    expect(firstPageRows.some((row) => within(row).getAllByRole('cell')[0].textContent === '51')).toBe(false)

    await user.click(screen.getByRole('button', { name: '下一页' }))
    expect(within(within(table).getAllByRole('row')[1]).getAllByRole('cell')[0]).toHaveTextContent('51')

    await user.type(screen.getByRole('textbox', { name: '筛选退出原因' }), 'target')
    expect(screen.getByText('60 / 121 笔 · 第 1 / 2 页')).toBeInTheDocument()
    expect(within(table).getAllByRole('row').slice(1)).toHaveLength(tradePageSize)

    await user.clear(screen.getByRole('textbox', { name: '筛选退出原因' }))
    await user.click(screen.getByRole('combobox', { name: '按成交方向筛选' }))
    await user.click(await screen.findByRole('option', { name: 'LONG' }))
    expect(screen.getByText('61 / 121 笔 · 第 1 / 2 页')).toBeInTheDocument()
  })
})
