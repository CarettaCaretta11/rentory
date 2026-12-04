import { useId, useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import type { components } from '../../api/schema'
import { useMe } from '../auth/useMe'
import { ReauthCancelled, withReauth } from '../auth/reauth'
import { settingsError } from './providerSettings'

/**
 * Provider staff (S5: ORG-ADMIN-03..05). Staff see the team; only the Provider Admin adds,
 * changes or removes people, and each change asks for the password again (re-auth).
 */

type StaffMember = components['schemas']['StaffMember']
type ProviderRole = 'provider_admin' | 'provider_operator'

const ROLE_LABEL: Record<string, string> = {
  provider_admin: 'Provider Admin',
  provider_operator: 'Operator',
}

const staffKey = (providerId: number) => ['provider', providerId, 'staff'] as const
const staffPath = (providerId: number) => `/providers/${providerId}/staff`

export function StaffSection({ providerId, canEdit }: { providerId: number; canEdit: boolean }) {
  const qc = useQueryClient()
  const me = useMe().data
  const staff = useQuery({
    queryKey: staffKey(providerId),
    queryFn: ({ signal }) => api.get<StaffMember[]>(staffPath(providerId), { signal }),
  })
  const emailId = useId()
  const roleId = useId()
  const [email, setEmail] = useState('')
  const [role, setRole] = useState<ProviderRole>('provider_operator')
  const [status, setStatus] = useState('')
  const [error, setError] = useState<string | null>(null)

  // Every change goes through the password dialog, then refreshes the list.
  const change = useMutation({
    mutationFn: (run: () => Promise<string>) => run(),
    onSuccess: (message) => {
      setStatus(message)
      setError(null)
    },
    onError: (e) => {
      setStatus('')
      setError(e instanceof ReauthCancelled ? null : settingsError(e, 'nothing was changed'))
    },
    onSettled: () => qc.invalidateQueries({ queryKey: staffKey(providerId) }),
  })

  function onAdd(e: FormEvent) {
    e.preventDefault()
    const address = email.trim().toLowerCase()
    if (!address) {
      setError('Enter their KAIST email.')
      return
    }
    change.mutate(async () => {
      const added = await withReauth('provider.staff.add', `${providerId}:${address}`, () =>
        api.post<StaffMember>(staffPath(providerId), { email: address, role }),
      )
      setEmail('')
      return `${added.name} was added as ${ROLE_LABEL[added.role]}. They need to log in again.`
    })
  }

  function onRole(member: StaffMember, next: ProviderRole) {
    change.mutate(async () => {
      await withReauth('provider.staff.role', `${providerId}:${member.user_id}`, () =>
        api.patch<StaffMember>(`${staffPath(providerId)}/${member.user_id}`, { role: next }),
      )
      return `${member.name} is now ${ROLE_LABEL[next]}. They were logged out and need to log in again.`
    })
  }

  function onRemove(member: StaffMember) {
    change.mutate(async () => {
      await withReauth('provider.staff.remove', `${providerId}:${member.user_id}`, () =>
        api.delete<void>(`${staffPath(providerId)}/${member.user_id}`),
      )
      return `${member.name} was removed from the staff.`
    })
  }

  return (
    <section className="policy-section" aria-labelledby="staff-title">
      <h2 id="staff-title">Staff</h2>
      <p className="policy-hint">
        Provider Admins manage the settings and the staff; Operators handle reservations, pickups
        and returns. Changing someone's role logs them out, so the new role applies when they log in
        again.
      </p>
      {staff.isPending && <p>Loading…</p>}
      {staff.isError && (
        <div className="policy-callout policy-callout-error" role="alert">
          <p>Couldn't load the staff list.</p>
          <button type="button" className="policy-button" onClick={() => staff.refetch()}>
            Try again
          </button>
        </div>
      )}
      {staff.data && (
        <div className="policy-table-wrap">
          <table className="policy-table">
            <thead>
              <tr>
                <th scope="col">Name</th>
                <th scope="col">Email</th>
                <th scope="col">Role</th>
                {canEdit && (
                  <th scope="col">
                    <span className="sr-only">Actions</span>
                  </th>
                )}
              </tr>
            </thead>
            <tbody>
              {staff.data.map((m) => {
                const isMe = m.user_id === me?.id
                return (
                  <tr key={m.user_id}>
                    <td>
                      {m.name}
                      {isMe && <span className="muted"> (you)</span>}
                    </td>
                    <td>{m.email}</td>
                    <td>
                      {canEdit ? (
                        <select
                          aria-label={`Role of ${m.name}`}
                          value={m.role}
                          disabled={change.isPending}
                          onChange={(e) => onRole(m, e.target.value as ProviderRole)}
                        >
                          <option value="provider_admin">Provider Admin</option>
                          <option value="provider_operator">Operator</option>
                        </select>
                      ) : (
                        ROLE_LABEL[m.role]
                      )}
                    </td>
                    {canEdit && (
                      <td>
                        <button
                          type="button"
                          className="policy-button"
                          disabled={change.isPending}
                          onClick={() => onRemove(m)}
                          aria-label={`Remove ${m.name} from the staff`}
                        >
                          {isMe ? 'Leave' : 'Remove'}
                        </button>
                      </td>
                    )}
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}

      {canEdit && (
        <form className="policy-form" onSubmit={onAdd} noValidate aria-label="Add a staff member">
          <h3>Add someone</h3>
          <p className="policy-hint">They need a Rentory account already.</p>
          <div className="policy-fields">
            <div className="policy-field">
              <label htmlFor={emailId}>KAIST email</label>
              <input
                id={emailId}
                type="email"
                value={email}
                placeholder="name@kaist.ac.kr"
                onChange={(e) => {
                  setEmail(e.target.value)
                  setError(null)
                }}
              />
            </div>
            <div className="policy-field">
              <label htmlFor={roleId}>Role</label>
              <select
                id={roleId}
                value={role}
                onChange={(e) => setRole(e.target.value as ProviderRole)}
              >
                <option value="provider_operator">Operator</option>
                <option value="provider_admin">Provider Admin</option>
              </select>
            </div>
          </div>
          <div className="policy-buttons">
            <button
              type="submit"
              className="policy-button policy-button-primary"
              disabled={change.isPending}
            >
              {change.isPending ? 'Saving…' : 'Add to staff'}
            </button>
          </div>
        </form>
      )}

      <p role="status" className="policy-status">
        {status}
      </p>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
    </section>
  )
}
