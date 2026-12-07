import { useId, useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from '../../api/client'
import type { components } from '../../api/schema'
import { ReauthCancelled, withReauth } from '../auth/reauth'

/**
 * S8 (BR-ORG-01, ORG-MANAGE-07, ORG-PROVIDER-07): close a group (its Owner) or a provider (its
 * Provider Admin). Shows what blocks it and what it cancels, then asks for the reason, the name
 * typed as confirmation, and the password. Owner: Son (built by Kamran).
 */

type Check = components['schemas']['TerminationCheck']
type Result = components['schemas']['TerminationOut']

export function CloseOrganization(props: {
  kind: 'group' | 'provider'
  orgId: number
  name: string
}) {
  const qc = useQueryClient()
  const base = props.kind === 'group' ? `/orgs/${props.orgId}` : `/providers/${props.orgId}`
  const reasonId = useId()
  const nameId = useId()
  const [open, setOpen] = useState(false)
  const [reason, setReason] = useState('')
  const [typed, setTyped] = useState('')
  const [error, setError] = useState('')
  const [done, setDone] = useState<Result | null>(null)
  const check = useQuery({
    queryKey: ['termination-check', props.kind, props.orgId],
    queryFn: ({ signal }) => api.get<Check>(`${base}/termination-check`, { signal }),
    enabled: open,
  })
  const close = useMutation({
    mutationFn: () =>
      withReauth('org.terminate', String(props.orgId), () =>
        api.post<Result>(`${base}/terminate`, { reason, confirm_name: typed }),
      ),
    onSuccess: (result) => {
      // Keep this message up; the organization list refreshes when they click "Done".
      setDone(result)
      setError('')
    },
    onError: (e) => {
      if (e instanceof ReauthCancelled) return
      setError(
        e instanceof ApiError && typeof e.detail === 'string'
          ? e.detail
          : "It wasn't closed. Please try again.",
      )
      void check.refetch()
    },
  })
  const what = props.kind === 'group' ? 'organization' : 'provider'

  if (done) {
    return (
      <section className="policy-section" aria-labelledby="close-title">
        <h2 id="close-title">Closed</h2>
        <p role="status">
          {props.name} is closed.{' '}
          {done.cancelled.length > 0
            ? `Cancelled before pickup: ${done.cancelled.join(', ')}.`
            : 'No reservations needed cancelling.'}
        </p>
        <button
          type="button"
          className="policy-button"
          onClick={() => void qc.invalidateQueries({ queryKey: ['orgs', 'mine'] })}
        >
          Done
        </button>
      </section>
    )
  }

  function submit(e: FormEvent) {
    e.preventDefault()
    close.mutate()
  }
  const blocking = check.data?.blocking ?? []
  return (
    <section className="policy-section danger-zone" aria-labelledby="close-title">
      <h2 id="close-title">Close this {what}</h2>
      <p className="policy-hint">
        Closing {props.name} can&apos;t be undone.{' '}
        {props.kind === 'group'
          ? 'Members lose access, and pending invitations and ownership offers end.'
          : 'It disappears from browsing and nobody can reserve from it any more.'}{' '}
        Reservations not picked up yet are cancelled. It can&apos;t be closed while items are still
        out.
      </p>
      {!open ? (
        <button type="button" className="policy-button" onClick={() => setOpen(true)}>
          Close {props.name}…
        </button>
      ) : (
        <form className="policy-form" onSubmit={submit} noValidate>
          {check.isPending && <p>Checking…</p>}
          {check.data && blocking.length > 0 && (
            <div className="policy-callout policy-callout-error" role="alert">
              <p>
                Items are still out on {blocking.join(', ')}. Close it after they are returned and
                inspected.
              </p>
            </div>
          )}
          {check.data && blocking.length === 0 && (
            <>
              <p>
                {check.data.will_cancel.length > 0
                  ? `This cancels ${check.data.will_cancel.join(', ')} and tells their person in charge.`
                  : 'No reservations will be cancelled.'}
              </p>
              <div className="policy-field">
                <label htmlFor={reasonId}>Reason (1-500 characters)</label>
                <textarea
                  id={reasonId}
                  maxLength={500}
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                />
              </div>
              <div className="policy-field">
                <label htmlFor={nameId}>
                  Type <strong>{props.name}</strong> to confirm
                </label>
                <input id={nameId} value={typed} onChange={(e) => setTyped(e.target.value)} />
              </div>
            </>
          )}
          {error && (
            <p className="error" role="alert">
              {error}
            </p>
          )}
          <div className="policy-buttons">
            <button
              type="submit"
              className="policy-button policy-button-danger"
              disabled={
                blocking.length > 0 ||
                !check.data ||
                !reason.trim() ||
                typed.trim() !== props.name ||
                close.isPending
              }
            >
              {close.isPending ? 'Closing…' : `Close ${what}`}
            </button>
            <button
              type="button"
              className="policy-button"
              onClick={() => setOpen(false)}
              disabled={close.isPending}
            >
              Cancel
            </button>
          </div>
        </form>
      )}
    </section>
  )
}
