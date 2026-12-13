import { describe, expect, it } from 'vitest'

import {
  dateRangeProblem,
  EMPTY_REPORT_FILTERS,
  formatMoney,
  formatPct,
  formatQty,
  issueReasonLabel,
  ISSUE_REASONS,
  lineTotal,
  nextSort,
  parseMoney,
  parseQuantity,
  periodLabel,
  reorderPrefill,
  dealerPrefill,
  isAbove,
  isCounted,
  priceDifference,
  toCents,
  reportQuery,
  stockStatusLabel,
  stockUnusableReason,
} from './stock'

describe('parseQuantity', () => {
  it('accepts whole numbers from 1 to 10,000,000', () => {
    expect(parseQuantity('1')).toBe(1)
    expect(parseQuantity(' 250 ')).toBe(250)
    expect(parseQuantity('10000000')).toBe(10_000_000)
  })
  it('rejects zero, negatives, decimals, text and out-of-range values', () => {
    for (const bad of ['', '0', '-3', '1.5', '1e3', 'abc', '10000001', '123456789']) expect(parseQuantity(bad)).toBeNull()
  })
})

describe('parseMoney', () => {
  it('accepts positive amounts with up to 2 decimals', () => {
    expect(parseMoney('12')).toBe('12')
    expect(parseMoney('12.5')).toBe('12.5')
    expect(parseMoney(' 0.01 ')).toBe('0.01')
  })
  it('rejects zero, negatives, 3 decimals and text', () => {
    for (const bad of ['', '0', '0.00', '-1', '1.234', 'abc', '1,000']) expect(parseMoney(bad)).toBeNull()
  })
})

describe('lineTotal', () => {
  it('multiplies exactly to the cent', () => {
    // 0.1 * 3 is 0.30000000000000004 in floating point; the helper must not drift.
    expect(lineTotal(3, '0.1')).toBe(formatMoney('0.30'))
    expect(lineTotal(7, '19.99')).toBe(formatMoney('139.93'))
    expect(lineTotal(1000, '1234.56')).toBe(formatMoney('1234560.00'))
  })
})

describe('issue reasons', () => {
  it('match the server codes', () => {
    expect(ISSUE_REASONS.map((r) => r.value)).toEqual(['GENERAL', 'INTERNAL_USE', 'DAMAGED', 'EXPIRED', 'OTHER'])
  })
  it('label known codes and pass unknown ones through', () => {
    expect(issueReasonLabel('DAMAGED')).toBe('Damaged stock')
    expect(issueReasonLabel('SOMETHING')).toBe('SOMETHING')
    expect(issueReasonLabel(null)).toBe('—')
  })
})

// ------------------------------------------------------------------ Phase 6 helpers

describe('reportQuery', () => {
  const f = { ...EMPTY_REPORT_FILTERS, q: ' apple ', product: 'p1', dealer: 'd1', warehouse: 'w1', from: '2026-12-01', to: '2026-12-10', sort: '-qty' }
  it('maps every supported filter to its API parameter', () => {
    expect(reportQuery(f, ['product', 'dealer', 'warehouse', 'date'])).toEqual({
      q: 'apple', product_id: 'p1', supplier_id: 'd1', warehouse_id: 'w1', date_from: '2026-12-01', date_to: '2026-12-10', sort: '-qty',
    })
  })
  it('drops filters the report does not support, and empty values', () => {
    const q = reportQuery({ ...f, q: '   ' }, ['product'])
    expect(q).toEqual({ q: undefined, product_id: 'p1', supplier_id: undefined, warehouse_id: undefined, date_from: undefined, date_to: undefined, sort: '-qty' })
  })
  it('is the same object for the table and the export (deterministic)', () => {
    expect(reportQuery(f, ['date'])).toEqual(reportQuery(f, ['date']))
  })
})

describe('dateRangeProblem', () => {
  it('flags only a "from" after "to"', () => {
    expect(dateRangeProblem('2026-12-10', '2026-12-01')).not.toBeNull()
    expect(dateRangeProblem('2026-12-01', '2026-12-01')).toBeNull()
    expect(dateRangeProblem('', '2026-12-01')).toBeNull()
    expect(dateRangeProblem('2026-12-01', '')).toBeNull()
  })
})

describe('nextSort', () => {
  it('toggles ascending / descending on the same column and resets on a new one', () => {
    expect(nextSort(undefined, 'qty')).toBe('qty')
    expect(nextSort('qty', 'qty')).toBe('-qty')
    expect(nextSort('-qty', 'qty')).toBe('qty')
    expect(nextSort('-qty', 'name')).toBe('name')
  })
})

describe('periodLabel', () => {
  it('labels day, week and month periods', () => {
    expect(periodLabel('2026-12-08', 'day')).toBe('8 Dec')
    expect(periodLabel('2026-12-07', 'week')).toBe('Wk of 7 Dec')
    expect(periodLabel('2026-12-01', 'month')).toBe('Dec 2026')
  })
})

describe('formatQty / formatPct / stockStatusLabel', () => {
  it('formats quantities and percentages', () => {
    expect(formatQty(1250)).toBe('1,250')
    expect(formatQty(3, 'box')).toBe('3 box')
    expect(formatQty(null)).toBe('—')
    expect(formatPct('71.4286')).toBe('71.4 %')
    expect(formatPct(null)).toBe('—')
  })
  it('labels stock statuses and passes unknown codes through', () => {
    expect(stockStatusLabel('OUT')).toBe('Out of stock')
    expect(stockStatusLabel('OUT_OF_STOCK')).toBe('Out of stock')
    expect(stockStatusLabel('LOW')).toBe('Low stock')
    expect(stockStatusLabel('NO_MINIMUM')).toBe('No minimum set')
    expect(stockStatusLabel('WEIRD')).toBe('WEIRD')
    expect(stockStatusLabel(null)).toBe('—')
  })
})

describe('reorderPrefill', () => {
  const base = { product: { id: 'p1', name: 'Apples' }, suggested_qty: 40 }
  it('pre-fills dealer, quantity, the real dealer price and its reference for counted products', () => {
    const p = reorderPrefill({ ...base, preferred_dealer: { id: 'd1' }, preferred_price: '12.50', price_id: 'r1', prefill_price_allowed: true, review_status: 'OK' })
    expect(p.supplier_id).toBe('d1')
    expect(p.lines).toEqual([{ product_id: 'p1', ordered_crates: 40, unit_price: '12.50', reference_price_id: 'r1' }])
  })
  it('never pre-fills a price for weighed products (unit not established)', () => {
    const p = reorderPrefill({ ...base, preferred_dealer: { id: 'd1' }, preferred_price: '12.50', price_id: 'r1', prefill_price_allowed: false })
    expect(p.supplier_id).toBe('d1')
    expect(p.lines[0].unit_price).toBeUndefined()
    expect(p.lines[0].reference_price_id).toBeUndefined()
    expect(reorderPrefill({ ...base, preferred_dealer: { id: 'd1' }, preferred_price: '12.50' }).lines[0].unit_price).toBeUndefined()
  })
  it('never pre-fills an undecided or rejected increase', () => {
    for (const review_status of ['INCREASE_PENDING', 'INCREASE_REJECTED']) {
      const p = reorderPrefill({ ...base, preferred_dealer: { id: 'd1' }, preferred_price: '15.00', price_id: 'r2', prefill_price_allowed: true, review_status })
      expect(p.lines[0].unit_price).toBeUndefined()
    }
  })
  it('never invents a price: no dealer or no price leaves it empty', () => {
    expect(reorderPrefill({ ...base, preferred_dealer: null, preferred_price: '12.50' }).lines[0].unit_price).toBeUndefined()
    expect(reorderPrefill({ ...base, preferred_dealer: { id: 'd1' }, preferred_price: null }).lines[0].unit_price).toBeUndefined()
    expect(reorderPrefill(base).supplier_id).toBeUndefined()
  })
})

describe('stockUnusableReason (who may be used in Stock In / Stock Out)', () => {
  const unit = { is_active: true, track_crates: true, track_weight: false }
  it('accepts active products counted in whole units', () => {
    expect(stockUnusableReason(unit)).toBeNull()
  })
  it('refuses inactive and weighed products with a reason', () => {
    expect(stockUnusableReason({ ...unit, is_active: false })).toMatch(/inactive/)
    expect(stockUnusableReason({ ...unit, track_weight: true })).toMatch(/weight/)
    expect(stockUnusableReason({ ...unit, track_crates: false })).toMatch(/weight/)
  })
})

describe('dealerPrefill (price-warning dialog)', () => {
  const product = { id: 'p1', name: 'Apples' }
  const price = { id: 'r9', unit_price: '105.00' }
  it('uses the chosen dealer and its exact recorded price with the reference', () => {
    const p = dealerPrefill({ product, qty: 10, dealerId: 'alt', price, allowed: true })
    expect(p.supplier_id).toBe('alt')
    expect(p.lines).toEqual([{ product_id: 'p1', ordered_crates: 10, unit_price: '105.00', reference_price_id: 'r9' }])
  })
  it('never reuses a rejected price and never prices weighed products', () => {
    expect(dealerPrefill({ product, qty: 10, dealerId: 'd', price, allowed: true, rejected: true }).lines[0].unit_price).toBeUndefined()
    expect(dealerPrefill({ product, qty: 10, dealerId: 'd', price, allowed: false }).lines[0].reference_price_id).toBeUndefined()
    expect(dealerPrefill({ product, qty: 10, dealerId: 'd', price: null, allowed: true }).supplier_id).toBe('d')
  })
})

describe('price arithmetic (exact cents)', () => {
  it('parses money strings exactly', () => {
    expect(toCents('12')).toBe(1200n)
    expect(toCents('12.5')).toBe(1250n)
    expect(toCents('-3.40')).toBe(-340n)
    expect(toCents('abc')).toBeNull()
    expect(toCents(null)).toBeNull()
  })
  it('shows the signed difference from the latest recorded price', () => {
    expect(priceDifference('105.00', '100.00')).toBe('+5.00')
    expect(priceDifference('85.50', '90')).toBe('-4.50')
    expect(priceDifference('0.1', '0.10')).toBe('0.00')
    expect(priceDifference('', '1')).toBeNull()
  })
  it('compares against the last accepted price', () => {
    expect(isAbove('100.01', '100')).toBe(true)
    expect(isAbove('100.00', '100')).toBe(false)
    expect(isAbove(null, '100')).toBe(false)
  })
  it('only counted products take a dealer price per unit', () => {
    expect(isCounted({ track_crates: true, track_weight: false })).toBe(true)
    expect(isCounted({ track_crates: true, track_weight: true })).toBe(false)
    expect(isCounted({ track_crates: false, track_weight: true })).toBe(false)
  })
})
