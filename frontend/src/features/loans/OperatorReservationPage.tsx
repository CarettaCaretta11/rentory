import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { Link, useParams } from 'react-router'
import { api } from '../../api/client'
import type { components } from '../../api/schema'
import { usePolling } from '../../api/usePolling'
import { formatKst } from '../orgs/applications'
import { BrowseIcon } from '../catalog/BrowseCatalogFields'
import { CorrectUnit, CorrectionsList } from './Corrections'
import OperatorImpactActions from './OperatorImpactActions'
import ReservationStatusPill from '../reservations/ReservationStatusPill'
import '../reservations/BorrowerReservations.css'
import { STATE, check, messageOf, operatorTasksPath, thumb, toggle } from './shared'

/**
 * M6: one reservation at the counter. Review (M2), hand over (M3), decide an extension (M9), then
 * collect and inspect the returned units (M5). Polls every 30 s (INT-COMM-06); the server
 * re-checks every rule. Owner: Minh.
 */

type PickupView = components['schemas']['PickupView']
type ReturnView = components['schemas']['ReturnView']
type ExtensionView = components['schemas']['ExtensionView']
type Unit = ReturnView['units'][number]
type Request = ReturnView['requests'][number]
type Ctx = { providerId: number; base: string }

const PICKED_UP = [
  'on_loan',
  'partially_returned',
  'awaiting_inspection',
  'returned',
  'closed_including_loss',
]
const UNCOLLECTED = ['on_loan', 'awaiting_online_confirmation']

/** An action that refreshes everything of this provider (task list included) when it works. */
function useAction<T = void>(ctx: Ctx, fn: (v: T) => Promise<unknown>, done?: () => void) {
  const client = useQueryClient()
  const [error, setError] = useState('')
  const m = useMutation({
    mutationFn: fn,
    onSuccess: () => {
      setError('')
      done?.()
      return client.invalidateQueries({ queryKey: ['provider', ctx.providerId] })
    },
    onError: (e) => setError(messageOf(e)),
  })
  return { run: m.mutate, busy: m.isPending, error }
}

function Problem({ text }: { text: string }) {
  return text ? (
    <p className="error" role="alert">
      {text}
    </p>
  ) : null
}

function Review({ ctx }: { ctx: Ctx }) {
  const [reason, setReason] = useState('')
  const approve = useAction(ctx, () => api.post(`${ctx.base}/approve`))
  const reject = useAction(ctx, () => api.post(`${ctx.base}/reject`, { reason }))
  return (
    <section className="card form">
      <h2>Review</h2>
      <div className="actions">
        <button
          type="button"
          className="primary-button"
          disabled={approve.busy}
          onClick={() => approve.run()}
        >
          Approve
        </button>
      </div>
      <label>
        Reason for rejecting
        <textarea maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} />
      </label>
      <div className="actions">
        <button type="button" disabled={!reason.trim() || reject.busy} onClick={() => reject.run()}>
          Reject
        </button>
      </div>
      <Problem text={approve.error || reject.error} />
    </section>
  )
}

function Pickup({ ctx, view }: { ctx: Ctx; view: PickupView }) {
  const [recipient, setRecipient] = useState(0)
  const [units, setUnits] = useState(view.units.map((u) => u.asset_id))
  const [comment, setComment] = useState('')
  const go = useAction(ctx, () =>
    api.post(`${ctx.base}/pickup`, { recipient_id: recipient, asset_ids: units, comment }),
  )
  const unitBox = (u: PickupView['units'][number]) => (
    <label key={u.asset_id} style={check}>
      <input
        type="checkbox"
        checked={units.includes(u.asset_id)}
        onChange={() => setUnits((s) => toggle(s, u.asset_id))}
      />{' '}
      {u.asset_number}
      {u.problem && <span className="error"> ({u.problem})</span>}
    </label>
  )
  function submit(e: FormEvent) {
    e.preventDefault()
    go.run()
  }
  return (
    <form className="card form" onSubmit={submit} noValidate>
      {view.window_error && <p className="error">{view.window_error}</p>}
      <label>
        Who is picking up
        <select value={recipient} onChange={(e) => setRecipient(Number(e.target.value))}>
          <option value={0}>Choose…</option>
          {view.recipients.map((p) => (
            <option key={p.user_id} value={p.user_id}>
              {p.name}
            </option>
          ))}
        </select>
      </label>
      <fieldset>
        <legend>Reserved units</legend>
        {view.units.map(unitBox)}
      </fieldset>
      {view.swap_candidates.length > 0 && (
        <fieldset>
          <legend>Swap in instead (untick the unit it replaces)</legend>
          {view.swap_candidates.map(unitBox)}
        </fieldset>
      )}
      <label>
        Comment (needed for a swap, fewer units or a warning)
        <textarea maxLength={1000} value={comment} onChange={(e) => setComment(e.target.value)} />
      </label>
      <Problem text={go.error} />
      <div className="actions">
        <button
          type="submit"
          disabled={!recipient || units.length === 0 || !!view.window_error || go.busy}
        >
          Hand over
        </button>
      </div>
    </form>
  )
}

/** M9: a pending extension request. Approving re-checks every rule and the bookings. */
function Extension({ ctx, queryKey }: { ctx: Ctx; queryKey: unknown[] }) {
  const view = usePolling<ExtensionView>(queryKey, `${ctx.base}/extension`)
  const [reason, setReason] = useState('')
  const q = view.data?.requests.find((x) => x.status === 'pending')
  const url = `${ctx.base}/extension-requests/${q?.id}`
  const approve = useAction(ctx, () => api.post(`${url}/approve`))
  const reject = useAction(ctx, () => api.post(`${url}/reject`, { reason }))
  if (!q) return null
  return (
    <section className="card form">
      <h2>Extension request</h2>
      <p>
        Return by {formatKst(q.new_end_at)} KST instead of {formatKst(q.old_end_at)} KST
      </p>
      <p className="muted">
        Sent {formatKst(q.created_at)} KST. It expires at the current deadline. Approving checks
        that nobody has booked these units for the extra time.
      </p>
      <div className="actions">
        <button
          type="button"
          className="primary-button"
          disabled={approve.busy}
          onClick={() => approve.run()}
        >
          Approve
        </button>
      </div>
      <label>
        Reason for rejecting
        <textarea maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} />
      </label>
      <div className="actions">
        <button type="button" disabled={!reason.trim() || reject.busy} onClick={() => reject.run()}>
          Reject
        </button>
      </div>
      <Problem text={approve.error || reject.error} />
    </section>
  )
}

function OnlineRequest({
  ctx,
  q,
  numberOf,
}: {
  ctx: Ctx
  q: Request
  numberOf: Map<number, string>
}) {
  const [reason, setReason] = useState('')
  const reject = useAction(ctx, () =>
    api.post(`${ctx.base}/return-requests/${q.id}/reject`, { reason }),
  )
  const open = q.assets.filter((a) => a.outcome === null)
  return (
    <section className="card form">
      <h2>Online return request</h2>
      <p>
        {open.map((a) => numberOf.get(a.asset_id)).join(', ')} · sent {formatKst(q.created_at)} KST
      </p>
      {q.description && <p className="muted">{q.description}</p>}
      <div>
        {q.photos.map((p) => (
          <a key={p.id} href={p.url} target="_blank" rel="noreferrer">
            <img src={p.url} alt={`Return photo ${p.id}`} style={thumb} />
          </a>
        ))}
      </div>
      <p className="muted">Photos aren't a return. Collect the units below when they arrive.</p>
      <label>
        Can't confirm it? Reason for rejecting
        <textarea maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} />
      </label>
      <Problem text={reject.error} />
      <div className="actions">
        <button type="button" disabled={!reason.trim() || reject.busy} onClick={() => reject.run()}>
          Reject request
        </button>
      </div>
    </section>
  )
}

function Collect({
  ctx,
  units,
  returners,
}: {
  ctx: Ctx
  units: Unit[]
  returners: ReturnView['returners']
}) {
  const [selected, setSelected] = useState<number[]>([])
  const [returnedBy, setReturnedBy] = useState(0)
  const [at, setAt] = useState('') // KST wall time from <input type="datetime-local">
  const [comment, setComment] = useState('')
  const go = useAction(
    ctx,
    () =>
      api.post(`${ctx.base}/collect`, {
        asset_ids: selected,
        returned_by_id: returnedBy || null,
        collected_at: at ? `${at}:00+09:00` : null,
        comment,
      }),
    () => setSelected([]),
  )
  function submit(e: FormEvent) {
    e.preventDefault()
    go.run()
  }
  return (
    <form className="card form" onSubmit={submit} noValidate>
      <h2>Collect</h2>
      <fieldset>
        <legend>Units you received</legend>
        {units.map((u) => (
          <label key={u.asset_id} style={check}>
            <input
              type="checkbox"
              checked={selected.includes(u.asset_id)}
              onChange={() => setSelected((s) => toggle(s, u.asset_id))}
            />{' '}
            {u.asset_number}
          </label>
        ))}
      </fieldset>
      <label>
        Brought back by (optional)
        <select value={returnedBy} onChange={(e) => setReturnedBy(Number(e.target.value))}>
          <option value={0}>Not recorded</option>
          {returners.map((p) => (
            <option key={p.user_id} value={p.user_id}>
              {p.name}
            </option>
          ))}
        </select>
      </label>
      <label>
        Received at, KST (leave empty for now)
        <input type="datetime-local" value={at} onChange={(e) => setAt(e.target.value)} />
      </label>
      <label>
        Comment (optional)
        <textarea maxLength={1000} value={comment} onChange={(e) => setComment(e.target.value)} />
      </label>
      <Problem text={go.error} />
      <div className="actions">
        <button type="submit" disabled={selected.length === 0 || go.busy}>
          Mark as collected
        </button>
      </div>
    </form>
  )
}

function Inspect({ ctx, unit }: { ctx: Ctx; unit: Unit }) {
  const [damaged, setDamaged] = useState(false)
  const [reason, setReason] = useState('')
  const [photos, setPhotos] = useState<File[]>([])
  const [comment, setComment] = useState('')
  const go = useAction(ctx, () => {
    const data = new FormData()
    data.set('result', damaged ? 'damaged' : 'normal')
    data.set('reason', damaged ? reason : '')
    data.set('comment', comment)
    photos.forEach((p) => data.append('photos', p))
    return api.post(`${ctx.base}/assets/${unit.asset_id}/inspect`, data)
  })
  function submit(e: FormEvent) {
    e.preventDefault()
    go.run()
  }
  return (
    <form className="card form" onSubmit={submit} noValidate>
      <h2>Inspect {unit.asset_number}</h2>
      {unit.collected_at && <p className="muted">Collected {formatKst(unit.collected_at)} KST</p>}
      <div>
        <label style={check}>
          <input type="radio" checked={!damaged} onChange={() => setDamaged(false)} /> Normal
        </label>
        <label style={check}>
          <input type="radio" checked={damaged} onChange={() => setDamaged(true)} /> Damaged
        </label>
      </div>
      {damaged && (
        <label>
          What is damaged
          <textarea maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} />
        </label>
      )}
      <label>
        Photos ({damaged ? '1-5 needed unless the online request has some' : 'optional'})
        <input
          type="file"
          accept="image/jpeg,image/png,image/webp"
          multiple
          onChange={(e) => setPhotos([...(e.target.files ?? [])].slice(0, 5))}
        />
      </label>
      <label>
        Comment (optional)
        <textarea maxLength={1000} value={comment} onChange={(e) => setComment(e.target.value)} />
      </label>
      <Problem text={go.error} />
      <div className="actions">
        <button type="submit" disabled={(damaged && !reason.trim()) || go.busy}>
          Save inspection
        </button>
      </div>
    </form>
  )
}

function Returns({ ctx, queryKey }: { ctx: Ctx; queryKey: unknown[] }) {
  const view = usePolling<ReturnView>(queryKey, `${ctx.base}/return`)
  if (view.isPending) return <p>Loading…</p>
  if (view.isError) return <p className="error">{messageOf(view.error)}</p>
  const v = view.data
  const numberOf = new Map(v.units.map((u) => [u.asset_id, u.asset_number]))
  const open = v.requests.filter((q) => q.assets.some((a) => a.outcome === null))
  const uncollected = v.units.filter((u) => UNCOLLECTED.includes(u.state))
  return (
    <>
      <h2>Units</h2>
      <ul className="list">
        {v.units.map((u) => (
          <li key={u.asset_id} className="card">
            {u.asset_number}: {STATE[u.state]}
            {u.inspection_reason && <span className="muted"> · {u.inspection_reason}</span>}
            {u.inspection_photos.map((p) => (
              <a key={p.id} href={p.url} target="_blank" rel="noreferrer">
                <img src={p.url} alt={`Inspection photo ${p.id}`} style={thumb} />
              </a>
            ))}{' '}
            <CorrectUnit
              providerId={ctx.providerId}
              base={ctx.base}
              reservationId={v.reservation_id}
              unit={u}
            />
          </li>
        ))}
      </ul>
      <CorrectionsList corrections={v.corrections ?? []} />
      {open.map((q) => (
        <OnlineRequest key={q.id} ctx={ctx} q={q} numberOf={numberOf} />
      ))}
      {uncollected.length > 0 && <Collect ctx={ctx} units={uncollected} returners={v.returners} />}
      {v.units
        .filter((u) => u.state === 'awaiting_inspection')
        .map((u) => (
          <Inspect key={u.asset_id} ctx={ctx} unit={u} />
        ))}
    </>
  )
}

export default function OperatorReservationPage() {
  const params = useParams()
  const providerId = Number(params.providerId)
  const reservationId = Number(params.reservationId)
  const ctx = { providerId, base: `/providers/${providerId}/reservations/${reservationId}` }
  const key = ['provider', providerId, 'reservation', reservationId]
  const pickup = usePolling<PickupView>([...key, 'pickup'], `${ctx.base}/pickup`)

  if (pickup.isPending) return <div className="page narrow">Loading…</div>
  if (pickup.isError) {
    return (
      <div className="page narrow">
        <p className="error">{messageOf(pickup.error)}</p>
      </div>
    )
  }
  const r = pickup.data.reservation
  return (
    <div className="page operator-reservation">
      <p>
        <Link className="browse-back-link" to={operatorTasksPath(providerId)}>
          <BrowseIcon name="left" /> Tasks
        </Link>
      </p>
      <div className="operator-impact-heading">
        <h1>{r.number}</h1>
        <ReservationStatusPill status={r.status} />
      </div>
      <section className="card borrower-reservation-details" aria-labelledby="operator-summary">
        <h2 id="operator-summary">Reservation summary</h2>
        <dl>
          <dt>Item</dt>
          <dd>{r.item_name_snapshot}</dd>
          <dt>Quantity</dt>
          <dd>
            {r.quantity} {r.quantity === 1 ? 'unit' : 'units'}
          </dd>
          <dt>Borrower organization</dt>
          <dd>{pickup.data.borrower_name ?? 'Unavailable'}</dd>
          <dt>Scheduled pickup</dt>
          <dd>
            <time dateTime={r.start_at}>{formatKst(r.start_at)} KST</time>
          </dd>
          <dt>Scheduled return</dt>
          <dd>
            <time dateTime={r.end_at}>{formatKst(r.end_at)} KST</time>
          </dd>
          <dt>Borrowing purpose</dt>
          <dd>{r.purpose || 'Not provided'}</dd>
        </dl>
      </section>
      <OperatorImpactActions
        key={ctx.base}
        base={ctx.base}
        providerId={providerId}
        reservationId={reservationId}
      >
        {r.status === 'pending_approval' && <Review ctx={ctx} />}
      </OperatorImpactActions>
      {r.status === 'confirmed' && (
        <details
          className="card operator-handover"
          open={!pickup.data.window_error?.startsWith('Pickup opens at ')}
        >
          <summary>
            <strong>Pickup and handover</strong>
            {pickup.data.window_error?.startsWith('Pickup opens at ') && (
              <span className="muted"> · Opens {formatKst(r.start_at)} KST</span>
            )}
          </summary>
          <Pickup
            key={pickup.data.units
              .map((unit) => unit.asset_id)
              .sort()
              .join(',')}
            ctx={ctx}
            view={pickup.data}
          />
        </details>
      )}
      {['on_loan', 'partially_returned'].includes(r.status) && (
        <Extension ctx={ctx} queryKey={[...key, 'extension']} />
      )}
      {PICKED_UP.includes(r.status) && <Returns ctx={ctx} queryKey={[...key, 'return']} />}
    </div>
  )
}
