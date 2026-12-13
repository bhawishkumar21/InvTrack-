import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { BellRing, Check, CheckCheck, CheckCircle2, ClipboardList, ExternalLink, History, Loader2, RefreshCw, ShoppingCart, XCircle } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { toast } from 'sonner'

import { type Column, DataTable, Pagination } from '@/components/data/DataTable'
import { ListToolbar, SearchInput } from '@/components/data/ListToolbar'
import { CodeText } from '@/components/data/StatusBadge'
import { AccessDenied, EmptyState, ErrorState } from '@/components/data/states'
import { PageHeader } from '@/components/PageHeader'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { api } from '@/lib/api/client'
import { useList } from '@/lib/api/hooks'
import type { AlertItem, AlertRefresh, LowStockAlert, ReorderSuggestion } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { formatBusinessDate, formatDateTime } from '@/lib/format'
import { toastError } from '@/lib/forms'
import { formatMoney, type POPrefill } from '@/lib/stock'
import { useDocActions } from '@/lib/stockops'
import { cn } from '@/lib/utils'

import { useReorder } from './price-warning'

const NUMBER = new Intl.NumberFormat('en-US')
const fmt = (n: number) => NUMBER.format(n)

export type { POPrefill }

/** Every list whose figures change when an alert is acknowledged, resolved or dismissed. */
const ALERT_QUERIES = ['/stock/alerts', '/stock/reorder-suggestions', '/stock/dashboard', '/alerts']

const EVENT_LABEL: Record<string, string> = {
  RAISED: 'Raised', SEEN_AGAIN: 'Seen again', ESCALATED: 'Escalated', ACKNOWLEDGED: 'Acknowledged',
  RESOLVED: 'Resolved', AUTO_RESOLVED: 'Resolved automatically (restocked)', DISMISSED: 'Dismissed', CLEARED: 'Condition cleared',
}

/** One alert's history and the lifecycle actions the server allows this user (existing /alerts API). */
function AlertDetails({ id, onClose }: { id: string; onClose: () => void }) {
  const q = useQuery({ queryKey: ['/alerts', id], queryFn: ({ signal }) => api.get<AlertItem>(`/alerts/${id}`, undefined, signal) })
  const act = useDocActions<AlertItem>(`/alerts/${id}`, ALERT_QUERIES)
  const a = q.data
  const allowed = (x: string) => !!a?.actions.includes(x)
  return (
    <Dialog open onOpenChange={(o) => !o && !act.busy && onClose()}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{a?.title ?? 'Alert'}</DialogTitle>
          <DialogDescription>{a?.description ?? 'Loading…'}</DialogDescription>
        </DialogHeader>
        {q.isError ? <ErrorState error={q.error} onRetry={() => void q.refetch()} /> : !a ? <Skeleton className="h-40 w-full" /> : (
          <div className="flex flex-col gap-3 text-sm">
            <div className="flex flex-wrap gap-2">
              <Badge variant={a.severity === 'HIGH' || a.severity === 'CRITICAL' ? 'destructive' : 'secondary'}>{a.severity.toLowerCase()}</Badge>
              <Badge variant="outline">{a.status.toLowerCase()}</Badge>
              {a.acknowledged_by ? <span className="text-muted-foreground">Acknowledged by {a.acknowledged_by.full_name}</span> : null}
            </div>
            <ol className="flex max-h-64 flex-col gap-2 overflow-y-auto" aria-label="Alert history">
              {a.history.map((h) => (
                <li key={h.id} className="flex gap-3">
                  <span className="mt-1.5 size-2 shrink-0 rounded-full bg-primary" aria-hidden />
                  <div>
                    <div className="font-medium">{EVENT_LABEL[h.event] ?? h.event}<span className="font-normal text-muted-foreground"> · {h.actor ? h.actor.full_name : 'system'}</span></div>
                    <div className="text-xs text-muted-foreground tabular-nums">{formatDateTime(h.at)}</div>
                    {h.note ? <div className="text-xs">{h.note}</div> : null}
                  </div>
                </li>
              ))}
            </ol>
          </div>
        )}
        <DialogFooter className="flex-wrap gap-2">
          {allowed('acknowledge') ? <Button variant="outline" disabled={act.busy} onClick={() => act.ask('acknowledge', 'Acknowledge this alert?', 'Shows the team someone is handling it. It stays open until stock is replenished or it is resolved.', 'Acknowledge', 'Alert acknowledged')}><Check /> Acknowledge</Button> : null}
          {allowed('resolve') ? <Button variant="outline" disabled={act.busy} onClick={() => act.ask('resolve', 'Resolve this alert?', 'If the product is still at or below its minimum, the next check raises a new alert.', 'Resolve', 'Alert resolved')}><CheckCheck /> Resolve</Button> : null}
          {allowed('dismiss') ? <Button variant="outline" disabled={act.busy} onClick={() => act.askReason('dismiss', 'Dismiss this alert?', 'No new alert is raised for this product until its stock goes back above the minimum.', 'Dismiss', 'Alert dismissed', { destructive: true })}><XCircle /> Dismiss</Button> : null}
          <Button variant="ghost" onClick={onClose}>Close</Button>
        </DialogFooter>
        {act.dialogs}
      </DialogContent>
    </Dialog>
  )
}

function StockFigure({ current, min, unit }: { current: number; min: number; unit: string }) {
  return (
    <div className="tabular-nums">
      <span className={cn('font-semibold', current <= 0 ? 'text-red-600 dark:text-red-400' : 'text-amber-600 dark:text-amber-400')}>{fmt(current)}</span>
      <span className="text-muted-foreground"> / min {fmt(min)} {unit}</span>
    </div>
  )
}

function AlertList({ status }: { status: 'active' | 'resolved' }) {
  const { can } = useAuth()
  const reorder = useReorder()
  const [page, setPage] = useState(1)
  const [search, setSearch] = useState('')
  const [details, setDetails] = useState<string | null>(null)
  const pageSize = 25
  const q = useList<LowStockAlert>('/stock/alerts', { status, page, page_size: pageSize, q: search || undefined })
  const columns: Column<LowStockAlert>[] = [
    { key: 'product', header: 'Product', cell: (a) => (
      <div>
        <Link to={`/products/${a.product.id}`} className="font-medium hover:underline">{a.product.name}</Link>
        <div className="text-xs text-muted-foreground"><CodeText>{a.product.sku}</CodeText>{!a.product_active ? ' · inactive' : ''}</div>
      </div>
    ) },
    { key: 'stock', header: status === 'active' ? 'Available / minimum' : 'Available now', cell: (a) => <StockFigure current={a.current_stock} min={a.min_stock_level} unit={a.product.unit} /> },
    { key: 'reorder', header: 'Suggested reorder', hideBelow: 'sm', className: 'text-right', cell: (a) => <span className="tabular-nums">{fmt(a.reorder_qty)} {a.product.unit}</span> },
    { key: 'status', header: 'Status', cell: (a) => status === 'active'
      ? <div className="flex flex-wrap gap-1"><Badge variant={a.severity === 'HIGH' ? 'destructive' : 'secondary'}>{a.current_stock <= 0 ? 'Out of stock' : 'Low stock'}</Badge>{a.status === 'ACKNOWLEDGED' ? <Badge variant="outline">Acknowledged</Badge> : null}</div>
      : <Badge variant="outline"><CheckCircle2 className="size-3" /> {a.status === 'DISMISSED' ? 'Dismissed' : a.resolution === 'AUTO' ? 'Resolved (restocked)' : 'Resolved'}</Badge> },
    { key: 'generated', header: 'Generated', hideBelow: 'md', cell: (a) => <span className="whitespace-nowrap text-muted-foreground">{formatDateTime(a.generated_at)}</span> },
    status === 'active'
      ? { key: 'checked', header: 'Last checked', hideBelow: 'lg', cell: (a) => <span className="whitespace-nowrap text-muted-foreground">{formatDateTime(a.last_checked_at)}</span> }
      : { key: 'resolved', header: 'Resolved', hideBelow: 'md', cell: (a) => <span className="whitespace-nowrap text-muted-foreground">{formatDateTime(a.resolved_at) ?? '—'}</span> },
  ]
  return (
    <Card className="gap-0 overflow-hidden py-0">
      <ListToolbar>
        <SearchInput value={search} onChange={(v) => { setSearch(v); setPage(1) }} placeholder="Search product name or code" />
      </ListToolbar>
      <DataTable
        columns={columns}
        rows={q.data?.items}
        rowKey={(a) => a.id}
        isLoading={q.isLoading}
        error={q.error}
        onRetry={() => void q.refetch()}
        empty={status === 'active'
          ? { title: 'No low-stock alerts', description: 'Every product with a minimum stock level is above it. Set a minimum on a product to be alerted.' }
          : { title: 'No resolved alerts yet', description: 'Alerts are resolved automatically when the product is restocked above its minimum.' }}
        actions={(a) => (
          <div className="flex justify-end gap-1">
            <Button variant="ghost" size="sm" onClick={() => setDetails(a.id)}><History /> Details</Button>
            <Button asChild variant="ghost" size="sm"><Link to={`/products/${a.product.id}`}><ExternalLink /> Product</Link></Button>
            {status === 'active' && can('purchase_orders.manage') && a.product_active ? (
              <Button variant="outline" size="sm" onClick={() => reorder.start(a.product, a.reorder_qty)}><ShoppingCart /> Reorder</Button>
            ) : null}
          </div>
        )}
      />
      {q.data && q.data.total > 0 ? <Pagination page={page} pageSize={pageSize} total={q.data.total} onPage={setPage} /> : null}
      {details ? <AlertDetails key={details} id={details} onClose={() => setDetails(null)} /> : null}
      {reorder.dialog}
    </Card>
  )
}

function ReorderSuggestions() {
  const { can } = useAuth()
  const reorder = useReorder()
  const q = useQuery({ queryKey: ['/stock/reorder-suggestions'], queryFn: ({ signal }) => api.get<ReorderSuggestion[]>('/stock/reorder-suggestions', undefined, signal) })
  const canOrder = can('purchase_orders.manage')
  if (q.isError) return <Card><ErrorState error={q.error} onRetry={() => void q.refetch()} /></Card>
  if (!q.data) return <Skeleton className="h-48 w-full" />
  if (!q.data.length) return <Card><EmptyState title="Nothing to reorder" description="No product is at or below its minimum stock level." /></Card>
  return (
    <Card className="gap-0 overflow-hidden py-0">
      <div className="border-b px-4 py-3 text-sm text-muted-foreground">
        Products at or below their minimum stock. “Create purchase order” opens a pre-filled <strong>draft</strong> in Purchase Orders; nothing is ordered until you save, submit and approve it there.
      </div>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Product</TableHead>
            <TableHead>Stock / minimum</TableHead>
            <TableHead className="text-right">Suggested qty</TableHead>
            <TableHead className="hidden md:table-cell">Preferred dealer</TableHead>
            <TableHead className="hidden text-right md:table-cell">Estimated amount</TableHead>
            <TableHead className="hidden lg:table-cell">Last purchase</TableHead>
            <TableHead className="hidden sm:table-cell">Open orders</TableHead>
            <TableHead className="w-0"><span className="sr-only">Actions</span></TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {q.data.map((s) => (
            <TableRow key={s.product.id}>
              <TableCell>
                <Link to={`/products/${s.product.id}`} className="font-medium hover:underline">{s.product.name}</Link>
                <div className="text-xs text-muted-foreground"><CodeText>{s.product.sku}</CodeText></div>
              </TableCell>
              <TableCell><StockFigure current={s.current_stock} min={s.min_stock_level} unit={s.product.unit} /></TableCell>
              <TableCell className="text-right font-medium tabular-nums">{fmt(s.suggested_qty)} {s.product.unit}</TableCell>
              <TableCell className="hidden md:table-cell">
                {s.preferred_dealer ? (
                  <>
                    <div>{s.preferred_dealer.name}</div>
                    <div className="text-xs text-muted-foreground">{s.preferred_price ? `${formatMoney(s.preferred_price)} / ${s.product.unit}` : 'No recorded price'} {s.dealer_source === 'PREFERRED' ? '(preferred dealer)' : '(lowest current price)'}</div>
                    {s.review_status === 'INCREASE_PENDING' ? <Badge variant="outline" className="mt-1 border-amber-500 text-amber-700 dark:text-amber-400">Price up +{formatMoney(s.price_increase)} — review</Badge> : null}
                    {s.review_status === 'INCREASE_REJECTED' ? <Badge variant="destructive" className="mt-1">Price increase rejected</Badge> : null}
                  </>
                ) : <span className="text-muted-foreground">{s.price_status === 'HIDDEN' ? 'Prices need dealer access' : 'No current dealer price'}</span>}
                {s.configured_dealer && s.configured_dealer_active === false ? <div className="mt-1 text-xs text-amber-700 dark:text-amber-400">Preferred dealer {s.configured_dealer.name} is inactive</div> : null}
              </TableCell>
              <TableCell className="hidden text-right tabular-nums md:table-cell">
                {s.estimated_amount ? <span className="font-medium">{formatMoney(s.estimated_amount)}</span> : <span className="text-muted-foreground">{s.price_status === 'HIDDEN' ? '—' : 'Price unavailable'}</span>}
              </TableCell>
              <TableCell className="hidden lg:table-cell">
                {s.last_purchase_date ? (<><div className="tabular-nums">{s.last_purchase_cost ? formatMoney(s.last_purchase_cost) : '—'}</div><div className="text-xs text-muted-foreground">{formatBusinessDate(s.last_purchase_date)}{s.last_dealer ? ` · ${s.last_dealer.name}` : ''}</div></>) : <span className="text-muted-foreground">Never received</span>}
              </TableCell>
              <TableCell className="hidden sm:table-cell">
                {s.open_po_count ? <Link to="/purchase-orders" className="text-sm text-primary hover:underline">{s.open_po_count} open</Link> : <span className="text-muted-foreground">None</span>}
              </TableCell>
              <TableCell className="text-right">
                {canOrder ? <Button size="sm" onClick={() => reorder.start(s.product, s.suggested_qty)}><ClipboardList /> Create purchase order</Button> : null}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {reorder.dialog}
    </Card>
  )
}

export function AlertsPage() {
  const { can } = useAuth()
  const qc = useQueryClient()
  const [params, setParams] = useSearchParams()
  const refresh = useMutation({
    mutationFn: () => api.post<AlertRefresh>('/stock/alerts/refresh', undefined, crypto.randomUUID()),
    onSuccess: async () => {
      await Promise.all(['/stock/alerts', '/stock/reorder-suggestions', '/stock/dashboard'].map((k) => qc.invalidateQueries({ queryKey: [k] })))
    },
  })
  // Re-check every product when the page opens (catches stock changed by other operations).
  const checked = useRef(false)
  const allowed = can('alerts.read')
  useEffect(() => {
    if (allowed && !checked.current) {
      checked.current = true
      refresh.mutate()
    }
  }, [allowed, refresh])
  if (!allowed) return (<><PageHeader title="Alerts" /><AccessDenied /></>)
  const tab = ['active', 'resolved', 'reorder'].includes(params.get('tab') ?? '') ? params.get('tab')! : 'active'
  const recheck = async () => {
    try {
      const r = await refresh.mutateAsync()
      toast.success('Stock levels checked', { description: `${r.active} active alert${r.active === 1 ? '' : 's'} · ${r.raised} new · ${r.resolved} resolved` })
    } catch (err) {
      toastError(err, 'Could not check stock levels')
    }
  }
  return (
    <>
      <PageHeader
        title="Alerts"
        description="Products whose available stock is at or below their minimum stock level, and what to reorder. Alerts resolve themselves when stock is replenished."
        actions={<Button variant="outline" onClick={() => void recheck()} disabled={refresh.isPending}>{refresh.isPending ? <Loader2 className="animate-spin" /> : <RefreshCw />} Check now</Button>}
      />
      <Tabs value={tab} onValueChange={(v) => setParams({ tab: v }, { replace: true })} className="gap-4">
        <TabsList className="h-auto flex-wrap">
          <TabsTrigger value="active"><BellRing /> Active alerts</TabsTrigger>
          <TabsTrigger value="resolved"><CheckCircle2 /> Resolved</TabsTrigger>
          <TabsTrigger value="reorder"><ShoppingCart /> Reorder suggestions</TabsTrigger>
        </TabsList>
        <TabsContent value="active"><AlertList status="active" /></TabsContent>
        <TabsContent value="resolved"><AlertList status="resolved" /></TabsContent>
        <TabsContent value="reorder"><ReorderSuggestions /></TabsContent>
      </Tabs>
    </>
  )
}
