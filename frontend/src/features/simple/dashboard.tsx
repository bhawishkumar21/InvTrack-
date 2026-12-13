import { useQuery } from '@tanstack/react-query'
import { Activity, AlertTriangle, ArrowDownToLine, ArrowUpFromLine, BellRing, Boxes, ClipboardList, Layers, Package, PackageCheck, PackageX, Wallet } from 'lucide-react'
import { type ReactNode, useState } from 'react'
import { Link } from 'react-router'

import { AccessDenied, EmptyState, ErrorState } from '@/components/data/states'
import { PageHeader } from '@/components/PageHeader'
import { POStatusBadge } from '@/components/procurement/DocStatusBadge'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { api } from '@/lib/api/client'
import type { RecentStockDoc, StockDashboard, TrendGranularity } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { formatBusinessDate, formatDateTime } from '@/lib/format'
import { formatMoney, formatQty, issueReasonLabel, movementLabel } from '@/lib/stock'
import { cn } from '@/lib/utils'

import { GranularityToggle, MovementTrendChart, REFRESH_MS, useMovementTrends } from './stock-charts'

const NUMBER = new Intl.NumberFormat('en-US')

function StatCard({ label, value, hint, icon, tone, to }: { label: string; value: number | string; hint?: string; icon: ReactNode; tone?: 'warning'; to?: string }) {
  const alarming = tone === 'warning' && typeof value === 'number' && value > 0
  const body = (
    <Card className={cn('h-full transition-colors', to && 'hover:border-primary/40', alarming && 'border-amber-500/50')}>
      <CardContent className="flex items-center gap-4 p-5">
        <div className={cn('grid size-11 shrink-0 place-items-center rounded-lg bg-primary/10 text-primary', alarming && 'bg-amber-500/15 text-amber-600 dark:text-amber-400')}>
          {icon}
        </div>
        <div className="min-w-0">
          <p className="text-sm text-muted-foreground">{label}</p>
          <p className="truncate text-2xl font-semibold tabular-nums">{typeof value === 'number' ? NUMBER.format(value) : value}</p>
          {hint ? <p className="truncate text-xs text-muted-foreground">{hint}</p> : null}
        </div>
      </CardContent>
    </Card>
  )
  return to ? <Link to={to} className="block rounded-xl focus-visible:outline-2 focus-visible:outline-ring">{body}</Link> : body
}

/** Stock In / Stock Out trend of the last 30 days (Phase 6). */
function TrendCard({ canOpenReports }: { canOpenReports: boolean }) {
  const [granularity, setGranularity] = useState<TrendGranularity>('day')
  const q = useMovementTrends({ granularity })
  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
        <CardTitle className="text-base">Stock in vs stock out (last 30 days)</CardTitle>
        <div className="flex items-center gap-3">
          <GranularityToggle value={granularity} onChange={setGranularity} />
          {canOpenReports ? <Link to="/reports?tab=analytics" className="text-sm text-primary hover:underline">More analytics</Link> : null}
        </div>
      </CardHeader>
      <CardContent><MovementTrendChart query={q} /></CardContent>
    </Card>
  )
}

/** The latest Stock In or Stock Out documents, linking to the Stock In/Out page. */
function RecentDocs({ title, docs, kind, canOpen }: { title: string; docs: RecentStockDoc[]; kind: 'in' | 'out'; canOpen: boolean }) {
  const Icon = kind === 'in' ? ArrowDownToLine : ArrowUpFromLine
  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between gap-2">
        <CardTitle className="flex items-center gap-2 text-base"><Icon className="size-4 text-muted-foreground" /> {title}</CardTitle>
        {canOpen ? <Link to={`/stock?tab=${kind === 'in' ? 'in' : 'out'}`} className="text-sm text-primary hover:underline">{kind === 'in' ? 'Stock in' : 'Stock out'}</Link> : null}
      </CardHeader>
      <CardContent>
        {docs.length === 0 ? (
          <p className="text-sm text-muted-foreground">{kind === 'in' ? 'No stock received yet.' : 'No stock issued yet.'}</p>
        ) : (
          <ul className="flex flex-col divide-y">
            {docs.map((r) => (
              <li key={r.id} className="flex items-center justify-between gap-3 py-2.5 first:pt-0 last:pb-0">
                <div className="min-w-0">
                  <p className="truncate text-sm font-medium">{r.product_name}</p>
                  <p className="truncate text-xs text-muted-foreground">
                    {r.number} · {formatDateTime(r.performed_at)}
                    {r.detail ? ` · ${kind === 'in' ? r.detail : issueReasonLabel(r.detail)}` : ''}
                  </p>
                </div>
                <span className={cn('shrink-0 text-sm font-semibold tabular-nums', kind === 'in' ? 'text-emerald-600 dark:text-emerald-400' : 'text-red-600 dark:text-red-400')}>
                  {kind === 'in' ? '+' : '−'}{NUMBER.format(r.quantity)} {r.unit}
                </span>
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  )
}

export function SimpleDashboardPage() {
  const { can } = useAuth()
  const allowed = can('dashboard.read')
  const q = useQuery({
    queryKey: ['/stock/dashboard'],
    queryFn: ({ signal }) => api.get<StockDashboard>('/stock/dashboard', undefined, signal),
    enabled: allowed,
    refetchInterval: REFRESH_MS,
  })
  if (!allowed) return <AccessDenied />

  const d = q.data
  return (
    <>
      <PageHeader title="Dashboard" description="Your stock at a glance. All figures come from the database." />
      {q.isError ? (
        <ErrorState error={q.error} onRetry={() => void q.refetch()} />
      ) : !d ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5">
          {[0, 1, 2, 3, 4].map((i) => <Skeleton key={i} className="h-[88px] rounded-xl" />)}
        </div>
      ) : (
        <div className="flex flex-col gap-6">
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
            <StatCard label="Active products" value={d.total_products} icon={<Package className="size-5" />} to="/products" />
            <StatCard label="Stock on hand" value={d.on_hand_quantity} hint="All units, all products" icon={<Boxes className="size-5" />} to="/products" />
            <StatCard label="Available stock" value={d.available_quantity} hint="On hand that can be issued" icon={<PackageCheck className="size-5" />} to="/products" />
            {d.stock_value !== null ? (
              <StatCard label="Stock value" value={formatMoney(d.stock_value)} hint={d.unpriced_quantity ? `${formatQty(d.unpriced_quantity)} unit(s) without a cost not valued` : 'At purchase cost'} icon={<Wallet className="size-5" />} to="/reports?tab=analytics" />
            ) : null}
            <StatCard label="Low-stock products" value={d.low_stock_count} hint="At or below their minimum" icon={<AlertTriangle className="size-5" />} tone="warning" to="/alerts" />
            <StatCard label="Out of stock" value={d.out_of_stock_count} hint="Active products with none available" icon={<PackageX className="size-5" />} tone="warning" to="/alerts" />
            <StatCard label="Active batches" value={d.active_batches} hint="Batches with stock left" icon={<Layers className="size-5" />} to="/stock?tab=batches" />
            <StatCard label="Active alerts" value={d.active_alert_count} icon={<BellRing className="size-5" />} tone="warning" to="/alerts" />
            <StatCard label={`Stock in (${d.period_days} days)`} value={d.stock_in_quantity} hint={`${d.stock_in_count} receipt${d.stock_in_count === 1 ? '' : 's'}`} icon={<ArrowDownToLine className="size-5" />} to="/stock?tab=in" />
            <StatCard label={`Stock out (${d.period_days} days)`} value={d.stock_out_quantity} hint={`${d.stock_out_count} issue${d.stock_out_count === 1 ? '' : 's'}`} icon={<ArrowUpFromLine className="size-5" />} to="/stock?tab=out" />
            <StatCard label={`Movements (${d.period_days} days)`} value={d.movement_count} hint="Ledger entries" icon={<Activity className="size-5" />} to="/stock?tab=history" />
            <StatCard label="Pending purchase orders" value={d.pending_po_count} icon={<ClipboardList className="size-5" />} to="/purchase-orders" />
          </div>

          <TrendCard canOpenReports={can('reports.read')} />

          <div className="grid gap-6 md:grid-cols-2">
            <RecentDocs title="Recent stock in" docs={d.recent_stock_in} kind="in" canOpen={can('inventory.read')} />
            <RecentDocs title="Recent stock out" docs={d.recent_stock_out} kind="out" canOpen={can('inventory.read')} />
          </div>

          <div className="grid gap-6 xl:grid-cols-3">
            <Card className="xl:col-span-2">
              <CardHeader>
                <CardTitle className="text-base">Recent stock activity</CardTitle>
              </CardHeader>
              <CardContent>
                {d.recent_activity.length === 0 ? (
                  <EmptyState title="No stock activity yet" description="Stock received and issued will appear here." />
                ) : (
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>When</TableHead>
                        <TableHead>Product</TableHead>
                        <TableHead>Activity</TableHead>
                        <TableHead className="text-right">Quantity</TableHead>
                        <TableHead className="hidden text-right md:table-cell">Batch left</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {d.recent_activity.map((a) => (
                        <TableRow key={a.id}>
                          <TableCell className="whitespace-nowrap text-muted-foreground">{formatDateTime(a.occurred_at)}</TableCell>
                          <TableCell>
                            <div className="font-medium">{a.product_name}</div>
                            <div className="text-xs text-muted-foreground">{a.sku} · batch {a.batch_code}</div>
                          </TableCell>
                          <TableCell>
                            <Badge variant={a.quantity > 0 ? 'secondary' : 'outline'}>{movementLabel(a.movement_type)}</Badge>
                          </TableCell>
                          <TableCell className={cn('text-right font-medium tabular-nums', a.quantity > 0 ? 'text-emerald-600 dark:text-emerald-400' : 'text-red-600 dark:text-red-400')}>
                            {a.quantity > 0 ? '+' : ''}{NUMBER.format(a.quantity)} {a.unit}
                          </TableCell>
                          <TableCell className="hidden text-right tabular-nums text-muted-foreground md:table-cell">{NUMBER.format(a.balance_after)}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                )}
              </CardContent>
            </Card>

            <div className="flex flex-col gap-6">
              <Card>
                <CardHeader>
                  <CardTitle className="text-base">Low-stock products</CardTitle>
                </CardHeader>
                <CardContent>
                  {d.low_stock.length === 0 ? (
                    <p className="text-sm text-muted-foreground">All products are above their minimum level.</p>
                  ) : (
                    <ul className="flex flex-col divide-y">
                      {d.low_stock.map((p) => (
                        <li key={p.product_id} className="flex items-center justify-between gap-3 py-2.5 first:pt-0 last:pb-0">
                          <div className="min-w-0">
                            <p className="truncate text-sm font-medium">{p.name}</p>
                            <p className="text-xs text-muted-foreground">Minimum {NUMBER.format(p.min_stock_level)} {p.unit}</p>
                          </div>
                          <span className="shrink-0 text-sm font-semibold tabular-nums text-amber-600 dark:text-amber-400">
                            {NUMBER.format(p.available)} {p.unit}
                          </span>
                        </li>
                      ))}
                    </ul>
                  )}
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <CardTitle className="text-base">Pending purchase orders</CardTitle>
                </CardHeader>
                <CardContent>
                  {d.pending_purchase_orders.length === 0 ? (
                    <p className="text-sm text-muted-foreground">No purchase orders are waiting for a decision.</p>
                  ) : (
                    <ul className="flex flex-col divide-y">
                      {d.pending_purchase_orders.map((po) => (
                        <li key={po.id} className="py-2.5 first:pt-0 last:pb-0">
                          <Link to={`/purchase-orders/${po.id}`} className="flex items-center justify-between gap-3 hover:underline">
                            <div className="min-w-0">
                              <p className="truncate text-sm font-medium">{po.po_number}</p>
                              <p className="truncate text-xs text-muted-foreground">{po.supplier_name} · {formatBusinessDate(po.order_date)}</p>
                            </div>
                            <POStatusBadge status={po.status} />
                          </Link>
                        </li>
                      ))}
                    </ul>
                  )}
                </CardContent>
              </Card>
            </div>
          </div>
        </div>
      )}
    </>
  )
}
