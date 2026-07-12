import { describe, expect, it } from 'vitest'
import { validationSchema } from './validation'

describe('validationSchema', () => {
  it('parses real validation shapes while preserving additive fields', () => {
    const parsed = validationSchema.parse({
      config: { folds: 3, monteCarloSeed: 17, futureConfig: true },
      trials: 9,
      walkForward: { folds: [{ foldIndex: 0, is: { sharpeRatio: 1.2 }, oos: { sharpeRatio: 0.8 }, params: { emaFast: 12 } }], oosConsistency: 0.75 },
      paramSensitivity: { axes: ['emaFast'], grid: [{ coords: [0], params: { emaFast: 8 }, value: 0.6 }], plateauScore: 0.8, shape: [1] },
      monteCarlo: { seed: 17, iterations: 40, methods: { blockBootstrap: { totalReturn: { p05: -0.1, p50: 0.05, p95: 0.2 }, histograms: { totalReturn: { bins: [-0.1, 0, 0.1], counts: [4, 6] } } } } },
      overfitting: { deflatedSharpe: 0.86, minTRL: null, pbo: 0.12, trials: 9 },
      futureEvidence: { version: 2 },
    })

    expect(parsed.walkForward?.folds[0].oos.sharpeRatio).toBe(0.8)
    expect(parsed.monteCarlo?.methods.blockBootstrap.histograms.totalReturn.counts).toEqual([4, 6])
    expect(parsed.overfitting?.minTRL).toBeNull()
    expect(parsed.futureEvidence).toEqual({ version: 2 })
  })

  it('accepts partial evidence without requiring all five blocks', () => {
    expect(validationSchema.parse({ overfitting: { pbo: 0.2 } })).toMatchObject({ overfitting: { pbo: 0.2 } })
  })
})
