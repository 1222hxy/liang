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
