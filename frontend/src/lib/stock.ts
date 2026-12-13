/** Helpers for the simplified stock system. */

import { ApiError } from '@/lib/api/client'
import { errorMessage } from '@/lib/forms'

/** Human label for a stock ledger movement type. */
export function movementLabel(type: string): string {
  if (type === 'STOCK_IN') return 'Stock in'
  if (type === 'STOCK_OUT') return 'Stock out'
  return type.charAt(0) + type.slice(1).toLowerCase().replaceAll('_', ' ')
}

const MONEY = new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })

/** "Rs. 5,000.00" from a decimal string (prices arrive as strings to keep exact values). */
export function formatMoney(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === '') return '—'
  return `Rs. ${MONEY.format(Number(value))}`
}

/** Common units offered in the product form (any other short unit may be typed). */
export const UNIT_SUGGESTIONS = ['pcs', 'box', 'pack', 'set', 'pair', 'kg', 'g', 'litre', 'ml', 'metre', 'roll', 'bag', 'carton', 'dozen']

/**
 * Client-side mirror of the server's barcode rule: printable characters without spaces, at
 * most 64; an all-digit code of 8, 12 or 13 digits (EAN-8 / UPC-A / EAN-13) must have a
 * correct GS1 check digit. Returns an error message, or null when valid.
 */
export function barcodeProblem(code: string): string | null {
  if (!code) return null
  if (!/^[!-~]{1,64}$/.test(code)) return 'Letters, digits and symbols only, no spaces (max 64)'
  if (/^\d+$/.test(code) && [8, 12, 13].includes(code.length) && !gs1Valid(code))
    return `The check digit of this ${code.length}-digit barcode is wrong. Check for a typing mistake.`
  return null
}

/** GS1 check digit: from the right, weights 3, 1, 3, ... (excluding the check digit). */
function checkDigitOk(code: string): boolean {
  const digits = [...code].map(Number)
  const check = digits.pop()!
  const total = digits.reverse().reduce((sum, d, i) => sum + d * (i % 2 === 0 ? 3 : 1), 0)
  return (10 - (total % 10)) % 10 === check
}

/** UPC-E (8 digits, number system 0/1) -> the UPC-A it stands for. */
export function expandUpcE(code: string): string | null {
  if (!/^[01]\d{7}$/.test(code)) return null
  const n = code[0], d = code.slice(1, 7), check = code[7], last = d[5]
  let body: string
  if ('012'.includes(last)) body = d.slice(0, 2) + last + '0000' + d.slice(2, 5)
  else if (last === '3') body = d.slice(0, 3) + '00000' + d.slice(3, 5)
  else if (last === '4') body = d.slice(0, 4) + '00000' + d[4]
  else body = d.slice(0, 5) + '0000' + last
  return n + body + check
}

/** Valid EAN-13 / UPC-A / EAN-8 / UPC-E number (same rules as the server). */
export function gs1Valid(code: string): boolean {
  if (code.length === 8) {
    const upca = expandUpcE(code)
    return checkDigitOk(code) || (upca !== null && checkDigitOk(upca))
  }
  return checkDigitOk(code)
}

/** Why a product lookup (scan or typed code) found nothing. */
export interface LookupFailure {
  kind: 'not-found' | 'invalid' | 'error'
  message: string
}

/** Turns a failed GET /stock/lookup into a message for the Scan Product page. */
export function describeLookupError(err: unknown, code: string): LookupFailure {
  if (err instanceof ApiError && err.kind === 'http') {
    if (err.status === 404)
      return { kind: 'not-found', message: `No product has the barcode or product code “${code}”. Check the code, or add the product on the Products & Stock page.` }
    if (err.status === 422) return { kind: 'invalid', message: `“${code}” is not a valid barcode or product code.` }
  }
  return { kind: 'error', message: errorMessage(err) }
}

// ------------------------------------------------------------------ Stock In / Out (Phase 5)

/** Stock Out reasons (same codes as the server). */
export const ISSUE_REASONS = [
  { value: 'GENERAL', label: 'General stock issue' },
  { value: 'INTERNAL_USE', label: 'Internal use' },
  { value: 'DAMAGED', label: 'Damaged stock' },
  { value: 'EXPIRED', label: 'Expired stock' },
  { value: 'OTHER', label: 'Other' },
] as const

export function issueReasonLabel(code: string | null | undefined): string {
  return ISSUE_REASONS.find((r) => r.value === code)?.label ?? (code ?? '—')
}

/** A whole quantity of at least 1 (as typed), or null. Mirrors the server limit. */
export function parseQuantity(text: string): number | null {
  const t = text.trim()
  if (!/^\d{1,8}$/.test(t)) return null
  const n = Number(t)
  return n >= 1 && n <= 10_000_000 ? n : null
}

/** A price greater than 0 with at most 2 decimals (as typed), or null. */
export function parseMoney(text: string): string | null {
  const t = text.trim()
  if (!/^\d{1,12}(\.\d{1,2})?$/.test(t)) return null
  return Number(t) > 0 ? t : null
}

/** quantity × unit price, exact to the cent (no floating point), formatted. */
export function lineTotal(quantity: number, unitPrice: string): string {
  const [int, frac = ''] = unitPrice.split('.')
  const cents = (BigInt(int) * 100n + BigInt((frac + '00').slice(0, 2))) * BigInt(quantity)
  return formatMoney(`${cents / 100n}.${(cents % 100n).toString().padStart(2, '0')}`)
}

/** Every query whose figures change when stock moves (invalidated after Stock In / Out). */
export const STOCK_QUERIES = [
  '/stock/products',
  '/stock/levels',
  '/stock/dashboard',
  '/stock/movements',
  '/stock/batches',
  '/stock/receipts',
  '/stock/issues',
  '/stock/alerts',
  '/stock/reorder-suggestions',
  '/stock/receipts/purchase-orders',
  '/stock/issues/preview',
  // Phase 6: analytics (keys start with '/stock/analytics') and reports.
  '/stock/analytics',
  '/reports',
]

// ------------------------------------------------------------------ analytics & reports (Phase 6)

const QTY = new Intl.NumberFormat('en-US')

/** Whole quantity with thousands separators, optional unit: "1,250 pcs". */
export function formatQty(n: number | null | undefined, unit?: string): string {
  if (n === null || n === undefined) return '—'
  return unit ? `${QTY.format(n)} ${unit}` : QTY.format(n)
}

/** "71.4 %" from a decimal string, or "—". */
export function formatPct(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === '') return '—'
  return `${Number(value).toFixed(1)} %`
}

export const STOCK_STATUS_LABEL: Record<string, string> = {
  OK: 'In stock',
  LOW: 'Low stock',
  OUT: 'Out of stock',
  OUT_OF_STOCK: 'Out of stock',
  NO_MINIMUM: 'No minimum set',
}

export function stockStatusLabel(code: string | null | undefined): string {
  return (code && STOCK_STATUS_LABEL[code]) || (code ?? '—')
}

/** Filters of a simplified-stock report, as kept in the page state. Empty = not filtered. */
export interface ReportFilters {
  q: string
  product: string
  dealer: string
  warehouse: string
  from: string
  to: string
  sort?: string
}

export const EMPTY_REPORT_FILTERS: ReportFilters = { q: '', product: '', dealer: '', warehouse: '', from: '', to: '' }

/** "From" after "to" (the server refuses it too). */
export function dateRangeProblem(from: string, to: string): string | null {
  return from && to && from > to ? '“From” must be on or before “to”.' : null
}

/**
 * Query parameters for GET /reports/{key} and its export. The SAME object is used for the
 * table and for CSV / PDF, so an export always has the filters shown on screen. Filters the
 * report does not support (`supported`, from the catalog) are left out.
 */
export function reportQuery(f: ReportFilters, supported: string[]): Record<string, string | undefined> {
  const has = (k: string) => supported.includes(k)
  const v = (x: string) => (x.trim() === '' ? undefined : x.trim())
  return {
    q: v(f.q),
    product_id: has('product') ? v(f.product) : undefined,
    supplier_id: has('dealer') ? v(f.dealer) : undefined,
    warehouse_id: has('warehouse') ? v(f.warehouse) : undefined,
    date_from: has('date') ? v(f.from) : undefined,
    date_to: has('date') ? v(f.to) : undefined,
    sort: f.sort,
  }
}

/** Next sort for a clicked column: ascending, then descending, then ascending again. */
export function nextSort(current: string | undefined, key: string): string {
  return current === key ? `-${key}` : key
}

/** Axis label of a trend period ("11 Dec", "Wk of 8 Dec", "Dec 2026"). */
export function periodLabel(isoDate: string, granularity: 'day' | 'week' | 'month'): string {
  const [y, m, d] = isoDate.split('-').map(Number)
  const month = new Date(Date.UTC(y, m - 1, d)).toLocaleString('en-GB', { month: 'short', timeZone: 'UTC' })
  if (granularity === 'month') return `${month} ${y}`
  return granularity === 'week' ? `Wk of ${d} ${month}` : `${d} ${month}`
}

/** What the Purchase Orders form receives to start a draft (nothing is saved until the user does). */
export interface POPrefill {
  supplier_id?: string
  lines: { product_id: string; ordered_crates: number; unit_price?: string; reference_price_id?: string }[]
  note?: string
}

/**
 * A purchase-order DRAFT pre-filled from a reorder suggestion or a low-stock alert. Only a real
 * current dealer price is used: without one the price is left empty (never guessed). Weighed
 * products (`prefill_price_allowed` false) never get a price: what their dealer price is "per" is
 * not established. An undecided or rejected increase is never pre-filled either.
 */
export function reorderPrefill(s: {
  product: { id: string; name: string }
  suggested_qty: number
  preferred_dealer?: { id: string } | null
  preferred_price?: string | null
  price_id?: string | null
  prefill_price_allowed?: boolean
  review_status?: string | null
}): POPrefill {
  const priced = !!(s.preferred_dealer && s.preferred_price && s.prefill_price_allowed === true
    && s.review_status !== 'INCREASE_PENDING' && s.review_status !== 'INCREASE_REJECTED')
  return {
    supplier_id: s.preferred_dealer?.id,
    lines: [{
      product_id: s.product.id,
      ordered_crates: s.suggested_qty,
      unit_price: priced ? s.preferred_price! : undefined,
      reference_price_id: priced && s.price_id ? s.price_id : undefined,
    }],
    note: `Reorder: ${s.product.name} is at or below its minimum stock level.`,
  }
}

/**
 * Draft pre-fill for a dealer chosen in the price-warning dialog (the preferred dealer after an
 * accepted increase, or an alternative). `price` is that dealer's latest RECORDED price; it is
 * used only when allowed (counted product) and never when it is a rejected price.
 */
export function dealerPrefill(args: {
  product: { id: string; name: string }
  qty: number
  dealerId: string
  price: { id: string; unit_price: string } | null
  allowed: boolean
  rejected?: boolean
  note?: string
}): POPrefill {
  const priced = !!(args.price && args.allowed && !args.rejected)
  return {
    supplier_id: args.dealerId,
    lines: [{
      product_id: args.product.id,
      ordered_crates: args.qty,
      unit_price: priced ? args.price!.unit_price : undefined,
      reference_price_id: priced ? args.price!.id : undefined,
    }],
    note: args.note ?? `Reorder: ${args.product.name} is at or below its minimum stock level.`,
  }
}

/** Counted in whole units (the Stock In / Stock Out products): a dealer price is per unit. */
export function isCounted(p: { track_crates: boolean; track_weight: boolean }): boolean {
  return p.track_crates && !p.track_weight
}

/** Exact cents of a decimal money string ("12", "12.5", "-3.40"); null when not a valid amount. */
export function toCents(v: string | null | undefined): bigint | null {
  if (v === null || v === undefined) return null
  const m = /^(-)?(\d+)(?:\.(\d{1,2}))?$/.exec(v.trim())
  if (!m) return null
  const c = BigInt(m[2]) * 100n + BigInt(((m[3] ?? '') + '00').slice(0, 2))
  return m[1] ? -c : c
}

/** a - b as a signed money string ("+5.00", "-4.50", "0.00"); null when either is missing. */
export function priceDifference(a: string | null | undefined, b: string | null | undefined): string | null {
  const x = toCents(a)
  const y = toCents(b)
  if (x === null || y === null) return null
  const d = x - y
  const abs = d < 0n ? -d : d
  const text = `${abs / 100n}.${(abs % 100n).toString().padStart(2, '0')}`
  return d > 0n ? `+${text}` : d < 0n ? `-${text}` : text
}

/** True when `price` is strictly above `baseline` (exact, in cents). */
export function isAbove(price: string | null | undefined, baseline: string | null | undefined): boolean {
  const x = toCents(price)
  const y = toCents(baseline)
  return x !== null && y !== null && x > y
}

/**
 * Why a product cannot be used in Stock In / Stock Out, or null when it can: it must be active
 * and counted in whole units (not weighed, the earlier warehouse workflow). The server checks the
 * same; this decides what the picker, the product page and the Stock page offer.
 */
export function stockUnusableReason(p: { is_active: boolean; track_crates: boolean; track_weight: boolean }): string | null {
  if (!p.is_active) return 'This product is inactive. Reactivate it on the Products & Stock page first.'
  if (!p.track_crates || p.track_weight) return 'This product is measured by weight (earlier warehouse workflow) and cannot be used here.'
  return null
}
