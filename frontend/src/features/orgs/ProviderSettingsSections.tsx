import { useId, useState, type FormEvent } from 'react'
import { ReauthCancelled } from '../auth/reauth'
import {
  formatDay,
  settingsError,
  todayKst,
  useAddClosureDay,
  useClosureDays,
  useRemoveClosureDay,
  useSetTwoFactorPolicy,
  useSetVisibility,
  useTwoFactorPolicy,
  useVisibility,
} from './providerSettings'

/**
 * Provider visibility and closure days (S4). Shown on the Lending policy page; staff see them,
 * only the Provider Admin can change them.
 */

export function VisibilitySection({
  providerId,
  canEdit,
}: {
  providerId: number
  canEdit: boolean
}) {
  const visibility = useVisibility(providerId)
  const save = useSetVisibility(providerId)
  const [error, setError] = useState<string | null>(null)
  const v = visibility.data

  function toggle() {
    if (!v) return
    setError(null)
    save.mutate(!v.is_public, {
      onError: (e) => setError(settingsError(e, "the provider's visibility wasn't changed")),
    })
  }

  return (
    <section className="policy-section" aria-labelledby="visibility-title">
      <h2 id="visibility-title">Visibility</h2>
      {visibility.isPending && <p>Loading…</p>}
      {visibility.isError && (
        <div className="policy-callout policy-callout-error" role="alert">
          <p>Couldn't load the visibility setting.</p>
          <button type="button" className="policy-button" onClick={() => visibility.refetch()}>
            Try again
          </button>
        </div>
      )}
      {v && (
        <>
          <p>
            {v.is_public ? (
              <>
                <strong>Public.</strong> Borrowers can find this provider and make reservations.
              </>
            ) : (
              <>
                <strong>Not public.</strong> Borrowers can't find this provider or make new
                reservations. Existing reservations and loans continue as usual.
              </>
            )}
          </p>
          {!v.is_public && v.publish_blockers.length > 0 && (
            <div className="policy-callout policy-callout-warning">
              <p>Before publishing: {v.publish_blockers.join(' ')}</p>
            </div>
          )}
          {canEdit && (
            <div className="policy-buttons">
              <button
                type="button"
                className={v.is_public ? 'policy-button' : 'policy-button policy-button-primary'}
                onClick={toggle}
                disabled={save.isPending || (!v.is_public && v.publish_blockers.length > 0)}
              >
                {save.isPending ? 'Saving…' : v.is_public ? 'Unpublish' : 'Publish'}
              </button>
            </div>
          )}
          {error && (
            <p className="error" role="alert">
              {error}
            </p>
          )}
        </>
      )}
    </section>
  )
}

export function ClosureDaysSection(props: { providerId: number; canEdit: boolean }) {
  const days = useClosureDays(props.providerId)
  const add = useAddClosureDay(props.providerId)
  const remove = useRemoveClosureDay(props.providerId)
  const inputId = useId()
  const [day, setDay] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [status, setStatus] = useState('')
  const [affected, setAffected] = useState<string[]>([])
  const today = todayKst()

  function onAdd(e: FormEvent) {
    e.preventDefault()
    setError(null)
    setStatus('')
    setAffected([])
    if (!day) {
      setError('Pick a day first.')
      return
    }
    add.mutate(day, {
      onSuccess: (added) => {
        setStatus(`${formatDay(added.day)} is now a closure day.`)
        setAffected(added.affected_reservations)
        setDay('')
      },
      onError: (err) => setError(settingsError(err, "the closure day wasn't added")),
    })
  }

  function onRemove(d: string) {
    setError(null)
    setStatus('')
    setAffected([])
    remove.mutate(d, {
      onSuccess: () => setStatus(`The counter is open again on ${formatDay(d)}.`),
      onError: (err) => setError(settingsError(err, "the closure day wasn't removed")),
    })
  }

  const busy = add.isPending || remove.isPending

  return (
    <section className="policy-section" aria-labelledby="closure-title">
      <h2 id="closure-title">Closure days</h2>
      <p className="policy-hint">
        Days the counter is closed even though it's normally open, e.g. holidays or exam weeks.
        Pickups and returns can't be on a closure day; a closed day inside a loan period is fine.
      </p>
      {days.isPending && <p>Loading…</p>}
      {days.isError && (
        <div className="policy-callout policy-callout-error" role="alert">
          <p>Couldn't load the closure days.</p>
          <button type="button" className="policy-button" onClick={() => days.refetch()}>
            Try again
          </button>
        </div>
      )}
      {days.data &&
        (days.data.length === 0 ? (
          <p className="muted">No upcoming closure days.</p>
        ) : (
          <ul className="closure-days">
            {days.data.map((d) => (
              <li key={d}>
                <span>{formatDay(d)}</span>
                {props.canEdit && (
                  <button
                    type="button"
                    className="policy-button"
                    onClick={() => onRemove(d)}
                    disabled={busy}
                    aria-label={`Open again on ${formatDay(d)}`}
                  >
                    Remove
                  </button>
                )}
              </li>
            ))}
          </ul>
        ))}

      {props.canEdit && (
        <form className="policy-form" onSubmit={onAdd} noValidate aria-label="Add a closure day">
          <div className="policy-field">
            <label htmlFor={inputId}>Add a closure day</label>
            <input
              id={inputId}
              type="date"
              min={today}
              value={day}
              onChange={(e) => {
                setDay(e.target.value)
                setError(null)
              }}
            />
          </div>
          <div className="policy-buttons">
            <button type="submit" className="policy-button policy-button-primary" disabled={busy}>
              {add.isPending ? 'Adding…' : 'Add closure day'}
            </button>
          </div>
        </form>
      )}

      <p role="status" className="policy-status">
        {status}
      </p>
      {affected.length > 0 && (
        <div className="policy-callout policy-callout-warning" role="status">
          <p>
            {affected.length === 1 ? 'Reservation' : 'Reservations'} {affected.join(', ')}{' '}
            {affected.length === 1 ? 'has its' : 'have their'} pickup or return on this day. The
            person in charge was notified to cancel and apply again for another day.
          </p>
        </div>
      )}
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
    </section>
  )
}

/**
 * Optional two-factor requirement for the provider's staff (S6). Off by default, because the
 * client wants operators to work without an authenticator app. Only the Provider Admin sees it.
 */
export function TwoFactorSection({ providerId }: { providerId: number }) {
  const policy = useTwoFactorPolicy(providerId, true)
  const save = useSetTwoFactorPolicy(providerId)
  const [error, setError] = useState<string | null>(null)
  const p = policy.data

  function toggle() {
    if (!p) return
    setError(null)
    save.mutate(!p.require, {
      onError: (e) => {
        if (!(e instanceof ReauthCancelled)) {
          setError(settingsError(e, "the two-factor requirement wasn't changed"))
        }
      },
    })
  }

  return (
    <section className="policy-section" aria-labelledby="two-factor-title">
      <h2 id="two-factor-title">Two-factor authentication for staff</h2>
      {policy.isPending && <p>Loading…</p>}
      {policy.isError && (
        <div className="policy-callout policy-callout-error" role="alert">
          <p>Couldn't load this setting.</p>
          <button type="button" className="policy-button" onClick={() => policy.refetch()}>
            Try again
          </button>
        </div>
      )}
      {p && (
        <>
          <p>
            {p.require ? (
              <>
                <strong>Required.</strong> Staff need two-factor authentication on their account to
                use this provider.
              </>
            ) : (
              <>
                <strong>Not required.</strong> Staff can work without an authenticator app. You can
                require it for everyone on the team.
              </>
            )}
          </p>
          {p.staff_without_two_factor.length > 0 && (
            <div className="policy-callout policy-callout-warning">
              <p>
                {p.require
                  ? 'Blocked until they turn it on in their profile: '
                  : 'Without it now: '}
                {p.staff_without_two_factor.join(', ')}.
              </p>
            </div>
          )}
          <div className="policy-buttons">
            <button
              type="button"
              className={p.require ? 'policy-button' : 'policy-button policy-button-primary'}
              onClick={toggle}
              disabled={save.isPending}
            >
              {save.isPending ? 'Saving…' : p.require ? 'Stop requiring it' : 'Require it'}
            </button>
          </div>
          {!p.require && (
            <p className="policy-hint">
              You need two-factor authentication on your own account first. Staff without it are
              told and can't use this provider until they set it up.
            </p>
          )}
          {error && (
            <p className="error" role="alert">
              {error}
            </p>
          )}
        </>
      )}
    </section>
  )
}
