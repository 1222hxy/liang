import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { EvidenceInspector, evidenceLeafPaths, sanitizeEvidence } from './evidence-inspector'

describe('EvidenceInspector', () => {
  it('preserves every leaf path while redacting credential values', () => {
    const sanitized = sanitizeEvidence({ accessToken: 'hidden-too', apiSecret: 'hidden', report: { values: [1, null, { score: 0.8 }] } })
    expect(sanitized).toEqual({ accessToken: '[redacted]', apiSecret: '[redacted]', report: { values: [1, null, { score: 0.8 }] } })
    expect(evidenceLeafPaths(sanitized).map((item) => item.path)).toEqual(['$.accessToken', '$.apiSecret', '$.report.values[0]', '$.report.values[1]', '$.report.values[2].score'])
  })

  it('searches paths and exposes the sanitized JSON view', async () => {
    const user = userEvent.setup()
    render(<EvidenceInspector data={{ apiKey: 'secret', summary: { sharpeRatio: 1.42 } }} label="测试证据" />)
    await user.type(screen.getByRole('textbox', { name: '搜索测试证据' }), 'sharpe')
    expect(screen.getByText('$.summary.sharpeRatio')).toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: 'JSON' }))
    expect(screen.getByText(/\[redacted\]/)).toBeInTheDocument()
    expect(screen.queryByText('secret')).not.toBeInTheDocument()
  })
})
