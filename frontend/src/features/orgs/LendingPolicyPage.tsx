import {
  useEffect,
  useId,
  useRef,
  useState,
  type FormEvent,
  type MouseEvent,
  type ReactNode,
} from 'react'
import { useLocation, useSearchParams } from 'react-router'
import { formatKst } from './applications'
import { CounterSection } from './CounterSection'
import { ClosureDaysSection, TwoFactorSection, VisibilitySection } from './ProviderSettingsSections'
import { StaffSection } from './StaffSection'
import { CloseOrganization } from './CloseOrganization'
import { useUnsavedChangesGuard } from './leaveGuard'
import {
  changedFields,
  FIELD_LABEL,
  formatFormValue,
  formatHours,
  formatValue,
  HALF_HOURS,
  POLICY_FIELDS,
  samePolicy,
  saveErrors,
  toForm,
  toRequest,
  useLendingPolicy,
  usePolicyHistory,
  useSavePolicy,
  validatePolicy,
  WEEKDAY_NAMES,
  WEEKDAYS,
  conflictOf,
  type PolicyErrors,
  type PolicyField,
  type PolicyForm,
  type PolicyVersion,
} from './lendingPolicy'
import { useActiveOrg } from './orgScope'
import { roleLabel, type MyOrg } from './useMyOrgs'

const HINT: Record<PolicyField, string> = {
  max_period_minutes: 'Longest period a reservation can be requested for. Default 168 h.',
  min_lead_minutes:
    'How long before its start a reservation must be submitted. At least 1 h. Default 1 h.',
  advance_limit_minutes:
    'How far ahead a reservation can start. At least the minimum lead time. Default 720 h.',
  max_quantity_per_reservation: 'Most units of one item in a single reservation. Default 5.',
  max_active_reservations_per_org:
    'Pending, confirmed and not-yet-returned reservations one borrower organization can hold with this provider at once. Default 5.',
  operating_weekdays:
    'Reservations start and end on these days; days in between may be closed. Default Monday to Friday.',
  opening_time: 'Korea Standard Time. Default 12:00.',
  closing_time: 'Korea Standard Time. Default 18:00.',
  extension_minutes:
    'How much one approved extension can add to the current deadline. Default 168 h.',
  extension_total_minutes:
    'Latest deadline, counted from the initial start. Longer than the maximum initial period. Default 336 h.',
}

const fieldId = (f: PolicyField) => `policy-${f}`

export default function LendingPolicyPage() {
  const { providerMemberships, isPending } = useActiveOrg()
  const [params, setParams] = useSearchParams()
  const location = useLocation()

  if (isPending) return <p>Loading…</p>
  if (providerMemberships.length === 0) {
    return (
      <div className="policy-page">
        <h1>Lending policy</h1>
        <p>
          This page is for provider staff. Your account isn't a Provider Admin or Operator of any
          provider.
        </p>
      </div>
    )
  }

  const requested = Number(params.get('provider'))
  const membership =
    providerMemberships.find((m) => m.org.id === requested) ?? providerMemberships[0]

  return (
    <PolicyScreen
      // A new location (another provider, or the same link clicked again after choosing to
      // discard) starts from the saved values.
      key={`${membership.org.id}:${location.key}`}
      membership={membership}
      memberships={providerMemberships}
      onSelectProvider={(id) => setParams({ provider: String(id) })}
    />
  )
}

function PolicyScreen(props: {
  membership: MyOrg
  memberships: MyOrg[]
  onSelectProvider: (id: number) => void
}) {
  const { org, role } = props.membership
  const canEdit = role === 'provider_admin'
  const policy = useLendingPolicy(org.id)
  const pickerId = useId()
  const [policyDirty, setPolicyDirty] = useState(false)
  const [counterDirty, setCounterDirty] = useState(false)
  const leave = useUnsavedChangesGuard(policyDirty || counterDirty)

  return (
    <div className="policy-page">
      <header className="policy-heading">
        <div>
          <h1>Lending policy</h1>
          <p className="muted">
            {org.name} · you are {roleLabel(role)}
          </p>
        </div>
        {props.memberships.length > 1 && (
          <div className="policy-provider-picker">
            <label htmlFor={pickerId}>Provider</label>
            <select
              id={pickerId}
              value={org.id}
              onChange={(e) => props.onSelectProvider(Number(e.target.value))}
            >
              {props.memberships.map((m) => (
                <option key={m.org.id} value={m.org.id}>
                  {m.org.name} ({roleLabel(m.role)})
                </option>
              ))}
            </select>
          </div>
        )}
      </header>

      <div className="policy-layout">
        <div className="policy-main">
          <VisibilitySection providerId={org.id} canEdit={canEdit} />
          <CounterSection providerId={org.id} canEdit={canEdit} onDirtyChange={setCounterDirty} />
          <ClosureDaysSection providerId={org.id} canEdit={canEdit} />
          <StaffSection providerId={org.id} canEdit={canEdit} />
          {canEdit && <TwoFactorSection providerId={org.id} />}
          {canEdit && <CloseOrganization kind="provider" orgId={org.id} name={org.name} />}
          {policy.isPending && <p>Loading the policy…</p>}
          {policy.isError && (
            <div className="policy-callout policy-callout-error" role="alert">
              <p>Couldn't load the lending policy. Check your connection, then try again.</p>
              <button type="button" className="policy-button" onClick={() => policy.refetch()}>
                Try again
              </button>
            </div>
          )}
          {policy.data &&
            (canEdit ? (
              <PolicyEditor
                providerId={org.id}
                current={policy.data}
                onDirtyChange={setPolicyDirty}
              />
            ) : (
              <PolicySummary version={policy.data} />
            ))}
          <CommonRules />
        </div>
        <PolicyHistory providerId={org.id} />
      </div>
      <LeaveDialog open={leave.asking} onStay={leave.stay} onLeave={leave.leave} />
    </div>
  )
}

function PolicyEditor({
  providerId,
  current,
  onDirtyChange,
}: {
  providerId: number
  current: PolicyVersion
  onDirtyChange: (dirty: boolean) => void
}) {
  const save = useSavePolicy(providerId)
  const [baseline, setBaseline] = useState(current)
  const [form, setForm] = useState(() => toForm(current))
  const [touched, setTouched] = useState<ReadonlySet<PolicyField>>(new Set())
  const [submitted, setSubmitted] = useState(false)
  const [serverErrors, setServerErrors] = useState<PolicyErrors>({})
  const [generalError, setGeneralError] = useState<string | null>(null)
  const [conflict, setConflict] = useState<PolicyVersion | null>(null)
  const [status, setStatus] = useState('')
  const [summaryFocus, setSummaryFocus] = useState(0)
  const summaryRef = useRef<HTMLDivElement>(null)

  const dirty = !samePolicy(form, toForm(baseline))
  useEffect(() => onDirtyChange(dirty), [dirty, onDirtyChange])
  useEffect(() => () => onDirtyChange(false), [onDirtyChange])

  // A newer saved version replaces the form only while nothing is being edited.
  if (current.version !== baseline.version && !dirty && !save.isPending) {
    setBaseline(current)
    setForm(toForm(current))
    setConflict(null)
  }

  useEffect(() => {
    if (summaryFocus) summaryRef.current?.focus()
  }, [summaryFocus])

  const clientErrors = validatePolicy(form)
  const errorFor = (f: PolicyField) =>
    ((submitted || touched.has(f)) && clientErrors[f]) || serverErrors[f]
  const shownErrors = POLICY_FIELDS.filter((f) => errorFor(f))

  function update<K extends keyof PolicyForm>(field: K, value: PolicyForm[K]) {
    setForm((f) => ({ ...f, [field]: value }))
    setServerErrors((errors) => {
      const rest = { ...errors }
      delete rest[field]
      return rest
    })
    setStatus('')
  }
  const touch = (f: PolicyField) => setTouched((t) => new Set(t).add(f))

  function submit(baseVersion: number) {
    setSubmitted(true)
    setGeneralError(null)
    setStatus('')
    if (Object.keys(clientErrors).length > 0) {
      setSummaryFocus((n) => n + 1)
      return
    }
    save.mutate(toRequest(form, baseVersion), {
      onSuccess: (saved) => {
        const nothingChanged = saved.version === baseVersion
        setBaseline(saved)
        setForm(toForm(saved))
        setConflict(null)
        setSubmitted(false)
        setTouched(new Set())
        setStatus(
          nothingChanged
            ? `Nothing changed: these are already the values of version ${saved.version}.`
            : `Saved as version ${saved.version}. It applies to reservations submitted from now on; existing reservations keep the version they were made under.`,
        )
      },
      onError: (error) => {
        const theirs = conflictOf(error)
        if (theirs) {
          setConflict(theirs.current)
          return
        }
        const { fields, general } = saveErrors(error)
        setServerErrors(fields)
        setGeneralError(general ?? null)
        if (Object.keys(fields).length > 0) setSummaryFocus((n) => n + 1)
      },
    })
  }

  function onSubmit(e: FormEvent) {
    e.preventDefault()
    submit(baseline.version)
  }

  function discard() {
    setForm(toForm(baseline))
    setServerErrors({})
    setGeneralError(null)
    setSubmitted(false)
    setTouched(new Set())
    setStatus('Changes discarded.')
  }

  function loadTheirs(theirs: PolicyVersion) {
    setBaseline(theirs)
    setForm(toForm(theirs))
    setConflict(null)
    setServerErrors({})
    setSubmitted(false)
    setTouched(new Set())
    setStatus(`Loaded version ${theirs.version}. Your edits were discarded.`)
  }

  const fieldProps = (f: PolicyField) => {
    const error = errorFor(f)
    return {
      id: fieldId(f),
      'aria-invalid': error ? true : undefined,
      'aria-describedby': `${fieldId(f)}-hint${error ? ` ${fieldId(f)}-error` : ''}`,
      onBlur: () => touch(f),
    }
  }

  const hoursInput = (f: Extract<PolicyField, `${string}_minutes`>) => (
    <Field field={f} error={errorFor(f)} unit="hours" extra={hoursEcho(form[f])}>
      <input
        {...fieldProps(f)}
        type="number"
        inputMode="decimal"
        min={0.5}
        step={0.5}
        value={form[f]}
        onChange={(e) => update(f, e.target.value)}
      />
    </Field>
  )
  const countInput = (f: 'max_quantity_per_reservation' | 'max_active_reservations_per_org') => (
    <Field field={f} error={errorFor(f)}>
      <input
        {...fieldProps(f)}
        type="number"
        inputMode="numeric"
        min={1}
        step={1}
        value={form[f]}
        onChange={(e) => update(f, e.target.value)}
      />
    </Field>
  )
  const timeSelect = (f: 'opening_time' | 'closing_time') => (
    <Field field={f} error={errorFor(f)} unit="KST">
      <select {...fieldProps(f)} value={form[f]} onChange={(e) => update(f, e.target.value)}>
        {HALF_HOURS.map((t) => (
          <option key={t} value={t}>
            {t}
          </option>
        ))}
      </select>
    </Field>
  )

  const weekdayError = errorFor('operating_weekdays')

  return (
    <form className="policy-form" onSubmit={onSubmit} noValidate aria-label="Lending policy">
      <p className="policy-version muted">
        Editing version {baseline.version}
        {baseline.version === 0 ? ' (built-in defaults)' : savedBy(baseline)}
      </p>

      {shownErrors.length > 0 && (submitted || Object.keys(serverErrors).length > 0) && (
        <div
          ref={summaryRef}
          tabIndex={-1}
          className="policy-callout policy-callout-error"
          role="alert"
          aria-labelledby="policy-error-summary"
        >
          <h2 id="policy-error-summary">Nothing was saved. Fix these values:</h2>
          <ul>
            {shownErrors.map((f) => (
              <li key={f}>
                <a href={`#${fieldId(f)}`} onClick={(e) => focusField(e, f)}>
                  {FIELD_LABEL[f]}: {errorFor(f)}
                </a>
              </li>
            ))}
          </ul>
        </div>
      )}

      {conflict && (
        <ConflictPanel
          mine={form}
          base={baseline}
          theirs={conflict}
          pending={save.isPending}
          onKeepMine={() => submit(conflict.version)}
          onLoadTheirs={() => loadTheirs(conflict)}
        />
      )}

      <section className="policy-group" role="group" aria-labelledby="policy-period-title">
        <h2 className="policy-group-title" id="policy-period-title">
          Reservation period
        </h2>
        <div className="policy-section">
          <div className="policy-fields">
            {hoursInput('max_period_minutes')}
            {hoursInput('min_lead_minutes')}
            {hoursInput('advance_limit_minutes')}
          </div>
        </div>
      </section>

      <section className="policy-group" role="group" aria-labelledby="policy-quantity-title">
        <h2 className="policy-group-title" id="policy-quantity-title">
          Quantity and count limits
        </h2>
        <div className="policy-section">
          <div className="policy-fields">
            {countInput('max_quantity_per_reservation')}
            {countInput('max_active_reservations_per_org')}
          </div>
        </div>
      </section>

      <section className="policy-group" role="group" aria-labelledby="policy-operating-title">
        <h2 className="policy-group-title" id="policy-operating-title">
          Operating days and hours
        </h2>
        <div className="policy-section">
          <fieldset
            className="policy-weekdays"
            id={fieldId('operating_weekdays')}
            tabIndex={-1}
            aria-describedby={`${fieldId('operating_weekdays')}-hint${weekdayError ? ` ${fieldId('operating_weekdays')}-error` : ''}`}
          >
            <legend>{FIELD_LABEL.operating_weekdays}</legend>
            <div className="policy-weekday-list">
              {WEEKDAYS.map((label, day) => (
                <label key={day} className="policy-weekday">
                  <input
                    type="checkbox"
                    checked={form.operating_weekdays.includes(day)}
                    aria-invalid={weekdayError ? true : undefined}
                    onChange={(e) => {
                      touch('operating_weekdays')
                      update(
                        'operating_weekdays',
                        e.target.checked
                          ? [...form.operating_weekdays, day].sort((a, b) => a - b)
                          : form.operating_weekdays.filter((d) => d !== day),
                      )
                    }}
                  />
                  <abbr title={WEEKDAY_NAMES[day]}>{label}</abbr>
                </label>
              ))}
            </div>
            <p className="policy-hint" id={`${fieldId('operating_weekdays')}-hint`}>
              {HINT.operating_weekdays}
            </p>
            <FieldError field="operating_weekdays" error={weekdayError} />
          </fieldset>
          <div className="policy-fields">
            {timeSelect('opening_time')}
            {timeSelect('closing_time')}
          </div>
        </div>
      </section>

      <section className="policy-group" role="group" aria-labelledby="policy-extension-title">
        <h2 className="policy-group-title" id="policy-extension-title">
          Extension
        </h2>
        <div className="policy-section">
          <div className="policy-fields">
            {hoursInput('extension_minutes')}
            {hoursInput('extension_total_minutes')}
          </div>
        </div>
      </section>

      <div className="policy-actions">
        <div className="policy-actions-text">
          <p role="status" className="policy-status">
            {status}
          </p>
          {generalError && (
            <p className="error" role="alert">
              {generalError}
            </p>
          )}
          <p className="muted policy-applies">
            {dirty
              ? 'Unsaved changes. Saving creates a new version for reservations submitted from now on; existing reservations keep theirs.'
              : 'No unsaved changes.'}
          </p>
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
            {save.isPending ? 'Saving…' : 'Save policy'}
          </button>
        </div>
      </div>
    </form>
  )
}

function focusField(e: MouseEvent, f: PolicyField) {
  const el = document.getElementById(fieldId(f))
  if (!el) return
  e.preventDefault()
  const target = f === 'operating_weekdays' ? el.querySelector('input') : el
  ;(target ?? el).focus()
  el.scrollIntoView({ block: 'center' })
}

function hoursEcho(value: string): string | undefined {
  const h = Number(value)
  if (value.trim() === '' || !Number.isFinite(h) || h < 24) return undefined
  return `= ${formatHours(h).replace(/^.*\((.*)\)$/, '$1')}`
}

function savedBy(v: PolicyVersion): string {
  if (!v.saved_at) return ''
  return `, saved ${formatKst(v.saved_at)} by ${v.saved_by ?? 'a deleted account'}`
}

function Field(props: {
  field: PolicyField
  error?: string
  unit?: string
  extra?: string
  children: ReactNode
}) {
  const id = fieldId(props.field)
  return (
    <div className="policy-field">
      <label htmlFor={id}>
        {FIELD_LABEL[props.field]}
        {props.unit && <span className="policy-unit"> ({props.unit})</span>}
      </label>
      <div className="policy-control">
        {props.children}
        {props.extra && (
          <span className="policy-echo muted" aria-hidden="true">
            {props.extra}
          </span>
        )}
      </div>
      <p className="policy-hint" id={`${id}-hint`}>
        {HINT[props.field]}
      </p>
      <FieldError field={props.field} error={props.error} />
    </div>
  )
}

function FieldError({ field, error }: { field: PolicyField; error?: string }) {
  if (!error) return null
  return (
    <p className="policy-error" id={`${fieldId(field)}-error`}>
      <span aria-hidden="true">⚠ </span>
      {error}
    </p>
  )
}

function ConflictPanel(props: {
  mine: PolicyForm
  base: PolicyVersion
  theirs: PolicyVersion
  pending: boolean
  onKeepMine: () => void
  onLoadTheirs: () => void
}) {
  const { theirs } = props
  const differing = POLICY_FIELDS.filter(
    (f) => formatFormValue(f, props.mine) !== formatValue(f, theirs),
  )
  return (
    <section className="policy-callout policy-callout-warning" role="alert">
      <h2>Someone else saved a newer version</h2>
      <p>
        {theirs.saved_by ?? 'Another admin'} saved version {theirs.version}
        {theirs.saved_at ? ` at ${formatKst(theirs.saved_at)}` : ''} while you were editing. Nothing
        of yours was saved, and your edits are still in the form below.
      </p>
      {differing.length > 0 ? (
        <div className="policy-table-wrap">
          <table className="policy-table">
            <caption className="sr-only">Values that differ</caption>
            <thead>
              <tr>
                <th scope="col">Setting</th>
                <th scope="col">Your value</th>
                <th scope="col">Version {theirs.version}</th>
              </tr>
            </thead>
            <tbody>
              {differing.map((f) => (
                <tr key={f}>
                  <th scope="row">{FIELD_LABEL[f]}</th>
                  <td>
                    {formatFormValue(f, props.mine)}
                    {formatFormValue(f, props.mine) === formatValue(f, props.base) && (
                      <span className="policy-revert-note">
                        Not changed by you: saving your values puts this back.
                      </span>
                    )}
                  </td>
                  <td>{formatValue(f, theirs)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p>Your values are the same as version {theirs.version}.</p>
      )}
      <div className="policy-buttons">
        <button
          type="button"
          className="policy-button policy-button-primary"
          onClick={props.onKeepMine}
          disabled={props.pending}
        >
          Save my values as version {theirs.version + 1}
        </button>
        <button
          type="button"
          className="policy-button"
          onClick={props.onLoadTheirs}
          disabled={props.pending}
        >
          Discard my edits and load version {theirs.version}
        </button>
      </div>
    </section>
  )
}

function LeaveDialog(props: { open: boolean; onStay: () => void; onLeave: () => void }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const dialog = ref.current
    if (props.open && dialog && !dialog.open) dialog.showModal()
    if (!props.open && dialog?.open) dialog.close()
  }, [props.open])

  return (
    <dialog
      ref={ref}
      className="policy-dialog"
      aria-labelledby="policy-leave-title"
      aria-describedby="policy-leave-text"
      onCancel={(e) => {
        e.preventDefault()
        props.onStay()
      }}
    >
      <h2 id="policy-leave-title">Discard unsaved changes?</h2>
      <p id="policy-leave-text">
        Your changes on this page haven't been saved. If you leave now, they will be lost.
      </p>
      <div className="policy-buttons">
        <button
          type="button"
          className="policy-button policy-button-primary"
          onClick={props.onStay}
          autoFocus
        >
          Keep editing
        </button>
        <button
          type="button"
          className="policy-button policy-button-danger"
          onClick={props.onLeave}
        >
          Discard changes and leave
        </button>
      </div>
    </dialog>
  )
}

function PolicySummary({ version }: { version: PolicyVersion }) {
  return (
    <section className="policy-section policy-readonly" aria-labelledby="policy-current-title">
      <h2 id="policy-current-title">Current policy (version {version.version})</h2>
      <p className="muted">
        {version.version === 0
          ? 'Built-in defaults.'
          : `Saved ${formatKst(version.saved_at!)} by ${version.saved_by ?? 'a deleted account'}.`}{' '}
        Only a Provider Admin can change it.
      </p>
      <PolicyValues version={version} />
    </section>
  )
}

function PolicyValues({ version }: { version: PolicyVersion }) {
  return (
    <dl className="policy-values">
      {POLICY_FIELDS.map((f) => (
        <div key={f}>
          <dt>{FIELD_LABEL[f]}</dt>
          <dd>{formatValue(f, version)}</dd>
        </div>
      ))}
    </dl>
  )
}

function CommonRules() {
  return (
    <details className="policy-common">
      <summary>Rules every provider shares (not adjustable)</summary>
      <ul>
        <li>
          A pending reservation expires 24 hours after it was submitted or when it starts, whichever
          is first.
        </li>
        <li>
          Pickup closes 60 minutes after the start, at the reservation end or at that day's closing
          time, whichever is first.
        </li>
        <li>Each unit is kept free for 60 minutes after a scheduled return before re-lending.</li>
        <li>A loan can have at most one approved extension.</li>
        <li>Closure days and the counter location always follow the current settings.</li>
      </ul>
    </details>
  )
}

const HISTORY_PREVIEW = 5

function PolicyHistory({ providerId }: { providerId: number }) {
  const history = usePolicyHistory(providerId)
  const [showAll, setShowAll] = useState(false)
  const hidden = Math.max(0, (history.data?.length ?? 0) - HISTORY_PREVIEW)
  return (
    <section className="policy-history" aria-labelledby="policy-history-title">
      <h2 id="policy-history-title">Change history</h2>
      {history.isPending && <p>Loading history…</p>}
      {history.isError && (
        <p className="error">
          Couldn't load the history.{' '}
          <button type="button" className="link" onClick={() => history.refetch()}>
            Try again
          </button>
        </p>
      )}
      {history.data && (
        <ol className="policy-history-list">
          {history.data.slice(0, showAll ? undefined : HISTORY_PREVIEW).map((v, i) => {
            const older = history.data[i + 1]
            const changes = older ? changedFields(older, v) : []
            return (
              <li key={v.version}>
                <div className="policy-history-meta">
                  <strong>Version {v.version}</strong>
                  {i === 0 && <span className="badge">Current</span>}
                </div>
                <p className="muted">
                  {v.saved_at
                    ? `${formatKst(v.saved_at)} · ${v.saved_by ?? 'deleted account'}`
                    : 'Built-in defaults (BR-RES-08)'}
                </p>
                {older && changes.length === 0 && <p>No value changed.</p>}
                {changes.length > 0 && (
                  <ul className="policy-changes">
                    {changes.map((f) => (
                      <li key={f}>
                        {FIELD_LABEL[f]}: {formatValue(f, older)} → {formatValue(f, v)}
                      </li>
                    ))}
                  </ul>
                )}
                <details>
                  <summary>All values of version {v.version}</summary>
                  <PolicyValues version={v} />
                </details>
              </li>
            )
          })}
        </ol>
      )}
      {hidden > 0 && (
        <button type="button" className="policy-button" onClick={() => setShowAll((s) => !s)}>
          {showAll ? 'Show fewer versions' : `Show ${hidden} older versions`}
        </button>
      )}
    </section>
  )
}
