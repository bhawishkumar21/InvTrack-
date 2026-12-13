/**
 * API types. Hand-maintained mirror of the backend Pydantic schemas
 * (backend/app/schemas/*.py). Keep in sync when a schema changes.
 * Decimal values (e.g. weights) arrive as strings to preserve exact precision.
 */

export type UUID = string
export type ISODateTime = string

export interface Page<T> {
  items: T[]
  total: number
  page: number
  page_size: number
}

export interface Ref {
  id: UUID
  code: string
  name: string
}

interface Audited {
  id: UUID
  is_active: boolean
  version: number
  created_at: ISODateTime
  updated_at: ISODateTime
}

// ------------------------------------------------------------------ identity

export interface RoleBrief {
  id: UUID
  code: string
  name: string
}

export interface WarehouseBrief {
  id: UUID
  code: string
  name: string
  is_active: boolean
}

export interface Me {
  id: UUID
  email: string
  full_name: string
  role: RoleBrief
  permissions: string[]
  all_warehouses: boolean
  warehouses: WarehouseBrief[]
  last_login_at: ISODateTime | null
}

export interface TokenResponse {
  access_token: string
  token_type: 'bearer'
  expires_in: number
  user: Me
}

export interface User {
  id: UUID
  email: string
  full_name: string
  role: RoleBrief
  is_active: boolean
  all_warehouses: boolean
  warehouses: WarehouseBrief[]
  last_login_at: ISODateTime | null
  locked_until: ISODateTime | null
  version: number
  created_at: ISODateTime
  updated_at: ISODateTime
}

export interface Permission {
  code: string
  category: string
  description: string
}

export interface Role {
  id: UUID
  code: string
  name: string
  description: string | null
  is_system: boolean
  is_locked: boolean
  permissions: string[]
  user_count: number
  created_at: ISODateTime
  updated_at: ISODateTime
}

export interface AuditLog {
  id: number
  occurred_at: ISODateTime
  actor: { id: UUID; email: string; full_name: string } | null
  action: string
  entity_type: string
  entity_id: string | null
  before: Record<string, unknown> | null
  after: Record<string, unknown> | null
  request_id: string | null
  ip: string | null
}

// ------------------------------------------------------------------ master data

export interface Category extends Audited {
  code: string
  name: string
  description: string | null
}

export interface CrateType extends Audited {
  code: string
  name: string
  description: string | null
  tare_weight_kg: string
}

export interface Product extends Audited {
  sku: string
  name: string
  description: string | null
  category: Ref | null
  track_crates: boolean
  track_weight: boolean
  default_crate_type: Ref | null
  /** Simplified stock system (Phase 3). The first (primary) of `barcodes`. */
  barcode: string | null
  /** Every barcode the product is known by, oldest first (pre-Phase 5). */
  barcodes: ProductBarcode[]
  unit: string
  min_stock_level: number
  reorder_qty: number
  /** Product photo: null when there is none. The file is served by /products/{id}/image. */
  image_key: string | null
  image_width: number | null
  image_height: number | null
  image_size_bytes: number | null
  image_updated_at: string | null
  /** Phase 7: the configured preferred dealer (may be inactive), or null. */
  preferred_supplier?: { id: UUID; code: string; name: string; is_active: boolean } | null
}

export interface ProductBarcode {
  id: string
  barcode: string
  created_at: string
}

/** GET /product-barcodes/check: can this barcode be registered for a product? */
export interface BarcodeCheck {
  barcode: string
  status: 'available' | 'this_product' | 'other_product'
  product: { id: string; sku: string; name: string; is_active: boolean } | null
  /** The form it was saved in (e.g. the 12-digit UPC-A form of a scanned 13-digit EAN). */
  registered_as: string | null
}

export interface Grade extends Audited {
  code: string
  name: string
  description: string | null
  is_rejection: boolean
  sort_order: number
}

export type DurationUnit = 'HOURS' | 'DAYS' | 'WEEKS'

export interface ShelfLifeRule extends Audited {
  product: { id: UUID; sku: string; name: string } | null
  category: Ref | null
  grade: Ref | null
  duration_value: number
  duration_unit: DurationUnit
  storage_conditions: string | null
  notes: string | null
  is_estimate: true
}

export interface Partner extends Audited {
  code: string
  name: string
  contact_person: string | null
  phone: string | null
  email: string | null
  address: string | null
}

export interface Warehouse extends Audited {
  code: string
  name: string
  address: string | null
  description: string | null
}

export type LocationType = 'ZONE' | 'RACK' | 'BIN' | 'QUARANTINE'

export interface Location extends Audited {
  warehouse_id: UUID
  parent_id: UUID | null
  location_type: LocationType
  code: string
  full_code: string
  name: string | null
  description: string | null
  child_count: number
}

// ------------------------------------------------------------------ procurement (Phase 2)

export type POStatus = 'DRAFT' | 'PENDING_APPROVAL' | 'APPROVED' | 'PARTIALLY_RECEIVED' | 'FULLY_RECEIVED' | 'CANCELLED'
export type GRNStatus = 'DRAFT' | 'SUBMITTED' | 'VERIFIED' | 'CANCELLED'
export type WeightMethod = 'GROSS_TARE' | 'NET'
export type PriceUnit = 'KG' | 'CRATE'

export interface UserRef {
  id: UUID
  full_name: string
  email: string
}

export interface ProductRef {
  id: UUID
  sku: string
  name: string
  track_crates: boolean
  track_weight: boolean
  /** Display unit; a "per crate" price on a counted product means per this unit. */
  unit?: string
}

/** A recorded dealer price (supplier_prices row) as shown on purchase-order lines. */
export interface LinePriceRef {
  id: UUID
  unit_price: string
  recorded_at: ISODateTime
}

export interface QtyTotals {
  ordered_crates: number
  ordered_kg: string
  received_crates: number
  received_kg: string
}

export interface POLine {
  id: UUID
  line_no: number
  product: ProductRef
  grade: Ref | null
  ordered_crates: number | null
  ordered_kg: string | null
  unit_price: string | null
  price_unit: PriceUnit | null
  line_value: string | null
  received_crates: number
  received_kg: string
  remaining_crates: number | null
  remaining_kg: string | null
  over_received_crates: number | null
  over_received_kg: string | null
  notes: string | null
  /** Phase 7: the recorded dealer price this line was based on. */
  reference_price_id?: UUID | null
  /** Phase 7, null without dealer-price access. */
  reference_price?: LinePriceRef | null
  latest_dealer_price?: LinePriceRef | null
  /** unit_price minus the dealer's latest recorded price. */
  difference_from_latest?: string | null
}

export interface GRNBrief {
  id: UUID
  grn_number: string
  status: GRNStatus
  received_at: ISODateTime
  delivery_reference: string | null
  received_crates: number
  received_kg: string
  reversed: boolean
}

export interface PurchaseOrder {
  id: UUID
  po_number: string
  status: POStatus
  supplier: Ref
  warehouse: Ref
  order_date: string
  expected_date: string | null
  notes: string | null
  created_by: UserRef | null
  submitted_at: ISODateTime | null
  submitted_by: UserRef | null
  approved_at: ISODateTime | null
  approved_by: UserRef | null
  rejected_at: ISODateTime | null
  rejected_by: UserRef | null
  rejection_reason: string | null
  cancelled_at: ISODateTime | null
  cancelled_by: UserRef | null
  cancel_reason: string | null
  created_at: ISODateTime
  updated_at: ISODateTime
  version: number
  totals: QtyTotals
  total_value: string | null
  lines: POLine[]
  receipts: GRNBrief[]
  actions: string[]
}

export interface POListItem {
  id: UUID
  po_number: string
  status: POStatus
  supplier: Ref
  warehouse: Ref
  order_date: string
  expected_date: string | null
  line_count: number
  totals: QtyTotals
  created_by: UserRef | null
  created_at: ISODateTime
  version: number
}

export interface GRNLine {
  id: UUID
  line_no: number
  po_item_id: UUID
  product: ProductRef
  grade: Ref | null
  crate_type: { id: UUID; code: string; name: string; tare_weight_kg: string } | null
  received_crates: number | null
  weight_method: WeightMethod | null
  gross_kg: string | null
  tare_kg: string | null
  net_kg: string | null
  damaged_crates: number | null
  damaged_kg: string | null
  notes: string | null
  ordered_crates: number | null
  ordered_kg: string | null
  previously_received_crates: number
  previously_received_kg: string
  remaining_before_crates: number | null
  remaining_before_kg: string | null
  variance_crates: number | null
  variance_kg: string | null
  over_crates: number | null
  over_kg: string | null
  values_frozen: boolean
}

export interface POBrief {
  id: UUID
  po_number: string
  status: POStatus
  order_date: string
}

export interface GRNTotals {
  received_crates: number
  net_kg: string
  damaged_crates: number
  damaged_kg: string
}

export interface GoodsReceipt {
  id: UUID
  grn_number: string
  status: GRNStatus
  purchase_order: POBrief
  supplier: Ref
  warehouse: Ref
  received_at: ISODateTime
  received_by: UserRef | null
  delivery_reference: string | null
  vehicle_no: string | null
  driver_name: string | null
  notes: string | null
  created_by: UserRef | null
  created_at: ISODateTime
  updated_at: ISODateTime
  submitted_at: ISODateTime | null
  submitted_by: UserRef | null
  returned_at: ISODateTime | null
  return_reason: string | null
  verified_at: ISODateTime | null
  verified_by: UserRef | null
  over_receipt_reason: string | null
  over_receipt_approved_by: UserRef | null
  over_receipt_approved_at: ISODateTime | null
  cancelled_at: ISODateTime | null
  cancelled_by: UserRef | null
  cancel_reason: string | null
  reversed_at: ISODateTime | null
  corrects_grn_id: UUID | null
  version: number
  lines: GRNLine[]
  totals: GRNTotals
  has_over_receipt: boolean
  actions: string[]
}

export interface GRNListItem {
  id: UUID
  grn_number: string
  status: GRNStatus
  purchase_order: POBrief
  supplier: Ref
  warehouse: Ref
  received_at: ISODateTime
  delivery_reference: string | null
  received_by: UserRef | null
  totals: GRNTotals
  has_over_receipt: boolean
  reversed: boolean
  version: number
}

// ------------------------------------------------------------------ quality & inventory (Phase 3)

export interface GradeRef {
  id: UUID
  code: string
  name: string
}

export interface LineQty {
  received_crates: number | null
  received_kg: string | null
  classified_crates: number | null
  classified_kg: string | null
  accepted_crates: number | null
  accepted_kg: string | null
  rejected_crates: number | null
  rejected_kg: string | null
  remaining_crates: number | null
  remaining_kg: string | null
}

export interface GRNLineRef {
  grn_id: UUID
  grn_number: string
  grn_item_id: UUID
  line_no: number
  po_id: UUID
  po_number: string
  received_at: ISODateTime
}

export interface PendingLine {
  grn: GRNLineRef
  product: ProductRef
  grade_ordered: GradeRef | null
  supplier: Ref
  warehouse: Ref
  qty: LineQty
  inspections: number
  draft_inspection_id: UUID | null
}

export type InspectionStatus = 'DRAFT' | 'COMPLETED' | 'CANCELLED'

export interface InspectionTotals {
  accepted_crates: number
  accepted_kg: string
  rejected_crates: number
  rejected_kg: string
}

export interface InspectionResultOut {
  id: UUID
  line_no: number
  grade: GradeRef
  is_rejection: boolean
  crates: number | null
  kg: string | null
  rejection_reason: string | null
  batch_id: UUID | null
  batch_code: string | null
}

export interface Inspection {
  id: UUID
  inspection_number: string
  status: InspectionStatus
  grn: GRNLineRef
  product: ProductRef
  supplier: Ref
  warehouse: Ref
  inspected_at: ISODateTime
  inspector: UserRef | null
  observations: string | null
  notes: string | null
  harvest_date: string | null
  supplier_best_before: string | null
  is_final: boolean
  unaccounted_crates: number | null
  unaccounted_kg: string | null
  variance_reason: string | null
  results: InspectionResultOut[]
  totals: InspectionTotals
  line: LineQty
  completed_at: ISODateTime | null
  completed_by: UserRef | null
  cancelled_at: ISODateTime | null
  cancel_reason: string | null
  created_at: ISODateTime
  version: number
  actions: string[]
}

export interface InspectionListItem {
  id: UUID
  inspection_number: string
  status: InspectionStatus
  grn: GRNLineRef
  product: ProductRef
  supplier: Ref
  warehouse: Ref
  inspected_at: ISODateTime
  inspector: UserRef | null
  is_final: boolean
  totals: InspectionTotals
}

export interface QualitySummary {
  pending_lines: number
  draft_inspections: number
  completed_today: number
  accepted_kg_today: string
  rejected_kg_today: string
}

export type BatchStatus = 'PENDING_PUTAWAY' | 'PARTIALLY_PUT_AWAY' | 'PUT_AWAY'

export interface LocationRef {
  id: UUID
  full_code: string
  name: string | null
  location_type: string
}

export interface BatchDates {
  received_date: string
  harvest_date: string | null
  supplier_best_before: string | null
  estimated_expiry_date: string | null
  shelf_life_value: number | null
  shelf_life_unit: string | null
}

export interface BatchQty {
  initial_crates: number | null
  initial_kg: string | null
  unassigned_crates: number
  unassigned_kg: string
  located_crates: number
  located_kg: string
  /** Dispatched on an inter-warehouse transfer, not yet received (in no location). */
  in_transit_crates: number
  in_transit_kg: string
}

export interface BatchListItem {
  id: UUID
  batch_code: string
  status: BatchStatus
  is_quarantine: boolean
  product: ProductRef
  grade: GradeRef
  supplier: Ref
  warehouse: Ref
  grn_number: string
  dates: BatchDates
  qty: BatchQty
  created_at: ISODateTime
}

export interface BalanceRow {
  id: UUID
  batch_id: UUID
  batch_code: string
  product: ProductRef
  grade: GradeRef
  warehouse: Ref
  location: LocationRef
  is_quarantine: boolean
  saleable: boolean
  /** Physical on hand. */
  crates: number
  kg: string
  /** Set aside for sales orders; available = on hand − reserved. */
  reserved_crates: number
  reserved_kg: string
  available_crates: number
  available_kg: string
  estimated_expiry_date: string | null
  supplier_best_before: string | null
  updated_at: ISODateTime
}

export type MovementType =
  | 'PUTAWAY'
  | 'QUARANTINE_PLACEMENT'
  | 'TRANSFER_OUT'
  | 'TRANSFER_IN'
  | 'ADJUSTMENT_INCREASE'
  | 'ADJUSTMENT_DECREASE'
  | 'RECONCILIATION_INCREASE'
  | 'RECONCILIATION_DECREASE'
  | 'WASTAGE'
  | 'DISPATCH'

export interface MovementRow {
  id: UUID
  movement_type: MovementType
  batch_id: UUID
  batch_code: string
  product: ProductRef
  warehouse: Ref
  location: LocationRef
  crates_delta: number
  kg_delta: string
  balance_after_crates: number
  balance_after_kg: string
  reference_type: string
  reference_id: UUID
  reference_number: string | null
  from_location: LocationRef | null
  to_location: LocationRef | null
  related_movement_id: UUID | null
  actor: UserRef | null
  occurred_at: ISODateTime
  notes: string | null
}

export interface PutawayOut {
  id: UUID
  putaway_number: string
  batch_id: UUID
  performed_by: UserRef | null
  performed_at: ISODateTime
  notes: string | null
  lines: { line_no: number; location: LocationRef; crates: number; kg: string }[]
}

export interface BatchDetail extends BatchListItem {
  inspection: {
    id: UUID
    inspection_number: string
    inspected_at: ISODateTime
    inspector: UserRef | null
    observations: string | null
    is_final: boolean
    result_crates: number | null
    result_kg: string | null
    accepted_crates: number
    accepted_kg: string
    rejected_crates: number
    rejected_kg: string
    rejection_reason: string | null
  }
  grn: {
    id: UUID
    grn_number: string
    status: string
    received_at: ISODateTime
    delivery_reference: string | null
    line_no: number
    received_crates: number | null
    received_net_kg: string | null
    weight_method: string | null
  }
  purchase_order: { id: UUID; po_number: string; order_date: string; line_no: number; ordered_crates: number | null; ordered_kg: string | null }
  balances: BalanceRow[]
  movements: MovementRow[]
  putaways: PutawayOut[]
  created_by: UserRef | null
  actions: string[]
}

export interface BatchLookup {
  id: UUID
  batch_code: string
  product: ProductRef
  grade: GradeRef
  warehouse: Ref
  status: BatchStatus
  is_quarantine: boolean
}

export interface StockSummaryRow {
  warehouse: Ref
  product: ProductRef
  saleable_crates: number
  saleable_kg: string
  quarantine_crates: number
  quarantine_kg: string
  pending_putaway_crates: number
  pending_putaway_kg: string
  pending_quarantine_crates: number
  pending_quarantine_kg: string
  pending_inspection_crates: number
  pending_inspection_kg: string
  /** Part of saleable set aside for orders; expired = past actual best-before (never saleable). */
  reserved_crates: number
  reserved_kg: string
  expired_crates: number
  expired_kg: string
  /** Dispatched to this warehouse, not yet received. */
  in_transit_crates: number
  in_transit_kg: string
  by_grade: { grade: GradeRef; saleable_crates: number; saleable_kg: string }[]
}

// ------------------------------------------------------------------ stock control (Phase 4)

export interface BatchBrief {
  id: UUID
  batch_code: string
  product: ProductRef
  grade: GradeRef
  is_quarantine: boolean
  estimated_expiry_date: string | null
  tracks_crates: boolean
  tracks_kg: boolean
}

export interface BalanceSnapshot {
  crates: number | null
  kg: string | null
}

export type TransferStatus = 'DRAFT' | 'PENDING_APPROVAL' | 'APPROVED' | 'IN_TRANSIT' | 'COMPLETED' | 'REJECTED' | 'CANCELLED'
export type DocStatus = 'DRAFT' | 'PENDING_APPROVAL' | 'APPROVED' | 'REJECTED' | 'APPLIED' | 'CANCELLED'
export type CountStatus = 'OPEN' | 'SUBMITTED' | 'APPROVED' | 'CANCELLED'
export type AdjustmentType = 'QUANTITY_CORRECTION' | 'PHYSICAL_COUNT' | 'DATA_ENTRY' | 'OTHER'
export type WastageReason = 'SPOILAGE' | 'PHYSICAL_DAMAGE' | 'HANDLING_LOSS' | 'QUALITY_DETERIORATION' | 'OTHER'

interface DocTrail {
  created_at: ISODateTime
  submitted_at: ISODateTime | null
  approved_by: UserRef | null
  approved_at: ISODateTime | null
  rejected_by: UserRef | null
  rejected_at: ISODateTime | null
  rejection_reason: string | null
  cancelled_by: UserRef | null
  cancelled_at: ISODateTime | null
  cancel_reason: string | null
  version: number
  movements: MovementRow[]
  actions: string[]
}

export interface Transfer extends DocTrail {
  id: UUID
  transfer_number: string
  status: TransferStatus
  kind: 'SAME_WAREHOUSE' | 'INTER_WAREHOUSE'
  batch: BatchBrief
  source_warehouse: Ref
  source_location: LocationRef
  dest_warehouse: Ref
  dest_location: LocationRef
  crates: number
  kg: string
  reason: string
  notes: string | null
  requested_by: UserRef | null
  dispatched_by: UserRef | null
  dispatched_at: ISODateTime | null
  completed_by: UserRef | null
  completed_at: ISODateTime | null
  out_movement_id: UUID | null
  in_movement_id: UUID | null
}

export interface Adjustment extends DocTrail {
  id: UUID
  adjustment_number: string
  status: DocStatus
  adjustment_type: AdjustmentType
  batch: BatchBrief
  warehouse: Ref
  location: LocationRef
  crates_delta: number
  kg_delta: string
  reason: string
  notes: string | null
  expected: BalanceSnapshot | null
  stock_count_id: UUID | null
  stock_count_number: string | null
  current_crates: number
  current_kg: string
  balance_before: BalanceSnapshot | null
  balance_after: BalanceSnapshot | null
  requested_by: UserRef | null
  applied_by: UserRef | null
  applied_at: ISODateTime | null
  movement_id: UUID | null
}

export interface Wastage extends DocTrail {
  id: UUID
  wastage_number: string
  status: DocStatus
  batch: BatchBrief
  warehouse: Ref
  location: LocationRef
  crates: number
  kg: string
  reason: WastageReason
  description: string
  occurred_at: ISODateTime
  current_crates: number
  current_kg: string
  balance_before: BalanceSnapshot | null
  balance_after: BalanceSnapshot | null
  reported_by: UserRef | null
  applied_by: UserRef | null
  applied_at: ISODateTime | null
  movement_id: UUID | null
}

export interface CountLine {
  id: UUID
  line_no: number
  batch: BatchBrief
  location: LocationRef
  system_crates: number
  system_kg: string
  physical_crates: number | null
  physical_kg: string | null
  variance_crates: number | null
  variance_kg: string | null
  counted: boolean
  counted_by: UserRef | null
  counted_at: ISODateTime | null
  notes: string | null
  adjustment_id: UUID | null
  adjustment_number: string | null
  adjustment_status: DocStatus | null
}

export interface StockCount {
  id: UUID
  count_number: string
  status: CountStatus
  warehouse: Ref
  scope: LocationRef | null
  notes: string | null
  created_by: UserRef | null
  created_at: ISODateTime
  submitted_by: UserRef | null
  submitted_at: ISODateTime | null
  reviewed_by: UserRef | null
  reviewed_at: ISODateTime | null
  review_notes: string | null
  returned_at: ISODateTime | null
  return_reason: string | null
  cancelled_by: UserRef | null
  cancelled_at: ISODateTime | null
  cancel_reason: string | null
  totals: { lines: number; counted: number; with_variance: number; system_crates: number; system_kg: string; physical_crates: number; physical_kg: string }
  version: number
  lines: CountLine[]
  actions: string[]
}

export interface Bucket {
  crates: number
  kg: string
}

export interface GroupRow {
  key: UUID
  label: string
  sub_label: string | null
  saleable_crates: number
  saleable_kg: string
  quarantine_crates: number
  quarantine_kg: string
  batches: number
}

export interface InventoryDashboard {
  totals: {
    saleable: Bucket
    quarantine: Bucket
    in_transit: Bucket
    pending_putaway: Bucket
    pending_quarantine: Bucket
    pending_inspection: Bucket
    batches_in_stock: number
    locations_in_use: number
  }
  by_product: GroupRow[]
  by_grade: GroupRow[]
  by_warehouse: GroupRow[]
  by_zone: GroupRow[]
  pending: {
    transfers_pending_approval: number
    transfers_approved: number
    transfers_in_transit: number
    adjustments_pending_approval: number
    adjustments_approved: number
    wastage_pending_approval: number
    wastage_approved: number
    counts_open: number
    counts_submitted: number
  }
  wastage_applied_30d: Bucket
  recent_movements: MovementRow[]
}

export interface LocationStock {
  location: LocationRef
  warehouse: Ref
  parent_code: string | null
  is_active: boolean
  crates: number
  kg: string
  batches: number
  saleable: boolean
}

// ------------------------------------------------------------------ sales & outbound (Phase 5)

export type OrderStatus = 'DRAFT' | 'SUBMITTED' | 'CONFIRMED' | 'PARTIALLY_RESERVED' | 'RESERVED' | 'PICKING' | 'PARTIALLY_DISPATCHED' | 'DISPATCHED' | 'CANCELLED'
export type ReservationStatus = 'ACTIVE' | 'PARTIALLY_CONSUMED' | 'CONSUMED' | 'RELEASED' | 'CANCELLED'
export type AllocationBasis = 'BEST_BEFORE' | 'ESTIMATED_EXPIRY' | 'RECEIVED_DATE'
export type TaskStatus = 'PENDING' | 'ASSIGNED' | 'IN_PROGRESS' | 'PARTIALLY_PICKED' | 'PICKED' | 'EXCEPTION' | 'CANCELLED'
export type PickLineStatus = 'PENDING' | 'PARTIALLY_PICKED' | 'PICKED' | 'EXCEPTION' | 'SHORT' | 'CANCELLED'
export type ExceptionType = 'SHORTAGE' | 'DAMAGED' | 'LOCATION_DISCREPANCY' | 'WRONG_BATCH'
export type Resolution = 'RELEASE_SHORTFALL' | 'REPICK' | 'ACCEPT_AS_IS'
export type DispatchStatus = 'DRAFT' | 'READY' | 'DISPATCHED' | 'CANCELLED'

export interface UnitQty {
  crates: number | null
  kg: string | null
}

export interface CustomerRef {
  id: UUID
  code: string
  name: string
}

export interface OrderLine {
  id: UUID
  line_no: number
  product: ProductRef
  grade: GradeRef | null
  unit_price: string | null
  price_unit: string
  notes: string | null
  ordered: UnitQty
  reserved: UnitQty
  picked: UnitQty
  dispatched: UnitQty
  shortage: UnitQty
}

export interface OrderListItem {
  id: UUID
  order_number: string
  status: OrderStatus
  customer: CustomerRef
  warehouse: Ref
  order_date: string
  requested_delivery_date: string | null
  line_count: number
  ordered_crates: number
  ordered_kg: string
  created_by: UserRef | null
  created_at: ISODateTime
}

export interface Reservation {
  id: UUID
  order_id: UUID
  order_number: string
  order_line_id: UUID
  line_no: number
  batch: BatchBrief
  warehouse: Ref
  location: LocationRef
  reserved_crates: number
  reserved_kg: string
  consumed_crates: number
  consumed_kg: string
  released_crates: number
  released_kg: string
  remaining_crates: number
  remaining_kg: string
  status: ReservationStatus
  allocation_basis: AllocationBasis
  allocation_date: string
  allocation_rank: number
  estimate_passed: boolean
  created_by: UserRef | null
  created_at: ISODateTime
  released_at: ISODateTime | null
  released_by: UserRef | null
  release_reason: string | null
  actions: string[]
}

export interface SalesOrder extends OrderListItem {
  delivery_address: string | null
  notes: string | null
  updated_at: ISODateTime
  submitted_by: UserRef | null
  submitted_at: ISODateTime | null
  confirmed_by: UserRef | null
  confirmed_at: ISODateTime | null
  cancelled_by: UserRef | null
  cancelled_at: ISODateTime | null
  cancel_reason: string | null
  short_closed_by: UserRef | null
  short_closed_at: ISODateTime | null
  short_close_reason: string | null
  version: number
  lines: OrderLine[]
  reservations: Reservation[]
  picking_tasks: { id: UUID; picking_number: string; status: TaskStatus; assigned_to: UserRef | null }[]
  dispatches: { id: UUID; dispatch_number: string; status: DispatchStatus; dispatched_at: ISODateTime | null }[]
  actions: string[]
}

export interface AvailabilityRow {
  balance_id: UUID
  batch: BatchBrief
  warehouse: Ref
  location: LocationRef
  on_hand_crates: number
  on_hand_kg: string
  reserved_crates: number
  reserved_kg: string
  available_crates: number
  available_kg: string
  allocation_basis: AllocationBasis
  allocation_date: string
  rank: number | null
  eligible: boolean
  excluded_reason: string | null
  estimate_passed: boolean
  received_date: string
  supplier_best_before: string | null
  estimated_expiry_date: string | null
}

export interface AvailabilityTotals {
  physical_crates: number
  physical_kg: string
  reserved_crates: number
  reserved_kg: string
  available_crates: number
  available_kg: string
  expired_crates: number
  expired_kg: string
  quarantine_crates: number
  quarantine_kg: string
  in_transit_crates: number
  in_transit_kg: string
  pending_putaway_crates: number
  pending_putaway_kg: string
}

export interface Availability {
  product: ProductRef
  grade: GradeRef | null
  warehouse: Ref
  business_date: string
  totals: AvailabilityTotals
  rows: AvailabilityRow[]
}

export interface PlannedPiece {
  batch: BatchBrief
  location: LocationRef
  crates: number
  kg: string
  allocation_basis: AllocationBasis
  allocation_date: string
  rank: number
  estimate_passed: boolean
  reservation_id: UUID | null
}

export interface LineAllocation {
  order_line_id: UUID
  line_no: number
  product: ProductRef
  grade: GradeRef | null
  wanted: UnitQty
  allocated: UnitQty
  shortage: UnitQty
  pieces: PlannedPiece[]
  message: string | null
}

export interface AllocationResult {
  order_id: UUID
  order_number: string
  mode: 'preview' | 'allocate'
  lines: LineAllocation[]
  fully_allocated: boolean
  order_status: OrderStatus
}

export interface PickLine {
  id: UUID
  sequence: number
  order_line_id: UUID
  line_no: number
  reservation_id: UUID
  batch: BatchBrief
  location: LocationRef
  to_pick_crates: number | null
  to_pick_kg: string | null
  picked_crates: number
  picked_kg: string
  dispatched_crates: number
  dispatched_kg: string
  status: PickLineStatus
  scanned: boolean
  scanned_at: ISODateTime | null
  scanned_by: UserRef | null
  picked_at: ISODateTime | null
  picked_by: UserRef | null
  open_exceptions: number
}

export interface PickException {
  id: UUID
  task_id: UUID
  picking_number: string
  order_number: string
  task_line_id: UUID
  batch_code: string
  location: LocationRef
  exception_type: ExceptionType
  crates: number | null
  kg: string | null
  scanned_code: string | null
  notes: string
  status: 'OPEN' | 'RESOLVED'
  reported_by: UserRef | null
  reported_at: ISODateTime
  resolution: Resolution | null
  resolution_notes: string | null
  resolved_by: UserRef | null
  resolved_at: ISODateTime | null
  actions: string[]
}

export interface PickingTask {
  id: UUID
  picking_number: string
  status: TaskStatus
  order_id: UUID
  order_number: string
  customer: CustomerRef
  warehouse: Ref
  assigned_to: UserRef | null
  assigned_by: UserRef | null
  assigned_at: ISODateTime | null
  started_at: ISODateTime | null
  completed_by: UserRef | null
  completed_at: ISODateTime | null
  cancelled_at: ISODateTime | null
  cancel_reason: string | null
  created_at: ISODateTime
  line_count: number
  lines_done: number
  open_exceptions: number
  version: number
  lines: PickLine[]
  exceptions: PickException[]
  actions: string[]
}

export interface ScanResult {
  matched: boolean
  scanned_code: string
  expected_code: string
  message: string
  line: PickLine
}

export interface Dispatchable {
  picking_line_id: UUID
  picking_number: string
  order_line_id: UUID
  order_line_no: number
  batch: BatchBrief
  location: LocationRef
  picked_crates: number
  picked_kg: string
  dispatched_crates: number
  dispatched_kg: string
  in_open_dispatch_crates: number
  in_open_dispatch_kg: string
  remaining_crates: number
  remaining_kg: string
}

export interface DispatchLineOut {
  id: UUID
  line_no: number
  order_line_id: UUID
  order_line_no: number
  picking_line_id: UUID
  reservation_id: UUID
  batch: BatchBrief
  location: LocationRef
  picked_crates: number
  picked_kg: string
  crates: number
  kg: string
  movement_id: UUID | null
}

export interface DispatchDoc {
  id: UUID
  dispatch_number: string
  status: DispatchStatus
  order_id: UUID
  order_number: string
  customer: CustomerRef
  warehouse: Ref
  vehicle_no: string | null
  driver_name: string | null
  driver_phone: string | null
  reference: string | null
  notes: string | null
  created_by: UserRef | null
  created_at: ISODateTime
  ready_by: UserRef | null
  ready_at: ISODateTime | null
  dispatched_by: UserRef | null
  dispatched_at: ISODateTime | null
  cancelled_by: UserRef | null
  cancelled_at: ISODateTime | null
  cancel_reason: string | null
  total_crates: number
  total_kg: string
  version: number
  lines: DispatchLineOut[]
  movements: MovementRow[]
  actions: string[]
}

export interface TraceRow {
  dispatch_line_id: UUID
  dispatch_id: UUID
  dispatch_number: string
  dispatched_at: ISODateTime
  customer: CustomerRef
  order_id: UUID
  order_number: string
  batch: BatchBrief
  warehouse: Ref
  location: LocationRef
  crates: number
  kg: string
  supplier: Ref
  po_number: string
  grn_id: UUID
  grn_number: string
  inspection_number: string
  received_date: string
}

export interface BatchTrace {
  batch: BatchBrief
  source: {
    supplier: Ref
    po_id: UUID
    po_number: string
    grn_id: UUID
    grn_number: string
    received_at: ISODateTime
    inspection_id: UUID
    inspection_number: string
    inspected_at: ISODateTime
    received_warehouse: Ref
    initial_crates: number | null
    initial_kg: string | null
  }
  on_hand: BalanceRow[]
  movements: MovementRow[]
  dispatches: TraceRow[]
  dispatched_crates: number
  dispatched_kg: string
}

// ------------------------------------------------------------------ insight (Phase 6)

export interface Qty6 {
  crates: number
  kg: string
}

export interface DashboardSummary {
  generated_at: ISODateTime
  business_date: string
  stock: Record<'saleable' | 'reserved' | 'available' | 'expired' | 'quarantine' | 'pending_putaway' | 'pending_quarantine' | 'pending_inspection' | 'in_transit', Qty6>
  batches: { active: number; expiring_soon: number; expiring_window_days: number; expired: number; estimate_passed: number }
  documents: {
    active_purchase_orders: number
    pending_grns: number
    active_sales_orders: number
    pending_reservations: number
    reserved_qty: Qty6
    pending_dispatches: number
    picked_not_dispatched: Qty6
  }
  flows: { period: { date_from: string; date_to: string }; put_away: Qty6; dispatched: Qty6; wastage: Qty6 }
  alerts_open: Record<string, number>
  alerts_last_evaluated_at: ISODateTime | null
}

export interface DistRow {
  key: string
  label: string
  sub_label: string | null
  saleable: Qty6
  reserved: Qty6
  expired: Qty6
  quarantine: Qty6
  batches: number
}

export interface Distribution {
  generated_at: ISODateTime
  by_product: DistRow[]
  by_grade: DistRow[]
  by_warehouse: DistRow[]
  by_location: DistRow[]
}

export type MovementSeries = 'received' | 'put_away' | 'transferred' | 'adjusted_in' | 'adjusted_out' | 'wastage' | 'dispatched'

export type MovementPoint = { period_start: string } & Record<MovementSeries, Qty6>

export interface MovementAnalytics {
  generated_at: ISODateTime
  period: { date_from: string; date_to: string }
  granularity: 'day' | 'week' | 'month'
  points: MovementPoint[]
  totals: MovementPoint
}

export interface Aging {
  generated_at: ISODateTime
  business_date: string
  basis: string
  buckets: { bucket: string; saleable: Qty6; expired: Qty6; quarantine: Qty6; batches: number }[]
}

export type ExpiryClass = 'EXPIRED' | 'ESTIMATE_PASSED' | 'WITHIN_1' | 'WITHIN_3' | 'WITHIN_7' | 'WITHIN_15' | 'SAFE' | 'NO_DATE'

export interface ExpiryRow {
  batch_id: UUID
  batch_code: string
  product: ProductRef
  grade: GradeRef
  warehouse: Ref
  expiry_class: ExpiryClass
  basis: 'BEST_BEFORE' | 'ESTIMATED_EXPIRY' | 'NONE'
  expiry_date: string | null
  days_left: number | null
  received_date: string
  on_hand: Qty6
  reserved: Qty6
}

export interface ExpiryMonitor {
  generated_at: ISODateTime
  business_date: string
  classes: { expiry_class: ExpiryClass; batches: number; on_hand: Qty6 }[]
  rows: ExpiryRow[]
  total: number
  page: number
  page_size: number
}

export interface ValuationRow {
  key: string
  label: string
  value: string
  on_hand: Qty6
  priced: Qty6
}

export interface Valuation {
  generated_at: ISODateTime
  basis: string
  currency_note: string
  value: string
  on_hand: Qty6
  priced: Qty6
  coverage_kg_pct: string | null
  coverage_crates_pct: string | null
  unpriced_batches: number
  complete: boolean
  warning: string | null
  by_product: ValuationRow[]
  by_warehouse: ValuationRow[]
}

export type AlertType =
  | 'EXPIRING' | 'EXPIRED' | 'LOW_STOCK' | 'OVERSTOCK' | 'HIGH_WASTAGE' | 'PENDING_QC' | 'PENDING_PUTAWAY'
  | 'DELAYED_PO' | 'PENDING_GRN_VERIFICATION' | 'SO_DELAYED' | 'PICKING_EXCEPTION' | 'PENDING_DISPATCH'
export type Severity = 'CRITICAL' | 'HIGH' | 'MEDIUM' | 'LOW'
export type AlertStatus = 'ACTIVE' | 'ACKNOWLEDGED' | 'RESOLVED' | 'DISMISSED'

export interface AlertItem {
  id: UUID
  alert_type: AlertType
  severity: Severity
  title: string
  description: string
  entity_type: string
  entity_id: UUID
  entity_label: string | null
  entity_path: string | null
  warehouse: Ref | null
  product: Ref | null
  status: AlertStatus
  details: Record<string, unknown>
  first_seen_at: ISODateTime
  last_seen_at: ISODateTime
  occurrences: number
  condition_cleared_at: ISODateTime | null
  acknowledged_by: UserRef | null
  acknowledged_at: ISODateTime | null
  resolved_by: UserRef | null
  resolved_at: ISODateTime | null
  resolution: 'MANUAL' | 'AUTO' | null
  resolution_note: string | null
  dismissed_by: UserRef | null
  dismissed_at: ISODateTime | null
  dismiss_reason: string | null
  history: { id: UUID; event: string; actor: UserRef | null; at: ISODateTime; note: string | null }[]
  actions: string[]
}

export interface EvaluationOut {
  ran: boolean
  started_at: ISODateTime | null
  finished_at: ISODateTime | null
  raised: number
  updated: number
  resolved: number
  last_evaluated_at: ISODateTime | null
}

export type RuleField = 'threshold_kg' | 'threshold_crates' | 'threshold_pct' | 'threshold_days' | 'threshold_hours'

export interface AlertRuleItem {
  id: UUID
  rule_type: AlertType
  warehouse: Ref | null
  product: Ref | null
  threshold_kg: string | null
  threshold_crates: number | null
  threshold_pct: string | null
  threshold_days: number | null
  threshold_hours: number | null
  severity: Severity
  is_enabled: boolean
  description: string | null
  updated_by: UserRef | null
  updated_at: ISODateTime
  version: number
  fields: RuleField[]
}

export interface ReportColumn {
  key: string
  label: string
  kind: 'text' | 'int' | 'kg' | 'money' | 'date' | 'datetime' | 'pct'
  sortable: boolean
}

export interface ReportInfo {
  key: string
  title: string
  description: string
  filters: string[]
  date_basis: string | null
}

export interface ReportResult {
  key: string
  title: string
  generated_at: ISODateTime
  columns: ReportColumn[]
  rows: Record<string, unknown>[]
  totals: Record<string, unknown>
  total: number
  page: number
  page_size: number
  filters: Record<string, unknown>
}

// ============================================================== Phase 7: offline & sync

export type OpType =
  | 'grn.record'
  | 'inspection.record'
  | 'putaway.record'
  | 'picking.scan'
  | 'picking.pick'
  | 'picking.exception'
  | 'dispatch.record'
export type ServerSyncStatus = 'ACCEPTED' | 'REJECTED' | 'CONFLICT' | 'BLOCKED'
export type ReviewStatus = 'OPEN' | 'RESOLVED' | 'DISMISSED'

export interface DeviceOut {
  id: UUID
  code: string
  name: string
  is_active: boolean
  registered_by: UserRef | null
  registered_at: ISODateTime
  last_seen_at: ISODateTime | null
  last_sync_at: ISODateTime | null
  last_batch_seq: number
  deactivated_at: ISODateTime | null
  version: number
}

export interface OperationResult {
  id: UUID
  op_type: OpType
  status: ServerSyncStatus
  replayed: boolean
  http_status: number
  error_code: string | null
  message: string | null
  conflict_type: string | null
  entity_type: string | null
  entity_id: UUID | null
  result: unknown
  processed_at: ISODateTime
}

export interface PushOut {
  device: DeviceOut
  results: OperationResult[]
  server_time: ISODateTime
}

export interface SyncOperationOut {
  id: UUID
  op_type: OpType
  status: ServerSyncStatus
  device: { id: UUID; code: string; name: string }
  user: UserRef | null
  warehouse_id: UUID | null
  payload: Record<string, unknown>
  depends_on: UUID[]
  client_created_at: ISODateTime
  received_at: ISODateTime
  processed_at: ISODateTime
  attempts: number
  http_status: number
  error_code: string | null
  message: string | null
  conflict_type: string | null
  entity_type: string | null
  entity_id: UUID | null
  result: unknown
  review_status: ReviewStatus | null
  reviewed_by: UserRef | null
  reviewed_at: ISODateTime | null
  review_notes: string | null
  version: number
  actions: string[]
}

export interface SyncStatusOut {
  server_time: ISODateTime
  device: DeviceOut | null
  counts: Partial<Record<ServerSyncStatus, number>>
  open_conflicts: number
  last_accepted_at: ISODateTime | null
}

export interface OffProduct { id: UUID; sku: string; name: string; track_crates: boolean; track_weight: boolean; is_active: boolean }
export interface OffGrade { id: UUID; code: string; name: string; is_rejection: boolean; is_active: boolean }
export interface OffWarehouse { id: UUID; code: string; name: string; is_active: boolean }
export interface OffLocation { id: UUID; warehouse_id: UUID; parent_id: UUID | null; location_type: string; code: string; full_code: string; is_active: boolean }
export interface OffBatch {
  id: UUID
  batch_code: string
  product_id: UUID
  grade_id: UUID
  warehouse_id: UUID
  status: string
  is_quarantine: boolean
  unassigned_crates: number
  unassigned_kg: string
  received_date: string
  supplier_best_before: string | null
  estimated_expiry_date: string | null
  created_offline: boolean
}
export interface OffBalance { batch_id: UUID; location_id: UUID; warehouse_id: UUID; crates: number; kg: string; reserved_crates: number; reserved_kg: string }
export interface OffDispatchable { order_id: UUID; order_number: string; customer: string; warehouse_id: UUID; lines: Dispatchable[] }

export interface PullOut {
  server_time: ISODateTime
  user_id: UUID
  warehouse_id: UUID | null
  products: OffProduct[]
  grades: OffGrade[]
  warehouses: OffWarehouse[]
  locations: OffLocation[]
  batches: OffBatch[]
  balances: OffBalance[]
  purchase_orders: PurchaseOrder[]
  inspection_lines: PendingLine[]
  picking_tasks: PickingTask[]
  dispatchable: OffDispatchable[]
  truncated: string[]
}

// ---------------------------------------------------------------- simplified stock system
// Mirrors backend/app/schemas/stock.py. Quantities are whole numbers in the product's unit.

export interface LowStockProduct {
  product_id: UUID
  sku: string
  name: string
  unit: string
  available: number
  min_stock_level: number
  reorder_qty: number
}

export interface StockActivity {
  id: UUID
  occurred_at: ISODateTime
  movement_type: string
  product_id: UUID
  product_name: string
  sku: string
  unit: string
  batch_code: string
  /** Signed: positive = stock added, negative = stock removed. */
  quantity: number
  balance_after: number
  actor_name: string | null
}

export interface PendingPurchaseOrder {
  id: UUID
  po_number: string
  supplier_name: string
  status: POStatus
  order_date: string
}

export interface StockDashboard {
  total_products: number
  total_stock_quantity: number
  low_stock_count: number
  low_stock: LowStockProduct[]
  pending_po_count: number
  pending_purchase_orders: PendingPurchaseOrder[]
  recent_activity: StockActivity[]
  /** Phase 5: open low-stock alerts and the latest receipts / issues. */
  active_alert_count: number
  recent_stock_in: RecentStockDoc[]
  recent_stock_out: RecentStockDoc[]
  /** Phase 6 KPIs: stock is a snapshot over all products holding stock. */
  on_hand_quantity: number
  available_quantity: number
  out_of_stock_count: number
  active_batches: number
  /** Null without analytics access. */
  stock_value: string | null
  unpriced_quantity: number
  /** Flows over the last `period_days` days, from `period_from`. */
  period_days: number
  period_from: string | null
  stock_in_quantity: number
  stock_in_count: number
  stock_out_quantity: number
  stock_out_count: number
  movement_count: number
}

/** A recent Stock In receipt or Stock Out issue (dashboard). */
export interface RecentStockDoc {
  id: UUID
  number: string
  performed_at: ISODateTime
  product_id: UUID
  product_name: string
  sku: string
  unit: string
  quantity: number
  /** Dealer name (Stock In) or the issue reason code (Stock Out). */
  detail: string | null
  actor_name: string | null
}

// ---------------------------------------------------------------- dealer prices (Phase 3)
// Mirrors backend/app/schemas/stock.py. Money values arrive as decimal strings.

export interface PriceDealer {
  id: UUID
  code: string
  name: string
  is_active: boolean
}

export interface PriceProduct {
  id: UUID
  sku: string
  name: string
  unit: string
  is_active: boolean
}

/** One recorded price (a row of the price history). */
export interface SupplierPrice {
  id: UUID
  supplier: PriceDealer
  product: PriceProduct
  unit_price: string
  recorded_at: ISODateTime
  recorded_by_name: string | null
  notes: string | null
}

/** A dealer's latest price for a product, compared with the other active dealers. */
export interface CurrentPrice {
  supplier: PriceDealer
  product: PriceProduct
  unit_price: string
  recorded_at: ISODateTime
  previous_price: string | null
  change: string | null
  is_lowest: boolean
  above_lowest: string | null
  price_count: number
}

// ------------------------------------------------------------------ price warning (Phase 7)

export type PriceReviewStatus = 'OK' | 'INCREASE_PENDING' | 'INCREASE_REJECTED' | 'NO_PRICE'

export interface PriceRef {
  id: UUID
  unit_price: string
  recorded_at: ISODateTime
}

export interface PriceDecision {
  id: UUID
  supplier_price_id: UUID
  baseline_price_id: UUID
  supplier: PriceDealer
  product: PriceProduct
  baseline_price: string
  new_price: string
  decision: 'ACCEPTED' | 'REJECTED'
  note: string | null
  decided_by_name: string | null
  decided_at: ISODateTime
}

export interface PriceAlternative {
  supplier: PriceDealer
  latest: PriceRef
  /** latest minus the reviewed dealer's latest price (negative = cheaper). */
  difference: string | null
  is_lowest: boolean
  review_status: PriceReviewStatus
}

/** GET /supplier-prices/review: a dealer's latest price against its last accepted price. */
export interface PriceReview {
  product: PriceProduct
  /** Counted products only: weighed products never get a pre-filled dealer price. */
  prefill_allowed: boolean
  preferred_dealer: PriceDealer | null
  dealer: PriceDealer | null
  dealer_source: 'REQUESTED' | 'PREFERRED' | 'CHEAPEST' | null
  status: PriceReviewStatus
  latest: PriceRef | null
  baseline: PriceRef | null
  event: PriceRef | null
  increase: string | null
  increase_percent: string | null
  decision: PriceDecision | null
  can_decide: boolean
  alternatives: PriceAlternative[]
}

// ------------------------------------------------------------------ product lookup (Phase 4)

/** GET /stock/lookup: the product a scanned or typed code belongs to. */
export interface ProductLookup {
  product: Product
  matched_by: 'barcode' | 'code'
  /** Usable stock (on hand minus reserved, not quarantined); 0 if never received. */
  current_stock: number
  /** False for inactive products: they must not be used in stock operations. */
  available_for_operations: boolean
}

/** GET /stock/products/{id}: current stock of one product. */
export interface ProductStock {
  product_id: string
  current_stock: number
  available_for_operations: boolean
}

// ------------------------------------------------------------- Stock In / Out (Phase 5)
// Mirrors backend/app/schemas/stock.py. Quantities are whole numbers; money is a decimal string.

export interface BriefRef {
  id: UUID
  code: string
  name: string
}

export interface StockProductRef {
  id: UUID
  sku: string
  name: string
  unit: string
}

export interface StockReceipt {
  id: UUID
  receipt_number: string
  batch_id: UUID
  batch_code: string
  product: StockProductRef
  supplier: BriefRef
  warehouse: BriefRef
  location_code: string
  purchase_order: BriefRef | null
  quantity: number
  unit_cost: string
  total_cost: string
  received_date: string
  lot_number: string | null
  manufacturing_date: string | null
  expiry_date: string | null
  reference: string | null
  notes: string | null
  batch_remaining: number
  performed_by_name: string | null
  performed_at: ISODateTime
}

export type IssueReason = 'GENERAL' | 'INTERNAL_USE' | 'DAMAGED' | 'EXPIRED' | 'OTHER'

/** Quantity taken (or to be taken) from one batch at one bin. */
export interface IssueSlice {
  batch_id: UUID
  batch_code: string
  location_code: string
  received_date: string
  expiry_date: string | null
  is_expired: boolean
  unit_cost: string | null
  available_before: number
  quantity: number
  remaining_after: number
}

export interface IssuePreview {
  product: StockProductRef
  warehouse: BriefRef
  requested: number
  available: number
  sufficient: boolean
  slices: IssueSlice[]
  uses_expired_stock: boolean
}

export interface StockIssue {
  id: UUID
  issue_number: string
  product: StockProductRef
  warehouse: BriefRef
  quantity: number
  reason: IssueReason
  reference: string | null
  notes: string | null
  lines: IssueSlice[]
  performed_by_name: string | null
  performed_at: ISODateTime
}

/** A row of the stock ledger, with its document. */
export interface StockMovement {
  id: UUID
  occurred_at: ISODateTime
  movement_type: string
  product: StockProductRef
  batch_id: UUID
  batch_code: string
  warehouse_code: string
  location_code: string
  /** Signed: positive = stock added, negative = stock removed. */
  quantity: number
  balance_after: number
  unit_cost: string | null
  reference_type: string
  reference_id: UUID
  document_number: string | null
  reason: IssueReason | null
  document_reference: string | null
  notes: string | null
  actor_id: UUID
  actor_name: string | null
}

export interface StockBatch {
  id: UUID
  batch_code: string
  product: StockProductRef
  supplier: BriefRef
  warehouse: BriefRef
  received_date: string
  received_at: ISODateTime
  unit_cost: string | null
  lot_number: string | null
  manufacturing_date: string | null
  expiry_date: string | null
  is_expired: boolean
  received_quantity: number
  issued_quantity: number
  remaining: number
  unavailable: number
  receipt_id: UUID | null
  receipt_number: string | null
  purchase_order: BriefRef | null
  /** 1 = issued next. Null when the batch has nothing left to issue. */
  fifo_rank: number | null
}

export interface StockBatchDetail extends StockBatch {
  movements: StockMovement[]
}

export interface ActorRef {
  id: UUID
  name: string
}

export interface ReceivablePOLine {
  po_id: UUID
  po_number: string
  status: string
  order_date: string
  supplier: BriefRef
  warehouse: BriefRef
  po_item_id: UUID
  ordered: number | null
  unit_price: string | null
  received_by_stock_in: number
}

// ------------------------------------------------------------- low-stock alerts (Phase 5)

export interface LowStockAlert {
  id: UUID
  status: 'ACTIVE' | 'ACKNOWLEDGED' | 'RESOLVED' | 'DISMISSED'
  severity: string
  title: string
  description: string
  product: StockProductRef
  product_active: boolean
  current_stock: number
  min_stock_level: number
  reorder_qty: number
  available_at_alert: number | null
  generated_at: ISODateTime
  last_checked_at: ISODateTime
  resolved_at: ISODateTime | null
  resolution: string | null
  resolution_note: string | null
}

export interface AlertRefresh {
  raised: number
  updated: number
  resolved: number
  active: number
}

export interface ReorderSuggestion {
  product: StockProductRef
  current_stock: number
  min_stock_level: number
  suggested_qty: number
  shortfall: number
  preferred_dealer: BriefRef | null
  preferred_price: string | null
  last_purchase_cost: string | null
  last_purchase_date: string | null
  last_dealer: BriefRef | null
  open_po_count: number
  alert_id: UUID | null
  /** suggested_qty x preferred_price; null without a current dealer price. */
  estimated_amount: string | null
  price_status: 'PRICED' | 'NO_PRICE' | 'HIDDEN'
  /** Phase 7: PREFERRED = the product's configured dealer; CHEAPEST = fallback. */
  dealer_source?: 'PREFERRED' | 'CHEAPEST' | null
  configured_dealer?: BriefRef | null
  configured_dealer_active?: boolean | null
  /** The recorded price row behind preferred_price. */
  price_id?: UUID | null
  review_status?: PriceReviewStatus | null
  baseline_price?: string | null
  price_increase?: string | null
  /** False for weighed products: never pre-fill their dealer price. */
  prefill_price_allowed?: boolean
}

// ------------------------------------------------------------------ simplified analytics (Phase 6)

export type TrendGranularity = 'day' | 'week' | 'month'

export interface MovementTrendPoint {
  period_start: string
  stock_in: number
  stock_out: number
  /** Movements of the earlier warehouse workflow, never counted as Stock In / Out. */
  other_in: number
  other_out: number
  net: number
  receipts: number
  issues: number
}

export interface ProductMovement {
  product_id: UUID
  sku: string
  name: string
  unit: string
  stock_in: number
  stock_out: number
  net: number
}

export interface MovementTrends {
  generated_at: string
  date_from: string
  date_to: string
  granularity: TrendGranularity
  points: MovementTrendPoint[]
  totals: MovementTrendPoint
  by_product: ProductMovement[]
  has_other_movements: boolean
}

export type StockStatus = 'OK' | 'LOW' | 'OUT' | 'NO_MINIMUM'

export interface ProductStockRow {
  product_id: UUID
  sku: string
  name: string
  unit: string
  on_hand: number
  available: number
  batches: number
  value: string | null
  min_stock_level: number
  status: StockStatus
  is_active: boolean
}

export interface AgingBand {
  band: string
  quantity: number
  batches: number
  value: string | null
}

export interface StockValuation {
  visible: boolean
  basis: string
  value: string | null
  on_hand: number
  priced_quantity: number
  unpriced_quantity: number
  unpriced_batches: number
  coverage_pct: string | null
  complete: boolean
  warning: string | null
}

export interface StockInventoryAnalytics {
  generated_at: string
  business_date: string
  on_hand: number
  available: number
  active_batches: number
  products_in_stock: number
  by_product: ProductStockRow[]
  aging: AgingBand[]
  valuation: StockValuation
  status_counts: { ok: number; low: number; out: number; no_minimum: number }
}
