import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, Ban, Check, CircleAlert, Info, PackageCheck, Pencil, RotateCcw, Send, X } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { toast } from 'sonner'

import { ConfirmDialog, type ConfirmRequest } from '@/components/ConfirmDialog'
import { ErrorState } from '@/components/data/states'
import { PageHeader } from '@/components/PageHeader'
import { GRNStatusBadge, POStatusBadge } from '@/components/procurement/DocStatusBadge'
import { ReasonDialog, type ReasonRequest } from '@/components/procurement/ReasonDialog'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { api } from '@/lib/api/client'
import { useWrite } from '@/lib/api/hooks'
import type { POLine, PurchaseOrder } from '@/lib/api/types'
import { formatBusinessDate, formatDateTime } from '@/lib/format'
import { toastError } from '@/lib/forms'
import { formatCrates, formatKg } from '@/lib/qty'
import { isCounted } from '@/lib/stock'
import { cn } from '@/lib/utils'

import { ReceivedProgress } from './po-list'

function Meta({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="text-sm font-medium">{children}</dd>
    </div>
  )
}

function Banner({ tone, icon: Icon, children }: { tone: 'warning' | 'danger' | 'info'; icon: typeof Info; children: React.ReactNode }) {
  return (
    <div
      className={cn(
        'mb-4 flex gap-2.5 rounded-md border px-3 py-2.5 text-sm',
        tone === 'warning' && 'border-warning/40 bg-warning/10',
        tone === 'danger' && 'border-destructive/30 bg-destructive/5 text-destructive',
        tone === 'info' && 'border-chart-2/30 bg-chart-2/5',
      )}
    >
      <Icon className="mt-0.5 size-4 shrink-0" />
      <div>{children}</div>
    </div>
  )
}

/** Ordered / received / remaining for one unit, plus a bar. */
function UnitCell({ ordered, received, remaining, over, kind }: { ordered: string | number | null; received: string | number; remaining: string | number | null; over: string | number | null; kind: 'kg' | 'crates' }) {
  if (ordered === null) return <span className="text-xs text-muted-foreground">Not ordered{Number(received) ? ` · ${kind === 'kg' ? formatKg(String(received)) : formatCrates(Number(received))} received` : ''}</span>
  const fmt = (v: string | number | null) => (kind === 'kg' ? formatKg(v === null ? null : String(v)) : formatCrates(v === null ? null : Number(v)))
  const isOver = over !== null && Number(over) > 0
  return (
    <div className="flex min-w-40 flex-col gap-1">
      <div className="tabular grid grid-cols-[auto_1fr] gap-x-2 text-xs">
        <span className="text-muted-foreground">Ordered</span><span className="text-right font-medium">{fmt(ordered)}</span>
        <span className="text-muted-foreground">Received</span><span className="text-right">{fmt(received)}</span>
        <span className="text-muted-foreground">{isOver ? 'Over' : 'Remaining'}</span>
        <span className={cn('text-right font-medium', isOver ? 'text-destructive' : Number(remaining) === 0 ? 'text-success' : '')}>{isOver ? `+${fmt(over)}` : fmt(remaining)}</span>
      </div>
      <ReceivedProgress ordered={ordered} received={received} />
    </div>
  )
}

export function PurchaseOrderDetailPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const po = useQuery({ queryKey: ['/purchase-orders', id], queryFn: ({ signal }) => api.get<PurchaseOrder>(`/purchase-orders/${id}`, undefined, signal) })
  const [confirm, setConfirm] = useState<ConfirmRequest | null>(null)
  const [reason, setReason] = useState<ReasonRequest | null>(null)
  const action = useWrite<{ path: string; body?: unknown }, PurchaseOrder>(({ path, body }, key) => api.post(`/purchase-orders/${id}/${path}`, body, key), ['/purchase-orders', '/goods-receipts'])

  if (po.error) return <ErrorState error={po.error} onRetry={() => void po.refetch()} />
  if (!po.data) return <Skeleton className="h-96 w-full" />
  const d = po.data
  const can = (a: string) => d.actions.includes(a)

  const run = (path: string, success: string, body?: unknown) => async () => {
    try {
      await action.mutateAsync({ path, body })
      toast.success(success)
    } catch (err) {
      toastError(err, 'Action failed')
      throw err
    }
  }
  const withReason = (path: string, title: string, description: string, confirmLabel: string, success: string, destructive = false, placeholder?: string) =>
    setReason({
      title, description, confirmLabel, destructive, placeholder,
      onConfirm: async (r) => {
        await action.mutateAsync({ path, body: { reason: r } })
        toast.success(success)
      },
    })

  const kgOrdered = d.lines.some((l) => l.ordered_kg !== null)
  return (
    <>
      <PageHeader
        title={d.po_number}
        description={`${d.supplier.name} → ${d.warehouse.code} · ${d.warehouse.name}`}
        actions={
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" onClick={() => navigate(-1)}><ArrowLeft /> Back</Button>
            {can('edit') ? <Button variant="outline" asChild><Link to={`/purchase-orders/${d.id}/edit`}><Pencil /> Edit</Link></Button> : null}
            {can('submit') ? (
              <Button onClick={() => setConfirm({ title: `Submit ${d.po_number} for approval?`, description: 'The order is locked for editing while it awaits approval.', confirmLabel: 'Submit', onConfirm: run('submit', 'Submitted for approval') })}>
                <Send /> Submit for approval
              </Button>
            ) : null}
            {can('reject') ? (
              <Button variant="outline" onClick={() => withReason('reject', `Reject ${d.po_number}?`, 'The order returns to draft so it can be amended and resubmitted.', 'Reject', 'Returned to draft', true, 'e.g. Price above agreed rate')}>
                <X /> Reject
              </Button>
            ) : null}
            {can('approve') ? (
              <Button onClick={() => setConfirm({ title: `Approve ${d.po_number}?`, description: 'Goods can then be received against it. Further changes require reopening and re-approval.', confirmLabel: 'Approve', onConfirm: run('approve', 'Purchase order approved') })}>
                <Check /> Approve
              </Button>
            ) : null}
            {can('reopen') ? (
              <Button variant="outline" onClick={() => withReason('reopen', `Reopen ${d.po_number} for amendment?`, 'Approval is withdrawn. The order returns to draft and must be approved again after editing.', 'Reopen', 'Reopened as draft', false, 'e.g. Supplier changed quantities')}>
                <RotateCcw /> Reopen for amendment
              </Button>
            ) : null}
            {can('cancel') ? (
              <Button variant="outline" onClick={() => withReason('cancel', `Cancel ${d.po_number}?`, d.status === 'PARTIALLY_RECEIVED' ? 'The remaining quantity is cancelled. Goods already received stay on record.' : 'No goods can be received against a cancelled order.', 'Cancel order', 'Purchase order cancelled', true)}>
                <Ban /> Cancel
              </Button>
            ) : null}
            {can('receive') ? (
              <Button asChild><Link to={`/receiving/new?po=${d.id}`}><PackageCheck /> Receive goods</Link></Button>
            ) : null}
          </div>
        }
      />

      {d.status === 'PENDING_APPROVAL' && !can('approve') && can('reject') ? (
        <Banner tone="info" icon={Info}>You created this order, so another approver must approve it.</Banner>
      ) : null}
      {d.rejection_reason && d.status === 'DRAFT' ? (
        <Banner tone="warning" icon={CircleAlert}>
          <strong>Returned by {d.rejected_by?.full_name}</strong> on {formatDateTime(d.rejected_at)}: {d.rejection_reason}
        </Banner>
      ) : null}
      {d.status === 'CANCELLED' ? (
        <Banner tone="danger" icon={Ban}>
          <strong>Cancelled by {d.cancelled_by?.full_name}</strong> on {formatDateTime(d.cancelled_at)}: {d.cancel_reason}
        </Banner>
      ) : null}

      <div className="grid gap-4 xl:grid-cols-[1fr_20rem]">
        <div className="flex min-w-0 flex-col gap-4">
          <Card>
            <CardContent>
              <dl className="grid grid-cols-2 gap-4 md:grid-cols-4">
                <Meta label="Status"><POStatusBadge status={d.status} /></Meta>
                <Meta label="Order date">{formatBusinessDate(d.order_date)}</Meta>
                <Meta label="Expected delivery">{formatBusinessDate(d.expected_date) ?? '—'}</Meta>
                <Meta label="Order value">{d.total_value ? `PKR ${Number(d.total_value).toLocaleString('en-US', { minimumFractionDigits: 2 })}` : '—'}</Meta>
                <Meta label="Ordered">{formatCrates(d.totals.ordered_crates)} · {formatKg(d.totals.ordered_kg)}</Meta>
                <Meta label="Received (verified)">{formatCrates(d.totals.received_crates)} · {formatKg(d.totals.received_kg)}</Meta>
                {d.notes ? <div className="col-span-2"><Meta label="Notes"><span className="font-normal whitespace-pre-wrap">{d.notes}</span></Meta></div> : null}
              </dl>
            </CardContent>
          </Card>

          <Card className="gap-0 overflow-hidden py-0">
            <CardHeader className="border-b py-4"><CardTitle className="text-base">Lines: ordered vs received</CardTitle></CardHeader>
            <Table>
              <TableHeader>
                <TableRow className="hover:bg-transparent">
                  <TableHead className="w-10">#</TableHead>
                  <TableHead>Product</TableHead>
                  <TableHead>Crates</TableHead>
                  {kgOrdered ? <TableHead>Weight</TableHead> : null}
                  <TableHead className="hidden text-right lg:table-cell">Price</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {d.lines.map((l: POLine) => (
                  <TableRow key={l.id} className="align-top">
                    <TableCell className="tabular text-muted-foreground">{l.line_no}</TableCell>
                    <TableCell>
                      <div className="font-medium">{l.product.name}</div>
                      <div className="text-xs text-muted-foreground">{l.product.sku}{l.grade ? ` · ${l.grade.name}` : ' · Any grade'}</div>
                      {l.notes ? <div className="mt-1 text-xs text-muted-foreground italic">{l.notes}</div> : null}
                    </TableCell>
                    <TableCell><UnitCell kind="crates" ordered={l.ordered_crates} received={l.received_crates} remaining={l.remaining_crates} over={l.over_received_crates} /></TableCell>
                    {kgOrdered ? <TableCell><UnitCell kind="kg" ordered={l.ordered_kg} received={l.received_kg} remaining={l.remaining_kg} over={l.over_received_kg} /></TableCell> : null}
                    <TableCell className="tabular hidden text-right text-sm lg:table-cell">
                      {l.unit_price ? <>PKR {l.unit_price}<span className="text-xs text-muted-foreground"> /{l.price_unit === 'KG' ? 'kg' : isCounted(l.product) ? (l.product.unit ?? 'unit') : 'crate'}</span><div className="text-xs text-muted-foreground">= {l.line_value}</div></> : '—'}
                      {l.reference_price ? <div className="text-xs text-muted-foreground">Based on PKR {l.reference_price.unit_price} ({formatDateTime(l.reference_price.recorded_at)})</div> : null}
                      {l.latest_dealer_price ? (
                        <div className="text-xs text-muted-foreground">
                          Latest recorded PKR {l.latest_dealer_price.unit_price}
                          {l.difference_from_latest !== null && l.difference_from_latest !== undefined ? (
                            <span data-testid={`detail-diff-${l.line_no}`} className={cn('ml-1 font-medium', Number(l.difference_from_latest) > 0 ? 'text-red-600 dark:text-red-400' : Number(l.difference_from_latest) < 0 ? 'text-emerald-700 dark:text-emerald-400' : '')}>
                              ({Number(l.difference_from_latest) > 0 ? '+' : ''}{l.difference_from_latest})
                            </span>
                          ) : null}
                        </div>
                      ) : null}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </Card>

          <Card className="gap-0 overflow-hidden py-0">
            <CardHeader className="border-b py-4"><CardTitle className="text-base">Receiving notes</CardTitle></CardHeader>
            {d.receipts.length === 0 ? (
              <p className="px-4 py-8 text-center text-sm text-muted-foreground">No goods received yet.</p>
            ) : (
              <Table>
                <TableHeader>
                  <TableRow className="hover:bg-transparent">
                    <TableHead>GRN</TableHead>
                    <TableHead>Received (PKT)</TableHead>
                    <TableHead className="hidden sm:table-cell">Delivery ref.</TableHead>
                    <TableHead className="text-right">Crates</TableHead>
                    <TableHead className="text-right">Net kg</TableHead>
                    <TableHead>Status</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {d.receipts.map((g) => (
                    <TableRow key={g.id} className="cursor-pointer" onClick={() => navigate(`/receiving/${g.id}`)}>
                      <TableCell className="font-mono text-[13px]">{g.grn_number}</TableCell>
                      <TableCell className="tabular whitespace-nowrap">{formatDateTime(g.received_at)}</TableCell>
                      <TableCell className="hidden sm:table-cell">{g.delivery_reference ?? '—'}</TableCell>
                      <TableCell className="tabular text-right">{formatCrates(g.received_crates, false)}</TableCell>
                      <TableCell className="tabular text-right">{formatKg(g.received_kg, false)}</TableCell>
                      <TableCell><GRNStatusBadge status={g.status} reversed={g.reversed} /></TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
            <p className="border-t px-4 py-2 text-xs text-muted-foreground">Only verified receiving notes count toward received quantities.</p>
          </Card>
        </div>

        <Card className="h-fit">
          <CardHeader><CardTitle className="text-base">History</CardTitle></CardHeader>
          <CardContent>
            <ol className="flex flex-col gap-3 text-sm">
              <Step done label="Created" who={d.created_by?.full_name} at={d.created_at} />
              <Step done={!!d.submitted_at} label="Submitted for approval" who={d.submitted_by?.full_name} at={d.submitted_at} />
              <Step done={!!d.approved_at} label="Approved" who={d.approved_by?.full_name} at={d.approved_at} />
              {d.status === 'CANCELLED' ? <Step done danger label="Cancelled" who={d.cancelled_by?.full_name} at={d.cancelled_at} /> : null}
            </ol>
            <p className="mt-4 text-xs text-muted-foreground">The full change history is in the audit log.</p>
          </CardContent>
        </Card>
      </div>
      <ConfirmDialog request={confirm} onClose={() => setConfirm(null)} />
      <ReasonDialog request={reason} onClose={() => setReason(null)} />
    </>
  )
}

function Step({ done, danger, label, who, at }: { done: boolean; danger?: boolean; label: string; who?: string; at: string | null }) {
  return (
    <li className="flex gap-2.5">
      <span className={cn('mt-1 size-2.5 shrink-0 rounded-full border-2', danger ? 'border-destructive bg-destructive' : done ? 'border-success bg-success' : 'border-muted-foreground/40')} />
      <div className={cn(!done && 'text-muted-foreground')}>
        <div className="font-medium">{label}</div>
        {done && at ? <div className="text-xs text-muted-foreground">{who ?? '—'} · {formatDateTime(at)}</div> : null}
      </div>
    </li>
  )
}
