export function formatNumber(value: unknown, maximumFractionDigits = 2): string {
  const number = Number(value)
  if (!Number.isFinite(number)) return '—'
  return new Intl.NumberFormat('zh-CN', { maximumFractionDigits }).format(number)
}

export function formatPercent(value: unknown, digits = 2): string {
  const number = Number(value)
  if (!Number.isFinite(number)) return '—'
  return new Intl.NumberFormat('zh-CN', {
    style: 'percent',
    maximumFractionDigits: digits,
    minimumFractionDigits: digits,
  }).format(Math.abs(number) > 2 ? number / 100 : number)
}

export function formatBytes(value: unknown): string {
  const bytes = Number(value)
  if (!Number.isFinite(bytes) || bytes < 0) return '—'
  if (bytes < 1024) return `${bytes} B`
  const units = ['KB', 'MB', 'GB', 'TB']
  let size = bytes / 1024
  let index = 0
  while (size >= 1024 && index < units.length - 1) {
    size /= 1024
    index += 1
  }
  return `${size.toFixed(size >= 100 ? 0 : size >= 10 ? 1 : 2)} ${units[index]}`
}

export function formatDateTime(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  const numeric = Number(value)
  const date = Number.isFinite(numeric)
    ? new Date(numeric < 10_000_000_000 ? numeric * 1000 : numeric)
    : new Date(String(value))
  if (Number.isNaN(date.getTime())) return '—'
  return new Intl.DateTimeFormat('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  }).format(date)
}

export function statusLabel(status: string | undefined): string {
  const labels: Record<string, string> = {
    ok: '正常',
    queued: '排队中',
    loading: '加载中',
    simulating: '计算中',
    validating: '验证中',
    finalizing: '生成报告',
    completed: '已完成',
    failed: '失败',
    cancelled: '已取消',
    collecting: '采集中',
    stopped: '已停止',
  }
  return labels[status || ''] || status || '未知'
}
