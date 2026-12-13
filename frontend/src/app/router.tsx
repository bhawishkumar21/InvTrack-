import { lazy } from 'react'
import { createBrowserRouter, Navigate, type RouteObject } from 'react-router'

import { AppLayout } from '@/app/layout/AppLayout'
import { CURRENT_PHASE, NAV_ITEMS, type NavItem } from '@/app/navigation'
import { ModulePlaceholder } from '@/components/ModulePlaceholder'
import { NotFoundPage } from '@/components/NotFoundPage'
import { RequireAuth } from '@/components/RequireAuth'
import { LoginPage } from '@/features/auth/LoginPage'

/*
 * Routes of the simplified InvTrack stock system. Only the eight sidebar sections (and the pages
 * they open) are routed. The earlier warehouse / quality / sales / analytics / offline screens
 * are kept in src/features but are intentionally not reachable from here.
 */

// Feature pages are code-split: each chunk loads on first visit.
// `any` here only widens the constraint; each page keeps its real prop types via C.
function page<K extends string, C extends React.ComponentType<any>>(load: () => Promise<{ [k in K]: C }>, name: K) {
  return lazy(async () => ({ default: (await load())[name] }))
}
const DashboardPage = page(() => import('@/features/simple/dashboard'), 'SimpleDashboardPage')
const ProductsPage = page(() => import('@/features/simple/products'), 'ProductsPage')
const ProductDetailPage = page(() => import('@/features/simple/products'), 'ProductDetailPage')
const ScanPage = page(() => import('@/features/simple/scan'), 'ScanPage')
const DealersPage = page(() => import('@/features/simple/dealers'), 'DealersPage')
const DealerDetailPage = page(() => import('@/features/simple/dealers'), 'DealerDetailPage')
const StockPage = page(() => import('@/features/simple/stock'), 'StockPage')
const AlertsPage = page(() => import('@/features/simple/alerts'), 'AlertsPage')
const ReportsPage = page(() => import('@/features/simple/reports'), 'ReportsPage')
const ReportViewPage = page(() => import('@/features/simple/reports'), 'ReportViewPage')
const WarehousesPage = page(() => import('@/features/master/pages'), 'WarehousesPage')
const SettingsPage = page(() => import('@/features/simple/settings'), 'SettingsPage')
const UsersPage = page(() => import('@/features/admin/users'), 'UsersPage')
const POList = page(() => import('@/features/procurement/po-list'), 'PurchaseOrderListPage')
const POForm = page(() => import('@/features/procurement/po-form'), 'PurchaseOrderFormPage')
const PODetail = page(() => import('@/features/procurement/po-detail'), 'PurchaseOrderDetailPage')

function nav(path: string): NavItem {
  const item = NAV_ITEMS.find((i) => i.path === path)
  if (!item) throw new Error(`No navigation item for ${path}`)
  return item
}

/** A section built in a later phase shows a "coming soon" placeholder until then. */
function section(path: string, element: React.ReactNode): React.ReactNode {
  const item = nav(path)
  return item.phase <= CURRENT_PHASE ? element : <ModulePlaceholder item={item} />
}

const appRoutes: RouteObject[] = [
  { index: true, element: <DashboardPage /> },
  { path: 'scan', element: section('/scan', <ScanPage />) },
  { path: 'products', children: [{ index: true, element: section('/products', <ProductsPage />) }, { path: ':id', element: <ProductDetailPage /> }] },
  { path: 'stock', element: section('/stock', <StockPage />) },
  { path: 'dealers', children: [{ index: true, element: section('/dealers', <DealersPage />) }, { path: ':id', element: <DealerDetailPage /> }] },
  {
    path: 'purchase-orders',
    children: [
      { index: true, element: <POList /> },
      { path: 'approvals', element: <POList approvals /> },
      { path: 'new', element: <POForm /> },
      { path: ':id', element: <PODetail /> },
      { path: ':id/edit', element: <POForm /> },
    ],
  },
  { path: 'alerts', element: section('/alerts', <AlertsPage />) },
  { path: 'reports', children: [{ index: true, element: section('/reports', <ReportsPage />) }, { path: ':key', element: section('/reports', <ReportViewPage />) }] },
  { path: 'settings', children: [{ index: true, element: <SettingsPage /> }, { path: 'users', element: <UsersPage /> }, { path: 'warehouses', element: <WarehousesPage /> }] },
  // Old addresses of screens that moved.
  { path: 'suppliers', element: <Navigate to="/dealers" replace /> },
  { path: 'users', element: <Navigate to="/settings/users" replace /> },
  { path: 'warehouses', element: <Navigate to="/settings/warehouses" replace /> },
  { path: '*', element: <NotFoundPage /> },
]

export const router = createBrowserRouter([
  { path: '/login', element: <LoginPage /> },
  {
    element: <RequireAuth />,
    children: [{ element: <AppLayout />, children: appRoutes }],
  },
])
