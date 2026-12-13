import { zodResolver } from '@hookform/resolvers/zod'
import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, ArrowDownToLine, ArrowUpFromLine, CheckCircle2, ClipboardCheck, History, Layers, Loader2 } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { useForm, useWatch } from 'react-hook-form'
import { Link, useLocation, useSearchParams } from 'react-router'
import { toast } from 'sonner'
import { z } from 'zod'

import { type Column, DataTable, Pagination } from '@/components/data/DataTable'
import { ListToolbar, SearchInput } from '@/components/data/ListToolbar'
import { CodeText } from '@/components/data/StatusBadge'
import { AccessDenied, ErrorState } from '@/components/data/states'
import { NONE, SelectField, TextAreaField, TextField } from '@/components/forms/fields'
import { PageHeader } from '@/components/PageHeader'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { api, ApiError } from '@/lib/api/client'
import { useList, useOptions, useWrite } from '@/lib/api/hooks'
import type {
  ActorRef,
  BriefRef,
  CurrentPrice,
  IssuePreview,
  IssueReason,
  IssueSlice,
  Product,
  ReceivablePOLine,
  StockBatch,
  StockBatchDetail,
  StockIssue,
  StockMovement,
  StockReceipt,
} from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { businessToday, formatBusinessDate, formatDateTime } from '@/lib/format'
import { applyServerErrors, errorMessage, nullable } from '@/lib/forms'
import { formatMoney, ISSUE_REASONS, issueReasonLabel, lineTotal, movementLabel, parseMoney, parseQuantity, STOCK_QUERIES, stockUnusableReason } from '@/lib/stock'
import { cn } from '@/lib/utils'

import { ProductPicker } from './product-picker'

const NUMBER = new Intl.NumberFormat('en-US')
const fmt = (n: number) => NUMBER.format(n)


/** What the product page (e.g. after a scan) hands over: the product to start Stock In / Out with. */
export interface StockStartState {
  product: Product
}

/** The product handed over by the product page, if any (only an active, unit-counted one). */
function useStartProduct(): Product | null {
  const state = useLocation().state as Partial<StockStartState> | null
  const p = state?.product
  return p && !stockUnusableReason(p) ? p : null
}

/** Warehouses the user may move stock in; with exactly one, it is chosen automatically. */
function useStockWarehouses() {
  return useQuery({
    queryKey: ['/stock/warehouses'],
    queryFn: ({ signal }) => api.get<BriefRef[]>('/stock/warehouses', undefined, signal),
    staleTime: 60_000,
    // A warehouse created or assigned a moment ago must show up when the user comes back here.
    refetchOnMount: 'always',
  })
}

type WarehouseQuery = ReturnType<typeof useStockWarehouses>

/**
 * Loading, failure and "none available" for the warehouse list. A failed or pending request is
 * never shown as "no warehouse": only an empty answer from the server is.
 */
function WarehouseNotice({ query }: { query: WarehouseQuery }) {
  const { can, user } = useAuth()
  if (query.isError) {
    return (
      <div role="alert" className="flex flex-wrap items-center gap-2 rounded-md border border-destructive/40 bg-destructive/10 px-4 py-3 text-sm">
        <AlertTriangle className="size-4 shrink-0 text-destructive" />
        <span className="flex-1">Could not load your warehouses: {errorMessage(query.error)}</span>
        <Button type="button" size="sm" variant="outline" onClick={() => void query.refetch()}>Try again</Button>
      </div>
    )
  }
  if (!query.data || query.data.length > 0) return null
  // Only users with access to all warehouses may create one (the API enforces it).
  const canCreate = can('warehouses.manage') && !!user?.all_warehouses
  return (
    <div role="alert" className="flex gap-2 rounded-md border border-amber-500/40 bg-amber-500/10 px-4 py-3 text-sm">
      <AlertTriangle className="mt-0.5 size-4 shrink-0 text-amber-600" />
      <div className="flex flex-col gap-1">
        <span>No active warehouse is available to you, so stock cannot be received or issued yet.</span>
        {canCreate || can('users.manage') ? (
          <span className="flex flex-wrap gap-x-3">
            {canCreate ? <Link to="/settings/warehouses" className="font-medium underline">Add or reactivate a warehouse</Link> : null}
            {can('users.manage') ? <Link to="/settings/users" className="font-medium underline">Give users warehouse access</Link> : null}
          </span>
        ) : (
          <span className="text-muted-foreground">Ask an administrator to add an active warehouse and give you access to it.</span>
        )}
      </div>
    </div>
  )
}

function WarehouseValue({ query, single }: { query: WarehouseQuery; single: BriefRef | null }) {
  return (
    <div className="flex flex-col gap-1.5">
      <Label>Warehouse</Label>
      <p className="flex h-9 items-center text-sm text-muted-foreground">
        {query.isPending ? 'Loading…' : single ? `${single.code} · ${single.name}` : query.isError ? 'Not loaded' : 'None available'}
      </p>
    </div>
  )
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex justify-between gap-4 py-1.5 text-sm">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="text-right font-medium">{children}</dd>
    </div>
  )
}

// =============================================================================== Stock In

const inSchema = z
  .object({
    supplier_id: z.string().min(1, 'Choose a dealer'),
    warehouse_id: z.string(),
    quantity: z.string().refine((v) => parseQuantity(v) !== null, 'A whole number, 1 or more'),
    unit_cost: z.string().refine((v) => parseMoney(v) !== null, 'An amount greater than 0, up to 2 decimals'),
    received_date: z.string().min(1, 'Required'),
    po_id: z.string(),
    lot_number: z.string().trim().max(64, 'At most 64 characters'),
    manufacturing_date: z.string(),
    expiry_date: z.string(),
    reference: z.string().trim().max(80, 'At most 80 characters'),
    notes: z.string().max(2000, 'At most 2000 characters'),
  })
  .superRefine((v, ctx) => {
    if (v.received_date && v.received_date > businessToday()) ctx.addIssue({ code: 'custom', path: ['received_date'], message: 'Cannot be in the future' })
    if (v.manufacturing_date && v.received_date && v.manufacturing_date > v.received_date)
      ctx.addIssue({ code: 'custom', path: ['manufacturing_date'], message: 'Cannot be after the receiving date' })
    if (v.expiry_date && v.manufacturing_date && v.expiry_date < v.manufacturing_date)
      ctx.addIssue({ code: 'custom', path: ['expiry_date'], message: 'Cannot be before the manufacturing date' })
    else if (v.expiry_date && v.received_date && v.expiry_date < v.received_date)
      ctx.addIssue({ code: 'custom', path: ['expiry_date'], message: 'This stock would already be expired' })
  })
type InForm = z.infer<typeof inSchema>
const IN_FIELDS = ['supplier_id', 'warehouse_id', 'quantity', 'unit_cost', 'received_date', 'po_id', 'lot_number', 'manufacturing_date', 'expiry_date', 'reference', 'notes'] as const

function inDefaults(keep?: Partial<InForm>): InForm {
  return {
    supplier_id: keep?.supplier_id ?? '',
    warehouse_id: keep?.warehouse_id ?? '',
    quantity: '',
    unit_cost: '',
    received_date: keep?.received_date ?? businessToday(),
    po_id: NONE,
    lot_number: '',
    manufacturing_date: '',
    expiry_date: '',
    reference: '',
    notes: '',
  }
}

function StockInTab() {
  const { can } = useAuth()
  const start = useStartProduct()
  const [product, setProduct] = useState<Product | null>(start)
  const [productError, setProductError] = useState<string>()
  const [review, setReview] = useState<InForm | null>(null)
  const [formError, setFormError] = useState<string | null>(null)
  const [last, setLast] = useState<StockReceipt | null>(null)
  const warehouses = useStockWarehouses()
  const dealers = useQuery({
    queryKey: ['/stock/dealers'],
    queryFn: ({ signal }) => api.get<BriefRef[]>('/stock/dealers', undefined, signal),
    staleTime: 60_000,
  })
  const form = useForm<InForm>({ resolver: zodResolver(inSchema), defaultValues: inDefaults() })
  const { register, control, formState: { errors } } = form
  const supplierId = useWatch({ control, name: 'supplier_id' })
  const poId = useWatch({ control, name: 'po_id' })
  const whList = useMemo(() => warehouses.data ?? [], [warehouses.data])
  const single = whList.length === 1 ? whList[0] : null

  useEffect(() => {
    if (single && form.getValues('warehouse_id') !== single.id) form.setValue('warehouse_id', single.id)
  }, [single, form])

  // Approved purchase orders for this product (and dealer), to link the receipt to.
  const canLinkPO = can('purchase_orders.read')
  const poLines = useQuery({
    queryKey: ['/stock/receipts/purchase-orders', product?.id, supplierId],
    queryFn: ({ signal }) => api.get<ReceivablePOLine[]>('/stock/receipts/purchase-orders', { product_id: product!.id, supplier_id: supplierId || undefined }, signal),
    enabled: Boolean(product) && canLinkPO,
  })
  const chosenPO = (poLines.data ?? []).find((l) => l.po_id === poId) ?? null

  // Suggest the dealer's latest recorded price (or the order's price) as the purchase cost.
  const prices = useQuery({
    queryKey: ['/supplier-prices/current', product?.id],
    queryFn: ({ signal }) => api.get<CurrentPrice[]>('/supplier-prices/current', { product_id: product!.id }, signal),
    enabled: Boolean(product) && can('suppliers.read'),
  })
  const suggested = chosenPO?.unit_price ?? (prices.data ?? []).find((p) => p.supplier.id === supplierId)?.unit_price ?? null
  useEffect(() => {
    if (suggested && !form.getValues('unit_cost')) form.setValue('unit_cost', suggested)
  }, [suggested, form])
  useEffect(() => {
    if (chosenPO && chosenPO.supplier.id !== form.getValues('supplier_id')) form.setValue('supplier_id', chosenPO.supplier.id)
    if (chosenPO && whList.some((w) => w.id === chosenPO.warehouse.id)) form.setValue('warehouse_id', chosenPO.warehouse.id)
  }, [chosenPO, form, whList])

  const save = useWrite<InForm, StockReceipt>(
    (f, key) =>
      api.post<StockReceipt>('/stock/receipts', {
        product_id: product!.id,
        supplier_id: f.supplier_id,
        warehouse_id: f.warehouse_id || null,
        quantity: parseQuantity(f.quantity),
        unit_cost: parseMoney(f.unit_cost),
        received_date: f.received_date,
        po_id: f.po_id && f.po_id !== NONE ? f.po_id : null,
        lot_number: nullable(f.lot_number),
        manufacturing_date: f.manufacturing_date || null,
        expiry_date: f.expiry_date || null,
        reference: nullable(f.reference),
        notes: nullable(f.notes),
      }, key),
    STOCK_QUERIES,
  )

  const onReview = form.handleSubmit((f) => {
    setFormError(null)
    if (!product) return setProductError('Choose a product')
    if (whList.length > 1 && !f.warehouse_id) return form.setError('warehouse_id', { message: 'Choose a warehouse' })
    setReview(f)
  }, () => { if (!product) setProductError('Choose a product') })

  const confirm = async () => {
    if (!review || !product) return
    try {
      const rec = await save.mutateAsync(review)
      toast.success(`Received ${fmt(rec.quantity)} ${rec.product.unit} of ${rec.product.name}`, { description: `Receipt ${rec.receipt_number} · new batch ${rec.batch_code}` })
      setLast(rec)
      setReview(null)
      setProduct(null)
      form.reset(inDefaults({ supplier_id: review.supplier_id, warehouse_id: review.warehouse_id, received_date: review.received_date }))
    } catch (err) {
      setReview(null)
      const msg = applyServerErrors(err, form.setError, IN_FIELDS)
      const productErr = err instanceof ApiError ? err.fieldErrors.find((e) => e.field === 'product_id') : undefined
      if (productErr) setProductError(productErr.message)
      setFormError(productErr ? null : msg)
    }
  }

  if (!can('stock.receive')) return <AccessDenied />
  const qty = parseQuantity(review?.quantity ?? '')
  const cost = parseMoney(review?.unit_cost ?? '')
  return (
    <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_22rem]">
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-base"><ArrowDownToLine className="size-4" /> Receive stock</CardTitle>
          <CardDescription>Every receipt becomes a new batch with its own cost and dates. Stock changes only after you confirm.</CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={onReview} noValidate className="flex flex-col gap-4">
            <WarehouseNotice query={warehouses} />
            <ProductPicker value={product} onChange={(p) => { setProduct(p); setProductError(undefined); form.setValue('po_id', NONE) }} error={productError} />
            <div className="grid gap-4 sm:grid-cols-2">
              <SelectField control={control} name="supplier_id" label="Dealer" required error={errors.supplier_id?.message}
                placeholder={dealers.isLoading ? 'Loading…' : 'Choose a dealer'}
                options={(dealers.data ?? []).map((d) => ({ value: d.id, label: `${d.name} (${d.code})` }))} />
              {whList.length > 1 ? (
                <SelectField control={control} name="warehouse_id" label="Warehouse" required error={errors.warehouse_id?.message}
                  options={whList.map((w) => ({ value: w.id, label: `${w.code} · ${w.name}` }))} />
              ) : (
                <WarehouseValue query={warehouses} single={single} />
              )}
            </div>
            <div className="grid gap-4 sm:grid-cols-3">
              <TextField register={register} name="quantity" label={`Quantity received${product ? ` (${product.unit})` : ''}`} required inputMode="numeric" error={errors.quantity?.message} />
              <TextField register={register} name="unit_cost" label="Purchase cost per unit (Rs.)" required inputMode="decimal" error={errors.unit_cost?.message}
                hint={suggested ? `Latest price: ${formatMoney(suggested)}` : undefined} />
              <TextField register={register} name="received_date" label="Receiving date" type="date" required error={errors.received_date?.message} />
            </div>
            {canLinkPO && product ? (
              <SelectField control={control} name="po_id" label="Purchase order (optional)" error={errors.po_id?.message}
                hint={chosenPO ? `${chosenPO.ordered != null ? `Ordered ${fmt(chosenPO.ordered)}` : 'Ordered'} · already received by Stock In ${fmt(chosenPO.received_by_stock_in)}. Linking does not change the order.` : poLines.data?.length === 0 ? 'No approved purchase order for this product.' : 'Link this delivery to the order it belongs to.'}
                options={[{ value: NONE, label: 'Not linked' }, ...(poLines.data ?? []).map((l) => ({ value: l.po_id, label: `${l.po_number} · ${l.supplier.name} · ${formatBusinessDate(l.order_date)}` }))]} />
            ) : null}
            <div className="grid gap-4 sm:grid-cols-3">
              <TextField register={register} name="lot_number" label="Batch / lot number" error={errors.lot_number?.message} hint="As printed by the dealer (optional)" />
              <TextField register={register} name="manufacturing_date" label="Manufacturing date" type="date" error={errors.manufacturing_date?.message} />
              <TextField register={register} name="expiry_date" label="Expiry date" type="date" error={errors.expiry_date?.message} />
            </div>
            <TextField register={register} name="reference" label="Delivery note / invoice no." error={errors.reference?.message} />
            <TextAreaField register={register} name="notes" label="Notes" rows={2} error={errors.notes?.message} />
            {formError ? <p className="rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2 text-sm text-destructive" role="alert">{formError}</p> : null}
            <div className="flex justify-end">
              <Button type="submit" disabled={save.isPending || whList.length === 0}><ClipboardCheck /> Review receipt</Button>
            </div>
          </form>
        </CardContent>
      </Card>

      <div className="flex flex-col gap-4">
        {last ? <ReceiptCard receipt={last} /> : (
          <Card><CardContent className="py-8 text-center text-sm text-muted-foreground">The confirmed receipt will appear here.</CardContent></Card>
        )}
      </div>

      <Dialog open={review !== null} onOpenChange={(o) => { if (!o && !save.isPending) setReview(null) }}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Confirm stock receipt</DialogTitle>
            <DialogDescription>A new batch is created and the stock becomes available immediately. Receipts cannot be edited later.</DialogDescription>
          </DialogHeader>
          {review && product ? (
            <dl className="divide-y">
              <Row label="Product">{product.name} <span className="text-muted-foreground">({product.sku})</span></Row>
              <Row label="Dealer">{(dealers.data ?? []).find((d) => d.id === review.supplier_id)?.name ?? '—'}</Row>
              <Row label="Warehouse">{whList.find((w) => w.id === review.warehouse_id)?.code ?? '—'}</Row>
              <Row label="Quantity received"><span className="text-emerald-600 dark:text-emerald-400">+{fmt(qty ?? 0)} {product.unit}</span></Row>
              <Row label="Cost per unit">{formatMoney(cost)}</Row>
              <Row label="Total cost">{qty && cost ? lineTotal(qty, cost) : '—'}</Row>
              <Row label="Receiving date">{formatBusinessDate(review.received_date)}</Row>
              {chosenPO ? <Row label="Purchase order">{chosenPO.po_number}</Row> : null}
              {review.lot_number ? <Row label="Lot number">{review.lot_number}</Row> : null}
              {review.manufacturing_date ? <Row label="Manufactured">{formatBusinessDate(review.manufacturing_date)}</Row> : null}
              {review.expiry_date ? <Row label="Expires">{formatBusinessDate(review.expiry_date)}</Row> : null}
              {review.reference ? <Row label="Reference">{review.reference}</Row> : null}
            </dl>
          ) : null}
          <DialogFooter>
            <Button variant="outline" onClick={() => setReview(null)} disabled={save.isPending}>Back</Button>
            <Button onClick={() => void confirm()} disabled={save.isPending}>
              {save.isPending ? <Loader2 className="animate-spin" /> : <CheckCircle2 />} Confirm receipt
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}

function ReceiptCard({ receipt: r }: { receipt: StockReceipt }) {
  return (
    <Card className="border-emerald-500/40">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base"><CheckCircle2 className="size-4 text-emerald-600" /> Received</CardTitle>
        <CardDescription>Receipt {r.receipt_number}</CardDescription>
      </CardHeader>
      <CardContent>
        <dl className="divide-y">
          <Row label="Product">{r.product.name}</Row>
          <Row label="Quantity">+{fmt(r.quantity)} {r.product.unit}</Row>
          <Row label="New batch"><CodeText>{r.batch_code}</CodeText></Row>
          <Row label="Placed in">{r.warehouse.code} · {r.location_code}</Row>
          <Row label="Total cost">{formatMoney(r.total_cost)}</Row>
          <Row label="Dealer">{r.supplier.name}</Row>
          {r.purchase_order ? <Row label="Purchase order"><Link className="text-primary hover:underline" to={`/purchase-orders/${r.purchase_order.id}`}>{r.purchase_order.code}</Link></Row> : null}
        </dl>
      </CardContent>
    </Card>
  )
}

// =============================================================================== Stock Out

const outSchema = z
  .object({
    warehouse_id: z.string(),
    quantity: z.string().refine((v) => parseQuantity(v) !== null, 'A whole number, 1 or more'),
    reason: z.string().min(1, 'Choose a reason'),
    reference: z.string().trim().max(80, 'At most 80 characters'),
    notes: z.string().max(2000, 'At most 2000 characters'),
  })
  .superRefine((v, ctx) => {
    if (v.reason === 'OTHER' && !v.notes.trim()) ctx.addIssue({ code: 'custom', path: ['notes'], message: 'Describe the reason' })
  })
type OutForm = z.infer<typeof outSchema>
const OUT_FIELDS = ['warehouse_id', 'quantity', 'reason', 'reference', 'notes'] as const

function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value)
  useEffect(() => {
    const t = window.setTimeout(() => setV(value), ms)
    return () => window.clearTimeout(t)
  }, [value, ms])
  return v
}

function SlicesTable({ slices, unit, done = false }: { slices: IssueSlice[]; unit: string; done?: boolean }) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Batch (oldest first)</TableHead>
          <TableHead className="hidden sm:table-cell">Received</TableHead>
          <TableHead className="text-right">{done ? 'Issued' : 'Take'}</TableHead>
          <TableHead className="text-right">Left after</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {slices.map((s) => (
          <TableRow key={`${s.batch_id}:${s.location_code}`}>
            <TableCell>
              <div className="flex flex-wrap items-center gap-1.5"><CodeText>{s.batch_code}</CodeText>
                {s.is_expired ? <Badge variant="destructive">Expired {formatBusinessDate(s.expiry_date)}</Badge> : s.expiry_date ? <span className="text-xs text-muted-foreground">exp. {formatBusinessDate(s.expiry_date)}</span> : null}
              </div>
              <div className="text-xs text-muted-foreground">{s.location_code} · {fmt(s.available_before)} {unit} before</div>
            </TableCell>
            <TableCell className="hidden whitespace-nowrap sm:table-cell">{formatBusinessDate(s.received_date)}</TableCell>
            <TableCell className="text-right font-medium tabular-nums text-red-600 dark:text-red-400">−{fmt(s.quantity)}</TableCell>
            <TableCell className="text-right tabular-nums">{fmt(s.remaining_after)}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}

function StockOutTab() {
  const { can } = useAuth()
  const start = useStartProduct()
  const [product, setProduct] = useState<Product | null>(start)
  const [productError, setProductError] = useState<string>()
  const [reviewing, setReviewing] = useState<OutForm | null>(null)
  const [formError, setFormError] = useState<string | null>(null)
  const [last, setLast] = useState<StockIssue | null>(null)
  const warehouses = useStockWarehouses()
  const whList = warehouses.data ?? []
  const single = whList.length === 1 ? whList[0] : null
  const form = useForm<OutForm>({ resolver: zodResolver(outSchema), defaultValues: { warehouse_id: '', quantity: '', reason: 'GENERAL', reference: '', notes: '' } })
  const { register, control, formState: { errors } } = form
  const [qtyText, warehouseId] = useWatch({ control, name: ['quantity', 'warehouse_id'] })
  useEffect(() => {
    if (single && form.getValues('warehouse_id') !== single.id) form.setValue('warehouse_id', single.id)
  }, [single, form])

  const qty = useDebounced(parseQuantity(qtyText), 300)
  const preview = useQuery({
    queryKey: ['/stock/issues/preview', product?.id, warehouseId, qty],
    queryFn: ({ signal }) => api.get<IssuePreview>('/stock/issues/preview', { product_id: product!.id, warehouse_id: warehouseId || undefined, quantity: qty! }, signal),
    enabled: Boolean(product && qty && warehouseId),
    retry: false,
  })
  const p = preview.data && preview.data.requested === qty && preview.data.product.id === product?.id ? preview.data : null

  const save = useWrite<OutForm, StockIssue>(
    (f, key) =>
      api.post<StockIssue>('/stock/issues', {
        product_id: product!.id,
        warehouse_id: f.warehouse_id || null,
        quantity: parseQuantity(f.quantity),
        reason: f.reason as IssueReason,
        reference: nullable(f.reference),
        notes: nullable(f.notes),
      }, key),
    STOCK_QUERIES,
  )

  const onReview = form.handleSubmit((f) => {
    setFormError(null)
    if (!product) return setProductError('Choose a product')
    if (whList.length > 1 && !f.warehouse_id) return form.setError('warehouse_id', { message: 'Choose a warehouse' })
    if (p && !p.sufficient) return form.setError('quantity', { message: `Only ${fmt(p.available)} ${product.unit} available` })
    setReviewing(f)
  }, () => { if (!product) setProductError('Choose a product') })

  const confirm = async () => {
    if (!reviewing || !product) return
    try {
      const out = await save.mutateAsync(reviewing)
      toast.success(`Issued ${fmt(out.quantity)} ${out.product.unit} of ${out.product.name}`, { description: `Issue ${out.issue_number} · from ${out.lines.length} batch${out.lines.length === 1 ? '' : 'es'}` })
      setLast(out)
      setReviewing(null)
      setProduct(null)
      form.reset({ warehouse_id: reviewing.warehouse_id, quantity: '', reason: 'GENERAL', reference: '', notes: '' })
    } catch (err) {
      setReviewing(null)
      setFormError(applyServerErrors(err, form.setError, OUT_FIELDS))
      void preview.refetch()
    }
  }

  if (!can('stock.issue')) return <AccessDenied />
  return (
    <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_26rem]">
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-base"><ArrowUpFromLine className="size-4" /> Issue stock</CardTitle>
          <CardDescription>Stock is taken from the oldest received batch first (FIFO). Nothing changes until you confirm.</CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={onReview} noValidate className="flex flex-col gap-4">
            <WarehouseNotice query={warehouses} />
            <ProductPicker value={product} onChange={(np) => { setProduct(np); setProductError(undefined) }} error={productError} />
            <div className="grid gap-4 sm:grid-cols-2">
              <TextField register={register} name="quantity" label={`Quantity to issue${product ? ` (${product.unit})` : ''}`} required inputMode="numeric" error={errors.quantity?.message} />
              {whList.length > 1 ? (
                <SelectField control={control} name="warehouse_id" label="Warehouse" required error={errors.warehouse_id?.message}
                  options={whList.map((w) => ({ value: w.id, label: `${w.code} · ${w.name}` }))} />
              ) : (
                <WarehouseValue query={warehouses} single={single} />
              )}
            </div>
            <div className="grid gap-4 sm:grid-cols-2">
              <SelectField control={control} name="reason" label="Reason" required error={errors.reason?.message} options={ISSUE_REASONS.map((r) => ({ value: r.value, label: r.label }))} />
              <TextField register={register} name="reference" label="Issued to / reference" error={errors.reference?.message} hint="Department, requisition or job no." />
            </div>
            <TextAreaField register={register} name="notes" label="Remarks" rows={2} error={errors.notes?.message} />
            {formError ? <p className="rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2 text-sm text-destructive" role="alert">{formError}</p> : null}
            <div className="flex justify-end">
              <Button type="submit" disabled={save.isPending || whList.length === 0 || (p !== null && !p.sufficient)}><ClipboardCheck /> Review issue</Button>
            </div>
          </form>
        </CardContent>
      </Card>

      <div className="flex flex-col gap-4">
        <Card>
          <CardHeader>
            <CardTitle className="text-base">Batches that will be used</CardTitle>
            <CardDescription>First in, first out: oldest receiving date first.</CardDescription>
          </CardHeader>
          <CardContent>
            {!product || !qty ? (
              <p className="text-sm text-muted-foreground">Choose a product and enter a quantity to see which batches will be used.</p>
            ) : preview.isError ? (
              <p className="text-sm text-destructive" role="alert">{errorMessage(preview.error)}</p>
            ) : !p ? (
              <Skeleton className="h-24 w-full" />
            ) : (
              <div className="flex flex-col gap-3">
                <p className="text-sm">Available in {p.warehouse.code}: <span className="font-semibold tabular-nums">{fmt(p.available)} {product.unit}</span></p>
                {!p.sufficient ? (
                  <p role="alert" className="rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2 text-sm text-destructive">
                    Not enough stock: {fmt(p.available)} {product.unit} available, {fmt(p.requested)} requested.
                  </p>
                ) : null}
                {p.uses_expired_stock ? (
                  <p role="alert" className="flex gap-2 rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm">
                    <AlertTriangle className="mt-0.5 size-4 shrink-0 text-amber-600" /> Some of this stock has passed its expiry date. FIFO still issues it first; choose “Expired stock” as the reason if you are removing it.
                  </p>
                ) : null}
                {p.slices.length ? <SlicesTable slices={p.slices} unit={product.unit} /> : <p className="text-sm text-muted-foreground">No stock to issue.</p>}
              </div>
            )}
          </CardContent>
        </Card>
        {last ? (
          <Card className="border-emerald-500/40">
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-base"><CheckCircle2 className="size-4 text-emerald-600" /> Issued</CardTitle>
              <CardDescription>Issue {last.issue_number} · {issueReasonLabel(last.reason)}</CardDescription>
            </CardHeader>
            <CardContent>
              <p className="mb-2 text-sm">{last.product.name}: <span className="font-semibold">−{fmt(last.quantity)} {last.product.unit}</span></p>
              <SlicesTable slices={last.lines} unit={last.product.unit} done />
            </CardContent>
          </Card>
        ) : null}
      </div>

      <Dialog open={reviewing !== null} onOpenChange={(o) => { if (!o && !save.isPending) setReviewing(null) }}>
        <DialogContent className="sm:max-w-xl">
          <DialogHeader>
            <DialogTitle>Confirm stock issue</DialogTitle>
            <DialogDescription>The stock is deducted from these batches. Issues cannot be edited later; a mistake is corrected with a new receipt.</DialogDescription>
          </DialogHeader>
          {reviewing && product ? (
            <>
              <dl className="divide-y">
                <Row label="Product">{product.name} <span className="text-muted-foreground">({product.sku})</span></Row>
                <Row label="Quantity"><span className="text-red-600 dark:text-red-400">−{fmt(parseQuantity(reviewing.quantity) ?? 0)} {product.unit}</span></Row>
                <Row label="Reason">{issueReasonLabel(reviewing.reason)}</Row>
                {reviewing.reference ? <Row label="Reference">{reviewing.reference}</Row> : null}
                {p ? <Row label="Available after">{fmt(p.available - p.requested)} {product.unit}</Row> : null}
              </dl>
              {p?.slices.length ? <SlicesTable slices={p.slices} unit={product.unit} /> : null}
              <p className="text-xs text-muted-foreground">If someone else issues this product at the same moment, the batches are re-checked when you confirm; you will never issue more than is there.</p>
            </>
          ) : null}
          <DialogFooter>
            <Button variant="outline" onClick={() => setReviewing(null)} disabled={save.isPending}>Back</Button>
            <Button variant="destructive" onClick={() => void confirm()} disabled={save.isPending}>
              {save.isPending ? <Loader2 className="animate-spin" /> : <CheckCircle2 />} Confirm issue
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}

// =============================================================================== history

const ALL = '__all__'
const MOVEMENT_TYPES = ['STOCK_IN', 'STOCK_OUT', 'PUTAWAY', 'TRANSFER_IN', 'TRANSFER_OUT', 'ADJUSTMENT_INCREASE', 'ADJUSTMENT_DECREASE', 'RECONCILIATION_INCREASE', 'RECONCILIATION_DECREASE', 'WASTAGE', 'DISPATCH', 'QUARANTINE_PLACEMENT']

function FilterSelect({ value, onChange, options, label, all }: { value: string; onChange: (v: string) => void; options: { value: string; label: string }[]; label: string; all: string }) {
  return (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger className="w-full sm:w-44" aria-label={label}><SelectValue /></SelectTrigger>
      <SelectContent>
        <SelectItem value={ALL}>{all}</SelectItem>
        {options.map((o) => <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>)}
      </SelectContent>
    </Select>
  )
}

function useProductOptions() {
  const products = useOptions<Product>('/products', true, { is_active: undefined })
  return useMemo(() => (products.data ?? []).map((p) => ({ value: p.id, label: `${p.name} (${p.sku})` })), [products.data])
}

function QtyCell({ q, unit }: { q: number; unit: string }) {
  return <span className={cn('font-medium tabular-nums', q > 0 ? 'text-emerald-600 dark:text-emerald-400' : 'text-red-600 dark:text-red-400')}>{q > 0 ? '+' : '−'}{fmt(Math.abs(q))} {unit}</span>
}

const movementColumns: Column<StockMovement>[] = [
  { key: 'when', header: 'When', cell: (m) => <span className="whitespace-nowrap text-muted-foreground">{formatDateTime(m.occurred_at)}</span> },
  { key: 'product', header: 'Product', cell: (m) => <div><div className="font-medium">{m.product.name}</div><div className="text-xs text-muted-foreground">{m.product.sku}</div></div> },
  { key: 'type', header: 'Movement', cell: (m) => (
    <div className="flex flex-col items-start gap-0.5">
      <Badge variant={m.quantity > 0 ? 'secondary' : 'outline'}>{movementLabel(m.movement_type)}</Badge>
      {m.reason ? <span className="text-xs text-muted-foreground">{issueReasonLabel(m.reason)}</span> : null}
    </div>
  ) },
  { key: 'qty', header: 'Quantity', className: 'text-right', cell: (m) => <QtyCell q={m.quantity} unit={m.product.unit} /> },
  { key: 'batch', header: 'Batch', hideBelow: 'md', cell: (m) => <div><CodeText>{m.batch_code}</CodeText><div className="text-xs text-muted-foreground">{m.warehouse_code} · {m.location_code} · left {fmt(m.balance_after)}</div></div> },
  { key: 'doc', header: 'Document', hideBelow: 'lg', cell: (m) => <div><div className="text-sm">{m.document_number ?? <span className="text-muted-foreground">{m.reference_type.replaceAll('_', ' ')}</span>}</div>{m.document_reference ? <div className="text-xs text-muted-foreground">{m.document_reference}</div> : null}</div> },
  { key: 'cost', header: 'Unit cost', hideBelow: 'lg', className: 'text-right', cell: (m) => <span className="tabular-nums">{formatMoney(m.unit_cost)}</span> },
  { key: 'user', header: 'By', hideBelow: 'md', cell: (m) => m.actor_name ?? '—' },
]

function HistoryTab() {
  const [page, setPage] = useState(1)
  const [f, setF] = useState({ product: ALL, type: ALL, user: ALL, from: '', to: '', batch: '', reference: '' })
  const set = (k: keyof typeof f) => (v: string) => { setF((x) => ({ ...x, [k]: v })); setPage(1) }
  const products = useProductOptions()
  const actors = useQuery({ queryKey: ['/stock/movements/actors'], queryFn: ({ signal }) => api.get<ActorRef[]>('/stock/movements/actors', undefined, signal), staleTime: 60_000 })
  const pageSize = 25
  const q = useList<StockMovement>('/stock/movements', {
    page, page_size: pageSize,
    product_id: f.product === ALL ? undefined : f.product,
    movement_type: f.type === ALL ? undefined : f.type,
    actor_id: f.user === ALL ? undefined : f.user,
    date_from: f.from || undefined, date_to: f.to || undefined,
    batch: f.batch || undefined, reference: f.reference || undefined,
  })
  const badRange = f.from && f.to && f.from > f.to
  return (
    <Card className="gap-0 overflow-hidden py-0">
      <ListToolbar>
        <div className="flex flex-col gap-2">
          <div className="flex flex-col flex-wrap gap-2 sm:flex-row">
            <FilterSelect label="Product" value={f.product} onChange={set('product')} options={products} all="All products" />
            <FilterSelect label="Movement type" value={f.type} onChange={set('type')} options={MOVEMENT_TYPES.map((t) => ({ value: t, label: movementLabel(t) }))} all="All movements" />
            <FilterSelect label="User" value={f.user} onChange={set('user')} options={(actors.data ?? []).map((a) => ({ value: a.id, label: a.name }))} all="All users" />
            <div className="flex items-center gap-1.5">
              <Input type="date" value={f.from} onChange={(e) => set('from')(e.target.value)} aria-label="From date" className="w-full sm:w-40" />
              <span className="text-muted-foreground">–</span>
              <Input type="date" value={f.to} onChange={(e) => set('to')(e.target.value)} aria-label="To date" className="w-full sm:w-40" />
            </div>
          </div>
          <div className="flex flex-col gap-2 sm:flex-row">
            <SearchInput value={f.batch} onChange={set('batch')} placeholder="Batch code" />
            <SearchInput value={f.reference} onChange={set('reference')} placeholder="Receipt / issue no., reference, lot" />
          </div>
          {badRange ? <p className="text-xs text-destructive">The start date is after the end date.</p> : null}
        </div>
      </ListToolbar>
      <DataTable columns={movementColumns} rows={q.data?.items} rowKey={(m) => m.id} isLoading={q.isLoading} error={q.error} onRetry={() => void q.refetch()}
        empty={{ title: 'No stock movements', description: 'Confirmed stock receipts and issues appear here. Every movement is kept permanently.' }} />
      {q.data && q.data.total > 0 ? <Pagination page={page} pageSize={pageSize} total={q.data.total} onPage={setPage} /> : null}
    </Card>
  )
}

// =============================================================================== batches

const batchColumns: Column<StockBatch>[] = [
  { key: 'batch', header: 'Batch', cell: (b) => (
    <div className="flex flex-col items-start gap-0.5">
      <span className="flex items-center gap-1.5"><CodeText>{b.batch_code}</CodeText>{b.fifo_rank === 1 ? <Badge>Next out</Badge> : b.fifo_rank ? <Badge variant="outline">#{b.fifo_rank}</Badge> : null}</span>
      {b.lot_number ? <span className="text-xs text-muted-foreground">Lot {b.lot_number}</span> : null}
    </div>
  ) },
  { key: 'product', header: 'Product', cell: (b) => <div><div className="font-medium">{b.product.name}</div><div className="text-xs text-muted-foreground">{b.product.sku}</div></div> },
  { key: 'received', header: 'Received', cell: (b) => <div className="whitespace-nowrap"><div>{formatBusinessDate(b.received_date)}</div><div className="text-xs text-muted-foreground">{b.supplier.name}</div></div> },
  { key: 'expiry', header: 'Expiry', hideBelow: 'md', cell: (b) => b.expiry_date ? (b.is_expired ? <Badge variant="destructive">{formatBusinessDate(b.expiry_date)}</Badge> : <span className="whitespace-nowrap">{formatBusinessDate(b.expiry_date)}</span>) : <span className="text-muted-foreground">—</span> },
  { key: 'cost', header: 'Unit cost', hideBelow: 'lg', className: 'text-right', cell: (b) => <span className="tabular-nums">{formatMoney(b.unit_cost)}</span> },
  { key: 'in', header: 'Received', hideBelow: 'lg', className: 'text-right', cell: (b) => <span className="tabular-nums">{fmt(b.received_quantity)}</span> },
  { key: 'out', header: 'Issued', hideBelow: 'lg', className: 'text-right', cell: (b) => <span className="tabular-nums">{fmt(b.issued_quantity)}</span> },
  { key: 'left', header: 'Remaining', className: 'text-right', cell: (b) => <span className={cn('font-medium tabular-nums', b.remaining === 0 && 'text-muted-foreground')}>{fmt(b.remaining)} {b.product.unit}</span> },
]

function BatchesTab() {
  const [page, setPage] = useState(1)
  const [product, setProduct] = useState(ALL)
  const [stock, setStock] = useState<'in_stock' | 'empty' | 'all'>('in_stock')
  const [search, setSearch] = useState('')
  const [open, setOpen] = useState<string | null>(null)
  const products = useProductOptions()
  const pageSize = 25
  const q = useList<StockBatch>('/stock/batches', { page, page_size: pageSize, stock, q: search || undefined, product_id: product === ALL ? undefined : product })
  return (
    <>
      <Card className="gap-0 overflow-hidden py-0">
        <ListToolbar>
          <SearchInput value={search} onChange={(v) => { setSearch(v); setPage(1) }} placeholder="Batch code, lot, product" />
          <FilterSelect label="Product" value={product} onChange={(v) => { setProduct(v); setPage(1) }} options={products} all="All products" />
          <Select value={stock} onValueChange={(v) => { setStock(v as typeof stock); setPage(1) }}>
            <SelectTrigger className="w-full sm:w-40" aria-label="Stock filter"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="in_stock">With stock</SelectItem>
              <SelectItem value="empty">Used up</SelectItem>
              <SelectItem value="all">All batches</SelectItem>
            </SelectContent>
          </Select>
        </ListToolbar>
        <DataTable columns={batchColumns} rows={q.data?.items} rowKey={(b) => b.id} isLoading={q.isLoading} error={q.error} onRetry={() => void q.refetch()} onRowClick={(b) => setOpen(b.id)}
          empty={{ title: 'No batches', description: 'Each Stock In creates a batch. Batches are listed oldest first — the order FIFO issues them in.' }} />
        {q.data && q.data.total > 0 ? <Pagination page={page} pageSize={pageSize} total={q.data.total} onPage={setPage} /> : null}
      </Card>
      {open ? <BatchDialog id={open} onClose={() => setOpen(null)} /> : null}
    </>
  )
}

function BatchDialog({ id, onClose }: { id: string; onClose: () => void }) {
  const q = useQuery({ queryKey: ['/stock/batches', id], queryFn: ({ signal }) => api.get<StockBatchDetail>(`/stock/batches/${id}`, undefined, signal) })
  const b = q.data
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>Batch {b?.batch_code ?? ''}</DialogTitle>
          <DialogDescription>{b ? `${b.product.name} · received ${formatBusinessDate(b.received_date)} from ${b.supplier.name}` : 'Loading…'}</DialogDescription>
        </DialogHeader>
        {q.isError ? <ErrorState error={q.error} onRetry={() => void q.refetch()} /> : !b ? <Skeleton className="h-40 w-full" /> : (
          <div className="flex flex-col gap-4">
            <dl className="grid gap-x-6 sm:grid-cols-2">
              <Row label="Received">{fmt(b.received_quantity)} {b.product.unit}</Row>
              <Row label="Issued">{fmt(b.issued_quantity)} {b.product.unit}</Row>
              <Row label="Remaining">{fmt(b.remaining)} {b.product.unit}{b.unavailable ? ` (${fmt(b.unavailable)} not issuable)` : ''}</Row>
              <Row label="FIFO position">{b.fifo_rank === 1 ? 'Issued next' : b.fifo_rank ? `#${b.fifo_rank}` : 'Nothing left to issue'}</Row>
              <Row label="Unit cost">{formatMoney(b.unit_cost)}</Row>
              <Row label="Warehouse">{b.warehouse.code}</Row>
              <Row label="Receipt">{b.receipt_number ?? '—'}</Row>
              <Row label="Lot number">{b.lot_number ?? '—'}</Row>
              <Row label="Manufactured">{formatBusinessDate(b.manufacturing_date) ?? '—'}</Row>
              <Row label="Expires">{b.expiry_date ? <span className={cn(b.is_expired && 'text-destructive')}>{formatBusinessDate(b.expiry_date)}{b.is_expired ? ' (expired)' : ''}</span> : '—'}</Row>
              {b.purchase_order ? <Row label="Purchase order"><Link className="text-primary hover:underline" to={`/purchase-orders/${b.purchase_order.id}`}>{b.purchase_order.code}</Link></Row> : null}
            </dl>
            <div>
              <h3 className="mb-2 text-sm font-semibold">Ledger of this batch</h3>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>When</TableHead>
                    <TableHead>Movement</TableHead>
                    <TableHead className="text-right">Quantity</TableHead>
                    <TableHead className="text-right">Balance</TableHead>
                    <TableHead className="hidden sm:table-cell">Document</TableHead>
                    <TableHead className="hidden sm:table-cell">By</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {b.movements.map((m) => (
                    <TableRow key={m.id}>
                      <TableCell className="whitespace-nowrap text-muted-foreground">{formatDateTime(m.occurred_at)}</TableCell>
                      <TableCell>{movementLabel(m.movement_type)}{m.reason ? <span className="block text-xs text-muted-foreground">{issueReasonLabel(m.reason)}</span> : null}</TableCell>
                      <TableCell className="text-right"><QtyCell q={m.quantity} unit={m.product.unit} /></TableCell>
                      <TableCell className="text-right tabular-nums">{fmt(m.balance_after)}</TableCell>
                      <TableCell className="hidden sm:table-cell">{m.document_number ?? m.reference_type.replaceAll('_', ' ')}</TableCell>
                      <TableCell className="hidden sm:table-cell">{m.actor_name ?? '—'}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          </div>
        )}
      </DialogContent>
    </Dialog>
  )
}

// =============================================================================== page

export function StockPage() {
  const { can } = useAuth()
  const [params, setParams] = useSearchParams()
  const tabs = [
    { value: 'in', label: 'Stock In', icon: <ArrowDownToLine />, show: can('stock.receive') },
    { value: 'out', label: 'Stock Out', icon: <ArrowUpFromLine />, show: can('stock.issue') },
    { value: 'history', label: 'Movement History', icon: <History />, show: can('inventory.read') },
    { value: 'batches', label: 'Batches', icon: <Layers />, show: can('inventory.read') },
  ].filter((t) => t.show)
  if (!tabs.length) return (<><PageHeader title="Stock In/Out" /><AccessDenied /></>)
  const wanted = params.get('tab')
  const tab = tabs.some((t) => t.value === wanted) ? wanted! : tabs[0].value
  return (
    <>
      <PageHeader title="Stock In/Out" description="Receive stock into batches, issue it first-in, first-out, and see every movement. Quantities are in each product's own unit." />
      <Tabs value={tab} onValueChange={(v) => setParams({ tab: v }, { replace: true })} className="gap-4">
        <TabsList className="h-auto flex-wrap">
          {tabs.map((t) => <TabsTrigger key={t.value} value={t.value}>{t.icon} {t.label}</TabsTrigger>)}
        </TabsList>
        {tabs.some((t) => t.value === 'in') ? <TabsContent value="in"><StockInTab /></TabsContent> : null}
        {tabs.some((t) => t.value === 'out') ? <TabsContent value="out"><StockOutTab /></TabsContent> : null}
        {tabs.some((t) => t.value === 'history') ? <TabsContent value="history"><HistoryTab /></TabsContent> : null}
        {tabs.some((t) => t.value === 'batches') ? <TabsContent value="batches"><BatchesTab /></TabsContent> : null}
      </Tabs>
    </>
  )
}
