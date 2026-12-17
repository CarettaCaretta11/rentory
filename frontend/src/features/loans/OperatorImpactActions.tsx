import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { api, ApiError } from '../../api/client'
import type { components } from '../../api/schema'
import { usePolling } from '../../api/usePolling'
import { formatKst } from '../orgs/applications'
import ReservationImpactNotice from '../reservations/ReservationImpactNotice'
import { messageOf, toggle } from './shared'
import './OperatorImpactActions.css'

type ImpactView = components['schemas']['ReservationImpactView']
type Action = 'reassign' | 'impact_resolution' | 'general'

function actionError(error: unknown) {
  if (error instanceof ApiError && error.detail && typeof error.detail === 'object') {
    if ('message' in error.detail && typeof error.detail.message === 'string') {
      return error.detail.message
    }
  }
  return messageOf(error)
}

export default function OperatorImpactActions({
  base,
  providerId,
  reservationId,
  children,
}: {
  base: string
  providerId: number
  reservationId: number
  children?: ReactNode
}) {
  const query = useQueryClient()
  const key = ['provider', providerId, 'reservation', reservationId, 'impact']
  const impact = usePolling<ImpactView>(key, `${base}/impact`)
  const [action, setAction] = useState<Action | null>(null)
  const [reason, setReason] = useState('')
  const [selected, setSelected] = useState<number[]>([])
  const [completed, setCompleted] = useState('')
  const dialog = useRef<HTMLDialogElement>(null)
  const submitting = useRef(false)
  useEffect(() => {
    if (action && dialog.current && !dialog.current.open) dialog.current.showModal()
  }, [action])

  const mutation = useMutation({
    mutationFn: (kind: Action) =>
      kind === 'reassign'
        ? api.post<ImpactView>(`${base}/reassign`, { replacement_asset_ids: selected })
        : api.post<ImpactView>(`${base}/cancel`, { reason, intent: kind }),
    onSuccess: (result, kind) => {
      query.setQueryData(key, result)
      setCompleted(kind === 'reassign' ? 'Units reassigned.' : 'Reservation cancelled.')
      dialog.current?.close()
      void query.invalidateQueries({ queryKey: ['provider', providerId] })
      void query.invalidateQueries({ queryKey: ['catalog-browse', 'items'] })
      void query.invalidateQueries({ queryKey: ['catalog-browse', 'item'] })
      void query.invalidateQueries({
        predicate: (entry) =>
          entry.queryKey.includes('borrower-reservation') ||
          entry.queryKey.includes('borrower-reservations'),
      })
    },
    onError: () => void impact.refetch(),
    onSettled: () => {
      submitting.current = false
    },
  })

  function open(kind: Action) {
    mutation.reset()
    setReason('')
    setSelected([])
    setCompleted('')
    setAction(kind)
  }

  const view = impact.data
  if (!view) {
    return (
      <>
        {impact.isError && <p className="error">Could not load reservation actions.</p>}
        {children}
      </>
    )
  }

  const replacementIds = new Set(view.replacement_options.map((option) => option.asset_id))
  const replacementValid =
    view.can_reassign &&
    selected.length === view.replacement_count &&
    selected.every((id) => replacementIds.has(id))

  return (
    <section className="operator-impact" aria-label="Reservation actions">
      {completed && <p role="status">{completed}</p>}
      {view.warning && (
        <div className="card borrower-reservation-details">
          <h2>Reservation impact</h2>
          <ReservationImpactNotice
            warning={view.warning}
            startAt={view.start_at}
            endAt={view.end_at}
          />
          {view.affected_units.length > 0 && (
            <p>Affected units: {view.affected_units.map((unit) => unit.asset_number).join(', ')}</p>
          )}
          <div className="operator-impact-actions">
            {view.can_reassign && (
              <button type="button" className="impact-primary" onClick={() => open('reassign')}>
                Reassign units
              </button>
            )}
            {view.can_cancel_impact && (
              <button
                type="button"
                className="impact-danger"
                onClick={() => open('impact_resolution')}
              >
                Cancel reservation
              </button>
            )}
          </div>
        </div>
      )}
      {children}
      {view.can_cancel && !view.can_cancel_impact && (
        <section className="card">
          <h2>General reservation actions</h2>
          <div className="operator-impact-actions">
            <button type="button" className="impact-danger" onClick={() => open('general')}>
              Cancel reservation
            </button>
          </div>
        </section>
      )}
      {action && (
        <dialog
          ref={dialog}
          className="operator-impact-dialog"
          aria-labelledby="operator-impact-title"
          onClose={() => setAction(null)}
          onCancel={(event) => {
            if (submitting.current) event.preventDefault()
          }}
        >
          <form
            onSubmit={(event) => {
              event.preventDefault()
              const valid =
                action === 'reassign'
                  ? replacementValid
                  : (action === 'general' ? view.can_cancel : view.can_cancel_impact) &&
                    reason.trim().length > 0
              if (!valid || submitting.current) return
              submitting.current = true
              mutation.mutate(action)
            }}
          >
            <h2 id="operator-impact-title">
              {action === 'reassign' ? 'Reassign units' : 'Cancel reservation?'}
            </h2>
            <p>
              {view.reservation_number} · {view.quantity} {view.quantity === 1 ? 'unit' : 'units'}
              <br />
              {formatKst(view.start_at)} to {formatKst(view.end_at)} KST
            </p>
            {action === 'reassign' ? (
              <fieldset disabled={mutation.isPending}>
                <legend>
                  Select {view.replacement_count} replacement units{' '}
                  <span className="impact-required" aria-label="required">
                    *
                  </span>
                </legend>
                <p>The original quantity and booking period will be preserved.</p>
                {view.replacement_options.map((unit) => (
                  <label key={unit.asset_id} className="operator-impact-option">
                    <input
                      type="checkbox"
                      checked={selected.includes(unit.asset_id)}
                      onChange={() => setSelected((ids) => toggle(ids, unit.asset_id))}
                    />
                    {unit.asset_number}
                  </label>
                ))}
                {selected.some((id) => !replacementIds.has(id)) && (
                  <button
                    type="button"
                    onClick={() => setSelected((ids) => ids.filter((id) => replacementIds.has(id)))}
                  >
                    Clear unavailable selections
                  </button>
                )}
                {!view.can_reassign && <p>No complete replacement is currently available.</p>}
              </fieldset>
            ) : (
              <>
                <p>
                  This cancels the entire reservation, releases all assigned units, and notifies the
                  person in charge. It cannot be undone.
                </p>
                <label>
                  <span>
                    Reason{' '}
                    <span className="impact-required" aria-hidden="true">
                      *
                    </span>
                  </span>
                  <textarea
                    required
                    maxLength={1000}
                    rows={3}
                    value={reason}
                    disabled={mutation.isPending}
                    onChange={(event) => setReason(event.target.value)}
                  />
                </label>
              </>
            )}
            {mutation.error && (
              <p role="alert" className="error">
                {actionError(mutation.error)}
              </p>
            )}
            <footer className="operator-impact-actions">
              <button
                type="button"
                disabled={mutation.isPending}
                onClick={() => dialog.current?.close()}
              >
                {action === 'reassign' ? 'Keep current assignments' : 'Keep reservation'}
              </button>
              <button
                type="submit"
                className={action === 'reassign' ? 'impact-primary' : 'impact-danger'}
                disabled={
                  mutation.isPending ||
                  (action === 'reassign'
                    ? !replacementValid
                    : !reason.trim() ||
                      !(action === 'general' ? view.can_cancel : view.can_cancel_impact))
                }
              >
                {mutation.isPending
                  ? 'Saving…'
                  : action === 'reassign'
                    ? 'Confirm reassignment'
                    : 'Cancel reservation'}
              </button>
            </footer>
          </form>
        </dialog>
      )}
    </section>
  )
}
