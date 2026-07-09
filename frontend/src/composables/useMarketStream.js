import { ref } from 'vue'

// Dual-socket market stream (book + kline) with per-stream reconnect and an
// aggregated status/error surface. Ported verbatim from the original App.vue
// market implementation so behaviour (URLs, params, backoff) is unchanged.
//
// options:
//   getSymbol()   -> current symbol string
//   getInterval() -> current kline interval string
//   depth         -> depth level string (default '20')
//   isActive()    -> whether reconnect should be attempted (component still live)
//   onDepth(bids, asks)
//   onTrade(payload)
//   onKline(payload)
export function useMarketStream(options) {
  const {
    getSymbol,
    getInterval,
    depth = '20',
    isActive = () => true,
    onDepth,
    onTrade,
    onKline,
  } = options

  const bookStatus = ref('idle')
  const klineStatus = ref('idle')
  const bookError = ref('')
  const klineError = ref('')
  const status = ref('idle')
  const error = ref('')

  const state = {
    book: {
      socket: null,
      reconnectTimer: null,
      reconnectAttempt: 0,
      manuallyClosed: false,
      status: bookStatus,
      error: bookError,
    },
    kline: {
      socket: null,
      reconnectTimer: null,
      reconnectAttempt: 0,
      manuallyClosed: false,
      status: klineStatus,
      error: klineError,
    },
  }

  function buildParams(kind) {
    const params = new URLSearchParams({
      symbol: getSymbol(),
      interval: getInterval(),
      depth,
    })
    if (kind === 'book') {
      params.set('includeDepth', 'true')
      params.set('includeTrades', 'true')
      params.set('includeKline', 'false')
    } else {
      params.set('includeDepth', 'false')
      params.set('includeTrades', 'false')
      params.set('includeKline', 'true')
    }
    return params
  }

  function syncUi() {
    const statuses = [bookStatus.value, klineStatus.value]
    const errors = [bookError.value, klineError.value].filter(Boolean)
    error.value = errors[0] || ''

    if (statuses.every((s) => s === 'live')) {
      status.value = 'live'
      return
    }
    if (statuses.some((s) => s === 'reconnecting')) {
      status.value = 'reconnecting'
      return
    }
    if (statuses.some((s) => s === 'connecting')) {
      status.value = 'connecting'
      return
    }
    if (statuses.some((s) => s === 'error')) {
      status.value = statuses.some((s) => s === 'live') ? 'partial' : 'error'
      return
    }
    if (statuses.every((s) => s === 'closed')) {
      status.value = 'closed'
      return
    }
    if (statuses.every((s) => s === 'idle')) {
      status.value = 'idle'
      return
    }
    status.value = statuses.find((s) => s && s !== 'idle') || 'idle'
  }

  function connect(kind) {
    const stream = state[kind]
    stream.manuallyClosed = false
    stream.status.value = 'connecting'
    stream.error.value = ''
    syncUi()
    const params = buildParams(kind)
    const wsProtocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
    const socket = new WebSocket(`${wsProtocol}//${window.location.host}/ws/market?${params}`)
    stream.socket = socket

    socket.onmessage = (event) => {
      let payload
      try {
        payload = JSON.parse(event.data)
      } catch (err) {
        stream.status.value = 'error'
        stream.error.value = err.message || 'Invalid market stream message.'
        syncUi()
        return
      }
      if (payload.type === 'status') {
        stream.status.value = payload.status
        stream.reconnectAttempt = 0
        stream.error.value = ''
        syncUi()
        return
      }
      if (payload.type === 'error') {
        stream.status.value = 'error'
        stream.error.value = payload.message || 'market stream error'
        syncUi()
        return
      }
      if (payload.type === 'depth' && kind === 'book') {
        onDepth?.(payload.bids || [], payload.asks || [])
        return
      }
      if (payload.type === 'kline' && kind === 'kline') {
        onKline?.(payload)
        return
      }
      if (payload.type === 'trade' && kind === 'book') {
        onTrade?.(payload)
      }
    }
    socket.onerror = () => {
      stream.status.value = 'error'
      stream.error.value = 'WebSocket connection failed.'
      syncUi()
    }
    socket.onclose = () => {
      stream.socket = null
      if (!stream.manuallyClosed && isActive()) {
        stream.status.value = 'reconnecting'
        syncUi()
        scheduleReconnect(kind)
        return
      }
      if (stream.status.value !== 'idle') {
        stream.status.value = 'closed'
      }
      syncUi()
    }
  }

  function ensure(kind) {
    if (!state[kind].socket) {
      connect(kind)
    }
  }

  function scheduleReconnect(kind) {
    const stream = state[kind]
    clearTimeout(stream.reconnectTimer)
    const delay = Math.min(10000, 1000 * 2 ** stream.reconnectAttempt)
    stream.reconnectAttempt += 1
    stream.reconnectTimer = setTimeout(() => {
      if (isActive()) {
        connect(kind)
      }
    }, delay)
  }

  function stop(kind = null) {
    if (!kind) {
      stop('book')
      stop('kline')
      return
    }
    const stream = state[kind]
    clearTimeout(stream.reconnectTimer)
    stream.reconnectTimer = null
    stream.manuallyClosed = true
    stream.reconnectAttempt = 0
    if (stream.socket) {
      stream.socket.onclose = null
      stream.socket.close()
      stream.socket = null
    }
    if (stream.status.value !== 'idle') {
      stream.status.value = 'closed'
    }
    stream.error.value = ''
    syncUi()
  }

  return { status, error, bookStatus, klineStatus, connect, ensure, stop }
}
