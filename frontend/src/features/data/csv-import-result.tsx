import { CheckCircle2 } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { formatNumber } from '@/lib/format'
import type { UploadCsvResponse } from '@/types'

export function CsvImportResult({ result }: { result: UploadCsvResponse }) {
  const previewColumns = Array.from(new Set(result.preview.flatMap((row) => Object.keys(row))))
  const fieldMapping = Object.entries(result.fieldMapping)

  return (
    <Card className="shadow-none xl:col-span-2" aria-label="CSV 导入结果">
      <CardHeader className="border-b">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <CardTitle className="flex items-center gap-2 text-sm"><CheckCircle2 className="size-4 text-success" />CSV 导入预览</CardTitle>
            <CardDescription className="mt-1">{result.dataset.name} · 已识别 {formatNumber(result.rowCount, 0)} 行</CardDescription>
          </div>
          <Badge variant="outline">{fieldMapping.length} 个字段映射</Badge>
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        <dl className="flex flex-wrap gap-2" aria-label="字段映射">
          {fieldMapping.length ? fieldMapping.map(([target, source]) => (
            <div key={target} className="flex items-center gap-1 rounded-md border bg-muted/25 px-2 py-1 text-xs">
              <dt className="font-mono text-muted-foreground">{source}</dt><span aria-hidden="true">→</span><dd className="font-mono font-medium">{target}</dd>
            </div>
          )) : <p className="text-xs text-muted-foreground">后端未返回字段映射。</p>}
        </dl>

        {result.preview.length && previewColumns.length ? (
          <div className="overflow-hidden rounded-lg border">
            <Table className="min-w-max text-xs" aria-label="CSV 数据预览">
              <TableHeader><TableRow>{previewColumns.map((column) => <TableHead key={column} className="font-mono text-xs">{column}</TableHead>)}</TableRow></TableHeader>
              <TableBody>
                {result.preview.map((row, rowIndex) => (
                  <TableRow key={rowIndex}>{previewColumns.map((column) => <TableCell key={column} className="max-w-48 truncate font-mono text-xs" title={formatPreviewValue(row[column])}>{formatPreviewValue(row[column])}</TableCell>)}</TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        ) : <p className="text-xs text-muted-foreground">导入成功，当前响应没有预览行。</p>}
      </CardContent>
    </Card>
  )
}

function formatPreviewValue(value: unknown): string {
  if (value === null || value === undefined) return '—'
  if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') return String(value)
  try { return JSON.stringify(value) } catch { return String(value) }
}
