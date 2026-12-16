import { CheckCircle2, CircleAlert, CircleDashed, Database, RefreshCw, Server } from 'lucide-react'
import type { ReactNode } from 'react'

import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { useHealth, useReadiness } from '@/lib/api/health'
import { describeApiError } from '@/lib/api/status'
import { cn } from '@/lib/utils'

/* ------------------------------------------------------------- System status */

type Tone = 'ok' | 'error' | 'warn' | 'pending'

function StatusRow({ icon, label, tone, value }: { icon: ReactNode; label: string; tone: Tone; value: string }) {
  const ToneIcon = tone === 'ok' ? CheckCircle2 : tone === 'pending' ? CircleDashed : CircleAlert
  return (
    <div className="flex items-center gap-3 py-2.5">
      <span className="text-muted-foreground">{icon}</span>
      <span className="text-sm">{label}</span>
      <span
        className={cn(
          'ml-auto inline-flex items-center gap-1.5 text-sm font-medium',
          tone === 'ok' && 'text-success',
          tone === 'error' && 'text-destructive',
          tone === 'warn' && 'text-warning-foreground dark:text-warning',
          tone === 'pending' && 'text-muted-foreground',
        )}
      >
        <ToneIcon className="size-4" />
        {value}
      </span>
    </div>
  )
}

function DetailRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex justify-between gap-4 py-1.5 text-sm">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="tabular truncate font-medium">{value}</dd>
    </div>
  )
}

export function SystemStatus() {
  const health = useHealth()
  const ready = useReadiness()

  const apiTone: Tone = health.isPending ? 'pending' : health.isError ? 'error' : 'ok'
  const apiValue = health.isPending ? 'Checking…' : health.isError ? 'Unreachable' : 'Running'

  let dbTone: Tone = 'pending'
  let dbValue = 'Checking…'
  if (health.isError || ready.isError) {
    dbTone = 'error'
    dbValue = 'Unknown'
  } else if (ready.data) {
    const map = {
      ok: ['ok', 'Connected'],
      not_configured: ['warn', 'Not configured'],
      unavailable: ['error', 'Unavailable'],
      misconfigured: ['error', 'Misconfigured connection'],
    } as const
    ;[dbTone, dbValue] = map[ready.data.database]
  }

  const refreshing = health.isFetching || ready.isFetching

  return (
    <Card>
      <CardHeader className="flex flex-row items-start justify-between gap-2">
        <div>
          <CardTitle className="text-base">System status</CardTitle>
          <CardDescription>API server and database connectivity</CardDescription>
        </div>
        <Button
          variant="outline"
          size="sm"
          onClick={() => {
            void health.refetch()
            void ready.refetch()
          }}
          disabled={refreshing}
        >
          <RefreshCw className={cn(refreshing && 'animate-spin')} />
          Retry
        </Button>
      </CardHeader>
      <CardContent>
        <div className="divide-y">
          <StatusRow icon={<Server className="size-4" />} label="API server" tone={apiTone} value={apiValue} />
          <StatusRow icon={<Database className="size-4" />} label="Database" tone={dbTone} value={dbValue} />
        </div>

        {health.isError ? (
          <p className="mt-3 rounded-md border border-destructive/30 bg-destructive/5 p-3 text-sm text-destructive">
            {describeApiError(health.error)}
          </p>
        ) : null}
        {ready.data?.database === 'not_configured' ? (
          <p className="mt-3 rounded-md border border-warning/40 bg-warning/10 p-3 text-sm">
            Database credentials have not been configured. Set <code className="font-mono">DATABASE_URL</code> in{' '}
            <code className="font-mono">backend/.env</code>.
          </p>
        ) : null}

        {health.data ? (
          <dl className="mt-4 border-t pt-3">
            <DetailRow label="Version" value={`${health.data.version} (${health.data.environment})`} />
            <DetailRow label="Business date" value={health.data.business_date} />
            <DetailRow label="Timezone" value={health.data.business_timezone} />
          </dl>
        ) : null}
      </CardContent>
    </Card>
  )
}
