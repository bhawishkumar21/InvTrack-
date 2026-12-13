import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, ArrowDownToLine, ArrowLeft, ArrowUpFromLine, Pencil, Power, PowerOff, ScanBarcode } from 'lucide-react'
import { useState } from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router'
import { toast } from 'sonner'
import { z } from 'zod'

import { ConfirmDialog, type ConfirmRequest } from '@/components/ConfirmDialog'
import { CodeText, StatusBadge } from '@/components/data/StatusBadge'
import { AccessDenied, ErrorState } from '@/components/data/states'
import { NONE, SelectField, TextAreaField, TextField } from '@/components/forms/fields'
import { PageHeader } from '@/components/PageHeader'
import { EditRecordDialog } from '@/components/resource/EditRecordDialog'
import { type ResourceConfig, ResourcePage } from '@/components/resource/ResourcePage'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { api } from '@/lib/api/client'
import { useOptions, useWrite } from '@/lib/api/hooks'
import type { Category, Product, ProductStock } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { formatDateTime } from '@/lib/format'
import { nullable, toastError } from '@/lib/forms'
import { MAX_BARCODES, sameBarcode } from '@/lib/productMedia'
import { stockUnusableReason, UNIT_SUGGESTIONS } from '@/lib/stock'
import { codeField, nameField, optionalText } from '@/lib/validation'
import { categoriesConfig } from '@/features/master/configs'
import type { StockStartState } from '@/features/simple/stock'

import { PreferredDealerCard } from './price-warning'
import { CurrentPricesCard, PriceHistoryCard } from './prices'
import { type ActiveCamera, BarcodeListField, type ImageChange, KEEP_IMAGE, ProductImageField, ProductThumb, saveImageChange } from './product-media'

const NUMBER = new Intl.NumberFormat('en-US')

const productSchema = z.object({
  sku: codeField('Product code'),
  name: nameField(),
  // Each barcode is validated (and checked against other products) when it is added.
  barcodes: z.array(z.string()).max(MAX_BARCODES, `At most ${MAX_BARCODES} barcodes`),
  image: z.custom<ImageChange>(),
  unit: z
    .string()
    .trim()
    .min(1, 'Unit is required')
    .max(20, 'At most 20 characters')
    .regex(/^[A-Za-z][A-Za-z0-9 ./-]*$/, 'Start with a letter, e.g. pcs, box, kg'),
  category_id: z.string(),
  min_stock_level: z.string().trim().regex(/^\d{1,10}$/, 'A whole number, 0 or more'),
  reorder_qty: z.string().trim().regex(/^[1-9]\d{0,9}$/, 'A whole number, 1 or more'),
  description: optionalText(),
})
type ProductForm = z.infer<typeof productSchema>

const idOrNull = (v: string) => (v && v !== NONE ? v : null)

function ProductFields({ form, mode, row }: { form: Parameters<ResourceConfig<Product, ProductForm>['renderFields']>[0]; mode: string; row: Product | null }) {
  const { register, control, formState: { errors } } = form
  const categories = useOptions<Category>('/product-categories')
  // Only one camera at a time: the photo camera or the barcode scanner.
  const [camera, setCamera] = useState<ActiveCamera>(null)
  const barcodes = form.watch('barcodes')
  const image = form.watch('image')
  const readOnly = mode === 'view'
  return (
    <>
      <div className="grid gap-4 sm:grid-cols-3">
        <TextField register={register} name="sku" label="Product code" required disabled={mode !== 'create'} error={errors.sku?.message} hint={mode === 'create' ? 'Unique. Cannot be changed later.' : undefined} />
        <TextField register={register} name="name" label="Product name" required error={errors.name?.message} className="sm:col-span-2" />
      </div>
      <div className="grid gap-4 sm:grid-cols-3">
        <div>
          <TextField register={register} name="unit" label="Unit" required list="unit-suggestions" error={errors.unit?.message} hint="pcs, box, kg …" inputClassName="lowercase" />
          <datalist id="unit-suggestions">
            {UNIT_SUGGESTIONS.map((u) => <option key={u} value={u} />)}
          </datalist>
        </div>
      </div>
      <div className="grid gap-4 sm:grid-cols-3">
        <TextField register={register} name="min_stock_level" label="Minimum stock" required inputMode="numeric" error={errors.min_stock_level?.message} hint="Alert at or below this. 0 = no alert." />
        <TextField register={register} name="reorder_qty" label="Reorder quantity" required inputMode="numeric" error={errors.reorder_qty?.message} hint="Suggested when reordering." />
        <SelectField
          control={control}
          name="category_id"
          label="Category"
          error={errors.category_id?.message}
          options={[{ value: NONE, label: 'No category' }, ...(categories.data ?? []).map((c) => ({ value: c.id, label: c.name }))]}
        />
      </div>
      <TextAreaField register={register} name="description" label="Description" error={errors.description?.message} />
      <ProductImageField
        product={row}
        value={image}
        onChange={(v) => form.setValue('image', v, { shouldDirty: true })}
        camera={camera}
        setCamera={setCamera}
        disabled={readOnly}
      />
      <BarcodeListField
        productId={row?.id ?? null}
        savedCodes={row ? savedBarcodes(row) : []}
        value={barcodes}
        onChange={(v) => form.setValue('barcodes', v, { shouldDirty: true })}
        camera={camera}
        setCamera={setCamera}
        error={errors.barcodes?.message}
        disabled={readOnly}
      />
    </>
  )
}

/** The product's saved barcodes (older records may only have the single `barcode`). */
function savedBarcodes(r: Product): string[] {
  const all = (r.barcodes ?? []).map((b) => b.barcode)
  return all.length ? all : r.barcode ? [r.barcode] : []
}

function stockFields(f: ProductForm) {
  return {
    barcodes: f.barcodes,
    unit: f.unit.trim().toLowerCase(),
    min_stock_level: Number(f.min_stock_level),
    reorder_qty: Number(f.reorder_qty),
  }
}

export const productsConfig: ResourceConfig<Product, ProductForm> = {
  title: 'Products & Stock',
  description: 'Your products with their photo, barcodes, unit and stock. Open a product to see its barcodes, dealers and prices.',
  path: '/products',
  noun: 'product',
  readPermission: 'products.read',
  managePermission: 'products.manage',
  searchPlaceholder: 'Search name, product code or barcode',
  wideForm: true,
  detailPath: (r) => `/products/${r.id}`,
  columns: [
    { key: 'photo', header: 'Photo', cell: (r) => <ProductThumb product={r} /> },
    { key: 'name', header: 'Name', cell: (r) => <span className="font-medium">{r.name}</span> },
    { key: 'sku', header: 'Code', cell: (r) => <CodeText>{r.sku}</CodeText> },
    { key: 'unit', header: 'Unit', cell: (r) => r.unit, hideBelow: 'sm' },
    { key: 'barcodes', header: 'Barcodes', cell: (r) => <BarcodeCount product={r} />, hideBelow: 'md' },
    { key: 'stock', header: 'Stock', cell: (r) => <StockCell product={r} /> },
    { key: 'min', header: 'Min. stock', cell: (r) => <span className="tabular-nums">{r.min_stock_level ? NUMBER.format(r.min_stock_level) : '—'}</span>, hideBelow: 'lg' },
    { key: 'category', header: 'Category', cell: (r) => r.category?.name ?? <span className="text-muted-foreground">—</span>, hideBelow: 'lg' },
  ],
  schema: productSchema,
  defaults: { sku: '', name: '', barcodes: [], image: KEEP_IMAGE, unit: 'pcs', category_id: NONE, min_stock_level: '0', reorder_qty: '1', description: '' },
  fieldNames: ['sku', 'name', 'barcodes', 'unit', 'category_id', 'min_stock_level', 'reorder_qty', 'description'],
  toForm: (r) => ({
    sku: r.sku,
    name: r.name,
    barcodes: savedBarcodes(r),
    image: KEEP_IMAGE,
    unit: r.unit,
    category_id: r.category?.id ?? NONE,
    min_stock_level: String(r.min_stock_level),
    reorder_qty: String(r.reorder_qty),
    description: r.description ?? '',
  }),
  // Quantities are whole numbers in the product's unit (stored in the ledger's count column).
  toCreate: (f) => ({
    sku: f.sku,
    name: f.name,
    description: nullable(f.description),
    category_id: idOrNull(f.category_id),
    track_crates: true,
    track_weight: false,
    ...stockFields(f),
  }),
  toUpdate: (f) => ({ name: f.name, description: nullable(f.description), category_id: idOrNull(f.category_id), ...stockFields(f) }),
  rowLabel: (r) => `${r.sku} · ${r.name}`,
  renderFields: (form, mode, row) => <ProductFields form={form} mode={mode} row={row} />,
  // The photo is a file: uploaded (or removed) once the product itself is saved.
  afterSave: (saved, values) => saveImageChange(saved.id, values.image),
}

function BarcodeCount({ product }: { product: Product }) {
  const n = savedBarcodes(product).length
  if (!n) return <span className="text-muted-foreground">None</span>
  const first = savedBarcodes(product)[0]
  return (
    <span className="flex flex-col">
      <span className="tabular-nums">{n === 1 ? '1 barcode' : `${n} barcodes`}</span>
      <span className="font-mono text-xs text-muted-foreground">{first}{n > 1 ? ' …' : ''}</span>
    </span>
  )
}

/** Current stock from one shared query for the whole list. */
function StockCell({ product }: { product: Product }) {
  const levels = useQuery({ queryKey: ['/stock/levels'], queryFn: ({ signal }) => api.get<Record<string, number>>('/stock/levels', undefined, signal), staleTime: 30_000 })
  if (levels.isError) return <span className="text-muted-foreground">—</span>
  if (!levels.data) return <Skeleton className="h-4 w-12" />
  const qty = levels.data[product.id] ?? 0
  return <span className={`tabular-nums ${qty === 0 ? 'text-muted-foreground' : ''}`}>{`${NUMBER.format(qty)} ${product.unit}`}</span>
}

export function ProductsPage() {
  return (
    <Tabs defaultValue="products" className="gap-4">
      <TabsList>
        <TabsTrigger value="products">Products</TabsTrigger>
        <TabsTrigger value="categories">Categories</TabsTrigger>
      </TabsList>
      <TabsContent value="products">
        <ResourcePage config={productsConfig} />
      </TabsContent>
      <TabsContent value="categories">
        <ResourcePage config={{ ...categoriesConfig, description: 'Optional groups for your products.' }} />
      </TabsContent>
    </Tabs>
  )
}

// ------------------------------------------------------------------ detail page

function Detail({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5">
      <dt className="text-xs uppercase tracking-wide text-muted-foreground">{label}</dt>
      <dd className="text-sm font-medium">{children}</dd>
    </div>
  )
}

/** Activate / deactivate a product or dealer, with confirmation. */
export function useToggleActive<T extends { id: string; version: number; is_active: boolean }>(path: string, noun: string, label: (r: T) => string) {
  const [confirm, setConfirm] = useState<ConfirmRequest | null>(null)
  const toggle = useWrite<T, T>((row, key) => api.patch<T>(`${path}/${row.id}`, { is_active: !row.is_active, version: row.version }, key), [path, '/supplier-prices/current'])
  const ask = (row: T) =>
    setConfirm({
      title: row.is_active ? `Deactivate ${noun}?` : `Reactivate ${noun}?`,
      description: row.is_active
        ? `"${label(row)}" will no longer be offered for selection. Its history and prices are kept, and you can reactivate it at any time.`
        : `"${label(row)}" will be available again.`,
      confirmLabel: row.is_active ? 'Deactivate' : 'Reactivate',
      destructive: row.is_active,
      onConfirm: async () => {
        try {
          await toggle.mutateAsync(row)
          toast.success(row.is_active ? `Deactivated ${noun}` : `Reactivated ${noun}`)
        } catch (err) {
          toastError(err, row.is_active ? 'Could not deactivate' : 'Could not reactivate')
          throw err
        }
      },
    })
  return { ask, dialog: <ConfirmDialog request={confirm} onClose={() => setConfirm(null)} /> }
}

export function ProductDetailPage() {
  const { id = '' } = useParams()
  const { can } = useAuth()
  const canManage = can('products.manage')
  const q = useQuery({ queryKey: ['/products', id], queryFn: ({ signal }) => api.get<Product>(`/products/${id}`, undefined, signal), enabled: can('products.read') })
  const stock = useQuery({ queryKey: ['/stock/products', id], queryFn: ({ signal }) => api.get<ProductStock>(`/stock/products/${id}`, undefined, signal), enabled: can('products.read') })
  // Opened by the Scan Product page (camera or typed code).
  const scanned = (useLocation().state as { scannedCode?: string; via?: string } | null) ?? null
  const navigate = useNavigate()
  const [editing, setEditing] = useState(false)
  const toggle = useToggleActive<Product>('/products', 'product', (r) => r.name)

  if (!can('products.read')) return <AccessDenied />
  const back = (
    <Button asChild variant="ghost" size="sm" className="-ml-2 mb-2">
      <Link to="/products"><ArrowLeft /> All products</Link>
    </Button>
  )
  if (q.isError) return <>{back}<ErrorState error={q.error} onRetry={() => void q.refetch()} /></>
  if (!q.data) return <>{back}<Skeleton className="h-40 w-full" /></>
  const p = q.data
  // Only active products counted in whole units can be moved with Stock In / Stock Out.
  const stockReady = !stockUnusableReason(p)

  return (
    <>
      {back}
      <PageHeader
        title={p.name}
        description={`Product code ${p.sku}`}
        actions={
          <>
            {/* Straight to Stock In / Stock Out with this product chosen (e.g. right after a scan). */}
            {stockReady && can('stock.receive') ? (
              <Button variant="outline" onClick={() => navigate('/stock?tab=in', { state: { product: p } satisfies StockStartState })}>
                <ArrowDownToLine /> Stock In
              </Button>
            ) : null}
            {stockReady && can('stock.issue') ? (
              <Button variant="outline" onClick={() => navigate('/stock?tab=out', { state: { product: p } satisfies StockStartState })}>
                <ArrowUpFromLine /> Stock Out
              </Button>
            ) : null}
            {canManage ? (
              <>
                <Button variant="outline" onClick={() => toggle.ask(p)}>
                  {p.is_active ? <PowerOff /> : <Power />} {p.is_active ? 'Deactivate' : 'Reactivate'}
                </Button>
                <Button onClick={() => setEditing(true)}>
                  <Pencil /> Edit
                </Button>
              </>
            ) : null}
          </>
        }
      />
      <div className="grid gap-6">
        {scanned?.scannedCode ? (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-emerald-500/40 bg-emerald-500/10 px-4 py-3 text-sm" role="status">
            <span>
              Found by {scanned.via ?? 'scan'}: <span className="font-mono font-medium">{scanned.scannedCode}</span>
            </span>
            <Button size="sm" onClick={() => navigate('/scan', { state: { autoStart: scanned.via?.startsWith('scanned') ?? false } })}>
              <ScanBarcode /> Scan another product
            </Button>
          </div>
        ) : null}
        {!p.is_active ? (
          <div role="alert" className="flex gap-2 rounded-md border border-amber-500/40 bg-amber-500/10 px-4 py-3 text-sm">
            <AlertTriangle className="mt-0.5 size-4 shrink-0 text-amber-600" />
            This product is inactive. It is not available for stock operations until it is reactivated.
          </div>
        ) : null}
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-3 text-base">
              Product details <StatusBadge active={p.is_active} />
            </CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-5 sm:flex-row">
            <ProductThumb product={p} size="full" className="size-40 sm:size-48" />
            <div className="min-w-0 flex-1">
            <dl className="grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
              <Detail label="Product code"><CodeText>{p.sku}</CodeText></Detail>
              <Detail label="Barcodes">{savedBarcodes(p).length ? `${savedBarcodes(p).length}` : <span className="text-muted-foreground">None</span>}</Detail>
              <Detail label="Unit">{p.unit}</Detail>
              <Detail label="Current stock">
                {stock.data ? (
                  <>
                    {`${NUMBER.format(stock.data.current_stock)} ${p.unit}`}
                    {stock.data.current_stock === 0 ? <span className="ml-2 text-xs font-normal text-muted-foreground">No stock</span> : null}
                  </>
                ) : stock.isError ? <span className="text-muted-foreground">Not available</span> : <Skeleton className="h-5 w-16" />}
              </Detail>
              <Detail label="Status">{p.is_active ? 'Active' : 'Inactive'}</Detail>
              <Detail label="Category">{p.category?.name ?? <span className="text-muted-foreground">None</span>}</Detail>
              <Detail label="Minimum stock">{p.min_stock_level ? `${NUMBER.format(p.min_stock_level)} ${p.unit}` : <span className="text-muted-foreground">No alert</span>}</Detail>
              <Detail label="Reorder quantity">{`${NUMBER.format(p.reorder_qty)} ${p.unit}`}</Detail>
              <Detail label="Last changed">{formatDateTime(p.updated_at)}</Detail>
              <Detail label="Created">{formatDateTime(p.created_at)}</Detail>
            </dl>
            {p.description ? <p className="mt-5 whitespace-pre-line text-sm text-muted-foreground">{p.description}</p> : null}
            </div>
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle className="text-base">Barcodes</CardTitle>
          </CardHeader>
          <CardContent>
            {p.barcodes.length ? (
              <ul className="flex flex-col divide-y rounded-md border" aria-label="Barcodes of this product">
                {p.barcodes.map((b) => (
                  <li key={b.id} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-sm">
                    <span className="flex items-center gap-2">
                      <span className="font-mono">{b.barcode}</span>
                      {b.barcode === p.barcode ? <Badge variant="secondary">primary</Badge> : null}
                      {scanned?.scannedCode && sameBarcode(scanned.scannedCode, b.barcode) ? <Badge>scanned</Badge> : null}
                    </span>
                    <span className="text-xs text-muted-foreground">Added {formatDateTime(b.created_at)}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-sm text-muted-foreground">No barcodes yet.{canManage ? ' Use Edit to add the barcodes this product is sold with.' : ''}</p>
            )}
            <p className="mt-3 text-xs text-muted-foreground">Scanning any of these barcodes on the Scan Product page opens this product. Barcodes identify the product; they are not stock.</p>
          </CardContent>
        </Card>
        {can('suppliers.read') ? (
          <>
            <PreferredDealerCard product={p} />
            <CurrentPricesCard scope={{ productId: p.id }} canRecord={can('suppliers.manage') && p.is_active} unit={p.unit} />
            <PriceHistoryCard scope={{ productId: p.id }} />
          </>
        ) : null}
      </div>
      {editing ? <EditRecordDialog config={productsConfig} row={p} onClose={() => setEditing(false)} /> : null}
      {toggle.dialog}
    </>
  )
}
