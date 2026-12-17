import { skipToken, useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useLayoutEffect, useRef, useState, type FormEvent } from 'react'
import { Link } from 'react-router'
import { ApiError, api } from '../../api/client'
import type { components } from '../../api/schema'
import { PeriodBoundary } from '../catalog/BrowsePeriodPicker'
import {
  kstTimestamp,
  timeSlots,
  toKstDraft,
  type DateTimeDraft,
} from '../catalog/browsePeriodTime'
import { CatalogPhotoImage } from '../catalog/CatalogPhoto'
import { orgKey } from '../orgs'
import ReservationStatusPill from './ReservationStatusPill'
import './ReservationRequest.css'

type Item = components['schemas']['BrowseItemDetail']
type Options = components['schemas']['ReservationOptions']
type Request = components['schemas']['ReservationCreate']
type Receipt = components['schemas']['CreationReceipt']
type Submission = { body: Request; key: string }
type Borrower = { id: number; name: string; kind: string }

const weekdays = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
const kstDisplay = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'Asia/Seoul',
  dateStyle: 'medium',
  timeStyle: 'short',
  hourCycle: 'h23',
})

function dateTime(timestamp: string) {
  return `${kstDisplay.format(new Date(timestamp))} KST`
}

function minutesLabel(minutes: number) {
  const hours = Math.floor(minutes / 60)
  const remainder = minutes % 60
  return (
    [hours && `${hours} h`, remainder && `${remainder} min`].filter(Boolean).join(' ') || '0 min'
  )
}

function unitsLabel(quantity: number) {
  return `${quantity} ${quantity === 1 ? 'unit' : 'units'}`
}

function bookingDuration(minutes: number) {
  const [amount, unit] =
    minutes % 1440 === 0
      ? [minutes / 1440, 'day']
      : minutes % 60 === 0
        ? [minutes / 60, 'hour']
        : [minutes, 'minute']
  return `${amount} ${unit}${amount === 1 ? '' : 's'}`
}

function calendarIssue(policy: Options['policy'], day: string, label: string) {
  if (policy.closure_dates.includes(day)) return `${label} date is a temporary closure day.`
  const weekday = (new Date(`${day}T00:00:00Z`).getUTCDay() + 6) % 7
  if (!policy.operating_weekdays.includes(weekday)) return `${label} date is a non-operating day.`
  return ''
}

function pickupIssue(preview: Options, pickup: DateTimeDraft, choices: readonly string[]) {
  if (!pickup.date) return ''
  const { policy, earliest_start_at: earliest, latest_start_at: latest } = preview
  const calendar = calendarIssue(policy, pickup.date, 'Pickup')
  if (calendar) return calendar
  const opening = policy.opening_time.slice(0, 5)
  const closing = policy.closing_time.slice(0, 5)
  if (pickup.time && (pickup.time < opening || pickup.time >= closing)) {
    return `Pickup must be at or after ${opening} and before ${closing} KST.`
  }
  const operatingSlots = timeSlots.filter((time) => time >= opening && time < closing)
  const first = pickup.time || operatingSlots[0] || ''
  const last = pickup.time || operatingSlots.at(-1) || ''
  if (
    pickup.date < toKstDraft(earliest).date ||
    Date.parse(kstTimestamp({ ...pickup, time: last })) < Date.parse(earliest)
  ) {
    return `Pickup must be scheduled at least ${bookingDuration(policy.min_lead_minutes)} in advance.`
  }
  if (
    pickup.date > toKstDraft(latest).date ||
    Date.parse(kstTimestamp({ ...pickup, time: first })) > Date.parse(latest)
  ) {
    return `Pickup cannot be scheduled more than ${bookingDuration(policy.advance_limit_minutes)} in advance.`
  }
  if (!choices.length) {
    return `Pickup is outside the permitted booking window (${dateTime(earliest)} to ${dateTime(latest)}).`
  }
  if (pickup.time && !choices.includes(pickup.time)) return 'Choose an available pickup time.'
  return ''
}

function returnIssue(
  policy: Options['policy'],
  pickup: DateTimeDraft,
  end: DateTimeDraft,
  start: string | null,
  choices: readonly string[] | undefined,
) {
  if (!end.date) return ''
  if (pickup.date && end.date < pickup.date) return 'Return date cannot be before pickup date.'
  const calendar = calendarIssue(policy, end.date, 'Return')
  if (calendar) return calendar
  if (!start) return ''
  const opening = policy.opening_time.slice(0, 5)
  const closing = policy.closing_time.slice(0, 5)
  const startInstant = Date.parse(start)
  const endInstant = Date.parse(kstTimestamp(end))
  if (end.time && endInstant <= startInstant) return 'Return time must be after pickup time.'
  const latest = startInstant + policy.max_period_minutes * 60_000
  if (endInstant > latest || Date.parse(kstTimestamp({ date: end.date, time: opening })) > latest) {
    return `The provider allows a maximum borrowing period of ${minutesLabel(policy.max_period_minutes)}.`
  }
  if (end.time && (end.time < opening || end.time > closing)) {
    return `Return must be between ${opening} and ${closing} KST.`
  }
  if (choices?.length === 0)
    return 'No valid return times remain on this date. Choose another date.'
  if (end.time && choices && !choices.includes(end.time)) return 'Choose a permissible return time.'
  return ''
}

function quantityIssue(quantity: string, maximum: number) {
  const value = Number(quantity)
  if (value < 1) return 'Please enter a quantity of at least 1.'
  if (!Number.isInteger(value)) return 'Please enter a whole number.'
  if (value > maximum) {
    return `The provider’s lending policy allows a maximum of ${unitsLabel(maximum)} per reservation.`
  }
  return ''
}

function apiMessage(error: unknown, fallback: string): string {
  if (!(error instanceof ApiError)) return fallback
  if (typeof error.detail === 'string') return error.detail
  if (Array.isArray(error.detail)) {
    const first = error.detail[0]
    if (typeof first?.msg === 'string') return first.msg
  }
  if (
    typeof error.detail === 'object' &&
    error.detail !== null &&
    'message' in error.detail &&
    typeof error.detail.message === 'string'
  ) {
    return error.detail.message
  }
  return fallback
}

function PolicySummary({
  policy,
  heading: Heading = 'h4',
}: {
  policy: Options['policy']
  heading?: 'h2' | 'h4'
}) {
  return (
    <div className="reservation-policy">
      <Heading>Applied lending policy</Heading>
      <dl className="reservation-summary">
        <dt>Operating hours</dt>
        <dd>
          {policy.operating_weekdays.map((day) => weekdays[day]).join(', ')} ·{' '}
          {policy.opening_time.slice(0, 5)}–{policy.closing_time.slice(0, 5)} KST
        </dd>
        <dt>Pickup booking window</dt>
        <dd>
          {minutesLabel(policy.min_lead_minutes)} to {minutesLabel(policy.advance_limit_minutes)}{' '}
          ahead
        </dd>
        <dt>Maximum borrowing period</dt>
        <dd>{minutesLabel(policy.max_period_minutes)}</dd>
        <dt>Limits</dt>
        <dd>
          {policy.max_quantity_per_reservation} units per request ·{' '}
          {policy.max_active_reservations_per_org} active reservations with this provider
        </dd>
      </dl>
    </div>
  )
}

function focusReservationStep(heading: HTMLHeadingElement | null) {
  heading?.focus({ preventScroll: true })
  heading?.scrollIntoView({ block: 'start', behavior: 'instant' })
}

function ReservationReceipt({ receipt, onClose }: { receipt: Receipt; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const id = useId()
  useLayoutEffect(() => {
    const modal = dialog.current
    if (!modal || modal.open) return
    modal.showModal()
    modal.scrollTop = 0
    heading.current?.focus({ preventScroll: true })
  }, [])

  return (
    <dialog
      ref={dialog}
      className="card reservation-receipt"
      aria-labelledby={id}
      aria-describedby={`${id}-description`}
      onClose={onClose}
    >
      <header className="reservation-receipt-header">
        <h2 id={id} ref={heading} tabIndex={-1}>
          Reservation submitted
        </h2>
        <p id={`${id}-description`} className="muted">
          The provider will review your request.
        </p>
      </header>
      <dl className="reservation-summary">
        <dt>Reservation number</dt>
        <dd>{receipt.number}</dd>
        <dt>Initial status</dt>
        <dd>
          <ReservationStatusPill status="pending_approval" />
        </dd>
        <dt>Approval deadline</dt>
        <dd>{dateTime(receipt.approval_deadline)}</dd>
        <dt>Pickup deadline if approved</dt>
        <dd>{dateTime(receipt.pickup_deadline)}</dd>
      </dl>
      <footer className="browse-filter-actions reservation-receipt-footer">
        <button className="text-button" type="button" onClick={() => dialog.current?.close()}>
          Continue browsing
        </button>
        <Link className="primary-button" to={`/reservations/${receipt.id}`}>
          View reservation
        </Link>
      </footer>
    </dialog>
  )
}

export default function ReservationRequest({
  item,
  borrower,
  initialStart,
  initialEnd,
}: {
  item: Item
  borrower: Borrower
  initialStart: string | null
  initialEnd: string | null
}) {
  const [opened, setOpened] = useState(false)
  const [pickup, setPickup] = useState(() => toKstDraft(initialStart))
  const [returnSlot, setReturnSlot] = useState(() => toKstDraft(initialEnd))
  const [quantity, setQuantity] = useState('1')
  const [purpose, setPurpose] = useState('')
  const [confirmation, setConfirmation] = useState<{
    submission: Submission
    options: Options
  } | null>(null)
  const [receipt, setReceipt] = useState<Receipt | null>(null)
  const [error, setError] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [reviewed, setReviewed] = useState(false)
  const requestInFlight = useRef(false)
  const lastSubmission = useRef<Submission | null>(null)
  const confirmationHeading = useRef<HTMLHeadingElement>(null)
  const draftHeading = useRef<HTMLHeadingElement>(null)
  const startButton = useRef<HTMLButtonElement>(null)
  const restoreFocus = useRef(false)
  const formId = useId()
  const queryClient = useQueryClient()
  const optionsUrl = `/orgs/${borrower.id}/reservation-options`
  const optionsKey = orgKey(borrower.id, 'reservation-options', item.id)
  const base = useQuery({
    queryKey: optionsKey,
    queryFn: ({ signal }) => api.get<Options>(`${optionsUrl}?item_type_id=${item.id}`, { signal }),
    enabled: opened && !receipt,
    retry: false,
  })
  const preview = base.data
  const weekday = (new Date(`${pickup.date}T00:00:00Z`).getUTCDay() + 6) % 7
  const pickupTimes =
    preview?.policy.operating_weekdays.includes(weekday) &&
    !preview.policy.closure_dates.includes(pickup.date)
      ? timeSlots.filter((time) => {
          const instant = Date.parse(kstTimestamp({ ...pickup, time }))
          return (
            time >= preview.policy.opening_time.slice(0, 5) &&
            time < preview.policy.closing_time.slice(0, 5) &&
            instant >= Date.parse(preview.earliest_start_at) &&
            instant <= Date.parse(preview.latest_start_at)
          )
        })
      : []
  const start = pickupTimes.includes(pickup.time) ? kstTimestamp(pickup) : null
  const endOptions = useQuery({
    queryKey: [...optionsKey, start, returnSlot.date],
    queryFn: ({ signal }) => {
      const params = new URLSearchParams({
        item_type_id: String(item.id),
        start_at: start!,
        return_date: returnSlot.date,
      })
      return api.get<Options>(`${optionsUrl}?${params}`, { signal })
    },
    enabled: Boolean(opened && !receipt && start && returnSlot.date),
    retry: false,
  })
  const returnTimes = (endOptions.data?.permissible_end_times ?? []).map(
    (timestamp) => toKstDraft(timestamp).time,
  )
  const end = returnTimes.includes(returnSlot.time) ? kstTimestamp(returnSlot) : null
  const itemKey = ['catalog-browse', 'item', item.provider_id, item.id]
  // A reset draft must never supply the item detail query's fetch function.
  const draftAvailabilityKey = [
    'catalog-browse',
    'reservation-availability',
    item.provider_id,
    item.id,
  ]
  const availability = useQuery({
    queryKey: [...draftAvailabilityKey, start, end],
    queryFn:
      opened && !receipt && start && end
        ? ({ signal }) => {
            const params = new URLSearchParams({
              provider_id: String(item.provider_id),
              start,
              end,
            })
            return api.get<Item>(`/items/${item.id}?${params}`, { signal })
          }
        : skipToken,
    retry: false,
  })
  const available =
    availability.isSuccess && availability.data.quantity_basis === 'period_available'
      ? availability.data.quantity
      : undefined
  const purposeLength = [...purpose.trim()].length
  const pickupError =
    (preview && pickupIssue(preview, pickup, pickupTimes)) ||
    (reviewed && (!pickup.date || !pickup.time) ? 'Choose a pickup date and time.' : '')
  const returnError =
    (!end &&
      preview &&
      returnIssue(
        endOptions.data?.policy ?? preview.policy,
        pickup,
        returnSlot,
        start,
        endOptions.isSuccess && !endOptions.isFetching ? returnTimes : undefined,
      )) ||
    (reviewed && start && (!returnSlot.date || !returnSlot.time) && !endOptions.isFetching
      ? 'Choose a return date and time.'
      : '')
  const quantityError =
    preview && (reviewed || quantity !== '')
      ? quantityIssue(quantity, preview.policy.max_quantity_per_reservation)
      : ''
  const purposeError =
    purposeLength > 500
      ? 'Purpose must be 500 characters or fewer.'
      : reviewed && purposeLength < 1
        ? 'Please enter a purpose.'
        : ''
  const lendingAllowed =
    item.lending_target === 'both' ||
    (item.lending_target === 'individuals_only' && borrower.kind === 'personal') ||
    (item.lending_target === 'organizations_only' && borrower.kind === 'group')
  const showDraft = opened && Boolean(preview) && !confirmation && !receipt && lendingAllowed

  useLayoutEffect(() => {
    if (confirmation && !receipt) focusReservationStep(confirmationHeading.current)
  }, [confirmation, receipt])

  useLayoutEffect(() => {
    if (showDraft) focusReservationStep(draftHeading.current)
    if (!opened && restoreFocus.current) {
      startButton.current?.focus()
      restoreFocus.current = false
    }
  }, [opened, showDraft])

  function review(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setError('')
    setReviewed(true)
    if (
      !preview ||
      base.isError ||
      !start ||
      !end ||
      endOptions.isError ||
      quantityIssue(quantity, preview.policy.max_quantity_per_reservation) ||
      purposeLength < 1 ||
      purposeLength > 500
    ) {
      return
    }
    const body = {
      item_type_id: item.id,
      quantity: Number(quantity),
      start_at: start,
      end_at: end,
      purpose: purpose.trim(),
    }
    const existing = lastSubmission.current
    const matching = existing && JSON.stringify(existing.body) === JSON.stringify(body)
    const submission = matching ? existing : { body, key: crypto.randomUUID() }
    lastSubmission.current = submission
    setConfirmation({ submission, options: endOptions.data ?? preview })
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!confirmation || receipt || requestInFlight.current) return
    requestInFlight.current = true
    setSubmitting(true)
    setError('')
    try {
      const { body, key } = confirmation.submission
      const result = await api.post<Receipt>(`/orgs/${borrower.id}/reservations`, body, {
        idempotencyKey: key,
      })
      setReceipt(result)
    } catch (failure) {
      const fallback =
        'The outcome is uncertain. Keep this page open and retry this submission to check safely.'
      setError(
        failure instanceof ApiError && failure.status < 500
          ? apiMessage(failure, fallback)
          : fallback,
      )
      if (failure instanceof ApiError && [409, 422].includes(failure.status)) {
        void queryClient.invalidateQueries({ queryKey: optionsKey })
        void queryClient.invalidateQueries({ queryKey: itemKey })
        void queryClient.invalidateQueries({ queryKey: draftAvailabilityKey })
      }
    } finally {
      requestInFlight.current = false
      setSubmitting(false)
    }
  }

  function dismissReceipt() {
    lastSubmission.current = null
    restoreFocus.current = true
    setConfirmation(null)
    setReceipt(null)
    setOpened(false)
    setPickup(toKstDraft(null))
    setReturnSlot(toKstDraft(null))
    setQuantity('1')
    setPurpose('')
    setReviewed(false)
    setError('')
    void queryClient.invalidateQueries({ queryKey: itemKey })
    void queryClient.invalidateQueries({ queryKey: draftAvailabilityKey })
    void queryClient.invalidateQueries({ queryKey: ['catalog-browse', 'items', item.provider_id] })
  }

  return (
    <section
      className="card browse-detail-section reservation-request"
      aria-labelledby={formId}
      data-review={confirmation ? '' : undefined}
    >
      {(!confirmation || receipt) && <h2 id={formId}>Request a reservation</h2>}
      {receipt ? (
        <ReservationReceipt receipt={receipt} onClose={dismissReceipt} />
      ) : confirmation ? (
        <form className="form" onSubmit={submit}>
          <h1
            id={formId}
            ref={confirmationHeading}
            tabIndex={-1}
            className="reservation-step-heading"
            aria-describedby={`${formId}-review-note`}
          >
            Review your reservation
          </h1>
          <p className="muted reservation-step">Step 2 of 2: Review</p>
          <p className="reservation-review-note" id={`${formId}-review-note`}>
            Your reservation has not been submitted yet. Please review your details and submit your
            reservation below.
          </p>
          <div className="reservation-review-item">
            <CatalogPhotoImage url={item.representative_thumbnail_url} alt="" eager />
            <div>
              <strong>{confirmation.options.item.name}</strong>
              <p className="muted">{confirmation.options.provider.name}</p>
            </div>
          </div>
          <div className="reservation-review-details">
            <dl className="reservation-summary">
              <dt>Borrowing as</dt>
              <dd>
                {borrower.name} ({borrower.kind === 'personal' ? 'individual' : 'organization'})
              </dd>
              <dt>Quantity</dt>
              <dd>{confirmation.submission.body.quantity}</dd>
              <dt>Pickup</dt>
              <dd>{dateTime(confirmation.submission.body.start_at)}</dd>
              <dt>Return</dt>
              <dd>{dateTime(confirmation.submission.body.end_at)}</dd>
              <dt>Counter</dt>
              <dd>
                {confirmation.options.counter.place_name} ·{' '}
                {confirmation.options.counter.location_guidance}
              </dd>
              <dt>Purpose</dt>
              <dd>{confirmation.submission.body.purpose}</dd>
            </dl>
            <PolicySummary policy={confirmation.options.policy} heading="h2" />
          </div>
          <p className="muted">Policy and availability are checked again when you submit.</p>
          {error && (
            <p className="error" role="alert">
              {error}
            </p>
          )}
          <div className="browse-filter-actions reservation-review-actions">
            <button
              className="text-button"
              type="button"
              disabled={submitting}
              onClick={() => {
                setConfirmation(null)
                setError('')
              }}
            >
              Edit request
            </button>
            <button className="primary-button" type="submit" disabled={submitting}>
              {submitting ? 'Submitting…' : error ? 'Retry submission' : 'Submit reservation'}
            </button>
          </div>
        </form>
      ) : !lendingAllowed ? (
        <p>
          This item is unavailable to the active borrower organization under its lending
          restrictions.
        </p>
      ) : !opened ? (
        <div className="browse-filter-actions">
          <button
            ref={startButton}
            className="primary-button"
            type="button"
            onClick={() => {
              setPickup(toKstDraft(initialStart))
              setReturnSlot(toKstDraft(initialEnd))
              setOpened(true)
            }}
          >
            Start reservation request
          </button>
        </div>
      ) : (
        <>
          {base.isPending && <p role="status">Loading reservation options…</p>}
          {base.isError && (
            <>
              <p className="error" role="alert">
                {apiMessage(base.error, 'Could not load reservation options.')}
              </p>
              <button className="text-button" type="button" onClick={() => void base.refetch()}>
                Refresh reservation options
              </button>
            </>
          )}
          {preview && (
            <form className="form" noValidate onSubmit={review}>
              <h3 ref={draftHeading} tabIndex={-1} className="reservation-step-heading">
                Reservation details
              </h3>
              <p className="muted reservation-step">Step 1 of 2: Request</p>
              <p className="muted">Borrowing as {borrower.name} · Times are in KST.</p>
              <div className="reservation-period">
                <div>
                  <PeriodBoundary
                    label="Pickup"
                    value={pickup}
                    onChange={(value) => {
                      setPickup(value)
                      if (value.date && !returnSlot.date)
                        setReturnSlot({ date: value.date, time: '' })
                    }}
                    choices={pickupTimes}
                    minDate={toKstDraft(preview.earliest_start_at).date}
                    maxDate={toKstDraft(preview.latest_start_at).date}
                    requiredFields
                    errorId={pickupError ? `${formId}-pickup-error` : undefined}
                  />
                  {pickupError && (
                    <p id={`${formId}-pickup-error`} className="error" role="alert">
                      {pickupError}
                    </p>
                  )}
                </div>
                <div>
                  <PeriodBoundary
                    label="Return"
                    value={returnSlot}
                    onChange={setReturnSlot}
                    choices={returnTimes}
                    minDate={pickup.date || undefined}
                    disabled={!start}
                    requiredFields
                    errorId={returnError ? `${formId}-return-error` : undefined}
                  />
                  {returnError && (
                    <p id={`${formId}-return-error`} className="error" role="alert">
                      {returnError}
                    </p>
                  )}
                  {start && returnSlot.date && endOptions.isFetching && (
                    <p className="muted" role="status">
                      Loading return times…
                    </p>
                  )}
                  {endOptions.isError && (
                    <>
                      <p className="error" role="alert">
                        {apiMessage(endOptions.error, 'Could not load return times.')}
                      </p>
                      <button
                        className="text-button"
                        type="button"
                        onClick={() => void endOptions.refetch()}
                      >
                        Refresh return times
                      </button>
                    </>
                  )}
                </div>
              </div>
              <div className="field">
                <label htmlFor={`${formId}-quantity`}>
                  <span>
                    Quantity{' '}
                    <span className="error" aria-hidden="true">
                      *
                    </span>
                  </span>
                </label>
                <input
                  id={`${formId}-quantity`}
                  type="number"
                  min={1}
                  max={preview.policy.max_quantity_per_reservation}
                  step={1}
                  value={quantity}
                  aria-invalid={quantityError ? true : undefined}
                  aria-describedby={quantityError ? `${formId}-quantity-error` : undefined}
                  required
                  onChange={(event) => setQuantity(event.target.value)}
                />
                {quantityError && (
                  <p id={`${formId}-quantity-error`} className="error" role="alert">
                    {quantityError}
                  </p>
                )}
              </div>
              {start && end && (
                <div className="reservation-availability" role="status">
                  <p className="muted">
                    {availability.isFetching
                      ? 'Checking availability…'
                      : available !== undefined
                        ? `${unitsLabel(available)} available for this period.`
                        : 'Availability could not be checked.'}
                  </p>
                  {!availability.isFetching &&
                    available !== undefined &&
                    !quantityError &&
                    Number(quantity) > available && (
                      <p className="error">
                        You requested {unitsLabel(Number(quantity))}, but{' '}
                        {available === 0
                          ? 'no units are'
                          : `only ${unitsLabel(available)} ${available === 1 ? 'is' : 'are'}`}{' '}
                        currently available for the selected period.
                      </p>
                    )}
                  <p className="muted">
                    Availability will be verified again when you submit your reservation.
                  </p>
                </div>
              )}
              <div className="field">
                <label htmlFor={`${formId}-purpose`}>
                  <span>
                    Purpose{' '}
                    <span className="error" aria-hidden="true">
                      *
                    </span>
                  </span>
                </label>
                <textarea
                  id={`${formId}-purpose`}
                  rows={3}
                  value={purpose}
                  required
                  onChange={(event) => setPurpose(event.target.value)}
                  aria-invalid={purposeError ? true : undefined}
                  aria-describedby={`${formId}-purpose-count${purposeError ? ` ${formId}-purpose-error` : ''}`}
                />
                <small id={`${formId}-purpose-count`} className="muted">
                  {purposeLength} / 500
                </small>
                {purposeError && (
                  <p id={`${formId}-purpose-error`} className="error" role="alert">
                    {purposeError}
                  </p>
                )}
              </div>
              <p>
                <strong>Counter</strong> · {preview.counter.place_name} ·{' '}
                {preview.counter.location_guidance}
              </p>
              <PolicySummary policy={preview.policy} />
              {error && (
                <p className="error" role="alert">
                  {error}
                </p>
              )}
              <div className="browse-filter-actions">
                <button className="primary-button" type="submit" disabled={base.isError}>
                  Review reservation
                </button>
              </div>
            </form>
          )}
        </>
      )}
    </section>
  )
}
