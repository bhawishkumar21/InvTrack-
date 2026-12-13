import {
  ArrowDownUp,
  BarChart3,
  Bell,
  ClipboardList,
  LayoutDashboard,
  type LucideIcon,
  Package,
  ScanBarcode,
  Settings,
  Truck,
} from 'lucide-react'

/**
 * Sidebar navigation of the simplified InvTrack stock system: nine sections, nothing else.
 * The older warehouse / quality / sales screens still exist in the code base (src/features) but
 * are no longer routed or shown.
 */
export interface NavItem {
  title: string
  path: string
  icon: LucideIcon
  /** Delivery phase in which the section becomes available (later phases show a placeholder). */
  phase: number
  description: string
  /** Permission needed to see the item (UI only; the API enforces access). */
  permission?: string
}

export interface NavGroup {
  label: string
  items: NavItem[]
}

/** Current delivery phase of the simplification: sections from later phases show a placeholder. */
export const CURRENT_PHASE = 6

export const NAV_ITEMS: NavItem[] = [
  { title: 'Dashboard', path: '/', icon: LayoutDashboard, phase: 0, description: 'Stock at a glance', permission: 'dashboard.read' },
  { title: 'Scan Product', path: '/scan', icon: ScanBarcode, phase: 4, description: 'Scan a barcode with the camera or type a product code', permission: 'products.read' },
  { title: 'Products & Stock', path: '/products', icon: Package, phase: 2, description: 'Products, barcodes, minimum stock levels and current stock', permission: 'products.read' },
  { title: 'Stock In/Out', path: '/stock', icon: ArrowDownUp, phase: 5, description: 'Receive stock into batches and issue stock first-in, first-out', permission: 'inventory.read' },
  { title: 'Dealers', path: '/dealers', icon: Truck, phase: 2, description: 'Dealers, the products they supply and their prices', permission: 'suppliers.read' },
  { title: 'Purchase Orders', path: '/purchase-orders', icon: ClipboardList, phase: 2, description: 'Orders to dealers. A draft is never sent until you approve it.', permission: 'purchase_orders.read' },
  { title: 'Alerts', path: '/alerts', icon: Bell, phase: 5, description: 'Low-stock alerts and reorder suggestions', permission: 'alerts.read' },
  { title: 'Reports', path: '/reports', icon: BarChart3, phase: 6, description: 'Stock reports, analytics and CSV/PDF exports', permission: 'reports.read' },
  { title: 'Settings', path: '/settings', icon: Settings, phase: 2, description: 'Your account, password, theme and users' },
]

/** Kept for components that render grouped navigation; the simplified app has one group. */
export const NAV_GROUPS: NavGroup[] = [{ label: 'Menu', items: NAV_ITEMS }]

export const ALL_NAV_ITEMS = NAV_ITEMS

function matches(item: NavItem, pathname: string): boolean {
  return item.path === '/' ? pathname === '/' : pathname === item.path || pathname.startsWith(`${item.path}/`)
}

/** Resolve the nav entry for a URL path: the most specific match wins. */
export function findNavItem(pathname: string): { item: NavItem; group: string } | null {
  let best: NavItem | null = null
  for (const item of NAV_ITEMS) {
    if (matches(item, pathname) && (!best || item.path.length > best.path.length)) best = item
  }
  return best ? { item: best, group: '' } : null
}

export function isNavItemActive(item: NavItem, pathname: string): boolean {
  return findNavItem(pathname)?.item === item
}

/** Items the user may see (by permission). */
export function visibleItems(can: (p: string) => boolean): NavItem[] {
  return NAV_ITEMS.filter((i) => !i.permission || can(i.permission))
}

/** Grouped variant of `visibleItems`. */
export function visibleGroups(can: (p: string) => boolean): NavGroup[] {
  const items = visibleItems(can)
  return items.length ? [{ label: 'Menu', items }] : []
}
