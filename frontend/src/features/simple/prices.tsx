import { zodResolver } from '@hookform/resolvers/zod'
import { useQuery } from '@tanstack/react-query'
import { ArrowDown, ArrowUp, History, Plus } from 'lucide-react'
import { useState } from 'react'
import { useForm } from 'react-hook-form'
import { Link } from 'react-router'
import { toast } from 'sonner'
import { z } from 'zod'

import { Pagination } from '@/components/data/DataTable'
import { EmptyState, ErrorState } from '@/components/data/states'
import { SelectField, TextAreaField, TextField } from '@/components/forms/fields'
import { FormDialog } from '@/components/forms/FormDialog'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { api } from '@/lib/api/client'
import { useList, useOptions, useWrite } from '@/lib/api/hooks'
import type { CurrentPrice, Partner, Product, SupplierPrice } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { formatDateTime } from '@/lib/format'
import { applyServerErrors } from '@/lib/forms'
import { formatMoney } from '@/lib/stock'
import { cn } from '@/lib/utils'

/** Query paths invalidated after a price is recorded. */
const PRICE_PATHS = ['/supplier-prices', '/supplier-prices/current', '/supplier-prices/review', '/stock/reorder-suggestions']

export type PriceScope = { productId: string; supplierId?: never } | { supplierId: string; productId?: never }

function scopeQuery(scope: PriceScope) {
  return scope.productId ? { product_id: scope.productId } : { supplier_id: scope.supplierId! }
}

export function useCurrentPrices(scope: PriceScope) {
  const query = scopeQuery(scope)
  return useQuery({
    queryKey: ['/supplier-prices/current', query],
    queryFn: ({ signal }) => api.get<CurrentPrice[]>('/supplier-prices/current', query, signal),
  })
}

// ------------------------------------------------------------------ record a price

const priceSchema = z.object({
  other_id: z.string().min(1, 'Required'),
  unit_price: z
    .string()
    .trim()
    .min(1, 'Price is required')
    .regex(/^\d{1,12}(\.\d{1,2})?$/, 'Enter an amount like 5000 or 4999.50 (at most 2 decimals)')
    .refine((v) => Number(v) > 0, 'The price must be more than 0'),
  notes: z.string().max(2000, 'At most 2000 characters'),
})
type PriceForm = z.infer<typeof priceSchema>

/** Record a new price. With a product scope the user picks the dealer, and vice versa. A fixed
 *  `presetOtherId` (e.g. "update this dealer's price") pre-selects the other side. */
export function RecordPriceDialog({ scope, presetOtherId, onClose }: { scope: PriceScope; presetOtherId?: string; onClose: () => void }) {
  const forProduct = !!scope.productId
  const dealers = useOptions<Partner>('/suppliers', forProduct)
  const products = useOptions<Product>('/products', !forProduct)
  const [formError, setFormError] = useState<string | null>(null)
  const form = useForm<PriceForm>({ resolver: zodResolver(priceSchema), defaultValues: { other_id: presetOtherId ?? '', unit_price: '', notes: '' } })
  const save = useWrite<PriceForm, SupplierPrice>(
    (v, key) =>
      api.post<SupplierPrice>(
        '/supplier-prices',
        {
          supplier_id: forProduct ? v.other_id : scope.supplierId,
          product_id: forProduct ? scope.productId : v.other_id,
          unit_price: v.unit_price,
          notes: v.notes.trim() || null,
        },
        key,
      ),
    PRICE_PATHS,
  )
  const onSubmit = form.handleSubmit(async (v) => {
    setFormError(null)
    try {
      const saved = await save.mutateAsync(v)
      toast.success('Price recorded', { description: `${saved.supplier.name} · ${saved.product.name}: ${formatMoney(saved.unit_price)} per ${saved.product.unit}` })
      onClose()
    } catch (err) {
      setFormError(applyServerErrors(err, form.setError, ['unit_price', 'notes']))
    }
  })
  const options = forProduct
    ? (dealers.data ?? []).map((d) => ({ value: d.id, label: `${d.name} (${d.code})` }))
    : (products.data ?? []).map((p) => ({ value: p.id, label: `${p.name} (${p.sku}) · per ${p.unit}` }))

  return (
    <FormDialog
      open
      onOpenChange={(o) => !o && onClose()}
      title="Record a dealer price"
      description="The new price becomes the dealer's latest price. Earlier prices are kept in the history."
      onSubmit={onSubmit}
      submitting={save.isPending}
      submitLabel="Save price"
      formError={formError}
    >
      <SelectField
        control={form.control}
        name="other_id"
        label={forProduct ? 'Dealer' : 'Product'}
        required
        disabled={!!presetOtherId}
        placeholder={forProduct ? 'Choose a dealer' : 'Choose a product'}
        options={options}
        error={form.formState.errors.other_id?.message}
        hint={options.length === 0 ? (forProduct ? 'No active dealers yet: add one under Dealers.' : 'No active products yet: add one under Products & Stock.') : undefined}
      />
      <TextField register={form.register} name="unit_price" label="Price per unit (Rs.)" required inputMode="decimal" placeholder="e.g. 5000" error={form.formState.errors.unit_price?.message} />
      <TextAreaField register={form.register} name="notes" label="Note (optional)" rows={2} error={form.formState.errors.notes?.message} />
    </FormDialog>
  )
}

// ------------------------------------------------------------------ latest prices + comparison

function Change({ change }: { change: string | null }) {
  if (change === null) return <span className="text-muted-foreground">First price</span>
  const n = Number(change)
  if (n === 0) return <span className="text-muted-foreground">No change</span>
  const up = n > 0
  return (
    <span className={cn('inline-flex items-center gap-1 font-medium', up ? 'text-red-600 dark:text-red-400' : 'text-emerald-600 dark:text-emerald-400')}>
      {up ? <ArrowUp className="size-3.5" /> : <ArrowDown className="size-3.5" />}
      {formatMoney(Math.abs(n))}
    </span>
  )
}

function Comparison({ row }: { row: CurrentPrice }) {
  if (!row.supplier.is_active) return <Badge variant="outline">Dealer inactive</Badge>
  if (row.is_lowest) return <Badge className="bg-emerald-600 text-white hover:bg-emerald-600">Lowest price</Badge>
  if (row.above_lowest === null) return null
  return <span className="text-sm text-muted-foreground">{formatMoney(row.above_lowest)} above lowest</span>
}

/**
 * Latest prices. Product scope: one row per dealer, cheapest first (the comparison).
 * Dealer scope: one row per product this dealer supplies, compared with other dealers.
 */
export function CurrentPricesCard({ scope, canRecord, unit }: { scope: PriceScope; canRecord: boolean; unit?: string }) {
  const forProduct = !!scope.productId
  const q = useCurrentPrices(scope)
  const [dialog, setDialog] = useState<{ preset?: string } | null>(null)
  const rows = q.data ?? []

  return (
    <Card>
      <CardHeader className="flex flex-row items-start justify-between gap-4">
        <div>
          <CardTitle className="text-base">{forProduct ? 'Dealer prices' : 'Products & prices'}</CardTitle>
          <CardDescription>
            {forProduct
              ? `Latest price of each dealer${unit ? ` per ${unit}` : ''}, cheapest first. Inactive dealers are never marked as lowest.`
              : 'Products this dealer supplies, with its latest price compared with other dealers.'}
          </CardDescription>
        </div>
        {canRecord ? (
          <Button size="sm" onClick={() => setDialog({})}>
            <Plus /> Record price
          </Button>
        ) : null}
      </CardHeader>
      <CardContent>
        {q.isError ? (
          <ErrorState error={q.error} onRetry={() => void q.refetch()} />
        ) : q.isPending ? (
          <Skeleton className="h-24 w-full" />
        ) : rows.length === 0 ? (
          <EmptyState
            title={forProduct ? 'No dealer prices yet' : 'No products linked yet'}
            description={forProduct ? 'Record a price to link a dealer to this product.' : 'Record a price to link a product to this dealer.'}
          />
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{forProduct ? 'Dealer' : 'Product'}</TableHead>
                <TableHead className="text-right">Latest price</TableHead>
                <TableHead className="hidden sm:table-cell">Change</TableHead>
                <TableHead className="hidden md:table-cell">Updated</TableHead>
                <TableHead>Comparison</TableHead>
                {canRecord ? <TableHead className="w-0" /> : null}
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((r) => (
                <TableRow key={`${r.supplier.id}-${r.product.id}`} className={cn(!r.supplier.is_active && 'opacity-60')}>
                  <TableCell>
                    {forProduct ? (
                      <Link to={`/dealers/${r.supplier.id}`} className="font-medium hover:underline">{r.supplier.name}</Link>
                    ) : (
                      <Link to={`/products/${r.product.id}`} className="font-medium hover:underline">{r.product.name}</Link>
                    )}
                    <div className="text-xs text-muted-foreground">
                      {forProduct ? r.supplier.code : `${r.product.sku} · per ${r.product.unit}`}
                      {r.previous_price !== null ? ` · before: ${formatMoney(r.previous_price)}` : ''}
                    </div>
                  </TableCell>
                  <TableCell className="text-right font-semibold tabular-nums">{formatMoney(r.unit_price)}</TableCell>
                  <TableCell className="hidden sm:table-cell"><Change change={r.change} /></TableCell>
                  <TableCell className="hidden whitespace-nowrap text-muted-foreground md:table-cell">{formatDateTime(r.recorded_at)}</TableCell>
                  <TableCell><Comparison row={r} /></TableCell>
                  {canRecord ? (
                    <TableCell>
                      <Button
                        variant="ghost"
                        size="sm"
                        disabled={!r.supplier.is_active || !r.product.is_active}
                        title={!r.supplier.is_active || !r.product.is_active ? 'Reactivate first to record a new price' : undefined}
                        onClick={() => setDialog({ preset: forProduct ? r.supplier.id : r.product.id })}
                      >
                        Update
                      </Button>
                    </TableCell>
                  ) : null}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </CardContent>
      {dialog ? <RecordPriceDialog scope={scope} presetOtherId={dialog.preset} onClose={() => setDialog(null)} /> : null}
    </Card>
  )
}

// ------------------------------------------------------------------ full history

export function PriceHistoryCard({ scope }: { scope: PriceScope }) {
  const forProduct = !!scope.productId
  const { can } = useAuth()
  const [page, setPage] = useState(1)
  const pageSize = 10
  const list = useList<SupplierPrice>('/supplier-prices', { ...scopeQuery(scope), page, page_size: pageSize }, can('suppliers.read'))
  const items = list.data?.items ?? []

  return (
    <Card className="gap-0 overflow-hidden pb-0">
      <CardHeader className="pb-4">
        <CardTitle className="flex items-center gap-2 text-base">
          <History className="size-4" /> Price history
        </CardTitle>
        <CardDescription>Every price ever recorded, newest first. Nothing is overwritten.</CardDescription>
      </CardHeader>
      {list.isError ? (
        <CardContent className="pb-6"><ErrorState error={list.error} onRetry={() => void list.refetch()} /></CardContent>
      ) : list.isPending ? (
        <CardContent className="pb-6"><Skeleton className="h-20 w-full" /></CardContent>
      ) : items.length === 0 ? (
        <CardContent className="pb-6"><p className="text-sm text-muted-foreground">No prices recorded yet.</p></CardContent>
      ) : (
        <>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="pl-6">Recorded</TableHead>
                <TableHead>{forProduct ? 'Dealer' : 'Product'}</TableHead>
                <TableHead className="text-right">Price</TableHead>
                <TableHead className="hidden md:table-cell">By</TableHead>
                <TableHead className="hidden lg:table-cell">Note</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {items.map((h) => (
                <TableRow key={h.id}>
                  <TableCell className="whitespace-nowrap pl-6 text-muted-foreground">{formatDateTime(h.recorded_at)}</TableCell>
                  <TableCell className="font-medium">{forProduct ? h.supplier.name : h.product.name}</TableCell>
                  <TableCell className="text-right tabular-nums">{formatMoney(h.unit_price)}</TableCell>
                  <TableCell className="hidden text-muted-foreground md:table-cell">{h.recorded_by_name ?? '—'}</TableCell>
                  <TableCell className="hidden max-w-64 truncate text-muted-foreground lg:table-cell">{h.notes ?? ''}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          {list.data && list.data.total > pageSize ? <Pagination page={page} pageSize={pageSize} total={list.data.total} onPage={setPage} /> : null}
        </>
      )}
    </Card>
  )
}
