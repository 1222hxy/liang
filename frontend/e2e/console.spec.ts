import { expect, test } from './fixtures'

const workspaceRoutes = [
  ['overview', '量化总览'],
  ['strategies', '策略中心'],
  ['experiments/new', '新建回测实验'],
  ['data', '数据中心'],
  ['tasks', '任务中心'],
  ['reports', '报告中心'],
  ['risk', '风险工作区'],
  ['settings', '系统设置'],
  ['themes', '主题中心'],
] as const

test('主工作台路由可用且没有人工交易入口', async ({ page, api: _api }) => {
  for (const [path, heading] of workspaceRoutes) {
    await page.goto(`/#/${path}`)
    await expect(page.getByRole('heading', { name: heading, exact: true })).toBeVisible()
    await expect(page.locator('body')).not.toContainText(/买入|卖出|订单簿|人工下单/)
  }
})

test('五色板、明暗模式、密度和减少动画会持久化并可完整重置', async ({ page, api: _api }) => {
  await page.goto('/#/themes')

  await page.getByRole('button', { name: /海蓝/ }).click()
  await page.getByRole('button', { name: '暗色' }).click()
  await page.getByRole('button', { name: '紧凑' }).click()
  await page.getByLabel('减少动画').click()

  const root = page.locator('html')
  await expect(root).toHaveAttribute('data-palette', 'ocean')
  await expect(root).toHaveAttribute('data-density', 'compact')
  await expect(root).toHaveAttribute('data-reduce-motion', 'true')
  await expect(root).toHaveClass(/dark/)
  await expect(page.getByText('静态样例', { exact: true })).toBeVisible()
  await expect(page.getByRole('link', { name: '创建实验' })).toHaveAttribute('href', '#/experiments/new')

  await page.reload()
  await expect(root).toHaveAttribute('data-palette', 'ocean')
  await expect(root).toHaveAttribute('data-density', 'compact')
  await expect(root).toHaveAttribute('data-reduce-motion', 'true')
  await expect(root).toHaveClass(/dark/)

  await page.getByRole('button', { name: '恢复默认' }).click()
  await expect(root).toHaveAttribute('data-palette', 'financial')
  await expect(root).toHaveAttribute('data-density', 'comfortable')
  await expect(root).toHaveAttribute('data-reduce-motion', 'false')
  await expect.poll(() => page.evaluate(() => window.localStorage.getItem('theme'))).toBe('system')
})

test('设置页只保留已接线偏好并展示服务端健康事实', async ({ page, api: _api }) => {
  await page.goto('/#/settings')

  await expect(page.getByText('E2E_RESEARCH')).toBeVisible()
  await expect(page.getByText('swappable-adapter', { exact: true })).toBeVisible()
  await expect(page.getByText('Research adapter ready')).toBeVisible()
  await expect(page.getByText('数字格式')).toHaveCount(0)

  const motion = page.getByLabel('减少动画')
  await motion.click()
  await expect(page.locator('html')).toHaveAttribute('data-reduce-motion', 'true')
  await page.reload()
  await expect(page.getByLabel('减少动画')).toBeChecked()
})

test('390px 视口的主要工作页没有页面级横向溢出', async ({ page, api: _api }) => {
  await page.setViewportSize({ width: 390, height: 844 })

  for (const [path, heading] of workspaceRoutes) {
    await page.goto(`/#/${path}`)
    await expect(page.getByRole('heading', { name: heading, exact: true })).toBeVisible()
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
    expect(overflow, `${path} should not overflow the page`).toBeLessThanOrEqual(1)
  }
})
