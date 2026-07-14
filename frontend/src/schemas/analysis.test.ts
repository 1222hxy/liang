import { describe, expect, it } from 'vitest'
import { analysisReportSchema, datasetsResponseSchema } from './analysis'

describe('analysisReportSchema custom series', () => {
  it('preserves custom points and unknown additive series fields', () => {
    const report = analysisReportSchema.parse({
      configSnapshot: {},
      reportId: 'report-1',
      riskCapabilityStatus: 'active',
      riskEnforcementStatus: 'enforced',
      riskEvidence: { integritySha256: 'a'.repeat(64) },
      riskEvidenceError: '',
      runtime: {
        approximations: ['bar_liquidity_modeled'],
        bundleSha256: 'b'.repeat(64),
        driver: { contractVersion: 1, kind: 'replay', model: 'bar-next-open-v1' },
        environmentFingerprint: { sha256: 'c'.repeat(64) },
        runConfig: { executionMode: 'bar', marginMode: 'isolated' },
      },
      source: {},
      strategy: {},
      summary: {
        finalCapital: 10_100,
        initialCapital: 10_000,
        maxDrawdown: -0.01,
        totalReturn: 0.01,
        tradeCount: 1,
      },
      series: {
        custom: {
          signal: [{ time: 1_700_000_000, value: 0.75, futureMetadata: true }],
        },
        indicators: {
          fast: [{ time: 1_700_000_000, value: 101 }],
          slow: [{ time: 1_700_000_000, value: 99 }],
        },
        futureSeries: [{ time: 1_700_000_000, value: 1 }],
      },
    })

    expect(report.series.custom?.signal).toEqual([
      { time: 1_700_000_000, value: 0.75, futureMetadata: true },
    ])
    expect(report.series.futureSeries).toEqual([
      { time: 1_700_000_000, value: 1 },
    ])
    expect(report.series.indicators).toEqual({
      fast: [{ time: 1_700_000_000, value: 101 }],
      slow: [{ time: 1_700_000_000, value: 99 }],
    })
    expect(report.runtime?.runConfig).toEqual({ executionMode: 'bar', marginMode: 'isolated' })
    expect(report.riskEnforcementStatus).toBe('enforced')
  })
})

describe('datasetsResponseSchema', () => {
  it('accepts a warehouse dataset without a current error', () => {
    const response = datasetsResponseSchema.parse({
      datasets: [{ name: 'BTCUSDT · spot', path: 'data/bars/spot/BTCUSDT', error: null }],
      inventory: {
        binanceKlines: [],
        csvKlines: [],
        hftDatasets: [],
        l1Datasets: [],
        rawFeeds: [],
        warehouseBars: [{ name: 'BTCUSDT · spot', path: 'data/bars/spot/BTCUSDT', error: null }],
      },
    })

    expect(response.inventory.warehouseBars[0].error).toBeNull()
  })
})
