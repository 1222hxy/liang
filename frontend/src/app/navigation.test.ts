import { describe, expect, it } from 'vitest'
import { isNavigationItemActive, navigationForPath, navigationItems } from './navigation'

describe('application navigation', () => {
  it.each([
    ['/strategies/local-alpha', '/strategies'],
    ['/experiments/task-1', '/experiments/new'],
    ['/reports/detail', '/reports'],
  ])('maps %s to its owning navigation item', (pathname, expectedPath) => {
    expect(navigationForPath(pathname).path).toBe(expectedPath)
  })

  it('uses segment boundaries and activates only the matching item', () => {
    const activePaths = navigationItems
      .filter((item) => isNavigationItemActive(item, '/settings'))
      .map((item) => item.path)

    expect(activePaths).toEqual(['/settings'])
    expect(navigationItems.some((item) => isNavigationItemActive(item, '/settings-legacy'))).toBe(false)
  })
})
