import { z } from 'zod'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, apiGet, resolveApiUrl } from './client'

afterEach(() => vi.unstubAllGlobals())

describe('API client boundary', () => {
  it('keeps API paths relative when no deployment base is configured', () => {
    expect(resolveApiUrl('/api/health')).toBe('/api/health')
    expect(resolveApiUrl('/api/backtests', { status: 'completed', page: 2 })).toBe('/api/backtests?status=completed&page=2')
  })

  it('rejects arbitrary absolute endpoint URLs', () => {
    expect(() => resolveApiUrl('https://example.invalid/api')).toThrow(ApiError)
  })

  it('uses the backend detail for HTTP errors', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: 'invalid snapshot' }), {
      status: 400,
      headers: { 'Content-Type': 'application/json' },
    })))
    await expect(apiGet('/api/backtests')).rejects.toMatchObject({ status: 400, detail: 'invalid snapshot' })
  })

  it('validates successful response payloads', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ status: 7 }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    })))
    await expect(apiGet('/api/test', z.object({ status: z.string() }))).rejects.toMatchObject({ code: 'INVALID_RESPONSE' })
  })
})
