/**
 * Phase 7 — dealer price warning & alternatives.
 *
 * The reorder flow opens ReorderDialog: it shows the dealer to order from (the product's
 * preferred dealer, else the cheapest active dealer) with its latest recorded price compared with
 * the LAST ACCEPTED price. When the preferred dealer's price went up, the user must accept or
 * reject the increase before continuing with that dealer. Rejecting shows the active alternative
 * dealers with their latest recorded prices; choosing one opens a pre-filled DRAFT. Nothing here
 * creates, submits, approves or sends a purchase order: the draft is only saved by the user.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, ArrowRight, Check, CheckCircle2, Loader2, X } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { toast } from 'sonner'

import { EmptyState, ErrorState } from '@/components/data/states'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { api } from '@/lib/api/client'
import { useWrite } from '@/lib/api/hooks'
import type { PriceAlternative, PriceDecision, PriceReview, Product } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { formatDateTime } from '@/lib/format'
import { toastError } from '@/lib/forms'
import { dealerPrefill, formatMoney, type POPrefill } from '@/lib/stock'
import { cn } from '@/lib/utils'

import { useCurrentPrices } from './prices'

/** Queries whose figures change when a decision is recorded. */
export const DECISION_QUERIES = ['/supplier-prices/review', '/supplier-prices/decisions', '/stock/reorder-suggestions']

/** The price review of a product (its preferred dealer, or `supplierId` when given). */
export function usePriceReview(productId: string | null | undefined, supplierId?: string | null, enabled = true) {
  const params: Record<string, string> = productId ? { product_id: productId } : {}
  if (supplierId) params.supplier_id = supplierId
  return useQuery({
    queryKey: ['/supplier-prices/review', params],
    queryFn: ({ signal }) => api.get<PriceReview>('/supplier-prices/review', params, signal),
    enabled: enabled && !!productId,
  })
}

/** "+Rs. 20.00 (+20.0%)" style increase text. */
function increaseText(r: PriceReview): string {
  const pct = r.increase_percent ? ` (+${r.increase_percent}%)` : ''
  return `+${formatMoney(r.increase)}${pct}`
}

/** The warning box: last accepted price → new price, and the decision if any. */
export function PriceIncreaseNotice({ review, className }: { review: PriceReview; className?: string }) {
  if (review.status !== 'INCREASE_PENDING' && review.status !== 'INCREASE_REJECTED') return null
  const rejected = review.status === 'INCREASE_REJECTED'
  const unit = review.product.unit
  return (
    <div role="alert" className={cn('flex gap-2 rounded-md border px-3 py-2 text-sm', rejected ? 'border-destructive/30 bg-destructive/5' : 'border-amber-500/40 bg-amber-500/10', className)}>
      <AlertTriangle className={cn('mt-0.5 size-4 shrink-0', rejected ? 'text-destructive' : 'text-amber-600')} />
      <div className="flex flex-col gap-0.5">
        <span className="font-medium">
          {rejected ? 'Price increase rejected' : 'Price increase'}: {review.dealer?.name}
        </span>
        <span className="tabular-nums">
          Last accepted {formatMoney(review.baseline?.unit_price)} → now {formatMoney(review.latest?.unit_price)} per {unit}{' '}
          <span className="font-medium text-red-600 dark:text-red-400">{increaseText(review)}</span>
        </span>
        <span className="text-xs text-muted-foreground">
          New price recorded {formatDateTime(review.event?.recorded_at)}
          {review.decision ? ` · rejected by ${review.decision.decided_by_name ?? 'a user'} on ${formatDateTime(review.decision.decided_at)}` : ''}
        </span>
      </div>
    </div>
  )
}

/** Accept / Reject buttons for the current increase (shown only when the server allows it). */
export function PriceDecisionButtons({ review, onDecided, size = 'default' }: { review: PriceReview; onDecided?: (d: PriceDecision) => void; size?: 'default' | 'sm' }) {
  const decide = useWrite<'ACCEPTED' | 'REJECTED', PriceDecision>(
    (decision, key) => api.post<PriceDecision>('/supplier-prices/decisions', { supplier_price_id: review.event!.id, decision }, key),
    DECISION_QUERIES,
  )
  const [pending, setPending] = useState<'ACCEPTED' | 'REJECTED' | null>(null)
  if (!review.can_decide || !review.event) return null
  const run = async (decision: 'ACCEPTED' | 'REJECTED') => {
    setPending(decision)
    try {
      const d = await decide.mutateAsync(decision)
      toast.success(decision === 'ACCEPTED' ? 'Price increase accepted' : 'Price increase rejected', {
        description: `${review.dealer?.name}: ${formatMoney(d.new_price)} per ${review.product.unit}`,
      })
      onDecided?.(d)
    } catch (err) {
      toastError(err, 'Could not record the decision')
    } finally {
      setPending(null)
    }
  }
  return (
    <div className="flex flex-wrap gap-2">
      <Button type="button" size={size} disabled={decide.isPending} onClick={() => void run('ACCEPTED')}>
        {pending === 'ACCEPTED' ? <Loader2 className="animate-spin" /> : <Check />} Accept new price
      </Button>
      <Button type="button" size={size} variant="outline" disabled={decide.isPending} onClick={() => void run('REJECTED')}>
        {pending === 'REJECTED' ? <Loader2 className="animate-spin" /> : <X />} Reject
      </Button>
    </div>
  )
}

function AlternativeList({ review, chosen, onChoose }: { review: PriceReview; chosen: string | null; onChoose: (a: PriceAlternative) => void }) {
  if (!review.alternatives.length) {
    return (
      <EmptyState
        title="No alternative dealers"
        description="No other active dealer has a recorded price for this product. Record dealer prices on the product page, or continue without a price."
        action={<Button asChild variant="outline" size="sm"><Link to={`/products/${review.product.id}`}>Open product</Link></Button>}
      />
    )
  }
  return (
    <ul className="flex flex-col gap-2" aria-label="Alternative dealers">
      {review.alternatives.map((a) => {
        const cheaper = a.difference !== null && a.difference.startsWith('-')
        return (
          <li key={a.supplier.id}>
            <button
              type="button"
              onClick={() => onChoose(a)}
              aria-pressed={chosen === a.supplier.id}
              className={cn('flex w-full items-center justify-between gap-3 rounded-md border px-3 py-2 text-left text-sm hover:bg-muted', chosen === a.supplier.id && 'border-primary ring-1 ring-primary')}
            >
              <span className="flex flex-col">
                <span className="font-medium">{a.supplier.name}</span>
                <span className="text-xs text-muted-foreground">{a.supplier.code} · recorded {formatDateTime(a.latest.recorded_at)}</span>
              </span>
              <span className="flex flex-col items-end tabular-nums">
                <span className="font-medium">{formatMoney(a.latest.unit_price)} / {review.product.unit}</span>
                <span className="flex gap-1 text-xs">
                  {a.is_lowest ? <Badge className="bg-emerald-600 text-white hover:bg-emerald-600">Lowest</Badge> : null}
                  {a.review_status === 'INCREASE_REJECTED' ? <Badge variant="destructive">Rejected price</Badge> : null}
                  {a.difference !== null ? <span className={cheaper ? 'text-emerald-600' : 'text-muted-foreground'}>{a.difference.startsWith('-') ? '' : '+'}{formatMoney(a.difference)} vs current</span> : null}
                </span>
              </span>
            </button>
          </li>
        )
      })}
    </ul>
  )
}

/**
 * Create a purchase order from a reorder suggestion or alert, going through the price warning.
 * Without dealer-price access the draft opens directly (no dealer, no price), as before.
 */
export function ReorderDialog({ product, qty, onClose }: { product: { id: string; name: string; unit: string }; qty: number; onClose: () => void }) {
  const navigate = useNavigate()
  const qc = useQueryClient()
  const review = usePriceReview(product.id)
  const [choice, setChoice] = useState<PriceAlternative | null>(null)
  const r = review.data

  const open = (prefill: POPrefill) => {
    onClose()
    navigate('/purchase-orders/new', { state: { prefill } })
  }
  const withDealer = (dealerId: string, price: { id: string; unit_price: string } | null, rejected = false) =>
    open(dealerPrefill({ product, qty, dealerId, price, allowed: !!r?.prefill_allowed, rejected }))

  const preferredInactive = !!r?.preferred_dealer && !r.preferred_dealer.is_active
  const warning = r?.status === 'INCREASE_PENDING' && r.dealer_source === 'PREFERRED'
  const rejected = r?.status === 'INCREASE_REJECTED'

  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Reorder {product.name}</DialogTitle>
          <DialogDescription>
            Opens a pre-filled <strong>draft</strong> purchase order for {qty} {product.unit}. Nothing is ordered until you save, submit and approve it.
          </DialogDescription>
        </DialogHeader>

        {review.isError ? <ErrorState error={review.error} onRetry={() => void review.refetch()} /> : !r ? (
          <div className="flex flex-col gap-2" aria-busy="true"><Skeleton className="h-16 w-full" /><Skeleton className="h-10 w-full" /></div>
        ) : (
          <div className="flex flex-col gap-3 text-sm">
            {preferredInactive ? (
              <p role="status" className="rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2">
                The preferred dealer <strong>{r.preferred_dealer!.name}</strong> is inactive.
                {r.dealer ? <> Showing the cheapest active dealer instead.</> : null}{' '}
                <Link to={`/products/${product.id}`} className="text-primary underline">Change the preferred dealer</Link>
              </p>
            ) : null}
            {!r.prefill_allowed ? (
              <p className="text-xs text-muted-foreground">This product is weighed: its dealer price is not pre-filled (the unit is not established). Enter the price on the order.</p>
            ) : null}

            {!r.dealer ? (
              <EmptyState title="No dealer price recorded" description="No active dealer has a recorded price for this product. The draft opens without a dealer or price." />
            ) : (
              <div className="flex items-center justify-between gap-3 rounded-md border px-3 py-2">
                <div className="flex flex-col">
                  <span className="font-medium">{r.dealer.name}</span>
                  <span className="text-xs text-muted-foreground">{r.dealer_source === 'PREFERRED' ? 'Preferred dealer' : 'Cheapest active dealer (no preferred dealer set)'}</span>
                </div>
                <div className="text-right tabular-nums">
                  <div className="font-medium">{formatMoney(r.latest?.unit_price)} / {product.unit}</div>
                  {r.status === 'OK' ? <div className="flex items-center justify-end gap-1 text-xs text-emerald-700 dark:text-emerald-400"><CheckCircle2 className="size-3" /> Accepted price</div> : null}
                </div>
              </div>
            )}

            {warning || rejected ? <PriceIncreaseNotice review={r} /> : null}
            {warning && !r.can_decide ? (
              <p className="text-xs text-muted-foreground">You cannot accept or reject price increases. Ask someone who manages purchase orders.</p>
            ) : null}

            {rejected ? (
              <div className="flex flex-col gap-2">
                <span className="font-medium">Choose an alternative dealer</span>
                <AlternativeList review={r} chosen={choice?.supplier.id ?? null} onChoose={setChoice} />
              </div>
            ) : null}
          </div>
        )}

        <DialogFooter className="flex-wrap gap-2">
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          {!r ? null : warning ? (
            <PriceDecisionButtons review={r} onDecided={() => void qc.invalidateQueries({ queryKey: ['/supplier-prices/review'] })} />
          ) : rejected ? (
            <>
              <Button variant="outline" onClick={() => withDealer(r.dealer!.id, null, true)} title="Opens the draft with this dealer but without the rejected price">
                Continue with {r.dealer!.name} (no price)
              </Button>
              <Button disabled={!choice} onClick={() => choice && withDealer(choice.supplier.id, choice.latest, choice.review_status === 'INCREASE_REJECTED')}>
                Use {choice ? choice.supplier.name : 'alternative'} <ArrowRight />
              </Button>
            </>
          ) : r.dealer ? (
            <Button onClick={() => withDealer(r.dealer!.id, r.latest)}>Open draft order <ArrowRight /></Button>
          ) : (
            <Button onClick={() => open(dealerPrefill({ product, qty, dealerId: '', price: null, allowed: false }))}>Open draft order <ArrowRight /></Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

/** The reorder entry point: the dialog for users who may see dealer prices, else straight to the draft. */
export function useReorder() {
  const { can } = useAuth()
  const navigate = useNavigate()
  const [target, setTarget] = useState<{ product: { id: string; name: string; unit: string }; qty: number } | null>(null)
  const start = (product: { id: string; name: string; unit: string }, qty: number) => {
    if (can('suppliers.read')) setTarget({ product, qty })
    else navigate('/purchase-orders/new', { state: { prefill: dealerPrefill({ product, qty, dealerId: '', price: null, allowed: false }) } })
  }
  const dialog = target ? <ReorderDialog key={target.product.id} product={target.product} qty={target.qty} onClose={() => setTarget(null)} /> : null
  return { start, dialog }
}

/**
 * Product page: the product's preferred dealer (configurable with products.manage). Only active
 * dealers with a recorded price for the product can be chosen; the server checks the same. The
 * preferred dealer is never changed automatically, even when another dealer becomes cheaper.
 */
export function PreferredDealerCard({ product }: { product: Product }) {
  const { can } = useAuth()
  const canManage = can('products.manage') && product.is_active
  const prices = useCurrentPrices({ productId: product.id })
  const review = usePriceReview(product.id)
  const [picked, setPicked] = useState<string>('')
  const save = useWrite<string | null, Product>(
    (supplierId, key) => api.patch<Product>(`/products/${product.id}`, { preferred_supplier_id: supplierId, version: product.version }, key),
    ['/products', ...DECISION_QUERIES],
  )
  const pref = product.preferred_supplier ?? null
  const choices = (prices.data ?? []).filter((c) => c.supplier.is_active)
  const run = async (supplierId: string | null) => {
    try {
      await save.mutateAsync(supplierId)
      setPicked('')
      toast.success(supplierId ? 'Preferred dealer saved' : 'Preferred dealer cleared')
    } catch (err) {
      toastError(err, 'Could not save the preferred dealer')
    }
  }
  const r = review.data
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Preferred dealer</CardTitle>
        <CardDescription>Reorders use this dealer. It never changes by itself when another dealer becomes cheaper; cheaper dealers are offered as alternatives.</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3 text-sm">
        {pref ? (
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-medium" data-testid="preferred-dealer-name">{pref.name}</span>
            <span className="text-muted-foreground">{pref.code}</span>
            {pref.is_active ? null : <Badge variant="destructive">Inactive</Badge>}
          </div>
        ) : (
          <p className="text-muted-foreground">Not set. Reorders suggest the cheapest active dealer.</p>
        )}
        {pref && !pref.is_active ? (
          <p role="status" className="rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2">
            {pref.name} is inactive, so reorders suggest the cheapest active dealer instead. Choose another preferred dealer{canManage ? ' below' : ''}.
          </p>
        ) : null}
        {review.isError ? <ErrorState error={review.error} onRetry={() => void review.refetch()} /> : null}
        {pref && pref.is_active && r && r.dealer_source === 'PREFERRED' ? (
          r.status === 'OK' ? (
            <p className="tabular-nums text-muted-foreground">Latest price {formatMoney(r.latest?.unit_price)} per {product.unit} (accepted).</p>
          ) : (
            <div className="flex flex-col gap-2">
              <PriceIncreaseNotice review={r} />
              <PriceDecisionButtons review={r} size="sm" />
            </div>
          )
        ) : null}
        {canManage ? (
          prices.isError ? <ErrorState error={prices.error} onRetry={() => void prices.refetch()} /> : !prices.data ? <Skeleton className="h-9 w-64" /> : choices.length === 0 ? (
            <p className="text-muted-foreground">Record a dealer price for this product first (Dealer prices below), then choose its dealer here.</p>
          ) : (
            <div className="flex flex-wrap items-end gap-2">
              <div className="flex flex-col gap-1">
                <label htmlFor="preferred-dealer" className="text-xs text-muted-foreground">Change preferred dealer</label>
                <Select value={picked} onValueChange={setPicked}>
                  <SelectTrigger id="preferred-dealer" className="w-72" aria-label="Preferred dealer"><SelectValue placeholder="Choose a dealer" /></SelectTrigger>
                  <SelectContent>
                    {choices.map((c) => (
                      <SelectItem key={c.supplier.id} value={c.supplier.id}>
                        {c.supplier.name} · {formatMoney(c.unit_price)}/{product.unit}{c.is_lowest ? ' (lowest)' : ''}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <Button size="sm" disabled={!picked || picked === pref?.id || save.isPending} onClick={() => void run(picked)}>
                {save.isPending ? <Loader2 className="animate-spin" /> : <Check />} Save
              </Button>
              {pref ? <Button size="sm" variant="ghost" disabled={save.isPending} onClick={() => void run(null)}>Clear</Button> : null}
            </div>
          )
        ) : null}
      </CardContent>
    </Card>
  )
}
