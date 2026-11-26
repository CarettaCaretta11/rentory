import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useState, type FormEvent } from 'react'
import {
  errorsByField,
  formatKst,
  useCancelApplication,
  useMyApplications,
  useSubmitApplication,
  type Application,
  type ApplicationInput,
} from './applications'

const KIND_LABEL = { group: 'Group (club, lab…)', provider: 'Provider (lends items)' } as const

export function ApplyForOrgForm() {
  const submit = useSubmitApplication()
  const [kind, setKind] = useState<ApplicationInput['kind']>('group')
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const { fields, general } = errorsByField(submit.error)

  function onSubmit(e: FormEvent) {
    e.preventDefault()
    submit.mutate(
      { kind, name, description },
      {
        onSuccess: () => {
          setName('')
          setDescription('')
        },
      },
    )
  }

  return (
    <form className="card form" onSubmit={onSubmit}>
      <h2>Apply for a new organization</h2>
      <p className="muted">A Platform Admin reviews every application.</p>
      <label>
        Type
        <select value={kind} onChange={(e) => setKind(e.target.value as typeof kind)}>
          {Object.entries(KIND_LABEL).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </label>
      <label>
        Name
        <input
          value={name}
          onChange={(e) => setName(e.target.value)}
          required
          maxLength={50}
          aria-invalid={!!fields.name}
        />
        {fields.name && <span className="error">{fields.name}</span>}
      </label>
      <label>
        Description
        <textarea
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          required
          maxLength={1000}
          rows={3}
          aria-invalid={!!fields.description}
        />
        {fields.description && <span className="error">{fields.description}</span>}
      </label>
      {general && <p className="error">{general}</p>}
      {submit.isSuccess && <p>Application submitted. You'll be notified of the result.</p>}
      <button type="submit" disabled={submit.isPending}>
        {submit.isPending ? 'Submitting…' : 'Submit application'}
      </button>
    </form>
  )
}

export function MyApplications() {
  const applications = useMyApplications()
  const cancel = useCancelApplication()
  const qc = useQueryClient()
  const approvedIds = (applications.data ?? [])
    .filter((a) => a.status === 'approved')
    .map((a) => a.id)
    .join(',')

  useEffect(() => {
    if (approvedIds) qc.invalidateQueries({ queryKey: ['orgs', 'mine'] })
  }, [approvedIds, qc])

  if (applications.isPending) return <p>Loading applications…</p>
  if (applications.isError) return <p className="error">Couldn't load your applications.</p>
  if (applications.data.length === 0) return null

  return (
    <section>
      <h2>My applications</h2>
      {cancel.isError && <p className="error">{errorsByField(cancel.error).general}</p>}
      <ul className="list">
        {applications.data.map((a) => (
          <ApplicationRow
            key={a.id}
            application={a}
            onCancel={() => cancel.mutate(a.id)}
            cancelling={cancel.isPending && cancel.variables === a.id}
          />
        ))}
      </ul>
    </section>
  )
}

function ApplicationRow(props: {
  application: Application
  onCancel: () => void
  cancelling: boolean
}) {
  const a = props.application
  return (
    <li className="card">
      <strong>{a.name}</strong>
      <span className="badge">{a.kind === 'group' ? 'Group' : 'Provider'}</span>
      <span className={`badge status-${a.status}`}>{a.status}</span>
      <div className="muted">Submitted {formatKst(a.created_at)}</div>
      {a.rejection_reason && <div>Reason: {a.rejection_reason}</div>}
      {a.status === 'pending' && (
        <button className="link" onClick={props.onCancel} disabled={props.cancelling}>
          {props.cancelling ? 'Cancelling…' : 'Cancel application'}
        </button>
      )}
    </li>
  )
}
