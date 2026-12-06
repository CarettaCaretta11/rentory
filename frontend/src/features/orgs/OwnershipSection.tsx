import { useId, useState, type FormEvent } from 'react'
import { ReauthCancelled } from '../auth/reauth'
import { useMe } from '../auth/useMe'
import { formatKst } from './applications'
import { memberError, useMembers } from './members'
import {
  useAnswerOffer,
  useCancelOffer,
  useMyOffers,
  useOfferOwnership,
  usePendingTransfer,
  type OfferForMe,
} from './ownership'
import { useActiveOrg } from './orgScope'
import { roleLabel } from './useMyOrgs'

/**
 * Ownership transfer (S7: ORG-MEMBER-05). The Owner offers it to a member, who accepts within
 * 7 days; both confirm with their password, and the previous Owner becomes an Admin.
 */

const errorText = (e: unknown, what: string, managing = true) =>
  e instanceof ReauthCancelled ? null : memberError(e, what, managing)

export function OwnershipOffersForMe() {
  const offers = useMyOffers()
  const answer = useAnswerOffer()
  const { switchOrg } = useActiveOrg()
  const [answered, setAnswered] = useState<{ offer: OfferForMe; accepted: boolean }>()
  const error = answer.isError ? errorText(answer.error, 'nothing was changed', false) : null

  function respond(offer: OfferForMe, accept: boolean) {
    answer.mutate({ offer, accept }, { onSuccess: () => setAnswered({ offer, accepted: accept }) })
  }

  if (offers.isError) {
    return (
      <p className="error" role="alert">
        Couldn't load ownership offers for you.{' '}
        <button className="link" onClick={() => offers.refetch()}>
          Try again
        </button>
      </p>
    )
  }
  return (
    <>
      {/* Always mounted, so screen readers announce what changes in it. */}
      <p role="status">
        {answered?.accepted === false &&
          `You declined to become the Owner of ${answered.offer.org.name}.`}
        {answered?.accepted && (
          <>
            You are now the Owner of {answered.offer.org.name}.{' '}
            <button className="link" onClick={() => switchOrg(answered.offer.org.id)}>
              Switch to it
            </button>
          </>
        )}
      </p>
      {(!!offers.data?.length || error) && (
        <section aria-labelledby="ownership-offers-title">
          <h2 id="ownership-offers-title">Ownership offers for you</h2>
          {error && (
            <p className="error" role="alert">
              {error}
            </p>
          )}
          <ul className="list">
            {offers.data?.map((o) => (
              <li key={o.id} className="card">
                <strong>{o.org.name}</strong>
                <div>
                  {o.from_name ?? 'The Owner'} wants to make you the Owner. They will become an
                  Admin.
                </div>
                <div className="muted">Valid until {formatKst(o.expires_at)}</div>
                <div className="actions">
                  <button disabled={answer.isPending} onClick={() => respond(o, true)}>
                    Become the Owner
                  </button>
                  <button
                    className="link"
                    disabled={answer.isPending}
                    onClick={() => respond(o, false)}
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

/** In the members section. The Owner offers and cancels; Admins only see a pending offer. */
export function TransferOwnership({ orgId, isOwner }: { orgId: number; isOwner: boolean }) {
  const me = useMe().data
  const pending = usePendingTransfer(orgId)
  const cancel = useCancelOffer(orgId)
  const [status, setStatus] = useState('')

  if (pending.isError) {
    return (
      <p className="error" role="alert">
        Couldn't load the ownership transfer.{' '}
        <button className="link" onClick={() => pending.refetch()}>
          Try again
        </button>
      </p>
    )
  }
  if (pending.isPending || (!isOwner && !pending.data)) return null

  return (
    <div>
      <h3>Transfer ownership</h3>
      {pending.data ? (
        <p>
          {pending.data.to_user_id === me?.id ? (
            'Offered to you: accept or decline it under "Ownership offers for you" above'
          ) : (
            <>
              Offered to <strong>{pending.data.to_name}</strong>, waiting for them to accept
            </>
          )}{' '}
          (valid until {formatKst(pending.data.expires_at)}).{' '}
          {isOwner && (
            <button
              type="button"
              className="policy-button"
              disabled={cancel.isPending}
              onClick={() =>
                cancel.mutate(undefined, { onSuccess: () => setStatus('Offer cancelled.') })
              }
            >
              Cancel offer
            </button>
          )}
        </p>
      ) : (
        <OfferForm orgId={orgId} onOffered={(name) => setStatus(`Offer sent to ${name}.`)} />
      )}
      <p role="status" className="policy-status">
        {status}
      </p>
      {cancel.isError && (
        <p className="error" role="alert">
          {memberError(cancel.error, 'the offer is still pending')}
        </p>
      )}
    </div>
  )
}

function OfferForm({ orgId, onOffered }: { orgId: number; onOffered: (name: string) => void }) {
  const me = useMe().data
  const members = useMembers(orgId)
  const offer = useOfferOwnership(orgId)
  const selectId = useId()
  const [userId, setUserId] = useState('')
  const candidates = (members.data ?? []).filter((m) => m.user_id !== me?.id)
  const error = offer.isError ? errorText(offer.error, 'no offer was sent') : null

  function onSubmit(e: FormEvent) {
    e.preventDefault()
    const chosen = candidates.find((m) => String(m.user_id) === userId)
    if (!chosen) return
    offer.mutate(chosen.user_id, {
      onSuccess: () => {
        setUserId('')
        onOffered(chosen.name)
      },
    })
  }

  if (members.isPending) return null
  if (members.isError) {
    return (
      <p className="error" role="alert">
        Couldn't load the members.{' '}
        <button className="link" onClick={() => members.refetch()}>
          Try again
        </button>
      </p>
    )
  }
  if (candidates.length === 0) {
    return <p className="policy-hint">Invite someone first: ownership goes to a member.</p>
  }
  return (
    <form className="policy-form" onSubmit={onSubmit} aria-label="Transfer ownership">
      <p className="policy-hint">
        The member has 7 days to accept, and both of you confirm with your password. Once they
        accept, they become the Owner and you become an Admin.
      </p>
      <div className="policy-fields">
        <div className="policy-field policy-field-wide">
          <label htmlFor={selectId}>New Owner</label>
          <select
            id={selectId}
            value={userId}
            onChange={(e) => {
              setUserId(e.target.value)
              offer.reset()
            }}
          >
            <option value="">Choose a member…</option>
            {candidates.map((m) => (
              <option key={m.user_id} value={m.user_id}>
                {m.name} · {roleLabel(m.role)}
              </option>
            ))}
          </select>
        </div>
      </div>
      <div className="policy-buttons">
        <button type="submit" className="policy-button" disabled={!userId || offer.isPending}>
          {offer.isPending ? 'Sending…' : 'Offer ownership'}
        </button>
      </div>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
    </form>
  )
}
