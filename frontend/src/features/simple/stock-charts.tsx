import { useQuery } from '@tanstack/react-query'
import { Bar, CartesianGrid, ComposedChart, Legend, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'

import { ErrorState } from '@/components/data/states'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { api } from '@/lib/api/client'
import type { MovementTrends, TrendGranularity } from '@/lib/api/types'
import { formatQty, periodLabel } from '@/lib/stock'

/** Dashboard / analytics refresh interval (the same 60 s as the original Phase 6 dashboard). */
export const REFRESH_MS = 60_000

export interface TrendParams {
  granularity: TrendGranularity
  date_from?: string
  date_to?: string
  product_id?: string
  warehouse_id?: string
}

/** GET /stock/analytics/movements. Keys start with '/stock/analytics' so Stock In / Out invalidate them. */
export function useMovementTrends(params: TrendParams, enabled = true) {
  return useQuery({
    queryKey: ['/stock/analytics', 'movements', params],
    queryFn: ({ signal }) => api.get<MovementTrends>('/stock/analytics/movements', { ...params }, signal),
    enabled,
    refetchInterval: REFRESH_MS,
  })
}

export function GranularityToggle({ value, onChange }: { value: TrendGranularity; onChange: (g: TrendGranularity) => void }) {
  return (
    <Tabs value={value} onValueChange={(v) => onChange(v as TrendGranularity)}>
      <TabsList aria-label="Group by">
        <TabsTrigger value="day">Day</TabsTrigger>
        <TabsTrigger value="week">Week</TabsTrigger>
        <TabsTrigger value="month">Month</TabsTrigger>
      </TabsList>
    </Tabs>
  )
}

/**
 * Stock In vs Stock Out per period (bars) and the net change (line), from the stock ledger.
 * Movements of the earlier warehouse workflow are shown only when there are any, as their own
 * series (never added to Stock In / Stock Out).
 */
export function MovementTrendChart({ query, height = 260 }: { query: ReturnType<typeof useMovementTrends>; height?: number }) {
  if (query.isError) return <ErrorState error={query.error} onRetry={() => void query.refetch()} />
  const d = query.data
  if (!d) return <Skeleton className="w-full" style={{ height }} />
  const other = d.has_other_movements
  const data = d.points.map((p) => ({
    period: periodLabel(p.period_start, d.granularity),
    'Stock in': p.stock_in,
    'Stock out': p.stock_out,
    ...(other ? { 'Other in': p.other_in, 'Other out': p.other_out } : {}),
    Net: p.net,
  }))
  const t = d.totals
  return (
    <div className="flex flex-col gap-3">
      <dl className="grid grid-cols-2 gap-2 text-sm sm:grid-cols-4">
        <div><dt className="text-muted-foreground">Stock in</dt><dd className="font-semibold tabular-nums text-emerald-600 dark:text-emerald-400">+{formatQty(t.stock_in)}<span className="ml-1 text-xs font-normal text-muted-foreground">({t.receipts} receipt{t.receipts === 1 ? '' : 's'})</span></dd></div>
        <div><dt className="text-muted-foreground">Stock out</dt><dd className="font-semibold tabular-nums text-red-600 dark:text-red-400">−{formatQty(t.stock_out)}<span className="ml-1 text-xs font-normal text-muted-foreground">({t.issues} issue{t.issues === 1 ? '' : 's'})</span></dd></div>
        <div><dt className="text-muted-foreground">Net change</dt><dd className="font-semibold tabular-nums">{t.net > 0 ? '+' : ''}{formatQty(t.net)}</dd></div>
        <div><dt className="text-muted-foreground">Period</dt><dd className="tabular-nums">{d.date_from} → {d.date_to}</dd></div>
      </dl>
      <div style={{ height }} role="img" aria-label={`Stock in and stock out per ${d.granularity}`}>
        <ResponsiveContainer>
          <ComposedChart data={data}>
            <CartesianGrid strokeDasharray="3 3" className="stroke-border" />
            <XAxis dataKey="period" tick={{ fontSize: 11 }} minTickGap={16} />
            <YAxis tick={{ fontSize: 11 }} allowDecimals={false} width={48} />
            <Tooltip />
            <Legend wrapperStyle={{ fontSize: 11 }} />
            <Bar dataKey="Stock in" fill="var(--chart-2)" />
            <Bar dataKey="Stock out" fill="var(--chart-5)" />
            {other ? <Bar dataKey="Other in" fill="var(--chart-3)" /> : null}
            {other ? <Bar dataKey="Other out" fill="var(--chart-4)" /> : null}
            <Line dataKey="Net" type="monotone" stroke="var(--chart-1)" strokeWidth={2} dot={false} />
          </ComposedChart>
        </ResponsiveContainer>
      </div>
      <p className="text-xs text-muted-foreground">
        Quantities in each product's own unit, from the stock ledger, by the time each movement was recorded. A Stock Out that used several batches counts as one issue.
        {other ? ' “Other” are movements of the earlier warehouse workflow.' : ''}
      </p>
    </div>
  )
}
