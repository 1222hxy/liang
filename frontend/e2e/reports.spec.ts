import { expect, reportPath, test } from './fixtures'

test('报告详情呈现自适应图表、只读 TradingView 图和五类验证证据', async ({ page, api: _api }) => {
  await page.goto(`/#/reports/detail?path=${encodeURIComponent(reportPath)}`)
  await expect(page.getByRole('heading', { name: 'Alpha Momentum' })).toBeVisible()
  await expect(page.getByText('权益曲线', { exact: true })).toBeVisible()
  await expect(page.getByText('回撤曲线', { exact: true })).toBeVisible()
  await expect(page.getByText('逐笔盈亏分布', { exact: true })).toBeVisible()

  await page.getByRole('tab', { name: '价格与信号' }).click()
  await expect(page.getByLabel('自定义研究序列')).toContainText('signalStrength')
  await expect(page.getByRole('link', { name: 'TradingView', exact: true })).toBeVisible()
  await expect(page.locator('#tv-attr-logo')).toHaveCount(0)

  await page.getByRole('tab', { name: '稳健性验证' }).click()
  await expect(page.getByLabel('稳健性评分卡')).toBeVisible()
  await expect(page.getByText('Walk-forward 折验证')).toBeVisible()
  await expect(page.getByText('参数敏感性', { exact: true })).toBeVisible()
  await expect(page.getByText('Monte Carlo 分布')).toBeVisible()
  await expect(page.getByText('成本敏感性', { exact: true })).toBeVisible()
})

test('报告可用原始不可变快照创建验证任务', async ({ page, api }) => {
  await page.goto(`/#/reports/detail?path=${encodeURIComponent(reportPath)}`)
  await page.getByRole('button', { name: '稳健性验证' }).click()

  await expect(page).toHaveURL(/#\/experiments\/validation-task-e2e$/)
  await expect(page.getByRole('heading', { name: '实验运行' })).toBeVisible()
  expect(api.createdBodies).toContainEqual(expect.objectContaining({
    name: 'Alpha Momentum 稳健性验证',
    configSnapshot: expect.objectContaining({
      dataset: expect.objectContaining({ dataSource: 'mock' }),
      strategy: expect.objectContaining({ strategyId: 'alpha-momentum' }),
    }),
  }))
})
