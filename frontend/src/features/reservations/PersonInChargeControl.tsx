import { useId, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from '../../api/client'
import type { components } from '../../api/schema'
import { orgKey } from '../orgs/orgScope'
import type { BorrowerBooking } from './borrowerReservations'

/**
 * L10 (RES-REQUEST-08, BR-RES-03): the Owner, an Admin or the current person in charge hands an
 * open reservation to another active Owner, Admin or Editor. Owner: Lull (built by Kamran).
 */

type Candidate = components['schemas']['ChargeCandidate']

const ROLE_LABEL: Record<string, string> = { owner: 'Owner', admin: 'Admin', editor: 'Editor' }

export default function PersonInChargeControl(props: {
  orgId: number
  path: string
  reservation: BorrowerBooking
}) {
  const qc = useQueryClient()
  const selectId = useId()
  const [open, setOpen] = useState(false)
  const [chosen, setChosen] = useState<number | ''>('')
  const [message, setMessage] = useState('')
  const candidates = useQuery({
    queryKey: orgKey(props.orgId, 'charge-candidates', props.reservation.id),
    queryFn: ({ signal }) =>
      api.get<Candidate[]>(`${props.path}/person-in-charge/candidates`, { signal }),
    enabled: open,
  })
  const save = useMutation({
    mutationFn: (userId: number) =>
      api.put<BorrowerBooking>(`${props.path}/person-in-charge`, { user_id: userId }),
    onSuccess: (updated) => {
      setMessage(`${updated.person_in_charge_name} is now in charge and was notified.`)
      setOpen(false)
      setChosen('')
      void qc.invalidateQueries({ queryKey: orgKey(props.orgId, 'borrower-reservation') })
    },
  })

  if (!open) {
    return (
      <>
        {props.reservation.can_change_person_in_charge && (
          <button
            type="button"
            className="link-button"
            onClick={() => {
              setMessage('')
              setOpen(true)
            }}
          >
            Change
          </button>
        )}
        {message && (
          <p role="status" className="muted">
            {message}
          </p>
        )}
      </>
    )
  }

  const others = (candidates.data ?? []).filter((c) => !c.is_current)
  const error =
    save.error instanceof ApiError && typeof save.error.detail === 'string'
      ? save.error.detail
      : save.error
        ? "The change wasn't saved. Please try again."
        : null

  return (
    <form
      className="person-in-charge-form"
      onSubmit={(e) => {
        e.preventDefault()
        if (chosen !== '') save.mutate(chosen)
      }}
    >
      {candidates.isPending && <p>Loading members…</p>}
      {candidates.isError && <p className="error">Couldn&apos;t load the members.</p>}
      {candidates.data && others.length === 0 && (
        <p className="muted">There is no other Owner, Admin or Editor to hand it to.</p>
      )}
      {others.length > 0 && (
        <>
          <label htmlFor={selectId}>New person in charge</label>{' '}
          <select
            id={selectId}
            value={chosen}
            onChange={(e) => setChosen(e.target.value ? Number(e.target.value) : '')}
          >
            <option value="">Choose a member…</option>
            {others.map((c) => (
              <option key={c.user_id} value={c.user_id}>
                {c.name} · {ROLE_LABEL[c.role] ?? c.role}
              </option>
            ))}
          </select>{' '}
          <button type="submit" disabled={chosen === '' || save.isPending}>
            {save.isPending ? 'Saving…' : 'Save'}
          </button>{' '}
        </>
      )}
      <button type="button" onClick={() => setOpen(false)} disabled={save.isPending}>
        Cancel
      </button>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
    </form>
  )
}
