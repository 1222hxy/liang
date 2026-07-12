import { describe, expect, it } from 'vitest'
import { parseSseBlock } from './sse'

describe('SSE parsing', () => {
  it('parses named JSON events', () => {
    expect(parseSseBlock('event: progress\nid: 8\ndata: {"progress":42}')).toEqual({
      event: 'progress',
      id: '8',
      retry: undefined,
      rawData: '{"progress":42}',
      data: { progress: 42 },
    })
  })

  it('joins multiline data and ignores comments', () => {
    const parsed = parseSseBlock(': keepalive\nevent: log\ndata: first\ndata: second')
    expect(parsed?.event).toBe('log')
    expect(parsed?.data).toBe('first\nsecond')
  })

  it('ignores frames without data', () => {
    expect(parseSseBlock('event: ping\n')).toBeNull()
  })
})
