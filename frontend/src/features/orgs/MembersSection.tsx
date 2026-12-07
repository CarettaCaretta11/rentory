import { useId, useState, type FormEvent } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { useMe } from '../auth/useMe'
import { ReauthCancelled, withReauth } from '../auth/reauth'
import { formatKst } from './applications'
import {
  memberError,
  membersPath,
  refreshMembers,
  useAnswerInvitation,
  useCancelInvitation,
  useInvitations,
  useInvite,
  useMembers,
  useMyInvitations,
  type InvitationForMe,
  type Member,
  type MemberRole,
} from './members'
import { useActiveOrg } from './orgScope'
import { TransferOwnership } from './OwnershipSection'
import { CloseOrganization } from './CloseOrganization'
import { roleLabel, type Role } from './useMyOrgs'

/**
 * Invitations and members of a group organization (S3: ORG-MEMBER-01..04/06/09, BR-ORG-03).
 * Admins manage Editors and Viewers; only the Owner manages Admins (BR-ACCESS-01).
 */

const ASSIGNABLE: Partial<Record<Role, MemberRole[]>> = {
  owner: ['admin', 'editor', 'viewer'],
  admin: ['editor', 'viewer'],
}

export function InvitationsForMe() {
  const invitations = useMyInvitations()
  const answer = useAnswerInvitation()
  const { switchOrg } = useActiveOrg()
  const [answered, setAnswered] = useState<{ org: InvitationForMe['org']; accepted: boolean }>()

  function respond(i: InvitationForMe, accept: boolean) {
    answer.mutate(
      { id: i.id, accept },
      { onSuccess: () => setAnswered({ org: i.org, accepted: accept }) },
    )
  }

  if (invitations.isError) {
    return (
      <div className="error" role="alert">
        Couldn't load invitations for you.{' '}
        <button className="link" onClick={() => invitations.refetch()}>
          Try again
        </button>
      </div>
    )
  }
  return (
    <>
      {/* Always mounted, so screen readers announce what changes in it. */}
      <p role="status">
        {answered?.accepted === false && `You declined the invitation to ${answered.org.name}.`}
        {answered?.accepted && (
          <>
            You joined {answered.org.name}.{' '}
            <button className="link" onClick={() => switchOrg(answered.org.id)}>
              Switch to it
            </button>
          </>
        )}
      </p>
      {(!!invitations.data?.length || answer.isError) && (
        <section aria-labelledby="my-invitations-title">
          <h2 id="my-invitations-title">Invitations for you</h2>
          {answer.isError && (
            <p className="error" role="alert">
              {memberError(answer.error, 'nothing was changed', false)}
            </p>
          )}
          <ul className="list">
            {invitations.data?.map((i) => (
              <li key={i.id} className="card">
                <strong>{i.org.name}</strong>
                <span className="badge">{roleLabel(i.role)}</span>
                <div className="muted">
                  {i.invited_by ? `Invited by ${i.invited_by}` : 'Invited'} · valid until{' '}
                  {formatKst(i.expires_at)}
                </div>
                <div className="actions">
                  <button disabled={answer.isPending} onClick={() => respond(i, true)}>
                    {answer.isPending && answer.variables.id === i.id && answer.variables.accept
                      ? 'Joining…'
                      : 'Accept'}
                  </button>
                  <button
                    className="link"
                    disabled={answer.isPending}
                    onClick={() => respond(i, false)}
                  >
                    Decline
                  </button>
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}
    </>
  )
}

/** Shown to the Owner and Admins of the active group organization. */
export function MembersSection() {
  const { activeOrg } = useActiveOrg()
  const assignable = activeOrg && ASSIGNABLE[activeOrg.role]
  if (!activeOrg || activeOrg.org.kind !== 'group' || !assignable) return null
  return (
    <section className="policy-section" aria-labelledby="members-title">
      <h2 id="members-title">Members of {activeOrg.org.name}</h2>
      <MemberTable orgId={activeOrg.org.id} assignable={assignable} />
      <PendingInvitations orgId={activeOrg.org.id} assignable={assignable} />
      <InviteForm orgId={activeOrg.org.id} assignable={assignable} />
      <TransferOwnership orgId={activeOrg.org.id} isOwner={activeOrg.role === 'owner'} />
    </section>
  )
}

/** S8: the Owner of the acting group can close it. */
export function CloseGroupSection() {
  const { activeOrg } = useActiveOrg()
  if (!activeOrg || activeOrg.org.kind !== 'group' || activeOrg.role !== 'owner') return null
  return <CloseOrganization kind="group" orgId={activeOrg.org.id} name={activeOrg.org.name} />
}

function MemberTable({ orgId, assignable }: { orgId: number; assignable: MemberRole[] }) {
  const qc = useQueryClient()
  const me = useMe().data
  const members = useMembers(orgId)
  const [status, setStatus] = useState('')
  const [error, setError] = useState<string | null>(null)

  const change = useMutation({
    mutationFn: (run: () => Promise<string>) => run(),
    onSuccess: (message) => {
      setStatus(message)
      setError(null)
    },
    onError: (e) => {
      setStatus('')
      setError(e instanceof ReauthCancelled ? null : memberError(e, 'nothing was changed'))
    },
    onSettled: () => {
      refreshMembers(qc, orgId)
      // Removing someone closes an ownership offer to them.
      qc.invalidateQueries({ queryKey: ['org', orgId, 'ownership-transfer'] })
    },
  })

  function onRole(m: Member, role: MemberRole) {
    change.mutate(async () => {
      await withReauth('org.member.role', `${orgId}:${m.user_id}`, () =>
        api.patch<Member>(`${membersPath(orgId)}/${m.user_id}`, { role }),
      )
      const handover =
        role === 'viewer' ? ' Reservations they were in charge of now go to the Owner.' : ''
      return `${m.name} is now ${roleLabel(role)}.${handover}`
    })
  }

  function onRemove(m: Member) {
    change.mutate(async () => {
      await withReauth('org.member.remove', `${orgId}:${m.user_id}`, () =>
        api.delete<void>(`${membersPath(orgId)}/${m.user_id}`),
      )
      return `${m.name} was removed. Reservations they were in charge of now go to the Owner.`
    })
  }

  if (members.isPending) return <p>Loading…</p>
  if (members.isError) {
    return (
      <div className="policy-callout policy-callout-error" role="alert">
        <p>Couldn't load the members.</p>
        <button type="button" className="policy-button" onClick={() => members.refetch()}>
          Try again
        </button>
      </div>
    )
  }

  return (
    <>
      <div className="policy-table-wrap">
        <table className="policy-table">
          <thead>
            <tr>
              <th scope="col">Name</th>
              <th scope="col">Email</th>
              <th scope="col">Role</th>
              <th scope="col">
                <span className="sr-only">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {members.data.map((m) => {
              const isMe = m.user_id === me?.id
              const manageable = !isMe && assignable.includes(m.role as MemberRole)
              return (
                <tr key={m.user_id}>
                  <td>
                    {m.name}
                    {isMe && <span className="muted"> (you)</span>}
                  </td>
                  <td>{m.email}</td>
                  <td>
                    {manageable ? (
                      <select
                        aria-label={`Role of ${m.name}`}
                        value={m.role}
                        disabled={change.isPending}
                        onChange={(e) => onRole(m, e.target.value as MemberRole)}
                      >
                        {assignable.map((r) => (
                          <option key={r} value={r}>
                            {roleLabel(r)}
                          </option>
                        ))}
                      </select>
                    ) : (
                      roleLabel(m.role)
                    )}
                  </td>
                  <td>
                    {manageable && (
                      <button
                        type="button"
                        className="policy-button"
                        disabled={change.isPending}
                        onClick={() => onRemove(m)}
                        aria-label={`Remove ${m.name}`}
                      >
                        Remove
                      </button>
                    )}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      <p role="status" className="policy-status">
        {status}
      </p>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
    </>
  )
}

function PendingInvitations({ orgId, assignable }: { orgId: number; assignable: MemberRole[] }) {
  const invitations = useInvitations(orgId)
  const cancel = useCancelInvitation(orgId)
  const feedback = (
    <>
      <p role="status" className="policy-status">
        {cancel.isSuccess && 'Invitation cancelled.'}
      </p>
      {cancel.isError && (
        <p className="error" role="alert">
          {memberError(cancel.error, 'nothing was changed')}
        </p>
      )}
    </>
  )
  if (invitations.isError) {
    return (
      <div className="policy-callout policy-callout-error" role="alert">
        <p>Couldn't load the pending invitations.</p>
        <button type="button" className="policy-button" onClick={() => invitations.refetch()}>
          Try again
        </button>
      </div>
    )
  }
  if (!invitations.data?.length) return feedback
  return (
    <>
      <h3>Waiting for an answer</h3>
      {feedback}
      <div className="policy-table-wrap">
        <table className="policy-table">
          <thead>
            <tr>
              <th scope="col">Email</th>
              <th scope="col">Role</th>
              <th scope="col">Valid until</th>
              <th scope="col">
                <span className="sr-only">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {invitations.data.map((i) => (
              <tr key={i.id}>
                <td>{i.email}</td>
                <td>{roleLabel(i.role)}</td>
                <td>
                  <span className="cell-label">Valid until </span>
                  {formatKst(i.expires_at)}
                </td>
                <td>
                  {assignable.includes(i.role as MemberRole) && (
                    <button
                      type="button"
                      className="policy-button"
                      disabled={cancel.isPending}
                      onClick={() => cancel.mutate(i.id)}
                      aria-label={`Cancel the invitation to ${i.email}`}
                    >
                      Cancel
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}

function InviteForm({ orgId, assignable }: { orgId: number; assignable: MemberRole[] }) {
  const invite = useInvite(orgId)
  const emailId = useId()
  const roleId = useId()
  const [email, setEmail] = useState('')
  const [role, setRole] = useState<MemberRole>('editor')
  const [sentTo, setSentTo] = useState('')
  const [missing, setMissing] = useState(false)

  function onSubmit(e: FormEvent) {
    e.preventDefault()
    const address = email.trim()
    setMissing(!address)
    if (!address) return
    invite.mutate(
      { email: address, role },
      {
        onSuccess: (sent) => {
          setSentTo(sent.email)
          setEmail('')
        },
      },
    )
  }

  return (
    <form className="policy-form" onSubmit={onSubmit} noValidate aria-label="Invite someone">
      <h3>Invite someone</h3>
      <p className="policy-hint">
        We email them an invitation that is valid for 7 days. They join when they log in with that
        address and accept it. Sending a new one to the same address replaces the old one. Editors
        borrow for the organization, Viewers only see its reservations, and Admins also manage
        members.
      </p>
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
              setMissing(false)
              setSentTo('')
              invite.reset()
            }}
          />
        </div>
        <div className="policy-field">
          <label htmlFor={roleId}>Role</label>
          <select id={roleId} value={role} onChange={(e) => setRole(e.target.value as MemberRole)}>
            {assignable.map((r) => (
              <option key={r} value={r}>
                {roleLabel(r)}
              </option>
            ))}
          </select>
        </div>
      </div>
      <div className="policy-buttons">
        <button
          type="submit"
          className="policy-button policy-button-primary"
          disabled={invite.isPending}
        >
          {invite.isPending ? 'Sending…' : 'Send invitation'}
        </button>
      </div>
      <p role="status" className="policy-status">
        {sentTo && `Invitation sent to ${sentTo}.`}
      </p>
      {(missing || invite.isError) && (
        <p className="error" role="alert">
          {missing
            ? 'Enter their KAIST email.'
            : memberError(invite.error, 'no invitation was sent')}
        </p>
      )}
    </form>
  )
}
