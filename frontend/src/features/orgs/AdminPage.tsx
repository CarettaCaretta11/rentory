import { useState } from 'react'
import { useMe } from '../auth/useMe'
import {
  errorsByField,
  formatKst,
  useReviewDecision,
  useReviewQueue,
  type ApplicationForReview,
  type ApplicationStatus,
} from './applications'

const STATUSES: ApplicationStatus[] = ['pending', 'approved', 'rejected', 'cancelled']

export default function AdminPage() {
  const me = useMe()
  const [status, setStatus] = useState<ApplicationStatus>('pending')
  const queue = useReviewQueue(status)

  if (!me.data?.is_platform_admin) return <p>This page is for Platform Admins.</p>

  return (
    <div>
      <h1>Platform admin</h1>
      <h2>Organization applications</h2>
      <div className="tabs" role="tablist">
        {STATUSES.map((s) => (
          <button
            key={s}
            role="tab"
            aria-selected={s === status}
            className={s === status ? 'tab active' : 'tab'}
            onClick={() => setStatus(s)}
          >
            {s}
          </button>
        ))}
      </div>
      {queue.isPending && <p>Loading…</p>}
      {queue.isError && <p className="error">Couldn't load applications.</p>}
      {queue.data?.length === 0 && <p className="muted">No {status} applications.</p>}
      <ul className="list">
        {queue.data?.map((a) => (
          <ReviewCard key={a.id} application={a} />
        ))}
      </ul>
    </div>
  )
}

function ReviewCard({ application: a }: { application: ApplicationForReview }) {
  const decide = useReviewDecision()
  const [rejecting, setRejecting] = useState(false)
  const [reason, setReason] = useState('')
  const { fields, general } = errorsByField(decide.error)

  return (
    <li className="card">
      <strong>{a.name}</strong>
      <span className="badge">{a.kind === 'group' ? 'Group' : 'Provider'}</span>
      <p>{a.description}</p>
      <div className="muted">
        Applicant: {a.applicant.name} · {a.applicant.email} · submitted {formatKst(a.created_at)}
      </div>
      {a.rejection_reason && <div>Rejection reason: {a.rejection_reason}</div>}
      {general && <p className="error">{general}</p>}

      {a.status === 'pending' && !rejecting && (
        <div className="actions">
          <button
            disabled={decide.isPending}
            onClick={() => decide.mutate({ id: a.id, approve: true })}
          >
            Approve
          </button>
          <button disabled={decide.isPending} onClick={() => setRejecting(true)}>
            Reject…
          </button>
        </div>
      )}
      {a.status === 'pending' && rejecting && (
        <form
          className="form"
          onSubmit={(e) => {
            e.preventDefault()
            decide.mutate({ id: a.id, reason })
          }}
        >
          <label>
            Reason (shown to the applicant)
            <textarea
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              required
              maxLength={500}
              rows={2}
              aria-invalid={!!fields.reason}
            />
            {fields.reason && <span className="error">{fields.reason}</span>}
          </label>
          <div className="actions">
            <button type="submit" disabled={decide.isPending}>
              Confirm rejection
            </button>
            <button type="button" className="link" onClick={() => setRejecting(false)}>
              Back
            </button>
          </div>
        </form>
      )}
    </li>
  )
}
