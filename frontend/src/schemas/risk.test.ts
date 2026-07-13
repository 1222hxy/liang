import { describe, expect, it } from 'vitest'
import { riskWorkspaceFixture } from '@/test/risk-fixture'
import { riskWorkspaceResponseSchema } from './risk'

describe('riskWorkspaceResponseSchema', () => {
  it('accepts the server-owned risk workspace contract', () => {
    expect(riskWorkspaceResponseSchema.parse(riskWorkspaceFixture)).toEqual(riskWorkspaceFixture)
  })

  it('rejects non-decimal quantities and inconsistent availability', () => {
    const numericQuantity = structuredClone(riskWorkspaceFixture)
    if (numericQuantity.report) numericQuantity.report.decisions[0].approvedQuantity = 6 as never
    expect(riskWorkspaceResponseSchema.safeParse(numericQuantity).success).toBe(false)

    expect(riskWorkspaceResponseSchema.safeParse({ ...riskWorkspaceFixture, available: false }).success).toBe(false)
  })
})
