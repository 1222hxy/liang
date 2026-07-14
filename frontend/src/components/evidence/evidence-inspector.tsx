import { Braces, Check, Copy, Search, TreePine } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'

const ARRAY_PAGE_SIZE = 100
const SEARCH_PAGE_SIZE = 100
const SECRET_KEY = /(?:^|[_-])(?:api[_-]?(?:key|secret)|secret|token|password|private[_-]?key)(?:$|[_-])/i

interface EvidenceInspectorProps {
  data: unknown
  defaultExpandedDepth?: number
  label?: string
}

interface EvidenceLeaf {
  path: string
  type: string
  value: unknown
}

export function EvidenceInspector({ data, defaultExpandedDepth = 1, label = '原始证据' }: EvidenceInspectorProps) {
  const [query, setQuery] = useState('')
  const [searchPage, setSearchPage] = useState(0)
  const [copied, setCopied] = useState(false)
  const sanitized = useMemo(() => sanitizeEvidence(data), [data])
  const leaves = useMemo(() => evidenceLeafPaths(sanitized), [sanitized])
  const normalizedQuery = query.trim().toLocaleLowerCase()
  const matches = useMemo(() => normalizedQuery
    ? leaves.filter((leaf) => `${leaf.path} ${displayPrimitive(leaf.value)}`.toLocaleLowerCase().includes(normalizedQuery))
    : [], [leaves, normalizedQuery])
  const pageCount = Math.max(1, Math.ceil(matches.length / SEARCH_PAGE_SIZE))
  const activePage = Math.min(searchPage, pageCount - 1)
  const visibleMatches = matches.slice(activePage * SEARCH_PAGE_SIZE, (activePage + 1) * SEARCH_PAGE_SIZE)
  const json = useMemo(() => safeStringify(sanitized), [sanitized])

  async function copyJson() {
    try {
      await navigator.clipboard.writeText(json)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1200)
    } catch {
      setCopied(false)
    }
  }

  return (
    <section className="min-w-0 overflow-hidden rounded-lg border bg-card" aria-label={label}>
      <div className="flex flex-col gap-3 border-b px-[var(--card-padding)] py-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex min-w-0 items-center gap-2">
          <Braces className="size-4 shrink-0 text-primary" />
          <div className="min-w-0">
            <h3 className="truncate text-sm font-semibold">{label}</h3>
            <p className="text-xs text-muted-foreground">{leaves.length} 个叶子字段 · 敏感凭据自动脱敏</p>
          </div>
        </div>
        <Button type="button" variant="outline" size="sm" onClick={copyJson}>
          {copied ? <Check className="size-3.5 text-success" /> : <Copy className="size-3.5" />}
          {copied ? '已复制' : '复制 JSON'}
        </Button>
      </div>

      <Tabs defaultValue="tree" className="gap-0">
        <div className="flex flex-col gap-2 border-b px-[var(--card-padding)] py-2 sm:flex-row sm:items-center sm:justify-between">
          <TabsList variant="line">
            <TabsTrigger value="tree"><TreePine className="size-3.5" />结构</TabsTrigger>
            <TabsTrigger value="json"><Braces className="size-3.5" />JSON</TabsTrigger>
          </TabsList>
          <div className="relative w-full sm:w-72">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground" />
            <Input
              value={query}
              onChange={(event) => { setQuery(event.target.value); setSearchPage(0) }}
              className="pl-8"
              placeholder="搜索字段、路径或值"
              aria-label={`搜索${label}`}
            />
          </div>
        </div>

        <TabsContent value="tree" className="m-0">
          {normalizedQuery ? (
            <div>
              <div className="divide-y">
                {visibleMatches.length ? visibleMatches.map((leaf) => (
                  <div key={leaf.path} className="grid gap-1 px-[var(--card-padding)] py-2.5 sm:grid-cols-[minmax(12rem,0.8fr)_minmax(0,1.2fr)_auto_auto] sm:items-center">
                    <code className="break-all text-[0.7rem] text-primary" data-evidence-path={leaf.path}>{leaf.path}</code>
                    <span className="min-w-0 break-words font-mono text-xs">{displayPrimitive(leaf.value)}</span>
                    <Badge variant="outline" className="justify-self-start font-mono text-[0.62rem]">{leaf.type}</Badge>
                    <div className="flex gap-1">
                      <CopyValueButton label="复制字段路径" text={leaf.path} />
                      <CopyValueButton label="复制字段值" text={displayPrimitive(leaf.value)} />
                    </div>
                  </div>
                )) : <EmptySearch />}
              </div>
              {matches.length > SEARCH_PAGE_SIZE ? (
                <Pager page={activePage} pageCount={pageCount} onPage={setSearchPage} />
              ) : null}
            </div>
          ) : (
            <div className="max-h-[38rem] overflow-auto p-2 font-mono text-xs">
              <EvidenceNode name="$" path="$" value={sanitized} depth={0} defaultExpandedDepth={defaultExpandedDepth} />
            </div>
          )}
        </TabsContent>
        <TabsContent value="json" className="m-0">
          <pre className="max-h-[38rem] overflow-auto bg-code-surface p-[var(--card-padding)] font-mono text-xs leading-5 whitespace-pre-wrap text-code-foreground">{json}</pre>
        </TabsContent>
      </Tabs>
    </section>
  )
}

function EvidenceNode({ defaultExpandedDepth, depth, name, path, value }: { defaultExpandedDepth: number; depth: number; name: string; path: string; value: unknown }) {
  if (!isContainer(value)) {
    return (
      <div className="grid grid-cols-[minmax(6rem,0.45fr)_minmax(0,1fr)] gap-3 rounded px-2 py-1.5 hover:bg-muted/45" data-evidence-path={path}>
        <span className="break-all text-muted-foreground">{name}</span>
        <span className={primitiveClass(value)}>{displayPrimitive(value)}</span>
      </div>
    )
  }
  return <ContainerNode defaultExpandedDepth={defaultExpandedDepth} depth={depth} name={name} path={path} value={value} />
}

function ContainerNode({ defaultExpandedDepth, depth, name, path, value }: { defaultExpandedDepth: number; depth: number; name: string; path: string; value: Record<string, unknown> | unknown[] }) {
  const [page, setPage] = useState(0)
  const entries = Array.isArray(value) ? value.map((item, index) => [String(index), item] as const) : Object.entries(value)
  const pageCount = Math.max(1, Math.ceil(entries.length / ARRAY_PAGE_SIZE))
  const activePage = Math.min(page, pageCount - 1)
  const visible = Array.isArray(value) ? entries.slice(activePage * ARRAY_PAGE_SIZE, (activePage + 1) * ARRAY_PAGE_SIZE) : entries

  return (
    <details open={depth < defaultExpandedDepth} className="group/tree" data-evidence-path={path}>
      <summary className="flex cursor-pointer list-none items-center gap-2 rounded px-2 py-1.5 hover:bg-muted/45 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
        <span className="text-[0.65rem] text-muted-foreground transition-transform group-open/tree:rotate-90">▶</span>
        <span className="break-all font-medium">{name}</span>
        <Badge variant="outline" className="h-4 px-1.5 font-mono text-[0.58rem]">{Array.isArray(value) ? 'array' : 'object'} · {entries.length}</Badge>
      </summary>
      <div className="ml-3 border-l pl-2">
        {visible.map(([key, item]) => (
          <EvidenceNode
            key={`${path}.${key}`}
            name={Array.isArray(value) ? `[${key}]` : key}
            path={Array.isArray(value) ? `${path}[${key}]` : `${path}.${key}`}
            value={item}
            depth={depth + 1}
            defaultExpandedDepth={defaultExpandedDepth}
          />
        ))}
        {Array.isArray(value) && pageCount > 1 ? <Pager page={activePage} pageCount={pageCount} onPage={setPage} compact /> : null}
      </div>
    </details>
  )
}

function Pager({ compact = false, onPage, page, pageCount }: { compact?: boolean; onPage: (page: number) => void; page: number; pageCount: number }) {
  return (
    <div className={`flex items-center justify-end gap-2 border-t ${compact ? 'mt-1 px-2 py-2' : 'px-[var(--card-padding)] py-3'}`}>
      <span className="numeric text-xs text-muted-foreground">{page + 1} / {pageCount}</span>
      <Button type="button" variant="outline" size="xs" disabled={page === 0} onClick={() => onPage(page - 1)}>上一页</Button>
      <Button type="button" variant="outline" size="xs" disabled={page >= pageCount - 1} onClick={() => onPage(page + 1)}>下一页</Button>
    </div>
  )
}

function EmptySearch() {
  return <div className="px-[var(--card-padding)] py-12 text-center text-xs text-muted-foreground">没有匹配的字段、路径或值。</div>
}

function CopyValueButton({ label, text }: { label: string; text: string }) {
  return <Button type="button" variant="ghost" size="icon-xs" aria-label={label} title={label} onClick={() => { void navigator.clipboard.writeText(text).catch(() => undefined) }}><Copy className="size-3" /></Button>
}

function isContainer(value: unknown): value is Record<string, unknown> | unknown[] {
  return value !== null && typeof value === 'object'
}

function primitiveClass(value: unknown) {
  if (typeof value === 'number') return 'numeric break-words text-info'
  if (typeof value === 'boolean') return 'break-words text-violet'
  if (value === null || value === undefined) return 'break-words text-muted-foreground'
  return 'break-words text-foreground'
}

function displayPrimitive(value: unknown): string {
  if (value === null) return 'null'
  if (value === undefined) return 'undefined'
  if (typeof value === 'string') return value || '""'
  return String(value)
}

function valueType(value: unknown): string {
  if (value === null) return 'null'
  if (Array.isArray(value)) return 'array'
  return typeof value
}

function safeStringify(value: unknown) {
  try { return JSON.stringify(value, null, 2) ?? 'null' } catch { return '"[unserializable]"' }
}

export function sanitizeEvidence(value: unknown, key = ''): unknown {
  if (key && isSecretKey(key)) return '[redacted]'
  if (Array.isArray(value)) return value.map((item) => sanitizeEvidence(item))
  if (value && typeof value === 'object') return Object.fromEntries(Object.entries(value).map(([name, item]) => [name, sanitizeEvidence(item, name)]))
  return value
}

function isSecretKey(key: string) {
  return SECRET_KEY.test(key.replace(/([a-z0-9])([A-Z])/g, '$1_$2'))
}

export function evidenceLeafPaths(value: unknown, path = '$'): EvidenceLeaf[] {
  if (Array.isArray(value)) return value.flatMap((item, index) => evidenceLeafPaths(item, `${path}[${index}]`))
  if (value && typeof value === 'object') return Object.entries(value).flatMap(([name, item]) => evidenceLeafPaths(item, `${path}.${name}`))
  return [{ path, type: valueType(value), value }]
}
