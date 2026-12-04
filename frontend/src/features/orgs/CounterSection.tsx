import { useEffect, useState, type FormEvent } from 'react'
import {
  COUNTER_FIELDS,
  COUNTER_LABEL,
  COUNTER_MAX_LENGTH,
  counterSaveErrors,
  EMPTY_COUNTER,
  sameCounter,
  useCounter,
  useSaveCounter,
  validateCounter,
  type Counter,
  type CounterErrors,
  type CounterField,
} from './counter'

const HINT: Record<CounterField, string> = {
  place_name: 'Where borrowers pick up and return items, e.g. "Clubs Union office".',
  location_guidance: 'How to find it, e.g. "Student Center 2F, next to the lounge".',
}

const fieldId = (f: CounterField) => `counter-${f}`

export function CounterSection(props: {
  providerId: number
  canEdit: boolean
  onDirtyChange: (dirty: boolean) => void
}) {
  const counter = useCounter(props.providerId)

  return (
    <section className="policy-section counter-section" aria-labelledby="counter-title">
      <h2 id="counter-title">Counter</h2>
      {counter.isPending && <p>Loading the counter…</p>}
      {counter.isError && counter.data === undefined && (
        <div className="policy-callout policy-callout-error" role="alert">
          <p>Couldn't load the counter. Check your connection, then try again.</p>
          <button type="button" className="policy-button" onClick={() => counter.refetch()}>
            Try again
          </button>
        </div>
      )}
      {counter.data !== undefined &&
        (props.canEdit ? (
          <CounterEditor
            providerId={props.providerId}
            current={counter.data}
            onDirtyChange={props.onDirtyChange}
          />
        ) : (
          <CounterSummary current={counter.data} />
        ))}
    </section>
  )
}

function NotSetNotice({ canEdit }: { canEdit: boolean }) {
  return (
    <div className="policy-callout policy-callout-warning">
      <p>
        No counter is set, so borrowers can't make reservations with this provider yet.
        {canEdit ? ' Set one below.' : ' Ask a Provider Admin to set one.'}
      </p>
    </div>
  )
}

function CounterSummary({ current }: { current: Counter | null }) {
  if (!current) return <NotSetNotice canEdit={false} />
  return (
    <dl className="policy-values">
      {COUNTER_FIELDS.map((f) => (
        <div key={f}>
          <dt>{COUNTER_LABEL[f]}</dt>
          <dd>{current[f]}</dd>
        </div>
      ))}
    </dl>
  )
}

function CounterEditor(props: {
  providerId: number
  current: Counter | null
  onDirtyChange: (dirty: boolean) => void
}) {
  const { onDirtyChange } = props
  const save = useSaveCounter(props.providerId)
  const [baseline, setBaseline] = useState(props.current ?? EMPTY_COUNTER)
  const [form, setForm] = useState(baseline)
  const [submitted, setSubmitted] = useState(false)
  const [serverErrors, setServerErrors] = useState<CounterErrors>({})
  const [generalError, setGeneralError] = useState<string | null>(null)
  const [status, setStatus] = useState('')
  const [changedElsewhere, setChangedElsewhere] = useState(false)
  const [focusRequest, setFocusRequest] = useState<{ field: CounterField } | null>(null)

  const dirty = !sameCounter(form, baseline)
  const saved = props.current ?? EMPTY_COUNTER

  // A value saved elsewhere replaces the fields this admin hasn't edited.
  if (!sameCounter(saved, baseline) && !save.isPending) {
    setBaseline(saved)
    setForm(
      (f) =>
        Object.fromEntries(
          COUNTER_FIELDS.map((k) => [k, f[k].trim() === baseline[k].trim() ? saved[k] : f[k]]),
        ) as Counter,
    )
    if (dirty) setChangedElsewhere(true)
  }

  useEffect(() => onDirtyChange(dirty), [dirty, onDirtyChange])
  useEffect(() => () => onDirtyChange(false), [onDirtyChange])
  useEffect(() => {
    if (focusRequest) document.getElementById(fieldId(focusRequest.field))?.focus()
  }, [focusRequest])

  const clientErrors = validateCounter(form)
  const errorFor = (f: CounterField) => (submitted && clientErrors[f]) || serverErrors[f]

  function update(f: CounterField, value: string) {
    setForm((c) => ({ ...c, [f]: value }))
    setServerErrors((errors) => {
      const rest = { ...errors }
      delete rest[f]
      return rest
    })
    setStatus('')
  }

  function onSubmit(e: FormEvent) {
    e.preventDefault()
    setSubmitted(true)
    setGeneralError(null)
    setStatus('')
    const firstInvalid = COUNTER_FIELDS.find((f) => clientErrors[f])
    if (firstInvalid) {
      setFocusRequest({ field: firstInvalid })
      return
    }
    save.mutate(
      { place_name: form.place_name.trim(), location_guidance: form.location_guidance.trim() },
      {
        onSuccess: (saved) => {
          setBaseline(saved)
          setForm(saved)
          setSubmitted(false)
          setChangedElsewhere(false)
          setStatus('Counter saved.')
        },
        onError: (error) => {
          const { fields, general } = counterSaveErrors(error)
          setServerErrors(fields)
          setGeneralError(general ?? null)
          const firstInvalid = COUNTER_FIELDS.find((f) => fields[f])
          if (firstInvalid) setFocusRequest({ field: firstInvalid })
        },
      },
    )
  }

  function discard() {
    setForm(baseline)
    setServerErrors({})
    setGeneralError(null)
    setSubmitted(false)
    setChangedElsewhere(false)
    setStatus('Changes discarded.')
  }

  return (
    <form className="policy-form counter-form" onSubmit={onSubmit} noValidate aria-label="Counter">
      {!props.current && <NotSetNotice canEdit />}
      {changedElsewhere && (
        <div className="policy-callout policy-callout-warning" role="status">
          <p>
            Someone else changed the counter while you were editing. Fields you didn't edit now show
            their value; your edits are kept until you save or discard them.
          </p>
        </div>
      )}
      <div className="policy-fields">
        {COUNTER_FIELDS.map((f) => {
          const error = errorFor(f)
          return (
            <div className="policy-field" key={f}>
              <label htmlFor={fieldId(f)}>{COUNTER_LABEL[f]}</label>
              <input
                id={fieldId(f)}
                type="text"
                value={form[f]}
                readOnly={save.isPending}
                required
                aria-invalid={error ? true : undefined}
                aria-describedby={`${fieldId(f)}-hint${error ? ` ${fieldId(f)}-error` : ''}`}
                onChange={(e) => update(f, e.target.value)}
              />
              <p className="policy-hint" id={`${fieldId(f)}-hint`}>
                {HINT[f]} Up to {COUNTER_MAX_LENGTH[f]} characters.
              </p>
              {error && (
                <p className="policy-error" id={`${fieldId(f)}-error`}>
                  <span aria-hidden="true">⚠ </span>
                  {error}
                </p>
              )}
            </div>
          )
        })}
      </div>
      <div className="counter-actions">
        <div className="policy-actions-text">
          <p role="status" className="policy-status">
            {status}
          </p>
          {generalError && (
            <p className="error" role="alert">
              {generalError}
            </p>
          )}
        </div>
        <div className="policy-buttons">
          <button
            type="button"
            className="policy-button"
            onClick={discard}
            disabled={!dirty || save.isPending}
          >
            Discard changes
          </button>
          <button
            type="submit"
            className="policy-button policy-button-primary"
            disabled={!dirty || save.isPending}
          >
            {save.isPending ? 'Saving…' : 'Save counter'}
          </button>
        </div>
      </div>
    </form>
  )
}
