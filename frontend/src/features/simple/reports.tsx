import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, BarChart3, Download, FileSpreadsheet, FileText, Loader2 } from 'lucide-react'
import { useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router'
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { toast } from 'sonner'

import { Pagination } from '@/components/data/DataTable'
import { SearchInput } from '@/components/data/ListToolbar'
import { AccessDenied, EmptyState, ErrorState } from '@/components/data/states'
import { PageHeader } from '@/components/PageHeader'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableFooter, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { api } from '@/lib/api/client'
import { useOptions } from '@/lib/api/hooks'
import type { BriefRef, ReportColumn, ReportInfo, ReportResult, StockInventoryAnalytics, TrendGranularity } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { businessToday, formatBusinessDate, formatDateTime } from '@/lib/format'
import { errorMessage } from '@/lib/forms'
import {
  dateRangeProblem,
  EMPTY_REPORT_FILTERS,
  formatMoney,
  formatPct,
  formatQty,
  issueReasonLabel,
  movementLabel,
  nextSort,
  type ReportFilters,
  reportQuery,
  stockStatusLabel,
} from '@/lib/stock'
import { cn } from '@/lib/utils'

import { GranularityToggle, MovementTrendChart, REFRESH_MS, useMovementTrends } from './stock-charts'

const ANY = '__any__'
const PAGE_SIZE = 50

/** The simplified-stock report catalog (only reports this user may open). */
function useCatalog(enabled: boolean) {
  return useQuery({
    queryKey: ['/reports', 'catalog', 'simple'],
    queryFn: ({ signal }) => api.get<ReportInfo[]>('/reports', { suite: 'simple' }, signal),
    enabled,
    staleTime: 5 * 60_000,
  })
}

// ------------------------------------------------------------------ filter options

interface Option { id: string; label: string }

function useFilterOptions(need: { product: boolean; dealer: boolean; warehouse: boolean }) {
  const { can } = useAuth()
  const products = useOptions<{ id: string; sku: string; name: string }>('/products', need.product && can('products.read'))
  // Dealer names: the dealer list (dealer access), else the Stock In dealer list.
  const viaSuppliers = can('suppliers.read')
  const suppliers = useOptions<{ id: string; code: string; name: string }>('/suppliers', need.dealer && viaSuppliers)
  const stockDealers = useQuery({
    queryKey: ['/stock/dealers'],
    queryFn: ({ signal }) => api.get<BriefRef[]>('/stock/dealers', undefined, signal),
    enabled: need.dealer && !viaSuppliers && can('stock.receive'),
    staleTime: 60_000,
  })
  const warehouses = useQuery({
    queryKey: ['/stock/warehouses'],
    queryFn: ({ signal }) => api.get<BriefRef[]>('/stock/warehouses', undefined, signal),
    enabled: need.warehouse && can('products.read'),
    staleTime: 60_000,
  })
  const dealerRows = viaSuppliers ? suppliers.data : stockDealers.data
  return {
    products: products.data?.map((p): Option => ({ id: p.id, label: `${p.name} (${p.sku})` })),
    dealers: dealerRows?.map((d): Option => ({ id: d.id, label: d.name })),
    warehouses: warehouses.data?.map((w): Option => ({ id: w.id, label: `${w.code} · ${w.name}` })),
  }
}

function OptionSelect({ label, value, options, onChange, className }: { label: string; value: string; options: Option[] | undefined; onChange: (v: string) => void; className?: string }) {
  return (
    <Select value={value || ANY} onValueChange={(v) => onChange(v === ANY ? '' : v)} disabled={!options}>
      <SelectTrigger className={cn('w-full sm:w-56', className)} aria-label={label}><SelectValue placeholder={label} /></SelectTrigger>
      <SelectContent>
        <SelectItem value={ANY}>All {label.toLowerCase()}s</SelectItem>
        {(options ?? []).map((o) => <SelectItem key={o.id} value={o.id}>{o.label}</SelectItem>)}
      </SelectContent>
    </Select>
  )
}

// ------------------------------------------------------------------ analytics tab

function InventoryAnalytics() {
  const q = useQuery({
    queryKey: ['/stock/analytics', 'inventory'],
    queryFn: ({ signal }) => api.get<StockInventoryAnalytics>('/stock/analytics/inventory', undefined, signal),
    refetchInterval: REFRESH_MS,
  })
  if (q.isError) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />
  const d = q.data
  if (!d) return <Skeleton className="h-80 w-full" />
  const v = d.valuation
  const sc = d.status_counts
  return (
    <div className="grid gap-6 xl:grid-cols-2">
      <Card>
        <CardHeader><CardTitle className="text-base">Stock status</CardTitle><CardDescription>Active products, by their available stock and minimum level.</CardDescription></CardHeader>
        <CardContent>
          <dl className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
            <div><dt className="text-muted-foreground">In stock</dt><dd className="text-xl font-semibold tabular-nums">{sc.ok}</dd></div>
            <div><dt className="text-muted-foreground">Low stock</dt><dd className="text-xl font-semibold tabular-nums text-amber-600 dark:text-amber-400">{sc.low}</dd></div>
            <div><dt className="text-muted-foreground">Out of stock</dt><dd className="text-xl font-semibold tabular-nums text-red-600 dark:text-red-400">{sc.out}</dd></div>
            <div><dt className="text-muted-foreground">No minimum set</dt><dd className="text-xl font-semibold tabular-nums">{sc.no_minimum}</dd></div>
          </dl>
          <p className="mt-3 text-xs text-muted-foreground">{formatQty(d.on_hand)} on hand · {formatQty(d.available)} available · {d.active_batches} batches with stock · {d.products_in_stock} products in stock</p>
        </CardContent>
      </Card>

      <Card>
        <CardHeader><CardTitle className="text-base">Stock valuation</CardTitle><CardDescription>{v.basis}</CardDescription></CardHeader>
        <CardContent className="flex flex-col gap-2 text-sm">
          {!v.visible ? <p className="text-muted-foreground">Stock values need the analytics permission.</p> : (
            <>
              <p className="text-2xl font-semibold tabular-nums">{formatMoney(v.value)}</p>
              <p className="text-muted-foreground">Coverage: {formatPct(v.coverage_pct)} of units on hand have a stored purchase cost ({formatQty(v.priced_quantity)} valued, {formatQty(v.unpriced_quantity)} not valued).</p>
              {v.warning ? <p className="rounded-md border border-amber-500/40 bg-amber-500/10 p-2 text-amber-800 dark:text-amber-300">{v.warning}</p> : null}
            </>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader><CardTitle className="text-base">Batch aging</CardTitle><CardDescription>Stock on hand by days since it was received (independent of expiry).</CardDescription></CardHeader>
        <CardContent>
          <div className="h-56" role="img" aria-label="Stock on hand by age band">
            <ResponsiveContainer>
              <BarChart data={d.aging.map((a) => ({ band: `${a.band} days`, Quantity: a.quantity, Batches: a.batches }))}>
                <CartesianGrid strokeDasharray="3 3" className="stroke-border" />
                <XAxis dataKey="band" tick={{ fontSize: 11 }} />
                <YAxis tick={{ fontSize: 11 }} allowDecimals={false} width={48} />
                <Tooltip />
                <Bar dataKey="Quantity" fill="var(--chart-1)" />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader><CardTitle className="text-base">Most stock on hand</CardTitle><CardDescription>Top products by quantity on hand.</CardDescription></CardHeader>
        <CardContent>
          {d.by_product.length === 0 ? <EmptyState title="No stock on hand" description="Stock received with Stock In appears here." /> : (
            <Table>
              <TableHeader><TableRow><TableHead>Product</TableHead><TableHead className="text-right">On hand</TableHead><TableHead className="hidden text-right sm:table-cell">Batches</TableHead>{v.visible ? <TableHead className="hidden text-right md:table-cell">Value</TableHead> : null}<TableHead>Status</TableHead></TableRow></TableHeader>
              <TableBody>
                {d.by_product.map((r) => (
                  <TableRow key={r.product_id}>
                    <TableCell><Link to={`/products/${r.product_id}`} className="font-medium hover:underline">{r.name}</Link><div className="text-xs text-muted-foreground">{r.sku}{r.is_active ? '' : ' · inactive'}</div></TableCell>
                    <TableCell className="text-right tabular-nums">{formatQty(r.on_hand, r.unit)}</TableCell>
                    <TableCell className="hidden text-right tabular-nums sm:table-cell">{r.batches}</TableCell>
                    {v.visible ? <TableCell className="hidden text-right tabular-nums md:table-cell">{formatMoney(r.value)}</TableCell> : null}
                    <TableCell><Badge variant={r.status === 'OUT' ? 'destructive' : r.status === 'LOW' ? 'secondary' : 'outline'}>{stockStatusLabel(r.status)}</Badge></TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </div>
  )
}

function AnalyticsTab() {
  const [granularity, setGranularity] = useState<TrendGranularity>('day')
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [product, setProduct] = useState('')
  const opts = useFilterOptions({ product: true, dealer: false, warehouse: false })
  const problem = dateRangeProblem(from, to)
  const trends = useMovementTrends({ granularity, date_from: from || undefined, date_to: to || undefined, product_id: product || undefined }, !problem)
  const top = trends.data?.by_product ?? []
  return (
    <div className="flex flex-col gap-6">
      <Card>
        <CardHeader className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
          <div><CardTitle className="text-base">Stock movement</CardTitle><CardDescription>Stock In, Stock Out and net change. Default: the last 30 days.</CardDescription></div>
          <GranularityToggle value={granularity} onChange={setGranularity} />
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center">
            <OptionSelect label="Product" value={product} options={opts.products} onChange={setProduct} className="sm:w-72" />
            <Input type="date" aria-label="From" value={from} max={businessToday()} onChange={(e) => setFrom(e.target.value)} className="w-full sm:w-40" />
            <Input type="date" aria-label="To" value={to} max={businessToday()} onChange={(e) => setTo(e.target.value)} className="w-full sm:w-40" aria-invalid={!!problem} />
            {from || to || product ? <Button variant="ghost" size="sm" onClick={() => { setFrom(''); setTo(''); setProduct('') }}>Clear</Button> : null}
          </div>
          {problem ? <p className="text-sm text-destructive" role="alert">{problem}</p> : <MovementTrendChart query={trends} height={300} />}
        </CardContent>
      </Card>

      {!product && top.length ? (
        <Card>
          <CardHeader><CardTitle className="text-base">Products that moved most</CardTitle><CardDescription>In the same period, by Stock In + Stock Out quantity.</CardDescription></CardHeader>
          <CardContent>
            <Table>
              <TableHeader><TableRow><TableHead>Product</TableHead><TableHead className="text-right">Stock in</TableHead><TableHead className="text-right">Stock out</TableHead><TableHead className="text-right">Net</TableHead></TableRow></TableHeader>
              <TableBody>
                {top.map((p) => (
                  <TableRow key={p.product_id}>
                    <TableCell><Link to={`/products/${p.product_id}`} className="font-medium hover:underline">{p.name}</Link><div className="text-xs text-muted-foreground">{p.sku}</div></TableCell>
                    <TableCell className="text-right tabular-nums text-emerald-600 dark:text-emerald-400">+{formatQty(p.stock_in, p.unit)}</TableCell>
                    <TableCell className="text-right tabular-nums text-red-600 dark:text-red-400">−{formatQty(p.stock_out, p.unit)}</TableCell>
                    <TableCell className="text-right tabular-nums">{p.net > 0 ? '+' : ''}{formatQty(p.net, p.unit)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      ) : null}

      <InventoryAnalytics />
    </div>
  )
}

// ------------------------------------------------------------------ catalog

function Catalog() {
  const q = useCatalog(true)
  if (q.isError) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />
  if (!q.data) return <Skeleton className="h-64 w-full" />
  if (!q.data.length) return <EmptyState title="No reports available" description="Your role has no access to the stock reports." />
  return (
    <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
      {q.data.map((r) => (
        <Link key={r.key} to={`/reports/${r.key}`} className="rounded-xl focus-visible:outline-2 focus-visible:outline-ring">
          <Card className="h-full gap-1 py-4 transition-colors hover:border-primary/40">
            <CardHeader className="px-4"><CardTitle className="flex items-center gap-2 text-sm"><FileText className="size-4 text-muted-foreground" />{r.title}</CardTitle><CardDescription className="text-xs">{r.description}</CardDescription></CardHeader>
            <CardContent className="px-4 text-xs text-muted-foreground">{r.date_basis ? `Date filter: ${r.date_basis.toLowerCase()}` : 'Snapshot now (no date filter)'}</CardContent>
          </Card>
        </Link>
      ))}
    </div>
  )
}

export function ReportsPage() {
  const { can } = useAuth()
  const [params, setParams] = useSearchParams()
  const tabs = [
    { value: 'reports', label: 'Reports', icon: <FileText />, show: can('reports.read') },
    { value: 'analytics', label: 'Analytics', icon: <BarChart3 />, show: can('dashboard.read') },
  ].filter((t) => t.show)
  if (!tabs.length) return (<><PageHeader title="Reports" /><AccessDenied /></>)
  const tab = tabs.some((t) => t.value === params.get('tab')) ? params.get('tab')! : tabs[0].value
  return (
    <>
      <PageHeader title="Reports" description="Stock reports and analytics from live data. Every report can be filtered, sorted and exported to CSV or PDF with exactly the rows shown." />
      <Tabs value={tab} onValueChange={(v) => setParams({ tab: v }, { replace: true })} className="gap-4">
        <TabsList>{tabs.map((t) => <TabsTrigger key={t.value} value={t.value}>{t.icon} {t.label}</TabsTrigger>)}</TabsList>
        {tabs.some((t) => t.value === 'reports') ? <TabsContent value="reports"><Catalog /></TabsContent> : null}
        {tabs.some((t) => t.value === 'analytics') ? <TabsContent value="analytics"><AnalyticsTab /></TabsContent> : null}
      </Tabs>
    </>
  )
}

// ------------------------------------------------------------------ one report

/** Columns holding a stock-movement type, an issue reason or a stock status get readable labels. */
const LABELLED: Record<string, (v: string) => string> = {
  type: movementLabel,
  reason: issueReasonLabel,
  status: (v) => stockStatusLabel(v) === v ? v.replaceAll('_', ' ').toLowerCase() : stockStatusLabel(v),
}

function Cell({ v, c }: { v: unknown; c: ReportColumn }) {
  if (v === null || v === undefined || v === '') return <span className="text-muted-foreground">—</span>
  if (typeof v === 'boolean') return <>{v ? 'Yes' : 'No'}</>
  if (c.kind === 'money') return <span className="tabular-nums">{formatMoney(String(v))}</span>
  if (c.kind === 'pct') return <span className="tabular-nums">{formatPct(String(v))}</span>
  if (c.kind === 'int') return <span className="tabular-nums">{formatQty(Number(v))}</span>
  if (c.kind === 'date') return <span className="tabular-nums">{formatBusinessDate(String(v))}</span>
  if (c.kind === 'datetime') return <span className="tabular-nums">{formatDateTime(String(v))}</span>
  const label = LABELLED[c.key]
  return <>{label ? label(String(v)) : String(v)}</>
}

const numeric = (c: ReportColumn) => c.kind === 'int' || c.kind === 'kg' || c.kind === 'money' || c.kind === 'pct'

export function ReportViewPage() {
  const { key = '' } = useParams()
  const { can } = useAuth()
  const [f, setF] = useState<ReportFilters>(EMPTY_REPORT_FILTERS)
  const [page, setPage] = useState(1)
  const [exporting, setExporting] = useState<'csv' | 'pdf' | null>(null)
  const allowed = can('reports.read')
  const catalog = useCatalog(allowed)
  const meta = catalog.data?.find((r) => r.key === key)
  const supported = meta?.filters ?? []
  const opts = useFilterOptions({ product: supported.includes('product'), dealer: supported.includes('dealer'), warehouse: supported.includes('warehouse') })
  const problem = dateRangeProblem(f.from, f.to)
  const query = reportQuery(f, supported)
  const res = useQuery({
    queryKey: ['/reports', key, query, page],
    queryFn: ({ signal }) => api.get<ReportResult>(`/reports/${key}`, { ...query, page, page_size: PAGE_SIZE }, signal),
    enabled: allowed && !!meta && !problem,
    placeholderData: (prev) => prev,
  })
  if (!allowed) return (<><PageHeader title="Report" /><AccessDenied /></>)
  // Changing a filter or the sort goes back to page 1; paging keeps every filter.
  const set = (patch: Partial<ReportFilters>) => { setF((x) => ({ ...x, ...patch })); setPage(1) }
  const download = async (format: 'csv' | 'pdf') => {
    setExporting(format)
    try {
      const blob = await api.blob(`/reports/${key}/export`, { ...query, format })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `invtrack-${key}-${businessToday()}.${format}`
      a.click()
      URL.revokeObjectURL(url)
    } catch (err) {
      toast.error(errorMessage(err))
    } finally {
      setExporting(null)
    }
  }
  if (catalog.isSuccess && !meta) {
    return (
      <>
        <PageHeader title="Report" actions={<Button variant="outline" asChild><Link to="/reports"><ArrowLeft /> Reports</Link></Button>} />
        <EmptyState title="Report not available" description="This report does not exist or your role cannot open it." />
      </>
    )
  }
  const r = res.data
  const showWarehouse = supported.includes('warehouse') && (opts.warehouses?.length ?? 0) > 1
  const filtered = Object.entries(query).some(([k, v]) => k !== 'sort' && v !== undefined)
  return (
    <>
      <PageHeader title={meta?.title ?? 'Report'} description={meta?.description}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Button variant="outline" asChild><Link to="/reports"><ArrowLeft /> Reports</Link></Button>
            {can('reports.export') ? (
              <>
                <Button variant="outline" disabled={!!exporting || !r || !!problem} onClick={() => void download('csv')}>{exporting === 'csv' ? <Loader2 className="animate-spin" /> : <FileSpreadsheet />} CSV</Button>
                <Button variant="outline" disabled={!!exporting || !r || !!problem} onClick={() => void download('pdf')}>{exporting === 'pdf' ? <Loader2 className="animate-spin" /> : <Download />} PDF</Button>
              </>
            ) : null}
          </div>
        } />
      <Card className="mb-3 py-3">
        <CardContent className="flex flex-col gap-2 px-3 lg:flex-row lg:flex-wrap lg:items-center">
          <SearchInput value={f.q} onChange={(q) => set({ q })} placeholder="Search" />
          {supported.includes('product') ? <OptionSelect label="Product" value={f.product} options={opts.products} onChange={(product) => set({ product })} /> : null}
          {supported.includes('dealer') && opts.dealers ? <OptionSelect label="Dealer" value={f.dealer} options={opts.dealers} onChange={(dealer) => set({ dealer })} /> : null}
          {showWarehouse ? <OptionSelect label="Warehouse" value={f.warehouse} options={opts.warehouses} onChange={(warehouse) => set({ warehouse })} /> : null}
          {supported.includes('date') ? (
            <div className="flex items-center gap-2">
              <Input type="date" aria-label="From" value={f.from} onChange={(e) => set({ from: e.target.value })} className="w-full sm:w-40" />
              <span className="text-muted-foreground">–</span>
              <Input type="date" aria-label="To" value={f.to} onChange={(e) => set({ to: e.target.value })} className="w-full sm:w-40" aria-invalid={!!problem} />
            </div>
          ) : null}
          {filtered ? <Button variant="ghost" size="sm" onClick={() => set({ ...EMPTY_REPORT_FILTERS, sort: f.sort })}>Clear filters</Button> : null}
        </CardContent>
      </Card>
      {problem ? <p className="mb-2 text-sm text-destructive" role="alert">{problem}</p> : null}
      {meta?.date_basis ? <p className="mb-2 text-xs text-muted-foreground">Date filter applies to: {meta.date_basis.toLowerCase()} (Asia/Karachi business days).</p> : null}
      {res.isError ? <ErrorState error={res.error} onRetry={() => void res.refetch()} /> : !r ? <Skeleton className="h-96 w-full" /> : (
        <Card className={cn('gap-0 overflow-hidden py-0', res.isFetching && 'opacity-70')}>
          <div className="flex items-center justify-between border-b px-4 py-2 text-xs text-muted-foreground">
            <span>{formatQty(r.total)} row{r.total === 1 ? '' : 's'}</span>
            <span>Generated {formatDateTime(r.generated_at)}</span>
          </div>
          {r.rows.length === 0 ? <EmptyState title="No rows match these filters" description={filtered ? 'Clear or change the filters.' : 'There is no data for this report yet.'} /> : (
            <div className="overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow className="hover:bg-transparent">
                    {r.columns.map((c) => (
                      <TableHead key={c.key} className={cn('whitespace-nowrap', numeric(c) && 'text-right', c.sortable && 'cursor-pointer select-none hover:text-foreground')}
                        onClick={() => c.sortable && set({ sort: nextSort(f.sort, c.key) })}
                        aria-sort={f.sort === c.key ? 'ascending' : f.sort === `-${c.key}` ? 'descending' : undefined}>
                        {c.label}{f.sort === c.key ? ' ▲' : f.sort === `-${c.key}` ? ' ▼' : ''}
                      </TableHead>
                    ))}
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {r.rows.map((row, i) => <TableRow key={i}>{r.columns.map((c) => <TableCell key={c.key} className={cn('text-xs', numeric(c) && 'text-right')}><Cell v={row[c.key]} c={c} /></TableCell>)}</TableRow>)}
                </TableBody>
                {Object.keys(r.totals).length ? (
                  <TableFooter>
                    <TableRow>{r.columns.map((c, i) => <TableCell key={c.key} className={cn('text-xs font-semibold', numeric(c) && 'text-right')}>{c.key in r.totals ? <Cell v={r.totals[c.key]} c={c} /> : i === 0 ? 'Total (all pages)' : ''}</TableCell>)}</TableRow>
                  </TableFooter>
                ) : null}
              </Table>
            </div>
          )}
          {r.total > 0 ? <Pagination page={page} pageSize={PAGE_SIZE} total={r.total} onPage={setPage} /> : null}
        </Card>
      )}
    </>
  )
}
