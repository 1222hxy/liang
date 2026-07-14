import { expect, test } from './fixtures'

test('数据清单支持 100+ 行、搜索和可访问排序状态', async ({ page, api: _api }) => {
  await page.goto('/#/data')
  const table = page.getByRole('table', { name: '数据集清单' })
  await expect(table).toBeVisible()
  await expect(page.getByText('105 / 105 个文件')).toBeVisible()

  const search = page.getByRole('textbox', { name: '搜索数据集' })
  await search.fill('ETHUSDT-UNIQUE')
  await expect(page.getByText('1 / 105 个文件')).toBeVisible()
  await expect(table.getByText('BTCUSDT-1h-042.zip')).toBeVisible()

  await search.clear()
  const nameHeader = page.getByRole('columnheader', { name: /名称 \/ 路径/ })
  await nameHeader.getByRole('button').click()
  await expect(nameHeader).toHaveAttribute('aria-sort', 'ascending')
})

test('回测向导提交真实快照并进入统一任务详情', async ({ page, api }) => {
  await page.goto('/#/experiments/new')
  await page.getByLabel('实验名称').fill('E2E 紧凑工作台实验')

  await page.getByRole('combobox').click()
  await page.getByRole('option', { name: 'Alpha Momentum' }).click()
  await page.getByRole('button', { name: '下一步' }).click()
  await expect(page.locator('form').getByText('数据', { exact: true })).toBeVisible()

  await page.getByRole('button', { name: '下一步' }).click()
  await expect(page.locator('form').getByText('执行与风险', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: '下一步' }).click()
  await expect(page.locator('form').getByText('确认', { exact: true })).toBeVisible()

  const submit = page.getByRole('button', { name: '创建回测任务' })
  await expect(submit).toBeEnabled()
  await page.evaluate(() => (document.querySelector('form') as HTMLFormElement | null)?.requestSubmit())
  await expect(page).toHaveURL(/#\/experiments\/experiment-task-e2e$/)
  await expect(page.getByRole('heading', { name: '实验运行' })).toBeVisible()
  await expect(page.getByText('研究完成').first()).toBeVisible()

  expect(api.createdBodies).toHaveLength(1)
  expect(api.createdBodies[0]).toMatchObject({
    name: 'E2E 紧凑工作台实验',
    configSnapshot: {
      dataset: { dataSource: 'warehouse', symbol: 'BTCUSDT' },
      execution: { matchingMode: 'bar' },
      strategy: { strategyId: 'alpha-momentum' },
    },
  })
})

test('SSE 断流后补读状态、去重重放并恢复到终态', async ({ page, api }) => {
  api.sseRecoveryIds.add('reconnect-task')
  await page.goto('/#/experiments/reconnect-task')

  await expect(page.getByText('完成 60%')).toBeVisible()
  await expect.poll(() => api.streamRequests).toBeGreaterThanOrEqual(3)
  await expect(page.getByText('研究完成').first()).toBeVisible()
  await expect(page.getByLabel('权益实时曲线')).toBeVisible()

  const connectionCard = page.getByText('重连次数').locator('..')
  await expect(connectionCard).toContainText('1')
  await expect(page.getByText('完成 60%')).toHaveCount(1)
})

test('报告删除必须二次确认且取消不会发出请求', async ({ page, api }) => {
  await page.goto('/#/reports')
  const menuButton = page.getByRole('button', { name: 'Alpha Momentum 报告操作' })

  await menuButton.click()
  await page.getByRole('menuitem', { name: '删除报告' }).click()
  await expect(page.getByRole('alertdialog')).toBeVisible()
  expect(api.requests.filter((item) => item === 'DELETE /api/backtests/analysis/run')).toHaveLength(0)
  await page.getByRole('button', { name: '取消' }).click()
  await expect(page.getByRole('alertdialog')).toHaveCount(0)

  await menuButton.click()
  await page.getByRole('menuitem', { name: '删除报告' }).click()
  await page.getByRole('button', { name: '确认删除' }).click()
  await expect.poll(() => api.requests.filter((item) => item === 'DELETE /api/backtests/analysis/run').length).toBe(1)
  await expect(page.getByText('没有符合条件的报告')).toBeVisible()
})
