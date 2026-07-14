import { expect, reportPath, test } from './fixtures'

test('报告详情呈现自适应图表、只读 TradingView 图和五类验证证据', async ({ page, api: _api }) => {
  await page.goto(`/#/reports/detail?path=${encodeURIComponent(reportPath)}`)
  await expect(page.getByRole('heading', { name: 'Alpha Momentum' })).toBeVisible()
  await expect(page.getByText('权益曲线', { exact: true })).toBeVisible()
  await expect(page.getByText('回撤曲线', { exact: true })).toBeVisible()
  await expect(page.getByText('逐笔盈亏分布', { exact: true })).toBeVisible()
  await expect(page.getByText('月度收益', { exact: true })).toBeVisible()
  await expect(page.getByText('敞口与杠杆', { exact: true })).toBeVisible()

  await page.getByRole('tab', { name: '完整概览' }).click()
  await expect(page.getByText('年化收益')).toBeVisible()
  await expect(page.getByText('成本利润比')).toBeVisible()

  await page.getByRole('tab', { name: '成交与执行' }).click()
  await page.getByRole('tab', { name: /引擎订单/ }).click()
  await expect(page.getByText('engine-1')).toBeVisible()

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

test('风险报告可下钻到决定、规则、账本和完整原始证据', async ({ page, api: _api }) => {
  await page.goto('/#/risk')
  await page.getByRole('link', { name: '完整风险报告' }).click()
  await expect(page.getByRole('heading', { name: '风险证据报告' })).toBeVisible()
  await expect(page.getByText('完整风险摘要')).toBeVisible()

  await page.getByRole('tab', { name: '决定与规则' }).click()
  await expect(page.getByText('decision-clip')).toBeVisible()
  await page.getByRole('tab', { name: '预占与账本' }).click()
  await expect(page.getByText('reservation-clip')).toBeVisible()
  await page.getByRole('tab', { name: '完整原始报告' }).click()
  await expect(page.getByRole('region', { name: '完整风险报告' })).toBeVisible()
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
