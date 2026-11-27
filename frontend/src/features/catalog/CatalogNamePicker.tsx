import { useEffect, useId, useRef, useState } from 'react'
import { ApiError } from '../../api/client'
import { FieldError, RequiredMark } from './CatalogFormFields'

type Choice = { id: number; name: string }

export default function CatalogNamePicker({
  kind,
  choices,
  selected,
  onChange,
  onCreate,
  disabled,
  unavailable,
  error,
}: {
  kind: 'category' | 'tag'
  choices: Choice[]
  selected: number[]
  onChange: (ids: number[]) => void
  onCreate: (name: string) => Promise<Choice>
  disabled: boolean
  unavailable: boolean
  error?: string
}) {
  const id = useId()
  const input = useRef<HTMLInputElement>(null)
  const addInput = useRef<HTMLInputElement>(null)
  const [search, setSearch] = useState<string | null>(null)
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(-1)
  const [draft, setDraft] = useState<string | null>(null)
  const [creating, setCreating] = useState(false)
  const [createError, setCreateError] = useState('')
  const single = kind === 'category'
  const name = search?.trim() ?? ''
  const normalized = name.toLowerCase()
  const maxed = !single && selected.length >= 10
  const selectedName = choices.find(({ id }) => id === selected[0])?.name
  const matches = choices.filter((choice) => choice.name.trim().toLowerCase().includes(normalized))
  const suggestions = single ? matches : matches.filter((choice) => !selected.includes(choice.id))
  const showAdd = Boolean(name) && matches.length === 0 && !unavailable
  const optionCount = suggestions.length + Number(showAdd)
  const activeIndex = active < optionCount ? active : -1
  const adding = draft !== null
  const expanded = open && !disabled && !maxed && !adding
  const label = single ? 'Category' : 'Tags'

  useEffect(() => {
    if (adding) addInput.current?.focus()
  }, [adding])

  function closeSearch() {
    setOpen(false)
    setActive(-1)
    setSearch(null)
  }

  function select(choice: Choice) {
    onChange(single ? [choice.id] : [...selected, choice.id])
    closeSearch()
  }

  function openAdd() {
    setDraft(name)
    setCreateError('')
    closeSearch()
  }

  function closeAdd() {
    setDraft(null)
    setCreateError('')
    input.current?.focus()
    closeSearch()
  }

  async function create() {
    if (draft === null || creating || disabled || maxed) return
    const value = draft.trim()
    if (!value || value.length > 30) {
      setCreateError('Enter a name from 1 to 30 characters.')
      return
    }
    if (choices.some((choice) => choice.name.trim().toLowerCase() === value.toLowerCase())) {
      setCreateError(`That ${kind} already exists. Choose it in the selector.`)
      return
    }
    setCreating(true)
    setCreateError('')
    try {
      const created = await onCreate(value)
      closeAdd()
      select(created)
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 409) {
        setCreateError(`That ${kind} already exists. Choose it in the selector.`)
      } else if (reason instanceof ApiError && Array.isArray(reason.detail)) {
        setCreateError(`Could not add the ${kind}. Enter a name from 1 to 30 characters.`)
      } else {
        setCreateError(`Could not add the ${kind}. Try again.`)
      }
    } finally {
      setCreating(false)
    }
  }

  return (
    <div
      className="catalog-picker"
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) closeSearch()
      }}
    >
      <div className="catalog-picker-heading">
        <label className="field-label" htmlFor={id}>
          {label} {single ? <RequiredMark /> : <span className="muted">(optional)</span>}
        </label>
        <button
          type="button"
          className="catalog-inline-add"
          onClick={openAdd}
          disabled={disabled || maxed || adding}
          aria-expanded={adding}
          aria-controls={adding ? `${id}-create` : undefined}
        >
          + Add {kind}
        </button>
      </div>
      <div className={`catalog-picker-control${single ? ' catalog-picker-single' : ''}`}>
        {!single && selected.length > 0 && (
          <ul className="catalog-picker-chips" aria-label="Selected tags">
            {selected.map((itemId) => {
              const title = choices.find((choice) => choice.id === itemId)?.name
              return (
                <li key={itemId}>
                  <span>{title ?? 'Loading…'}</span>
                  <button
                    type="button"
                    aria-label={`Remove tag ${title ?? ''}`}
                    disabled={disabled || adding}
                    onClick={() => {
                      onChange(selected.filter((value) => value !== itemId))
                      input.current?.focus()
                      setOpen(true)
                    }}
                  >
                    ×
                  </button>
                </li>
              )
            })}
          </ul>
        )}
        <div className="catalog-picker-input">
          <input
            ref={input}
            id={id}
            role="combobox"
            autoComplete="off"
            aria-autocomplete="list"
            aria-expanded={expanded}
            aria-controls={expanded ? `${id}-options` : undefined}
            aria-activedescendant={
              expanded && activeIndex >= 0 ? `${id}-option-${activeIndex}` : undefined
            }
            aria-required={single || undefined}
            aria-invalid={Boolean(error)}
            aria-describedby={
              [error && `${id}-error`, !single && `${id}-count`].filter(Boolean).join(' ') ||
              undefined
            }
            disabled={disabled}
            readOnly={adding || maxed}
            placeholder={
              maxed ? 'Tag limit reached' : single ? 'Select or search categories' : 'Search tags'
            }
            value={search ?? (single ? (selectedName ?? '') : '')}
            onFocus={(event) => {
              setOpen(true)
              if (single && search === null) event.currentTarget.select()
            }}
            onClick={() => setOpen(true)}
            onChange={(event) => {
              setSearch(event.target.value)
              setActive(-1)
              setOpen(true)
            }}
            onKeyDown={(event) => {
              if (event.key === 'Enter') event.preventDefault()
              if (event.key === 'Escape' && expanded) {
                event.preventDefault()
                event.stopPropagation()
                closeSearch()
                return
              }
              if (maxed || adding) return
              if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
                event.preventDefault()
                setOpen(true)
                if (optionCount) {
                  const index =
                    event.key === 'ArrowDown'
                      ? (activeIndex + 1) % optionCount
                      : activeIndex <= 0
                        ? optionCount - 1
                        : activeIndex - 1
                  setActive(index)
                  requestAnimationFrame(() =>
                    document
                      .getElementById(`${id}-option-${index}`)
                      ?.scrollIntoView({ block: 'nearest' }),
                  )
                }
              }
              if (event.key === 'Enter' && expanded && activeIndex >= 0) {
                const choice = suggestions[activeIndex]
                if (choice) select(choice)
                else openAdd()
              }
            }}
          />
          {single && (
            <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
              <path d="m4 6 4 4 4-4" fill="none" stroke="currentColor" strokeWidth="1.5" />
            </svg>
          )}
        </div>
        {expanded && (
          <div className="catalog-picker-popup">
            {unavailable && <p className="muted">Suggestions are currently unavailable.</p>}
            {showAdd && (
              <p className="catalog-picker-empty" role="status">
                No {kind} found for ‘{name}’.
              </p>
            )}
            {!single && matches.length > 0 && suggestions.length === 0 && (
              <p className="muted" role="status">
                All matching tags are already selected.
              </p>
            )}
            {!unavailable && !name && !choices.length && (
              <p className="muted">No {kind === 'tag' ? 'tags' : 'categories'} yet.</p>
            )}
            <ul id={`${id}-options`} role="listbox" aria-label={`${label} suggestions`}>
              {suggestions.map((choice, index) => (
                <li
                  key={choice.id}
                  id={`${id}-option-${index}`}
                  role="option"
                  aria-selected={
                    activeIndex === index ||
                    (activeIndex < 0 && single && selected.includes(choice.id))
                  }
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={() => select(choice)}
                >
                  {choice.name}
                </li>
              ))}
              {showAdd && (
                <li
                  className="catalog-picker-add"
                  id={`${id}-option-${suggestions.length}`}
                  role="option"
                  aria-selected={activeIndex === suggestions.length}
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={openAdd}
                >
                  + Add {kind} ‘{name}’
                </li>
              )}
            </ul>
          </div>
        )}
      </div>
      {adding && (
        <div className="catalog-picker-create" id={`${id}-create`}>
          <label htmlFor={`${id}-new-name`} className="field-label">
            {single ? 'Category' : 'Tag'} name <RequiredMark />
          </label>
          <input
            ref={addInput}
            id={`${id}-new-name`}
            maxLength={30}
            aria-required
            aria-invalid={Boolean(createError)}
            aria-describedby={createError ? `${id}-create-error` : undefined}
            value={draft}
            readOnly={creating}
            onChange={(event) => {
              setDraft(event.target.value)
              setCreateError('')
            }}
            onKeyDown={(event) => {
              if (event.key === 'Enter') {
                event.preventDefault()
                void create()
              }
              if (event.key === 'Escape') {
                event.preventDefault()
                event.stopPropagation()
                if (!creating) closeAdd()
              }
            }}
          />
          <FieldError id={`${id}-create-error`} message={createError} />
          <div className="catalog-picker-create-actions">
            <button type="button" disabled={creating} onClick={closeAdd}>
              Cancel
            </button>
            <button
              type="button"
              className="primary-button"
              disabled={creating}
              onClick={() => void create()}
            >
              {creating ? 'Adding…' : `Add ${kind}`}
            </button>
          </div>
        </div>
      )}
      {!single && (
        <span className="character-count catalog-picker-counter" id={`${id}-count`}>
          {selected.length} / 10 tags selected
        </span>
      )}
      <FieldError id={`${id}-error`} message={error} />
    </div>
  )
}
