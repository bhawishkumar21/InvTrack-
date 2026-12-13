import { useQuery } from '@tanstack/react-query'
import { Camera, Loader2, Search, X } from 'lucide-react'
import { useCallback, useEffect, useId, useRef, useState } from 'react'

import { CodeText } from '@/components/data/StatusBadge'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { api } from '@/lib/api/client'
import type { Page, Product, ProductLookup, ProductStock } from '@/lib/api/types'
import { cleanCode, FORMAT_LABELS, playSuccessTone, unlockAudio } from '@/lib/scanner'
import { describeLookupError, stockUnusableReason } from '@/lib/stock'
import { cn } from '@/lib/utils'

import { CameraScannerView, useCameraScanner } from './camera-scanner'
import { ProductThumb } from './product-media'

const NUMBER = new Intl.NumberFormat('en-US')

/** Products that can be used in Stock In / Stock Out (active, counted in whole units). */
const usable = stockUnusableReason

/** Current stock of the chosen product (shared cache with the product pages). */
export function useProductStock(productId: string | null) {
  return useQuery({
    queryKey: ['/stock/products', productId],
    queryFn: ({ signal }) => api.get<ProductStock>(`/stock/products/${productId}`, undefined, signal),
    enabled: Boolean(productId),
  })
}

/**
 * Choose a product by name, product code or barcode. Typing searches (any barcode of the
 * product matches); Enter — which is also what a USB barcode scanner sends — looks the code up
 * exactly first (all barcodes and their EAN/UPC equivalents, like the Scan Product page). The
 * camera button reads a barcode with the camera.
 */
export function ProductPicker({
  value,
  onChange,
  error,
  disabled,
  label = 'Product',
}: {
  value: Product | null
  onChange: (p: Product | null) => void
  error?: string
  disabled?: boolean
  label?: string
}) {
  const id = useId()
  const [text, setText] = useState('')
  const [term, setTerm] = useState('')
  const [open, setOpen] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const [looking, setLooking] = useState(false)
  const [scanning, setScanning] = useState(false)
  const inputRef = useRef<HTMLInputElement>(null)
  const stock = useProductStock(value?.id ?? null)

  useEffect(() => {
    const t = window.setTimeout(() => setTerm(text.trim()), 250)
    return () => window.clearTimeout(t)
  }, [text])

  const results = useQuery({
    queryKey: ['/products', 'picker', term],
    queryFn: ({ signal }) => api.get<Page<Product>>('/products', { q: term, is_active: true, page_size: 8 }, signal),
    enabled: term.length >= 1 && !value,
    staleTime: 15_000,
  })

  const choose = useCallback(
    (p: Product) => {
      const why = usable(p)
      if (why) {
        setProblem(`${p.name}: ${why}`)
        return false
      }
      setProblem(null)
      setText('')
      setOpen(false)
      onChange(p)
      return true
    },
    [onChange],
  )

  /**
   * Exact lookup of a typed / scanned code. Returns what happened and, when no product was
   * chosen, the reason in words (shown under the box, and in the scan dialog for camera scans).
   */
  const lookup = useCallback(
    async (raw: string, fromCamera = false): Promise<CodeOutcome> => {
      const code = cleanCode(raw)
      if (!code) return { outcome: 'not-found', title: 'Invalid code', message: 'Enter a barcode or product code.' }
      setLooking(true)
      try {
        const found = await api.get<ProductLookup>('/stock/lookup', { code })
        const why = !found.available_for_operations
          ? `${found.product.name}: ${usable(found.product) ?? 'not available for stock operations.'}`
          : usable(found.product) ? `${found.product.name}: ${usable(found.product)}` : null
        if (why) {
          setProblem(why)
          return { outcome: 'not-found', title: 'Not usable here', message: why }
        }
        choose(found.product)
        return { outcome: 'found' }
      } catch (err) {
        const f = describeLookupError(err, code)
        if (f.kind === 'error') {
          setProblem(f.message)
          return { outcome: 'error', title: f.kind === 'error' ? 'Lookup failed' : 'Invalid code', message: f.message }
        }
        // Not an exact code. Typed text may still be a name: keep it as a search, and only say
        // "no match" when the search shows nothing for it either.
        const searchShowsMatches = !fromCamera && term === code && (results.data?.items.length ?? 0) > 0
        const message = `No product has the barcode or product code “${code}”. Search by name instead, or add this barcode to the product on the Products & Stock page.`
        if (!searchShowsMatches) setProblem(message)
        if (!fromCamera) setOpen(true)
        return { outcome: 'not-found', title: f.kind === 'invalid' ? 'Invalid code' : 'Product not found', message: f.kind === 'invalid' ? f.message : message }
      } finally {
        setLooking(false)
      }
    },
    [choose, results.data, term],
  )

  const onKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    unlockAudio()
    if (e.key === 'Enter') {
      e.preventDefault()
      const items = results.data?.items ?? []
      // One search result already on screen for exactly this text: take it.
      if (items.length === 1 && term === text.trim()) choose(items[0])
      else void lookup(text)
    } else if (e.key === 'Escape') setOpen(false)
  }

  if (value) {
    return (
      <div className="flex flex-col gap-1.5">
        <Label>{label}<span className="text-destructive" aria-hidden> *</span></Label>
        <div className="flex items-center gap-3 rounded-md border bg-muted/30 p-3">
          <ProductThumb product={value} className="size-12" />
          <div className="min-w-0 flex-1">
            <p className="truncate font-medium">{value.name}</p>
            <p className="text-xs text-muted-foreground">
              <CodeText>{value.sku}</CodeText> · unit {value.unit}
            </p>
          </div>
          <div className="text-right">
            <p className="text-xs text-muted-foreground">Available now</p>
            {stock.data ? (
              <p className={cn('font-semibold tabular-nums', stock.data.current_stock === 0 && 'text-muted-foreground')}>
                {NUMBER.format(stock.data.current_stock)} {value.unit}
              </p>
            ) : stock.isError ? <p className="text-sm text-muted-foreground">—</p> : <Skeleton className="ml-auto h-5 w-16" />}
          </div>
          <Button type="button" variant="ghost" size="icon" onClick={() => { onChange(null); setTimeout(() => inputRef.current?.focus(), 0) }} disabled={disabled} aria-label="Choose another product">
            <X />
          </Button>
        </div>
      </div>
    )
  }

  const items = results.data?.items ?? []
  return (
    <div className="relative flex flex-col gap-1.5">
      <Label htmlFor={id}>{label}<span className="text-destructive" aria-hidden> *</span></Label>
      <div className="flex gap-2">
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            id={id}
            ref={inputRef}
            value={text}
            onChange={(e) => { setText(e.target.value); setOpen(true); setProblem(null) }}
            onKeyDown={onKeyDown}
            onFocus={() => setOpen(true)}
            onBlur={() => setTimeout(() => setOpen(false), 150)}
            placeholder="Search name, product code or barcode — or scan"
            className="pl-8"
            autoComplete="off"
            spellCheck={false}
            maxLength={64}
            disabled={disabled}
            aria-invalid={error || problem ? true : undefined}
            role="combobox"
            aria-expanded={open && items.length > 0}
            aria-controls={`${id}-list`}
          />
          {looking || results.isFetching ? <Loader2 className="absolute top-1/2 right-2.5 size-4 -translate-y-1/2 animate-spin text-muted-foreground" /> : null}
        </div>
        <Button type="button" variant="outline" onClick={() => setScanning(true)} disabled={disabled}>
          <Camera /> Scan
        </Button>
      </div>
      {open && term && items.length > 0 ? (
        <ul id={`${id}-list`} role="listbox" className="absolute top-full z-20 mt-1 max-h-72 w-full overflow-auto rounded-md border bg-popover p-1 shadow-md">
          {items.map((p) => (
            <li key={p.id} role="option" aria-selected={false}>
              <button
                type="button"
                className="flex w-full items-center gap-3 rounded px-2 py-1.5 text-left text-sm hover:bg-accent"
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => choose(p)}
              >
                <ProductThumb product={p} className="size-8" />
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-medium">{p.name}</span>
                  <span className="block text-xs text-muted-foreground">{p.sku}{p.barcode ? ` · ${p.barcode}` : ''}</span>
                </span>
                <span className="text-xs text-muted-foreground">{p.unit}</span>
              </button>
            </li>
          ))}
        </ul>
      ) : null}
      {open && term && results.data && items.length === 0 && !results.isFetching ? (
        <p className="text-xs text-muted-foreground">No active product matches “{term}”. Press Enter to look the code up exactly.</p>
      ) : null}
      {problem || error ? <p className="text-xs text-destructive" role="alert">{problem ?? error}</p> : <p className="text-xs text-muted-foreground">A USB barcode scanner works in this box.</p>}
      {scanning ? <ScanDialog onClose={() => setScanning(false)} onCode={lookup} /> : null}
    </div>
  )
}

type CodeOutcome = { outcome: 'found' } | { outcome: 'not-found' | 'error'; title: string; message: string }

/**
 * Camera barcode reading in a dialog; closes when the code matched a usable product. Anything
 * else (unknown code, product not usable here, lookup failure) is shown IN the dialog, and the
 * camera keeps scanning: the same unknown code is not looked up again, a failed lookup may be.
 */
function ScanDialog({ onClose, onCode }: { onClose: () => void; onCode: (code: string, fromCamera: boolean) => Promise<CodeOutcome> }) {
  const [last, setLast] = useState<{ code: string; format: string; title?: string; message?: string; error?: boolean } | null>(null)
  const handle = useCallback(
    async (code: string, format: string) => {
      setLast({ code, format: FORMAT_LABELS[format] ?? format })
      const r = await onCode(code, true)
      if (r.outcome === 'found') {
        playSuccessTone()
        onClose()
        return 'stop' as const
      }
      setLast({ code, format: FORMAT_LABELS[format] ?? format, title: r.title, message: r.message, error: r.outcome === 'error' })
      return r.outcome === 'not-found' ? ('block' as const) : ('retry' as const)
    },
    [onCode, onClose],
  )
  const cam = useCameraScanner(handle)
  const { start } = cam
  // Start the camera once when the dialog opens (switching cameras restarts it by itself).
  const started = useRef(false)
  useEffect(() => {
    if (started.current) return
    started.current = true
    void start()
  }, [start])
  return (
    <Dialog open onOpenChange={(o) => { if (!o) { cam.stop(); onClose() } }}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Scan a product barcode</DialogTitle>
          <DialogDescription>Hold the barcode in the frame. The product is chosen as soon as it is read.</DialogDescription>
        </DialogHeader>
        <CameraScannerView cam={cam} busy={false} />
        {last?.message ? (
          <div role="alert" className={cn('flex flex-col gap-1 rounded-md border px-3 py-2 text-sm', last.error ? 'border-destructive/40 bg-destructive/5' : 'border-amber-500/40 bg-amber-500/10')}>
            <p className="font-medium">{last.title}: <span className="font-mono">{last.code}</span> <span className="font-normal text-muted-foreground">({last.format})</span></p>
            <p className="text-muted-foreground">{last.message}</p>
            <p className="text-muted-foreground">{cam.camera.state === 'on' ? 'The camera is still scanning: show another barcode, or close this and search by name.' : 'Close this and search by name, or try the camera again.'}</p>
          </div>
        ) : last ? <p className="text-xs text-muted-foreground">Last code read: <span className="font-mono">{last.code}</span> ({last.format})</p> : null}
      </DialogContent>
    </Dialog>
  )
}
