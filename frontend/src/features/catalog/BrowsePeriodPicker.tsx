import { useEffect, useId, useRef, useState } from 'react'
import {
  kstTimestamp,
  nextKstStart,
  timeSlots,
  toKstDraft,
  type DateTimeDraft,
} from './browsePeriodTime'
import { placeCatalogPopover } from './catalogPopover'

function periodError(start: DateTimeDraft, end: DateTimeDraft) {
  if (!start.date || !start.time || !end.date || !end.time) {
    return 'Choose a date and time for both start and end.'
  }
  if (!timeSlots.includes(start.time) || !timeSlots.includes(end.time)) {
    return 'Choose times on the hour or half hour.'
  }
  const from = Date.parse(kstTimestamp(start))
  const to = Date.parse(kstTimestamp(end))
  if (!Number.isFinite(from) || !Number.isFinite(to)) {
    return 'Choose valid calendar dates.'
  }
  if (from >= to) {
    return 'The end must be after the start.'
  }
  return ''
}

function BrowseTimeSelect({
  label,
  value,
  onChange,
  choices,
  disabled = false,
  requiredFields,
  errorId,
}: {
  label: string
  value: string
  onChange: (time: string) => void
  choices: readonly string[]
  disabled?: boolean
  requiredFields?: boolean
  errorId?: string
}) {
  const id = useId()
  const trigger = useRef<HTMLButtonElement>(null)
  const listbox = useRef<HTMLDivElement>(null)
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(0)
  const display =
    value && !choices.includes(value) ? `${value} (unavailable)` : value || 'Select time'

  useEffect(() => {
    if (!open) return
    function position(event: Event) {
      if (event.target === listbox.current) return
      if (trigger.current && listbox.current) placeCatalogPopover(trigger.current, listbox.current)
    }
    window.addEventListener('resize', position)
    window.addEventListener('scroll', position, true)
    return () => {
      window.removeEventListener('resize', position)
      window.removeEventListener('scroll', position, true)
    }
  }, [open])

  function close() {
    listbox.current?.hidePopover()
    trigger.current?.focus({ preventScroll: true })
  }

  function choose(index: number) {
    if (choices[index]) onChange(choices[index])
    close()
  }

  return (
    <div className="browse-time-field">
      <span aria-hidden="true">Time {requiredFields && <span className="error">*</span>}</span>
      <button
        ref={trigger}
        className="browse-tag-trigger browse-time-trigger"
        type="button"
        aria-label={`${label}: ${display}${requiredFields ? ' (required)' : ''}`}
        aria-describedby={errorId}
        aria-invalid={errorId ? true : undefined}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={id}
        disabled={disabled || choices.length === 0}
        popoverTarget={id}
        onKeyDown={(event) => {
          if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
          event.preventDefault()
          listbox.current?.showPopover({ source: event.currentTarget })
        }}
      >
        {display}
        <svg
          width="16"
          height="16"
          viewBox="0 0 16 16"
          fill="none"
          stroke="currentColor"
          aria-hidden="true"
        >
          <path d="m4 6 4 4 4-4" />
        </svg>
      </button>
      <div
        ref={listbox}
        id={id}
        className="asset-action-menu browse-time-listbox"
        role="listbox"
        aria-label={label}
        aria-activedescendant={`${id}-${active}`}
        tabIndex={0}
        popover="auto"
        onToggle={(event) => {
          const list = event.currentTarget
          const visible = list.matches(':popover-open')
          setOpen(visible)
          if (!visible) return
          const index = Math.max(0, choices.indexOf(value))
          setActive(index)
          requestAnimationFrame(() => {
            if (!list.matches(':popover-open') || !trigger.current) return
            placeCatalogPopover(trigger.current, list)
            list.focus({ preventScroll: true })
            const row = list.children[index]?.getBoundingClientRect()
            if (!row) return
            const viewportTop = list.getBoundingClientRect().top + list.clientTop
            list.scrollTop += row.top + row.height / 2 - (viewportTop + list.clientHeight / 2)
          })
        }}
        onKeyDown={(event) => {
          if (event.key === 'Escape' || event.key === 'Tab') {
            if (event.key === 'Escape') event.preventDefault()
            close()
            return
          }
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault()
            choose(active)
            return
          }
          const last = choices.length - 1
          const index = {
            ArrowUp: Math.max(0, active - 1),
            ArrowDown: Math.min(last, active + 1),
            Home: 0,
            End: last,
          }[event.key]
          if (index === undefined) return
          event.preventDefault()
          setActive(index)
          const list = event.currentTarget
          const row = list.children[index]?.getBoundingClientRect()
          if (!row) return
          const top = list.getBoundingClientRect().top + list.clientTop
          const bottom = top + list.clientHeight
          if (row.top < top) list.scrollTop += row.top - top
          if (row.bottom > bottom) list.scrollTop += row.bottom - bottom
        }}
      >
        {choices.map((time, index) => (
          <div
            key={time}
            id={`${id}-${index}`}
            role="option"
            aria-selected={time === value}
            data-active={index === active || undefined}
            onClick={() => choose(index)}
          >
            {time}
          </div>
        ))}
      </div>
    </div>
  )
}

export function PeriodBoundary({
  label,
  value,
  onChange,
  choices = timeSlots,
  minDate,
  maxDate,
  disabled = false,
  requiredFields,
  errorId,
}: {
  label: string
  value: DateTimeDraft
  onChange: (value: DateTimeDraft) => void
  choices?: readonly string[]
  minDate?: string
  maxDate?: string
  disabled?: boolean
  requiredFields?: boolean
  errorId?: string
}) {
  return (
    <fieldset className="browse-period-boundary" disabled={disabled}>
      <legend>{label}</legend>
      <label>
        <span>
          Date{' '}
          {requiredFields && (
            <span className="error" aria-hidden="true">
              *
            </span>
          )}
        </span>
        <input
          type="date"
          aria-label={`${label} date`}
          aria-describedby={errorId}
          aria-invalid={errorId ? true : undefined}
          value={value.date}
          min={minDate}
          max={maxDate}
          onChange={(event) => onChange({ ...value, date: event.target.value })}
          required
        />
      </label>
      <BrowseTimeSelect
        label={`${label} time`}
        value={value.time}
        onChange={(time) => onChange({ ...value, time })}
        choices={choices}
        disabled={disabled}
        requiredFields={requiredFields}
        errorId={errorId}
      />
    </fieldset>
  )
}

export default function BrowsePeriodPicker({
  start,
  end,
  onPeriod,
}: {
  start: string | null
  end: string | null
  onPeriod: (start: string | null, end: string | null) => void
}) {
  const errorId = useId()
  // The route key changes when the applied period or provider/item scope changes.
  const [from, setFrom] = useState(() =>
    start === null && end === null ? nextKstStart() : toKstDraft(start),
  )
  const [to, setTo] = useState(() => toKstDraft(end))
  const [error, setError] = useState(() =>
    start !== null || end !== null ? periodError(from, to) : '',
  )
  return (
    <form
      className="card browse-search browse-period"
      aria-describedby={error ? errorId : undefined}
      noValidate
      onSubmit={(event) => {
        event.preventDefault()
        const message = periodError(from, to)
        setError(message)
        if (!message) onPeriod(kstTimestamp(from), kstTimestamp(to))
      }}
    >
      <h3>Availability period (KST)</h3>
      <PeriodBoundary label="Start" value={from} onChange={setFrom} />
      <PeriodBoundary label="End" value={to} onChange={setTo} />
      <div className="browse-filter-actions">
        <button className="primary-button" type="submit">
          Check availability
        </button>
        <button
          type="button"
          className="text-button"
          onClick={() => {
            if (start !== null || end !== null) {
              onPeriod(null, null)
            } else {
              setFrom(nextKstStart())
              setTo({ date: '', time: '' })
              setError('')
            }
          }}
        >
          Clear period
        </button>
      </div>
      {error && (
        <p id={errorId} className="error" role="alert">
          {error}
        </p>
      )}
    </form>
  )
}
