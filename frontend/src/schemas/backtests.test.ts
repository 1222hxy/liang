import { describe, expect, it } from 'vitest'
import { localStrategiesResponseSchema } from './backtests'

const manifest = {
  description: 'Causal alpha.',
  id: 'alpha-one',
  interface: 'ctx-v1',
  market: { default: 'spot', supported: ['spot'] },
  name: 'Alpha One',
  parameters: {
    lookback: { default: 20, minimum: 2, title: 'Lookback', type: 'integer' },
  },
  risk: { clipPolicy: 'auto', enforcementStatus: 'declared-only', mode: 'dynamic' },
  schema: 'liang.strategy-bundle',
  schemaVersion: 1,
  timeframes: { default: '1h', supported: ['1h'] },
  universe: { configurable: true, default: ['BTCUSDT'], maxSize: 4, minSize: 1 },
} as const

const descriptor = {
  bundlePath: 'alpha-location', bundleSha256: 'a'.repeat(64), declaredUniverse: ['BTCUSDT'],
  diagnostics: [], docstring: 'Causal alpha.', id: 'alpha-one', interface: 'ctx-v1', manifest,
  modifiedAt: '2026-07-12T00:00:00Z', name: 'Alpha One', path: 'alpha-location', ready: true,
  sizeBytes: 100, sourceKind: 'bundle', sourceSha256: 'a'.repeat(64), strategyConfig: {},
  strategyId: 'alpha-one', syntaxError: null, syntaxOk: true,
} as const

describe('local Strategy Bundle schema', () => {
  it('accepts the frozen v2 descriptor contract', () => {
    expect(localStrategiesResponseSchema.parse({ schemaVersion: 2, strategies: [descriptor] }).strategies[0].strategyId).toBe('alpha-one')
  })

  it('fails closed on unknown response or manifest versions', () => {
    expect(() => localStrategiesResponseSchema.parse({ schemaVersion: 3, strategies: [descriptor] })).toThrow()
    expect(() => localStrategiesResponseSchema.parse({ schemaVersion: 2, strategies: [{ ...descriptor, manifest: { ...manifest, schemaVersion: 2 } }] })).toThrow()
  })
})
