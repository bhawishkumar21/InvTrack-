import { KeyRound, Moon, Sun, Users, Warehouse } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'

import { ChangePasswordDialog } from '@/components/ChangePasswordDialog'
import { PageHeader } from '@/components/PageHeader'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { useAuth } from '@/lib/auth/auth-context'
import { formatDateTime } from '@/lib/format'
import { useTheme } from '@/lib/theme-context'

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex flex-col gap-0.5 py-2.5 first:pt-0 last:pb-0 sm:flex-row sm:justify-between sm:gap-4">
      <dt className="text-sm text-muted-foreground">{label}</dt>
      <dd className="text-sm font-medium">{value}</dd>
    </div>
  )
}

/** Basic account and application preferences. */
export function SettingsPage() {
  const { user, can } = useAuth()
  const { theme, toggle } = useTheme()
  const [changing, setChanging] = useState(false)
  if (!user) return null

  return (
    <>
      <PageHeader title="Settings" description="Your account and application preferences." />
      <div className="grid max-w-3xl gap-6">
        <Card>
          <CardHeader>
            <CardTitle className="text-base">My account</CardTitle>
          </CardHeader>
          <CardContent>
            <dl className="divide-y">
              <Row label="Name" value={user.full_name} />
              <Row label="Email" value={user.email} />
              <Row label="Role" value={user.role.name} />
              <Row label="Last sign-in" value={formatDateTime(user.last_login_at) ?? '—'} />
            </dl>
            <Button className="mt-5" variant="outline" onClick={() => setChanging(true)}>
              <KeyRound /> Change password
            </Button>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-base">Appearance</CardTitle>
            <CardDescription>Choose a light or dark screen. Saved on this device.</CardDescription>
          </CardHeader>
          <CardContent>
            <Button variant="outline" onClick={toggle}>
              {theme === 'dark' ? <Sun /> : <Moon />} Switch to {theme === 'dark' ? 'light' : 'dark'} theme
            </Button>
          </CardContent>
        </Card>

        {can('users.read') ? (
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Users</CardTitle>
              <CardDescription>Add people who can sign in, choose their role and deactivate accounts.</CardDescription>
            </CardHeader>
            <CardContent>
              <Button asChild variant="outline">
                <Link to="/settings/users">
                  <Users /> Manage users
                </Link>
              </Button>
            </CardContent>
          </Card>
        ) : null}
        {can('warehouses.read') ? (
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Warehouses</CardTitle>
              <CardDescription>Where stock is kept. Stock In and Stock Out need at least one active warehouse that the user has access to.</CardDescription>
            </CardHeader>
            <CardContent>
              <Button asChild variant="outline">
                <Link to="/settings/warehouses">
                  <Warehouse /> {can('warehouses.manage') ? 'Manage warehouses' : 'View warehouses'}
                </Link>
              </Button>
            </CardContent>
          </Card>
        ) : null}
      </div>
      {changing ? <ChangePasswordDialog open onOpenChange={setChanging} /> : null}
    </>
  )
}
