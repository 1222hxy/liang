import { ArrowLeft } from 'lucide-react'
import { Link } from 'react-router-dom'
import { Button } from '@/components/ui/button'

export function NotFoundPage() {
  return <div className="grid min-h-[60vh] place-items-center"><div className="max-w-md text-center"><p className="text-xs font-semibold tracking-[0.18em] text-primary uppercase">404</p><h1 className="mt-4 text-3xl font-medium tracking-[-0.04em]">这个研究页面不存在</h1><p className="mt-3 text-sm leading-6 text-muted-foreground">链接可能已经过期，或对应能力尚未由量化服务开放。</p><Button className="mt-6" asChild><Link to="/overview"><ArrowLeft className="size-4" />返回总览</Link></Button></div></div>
}
