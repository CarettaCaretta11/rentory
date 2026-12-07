import { useState, type FormEvent } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import type { components } from '../../api/schema'
import { ReauthCancelled, withReauth } from '../auth/reauth'
import { formatKst } from '../orgs/applications'
import { check, messageOf } from './shared'

/**
 * M11 (RETURN-INSPECT-08, BR-06): factual corrections of a returned unit's collection time or
 * inspection result, with the password and a reason. Every earlier value stays in the list.
 * Owner: Minh (built by Kamran).
 */

type ReturnView = components['schemas']['ReturnView']
type Unit = ReturnView['units'][number]
type Correction = components['schemas']['CorrectionOut']

const FIELD: Record<string, string> = {
  collected_at: 'Collection time',
  inspection_result: 'Inspection result',
}

/** "2026-12-08T13:30:00+09:00" -> "2026-12-08T13:30" in KST, for a datetime-local input. */
function kstInput(iso: string): string {
  return new Date(new Date(iso).getTime() + 9 * 3600_000).toISOString().slice(0, 16)
}

export function CorrectionsList({ corrections }: { corrections: Correction[] }) {
  if (corrections.length === 0) return null
  return (
    <>
      <h2>Corrections</h2>
      <ul className="list">
        {corrections.map((c) => (
          <li key={c.id} className="card">
            <strong>
              {c.asset_number} · {FIELD[c.field]}
            </strong>
            : {c.old_value} → {c.new_value}
            <br />
            <span className="muted">
              {c.reason} · {c.actor_name ?? 'Former operator'} · {formatKst(c.created_at)} KST
            </span>
          </li>
        ))}
      </ul>
    </>
  )
}

export function CorrectUnit(props: {
  providerId: number
  base: string
  reservationId: number
  unit: Unit
}) {
  const { unit } = props
  const qc = useQueryClient()
  const inspected = unit.inspection_result === 'normal' || unit.inspection_result === 'damaged'
  const [open, setOpen] = useState(false)
  const [what, setWhat] = useState<'inspection_result' | 'collected_at'>(
    inspected ? 'inspection_result' : 'collected_at',
  )
  const [at, setAt] = useState(unit.collected_at ? kstInput(unit.collected_at) : '')
  const [reason, setReason] = useState('')
  const [error, setError] = useState('')
  const flipped = unit.inspection_result === 'damaged' ? 'normal' : 'damaged'
  const save = useMutation({
    mutationFn: () =>
      withReauth('loan.correct', `${props.reservationId}:${unit.asset_id}`, () =>
        api.post(`${props.base}/corrections`, {
          asset_id: unit.asset_id,
          reason,
          ...(what === 'collected_at'
            ? { collected_at: `${at}:00+09:00` }
            : { inspection_result: flipped }),
        }),
      ),
    onSuccess: () => {
      setOpen(false)
      setReason('')
      setError('')
      return qc.invalidateQueries({ queryKey: ['provider', props.providerId] })
    },
    onError: (e) => setError(e instanceof ReauthCancelled ? '' : messageOf(e)),
  })

  if (!unit.collected_at) return null
  if (!open) {
    return (
      <div className="actions">
        <button type="button" onClick={() => setOpen(true)}>
          Correct…
        </button>
      </div>
    )
  }
  function submit(e: FormEvent) {
    e.preventDefault()
    save.mutate()
  }
  return (
    <form className="form correction-form" onSubmit={submit} noValidate>
      <div>
        {inspected && (
          <label style={check}>
            <input
              type="radio"
              checked={what === 'inspection_result'}
              onChange={() => setWhat('inspection_result')}
            />{' '}
            Change the result to <strong>{flipped}</strong>
          </label>
        )}
        <label style={check}>
          <input
            type="radio"
            checked={what === 'collected_at'}
            onChange={() => setWhat('collected_at')}
          />{' '}
          Change the collection time
        </label>
      </div>
      {what === 'collected_at' && (
        <label>
          Actually collected at (KST)
          <input
            type="datetime-local"
            step={60}
            value={at}
            onChange={(e) => setAt(e.target.value)}
          />
        </label>
      )}
      <label>
        {what === 'inspection_result' && flipped === 'damaged'
          ? 'Reason: what is damaged (the unit goes Under repair)'
          : 'Reason'}
        <textarea maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} />
      </label>
      <p className="muted">You'll be asked for your password. The old value stays on record.</p>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <div className="actions">
        <button type="submit" disabled={!reason.trim() || save.isPending}>
          {save.isPending ? 'Saving…' : 'Save correction'}
        </button>
        <button type="button" onClick={() => setOpen(false)} disabled={save.isPending}>
          Cancel
        </button>
      </div>
    </form>
  )
}
