const jsonHeaders = { 'Content-Type': 'application/json' }
const fallbackApiBases = ['http://127.0.0.1:8000', 'http://localhost:8000']

export async function apiGet(path) {
  const response = await request(path)
  return readResponse(response)
}

export async function apiPost(path, body) {
  const response = await request(path, {
    method: 'POST',
    headers: jsonHeaders,
    body: JSON.stringify(body),
  })
  return readResponse(response)
}

export async function apiPut(path, body) {
  const response = await request(path, {
    method: 'PUT',
    headers: jsonHeaders,
    body: JSON.stringify(body),
  })
  return readResponse(response)
}

export async function apiDelete(path) {
  const response = await request(path, { method: 'DELETE' })
  return readResponse(response)
}

export async function apiDownload(path, filename) {
  const response = await request(path)
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}))
    throw new Error(payload.detail || `HTTP ${response.status}`)
  }
  const blob = await response.blob()
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename || contentDispositionFilename(response.headers.get('Content-Disposition')) || 'download'
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}

export async function apiStreamEvents(path, onEvent) {
  const candidates = requestCandidates(path)
  let lastError = null
  for (const url of candidates) {
    try {
      const response = await fetch(url, { headers: { Accept: 'text/event-stream' } })
      if (!response.ok || !response.body) {
        if (shouldTryFallback(response, url, candidates)) {
          lastError = new Error(`HTTP ${response.status}`)
          continue
        }
        throw new Error(`HTTP ${response.status}`)
      }
      await readEventStream(response.body, onEvent)
      return
    } catch (exc) {
      lastError = exc
    }
  }
  throw lastError || new Error('API stream failed')
}

async function request(path, options = {}) {
  const candidates = requestCandidates(path)
  let lastError = null
  for (const url of candidates) {
    let response
    try {
      response = await fetch(url, options)
    } catch (exc) {
      lastError = exc
      continue
    }
    if (shouldTryFallback(response, url, candidates)) {
      lastError = new Error(`HTTP ${response.status}`)
      continue
    }
    return response
  }
  throw lastError || new Error('API request failed')
}

async function readEventStream(body, onEvent) {
  const reader = body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    const chunks = buffer.split('\n\n')
    buffer = chunks.pop() || ''
    for (const chunk of chunks) {
      const event = parseSseChunk(chunk)
      if (event) onEvent(event)
    }
  }
  if (buffer.trim()) {
    const event = parseSseChunk(buffer)
    if (event) onEvent(event)
  }
}

function parseSseChunk(chunk) {
  const lines = chunk.split(/\r?\n/)
  const type = lines.find((line) => line.startsWith('event:'))?.slice(6).trim() || 'message'
  const data = lines
    .filter((line) => line.startsWith('data:'))
    .map((line) => line.slice(5).trim())
    .join('\n')
  if (!data) return null
  return { type, data: JSON.parse(data) }
}

function requestCandidates(path) {
  if (/^https?:\/\//i.test(path)) return [path]
  const configuredBase = import.meta.env?.VITE_API_BASE_URL
  const bases = [configuredBase, '', ...fallbackApiBases].filter(Boolean)
  return [...new Set(bases.map((base) => joinUrl(base, path)))]
}

function joinUrl(base, path) {
  if (!base) return path
  return `${base.replace(/\/$/, '')}/${path.replace(/^\//, '')}`
}

function shouldTryFallback(response, url, candidates) {
  if (response.ok) return false
  if (candidates[candidates.length - 1] === url) return false
  return [404, 502, 503, 504].includes(response.status)
}

async function readResponse(response) {
  const payload = await response.json().catch(() => ({}))
  if (!response.ok) {
    throw new Error(payload.detail || `HTTP ${response.status}`)
  }
  return payload
}

function contentDispositionFilename(header) {
  if (!header) return ''
  const match = header.match(/filename=\"?([^"]+)\"?/)
  return match ? match[1] : ''
}
