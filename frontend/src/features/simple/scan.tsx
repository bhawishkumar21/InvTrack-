import { Camera, Loader2, ScanBarcode, Search, SearchX } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useLocation, useNavigate } from 'react-router'

import { AccessDenied } from '@/components/data/states'
import { PageHeader } from '@/components/PageHeader'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { api } from '@/lib/api/client'
import type { ProductLookup } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { cleanCode, createKeyboardScanBuffer, FORMAT_LABELS, playSuccessTone, unlockAudio } from '@/lib/scanner'
import { describeLookupError, type LookupFailure } from '@/lib/stock'

import { CameraScannerView, log, useCameraScanner } from './camera-scanner'

/** What the product details page receives when it was opened by a scan or a typed code. */
export interface ScanState {
  scannedCode: string
  via: string
}

type Lookup = { state: 'idle' } | { state: 'loading'; code: string } | ({ state: 'failed'; code: string; fromCamera: boolean } & LookupFailure)
type LookupOutcome = 'found' | 'not-found' | 'error'

/**
 * The one product lookup used by the camera and the code box. A match opens the product's
 * details page; anything else is shown on the scan page.
 */
function useProductLookup(onFound: (data: ProductLookup, code: string, via: string) => void) {
  const [result, setResult] = useState<Lookup>({ state: 'idle' })
  const seq = useRef(0)
  const lookup = useCallback(
    async (raw: string, via: string, fromCamera = false): Promise<LookupOutcome> => {
      const code = cleanCode(raw)
      if (!code) {
        setResult({ state: 'failed', code: '', fromCamera, kind: 'invalid', message: 'Enter a barcode or product code.' })
        return 'not-found'
      }
      const id = ++seq.current
      setResult({ state: 'loading', code })
      try {
        const data = await api.get<ProductLookup>('/stock/lookup', { code })
        if (id !== seq.current) return 'error'
        log(`"${code}" is product ${data.product.sku} (matched by ${data.matched_by})`)
        setResult({ state: 'idle' })
        onFound(data, code, via)
        return 'found'
      } catch (err) {
        if (id !== seq.current) return 'error'
        const failure = describeLookupError(err, code)
        log(`lookup of "${code}" failed: ${failure.kind}`, err)
        setResult({ state: 'failed', code, fromCamera, ...failure })
        return failure.kind === 'error' ? 'error' : 'not-found'
      }
    },
    [onFound],
  )
  const clear = useCallback(() => {
    seq.current++
    setResult({ state: 'idle' })
  }, [])
  return { result, lookup, clear }
}

export function ScanPage() {
  const { can } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  const [code, setCode] = useState('')
  const inputRef = useRef<HTMLInputElement>(null)
  const opened = useRef(false)

  const onFound = useCallback(
    (data: ProductLookup, scannedCode: string, via: string) => {
      if (opened.current) return // one scan opens the product once
      opened.current = true
      playSuccessTone() // only here: a valid code that matched a product
      navigate(`/products/${data.product.id}`, { state: { scannedCode, via } satisfies ScanState })
    },
    [navigate],
  )
  const { result, lookup, clear } = useProductLookup(onFound)
  const onCode = useCallback(
    async (c: string, format: string) => {
      const outcome = await lookup(c, `scanned (${FORMAT_LABELS[format] ?? format})`, true)
      return outcome === 'found' ? ('stop' as const) : outcome === 'not-found' ? ('block' as const) : ('retry' as const)
    },
    [lookup],
  )
  const cam = useCameraScanner(onCode)
  const { start } = cam

  // Sound needs a user gesture first; a USB scanner's burst of keys is recognised anywhere on the page.
  const [keys] = useState(() => createKeyboardScanBuffer())
  useEffect(() => {
    const onPointer = () => unlockAudio()
    const onKey = (e: KeyboardEvent) => {
      unlockAudio()
      const t = e.target as HTMLElement | null
      if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable)) return // the code box handles it
      const scanned = keys.key(e.key)
      if (scanned) {
        e.preventDefault()
        void lookup(scanned, 'scanned (USB scanner)')
      }
    }
    window.addEventListener('pointerdown', onPointer)
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('pointerdown', onPointer)
      window.removeEventListener('keydown', onKey)
    }
  }, [keys, lookup])

  // "Scan another product" on a product page comes back here and turns the camera on again.
  const autoStart = (location.state as { autoStart?: boolean } | null)?.autoStart === true
  const autoStarted = useRef(false)
  useEffect(() => {
    if (autoStart && !autoStarted.current) {
      autoStarted.current = true
      void start()
    }
  }, [autoStart, start])

  if (!can('products.read')) return (<><PageHeader title="Scan Product" /><AccessDenied /></>)

  const busy = result.state === 'loading'
  const submitTyped = (e: React.FormEvent) => {
    e.preventDefault()
    if (busy) return // one lookup at a time
    void lookup(code, 'typed')
    setCode('')
  }
  const again = () => {
    clear()
    cam.resetGate()
    if (cam.camera.state === 'off' && result.state === 'failed' && result.fromCamera) void cam.start()
    else inputRef.current?.focus()
  }

  return (
    <>
      <PageHeader title="Scan Product" description="Start the camera and hold a product barcode in the frame: it is read automatically and the product opens. You can also type or paste a code. Scanning only finds the product; it does not change stock." />
      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-base"><Camera className="size-4" /> Camera</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-4">
            <CameraScannerView cam={cam} busy={busy} onStart={() => { clear(); void cam.start() }} />
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-base"><ScanBarcode className="size-4" /> Type a code</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-3">
            <form onSubmit={submitTyped} className="flex gap-2">
              <Input
                ref={inputRef}
                value={code}
                onChange={(e) => setCode(e.target.value)}
                placeholder="Barcode or product code"
                className="h-11 font-mono text-base"
                aria-label="Barcode or product code"
                autoComplete="off"
                spellCheck={false}
                maxLength={64}
              />
              <Button type="submit" className="h-11" disabled={busy || !code.trim()}>
                {busy ? <Loader2 className="animate-spin" /> : null} Search
              </Button>
            </form>
            <p className="text-sm text-muted-foreground">Type or paste the code and press Search (or Enter). A USB barcode scanner works anywhere on this page — no need to click into the box first.</p>
          </CardContent>
        </Card>
      </div>

      <div className="mt-6">
        {result.state === 'loading' ? (
          <p className="flex items-center gap-2 text-sm text-muted-foreground" aria-live="polite"><Loader2 className="size-4 animate-spin" /> Looking up <span className="font-mono">{result.code}</span>…</p>
        ) : null}
        {result.state === 'failed' ? (
          <Card className="border-destructive/40" role="alert">
            <CardContent className="flex flex-col gap-3 pt-6">
              <p className="flex items-center gap-2 font-medium"><SearchX className="size-5 text-destructive" /> {result.kind === 'not-found' ? 'Product not found' : result.kind === 'invalid' ? 'Invalid code' : 'Lookup failed'}</p>
              <p className="text-sm text-muted-foreground">{result.message}</p>
              {result.fromCamera && cam.camera.state === 'on' ? (
                <p className="text-sm text-muted-foreground">The camera is still scanning: show another barcode. This one will not be looked up again.</p>
              ) : null}
              <div className="flex flex-wrap gap-2">
                <Button variant="outline" onClick={again}><ScanBarcode /> Scan another product</Button>
                {result.kind !== 'error' ? <Button variant="ghost" asChild><Link to="/products"><Search /> Search products by name</Link></Button> : null}
              </div>
            </CardContent>
          </Card>
        ) : null}
      </div>
    </>
  )
}
