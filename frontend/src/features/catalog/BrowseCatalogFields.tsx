import { useEffect, useId, useRef, useState } from 'react'
import type { components } from '../../api/schema'
import { placeCatalogPopover } from './catalogPopover'

const iconPaths = {
  building: 'M3 21h18M6 21V5l12-2v18M10 8h.01M14 8h.01M10 12h.01M14 12h.01M10 16h.01M14 16h.01',
  location: 'M20 10c0 5-8 11-8 11S4 15 4 10a8 8 0 1 1 16 0ZM12 13a3 3 0 1 0 0-6 3 3 0 0 0 0 6Z',
  search: 'm21 21-5-5m2-5a7 7 0 1 1-14 0 7 7 0 0 1 14 0Z',
  clear: 'm6 6 12 12M18 6 6 18',
  left: 'M19 12H5m7-7-7 7 7 7',
  right: 'M5 12h14m-7-7 7 7-7 7',
}

export function BrowseIcon({ name }: { name: keyof typeof iconPaths }) {
  return (
    <svg
      viewBox="0 0 24 24"
      width="20"
      height="20"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d={iconPaths[name]} />
    </svg>
  )
}

export function BrowseSearchField({
  label,
  query,
  onQuery,
}: {
  label: string
  query: string
  onQuery: (next: string) => void
}) {
  const input = useRef<HTMLInputElement>(null)
  const [urlQuery, setUrlQuery] = useState(query)
  const [draft, setDraft] = useState(query)
  if (query !== urlQuery) {
    setUrlQuery(query)
    setDraft(query)
  }

  useEffect(() => {
    const next = draft.trim()
    if (next === query) return
    const timeout = window.setTimeout(() => onQuery(next), 300)
    return () => window.clearTimeout(timeout)
  }, [draft, onQuery, query])

  return (
    <div className="browse-search-field" role="search" aria-label={label}>
      <BrowseIcon name="search" />
      <input
        ref={input}
        aria-label={label}
        autoComplete="off"
        type="search"
        placeholder={label}
        maxLength={100}
        value={draft}
        onChange={(event) => setDraft(event.target.value)}
      />
      {draft && (
        <button
          type="button"
          className="browse-clear-search"
          aria-label={`Clear ${label.toLowerCase()}`}
          onClick={() => {
            setDraft('')
            if (query) onQuery('')
            input.current?.focus()
          }}
        >
          <BrowseIcon name="clear" />
        </button>
      )}
    </div>
  )
}

export function BrowseTagFilter({
  tags,
  selected,
  onChange,
}: {
  tags: components['schemas']['BrowseLabel'][]
  selected: string[]
  onChange: (ids: string[]) => void
}) {
  const id = useId()
  const trigger = useRef<HTMLButtonElement>(null)
  const popover = useRef<HTMLDivElement>(null)
  const [open, setOpen] = useState(false)

  useEffect(() => {
    if (!open) return
    const place = () => {
      if (trigger.current && popover.current) placeCatalogPopover(trigger.current, popover.current)
    }
    window.addEventListener('resize', place)
    window.addEventListener('scroll', place, true)
    return () => {
      window.removeEventListener('resize', place)
      window.removeEventListener('scroll', place, true)
    }
  }, [open])

  return (
    <>
      <div className="browse-tag-filter">
        <span aria-hidden="true">Tags</span>
        <button
          type="button"
          className="browse-tag-trigger"
          ref={trigger}
          popoverTarget={id}
          aria-controls={id}
          aria-expanded={open}
          aria-label={selected.length ? `Tags, ${selected.length} selected` : 'Tags'}
        >
          {selected.length ? `${selected.length} selected` : 'All tags'}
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
          id={id}
          ref={popover}
          popover="auto"
          className="asset-action-menu browse-tag-popover"
          onToggle={(event) => {
            const visible = event.currentTarget.matches(':popover-open')
            setOpen(visible)
            if (visible && trigger.current) {
              placeCatalogPopover(trigger.current, event.currentTarget)
              event.currentTarget
                .querySelector<HTMLElement>('input:not(:disabled), [tabindex="-1"]')
                ?.focus()
            }
          }}
        >
          <fieldset>
            <legend>Filter by tags</legend>
            {tags.length === 0 && (
              <p className="muted" tabIndex={-1}>
                No tags are assigned to public items from this provider.
              </p>
            )}
            {tags.map((tag) => {
              const value = String(tag.id)
              const checked = selected.includes(value)
              return (
                <label key={tag.id}>
                  <input
                    type="checkbox"
                    checked={checked}
                    disabled={!checked && selected.length === 10}
                    onChange={() =>
                      onChange(
                        checked ? selected.filter((id) => id !== value) : [...selected, value],
                      )
                    }
                  />
                  <span>{tag.name}</span>
                </label>
              )
            })}
            {selected.length === 10 && <p className="muted">Up to 10 tags can be selected.</p>}
          </fieldset>
        </div>
      </div>
      {selected.length > 0 && (
        <div className="browse-tag-selection" role="group" aria-label="Selected tags">
          {tags
            .filter((tag) => selected.includes(String(tag.id)))
            .map((tag) => (
              <button
                key={tag.id}
                type="button"
                className="browse-tag-chip"
                aria-label={`Remove tag ${tag.name}`}
                onClick={() => {
                  trigger.current?.focus()
                  onChange(selected.filter((id) => id !== String(tag.id)))
                }}
              >
                {tag.name}
                <BrowseIcon name="clear" />
              </button>
            ))}
          <button
            type="button"
            className="text-button"
            onClick={() => {
              trigger.current?.focus()
              onChange([])
            }}
          >
            Clear tags
          </button>
        </div>
      )}
    </>
  )
}

export function BrowseTagList({
  tags,
  limit = tags.length,
}: {
  tags: components['schemas']['BrowseLabel'][]
  limit?: number
}) {
  if (!tags.length) return null
  const extra = tags.length - limit
  return (
    <ul className="browse-item-tags" aria-label="Item tags">
      {tags.slice(0, limit).map((tag) => (
        <li className="browse-tag-chip" key={tag.id}>
          {tag.name}
        </li>
      ))}
      {extra > 0 && (
        <li
          className="browse-tag-chip"
          title={tags
            .slice(limit)
            .map(({ name }) => name)
            .join(', ')}
        >
          <span aria-hidden="true">+{extra}</span>
          <span className="browse-visually-hidden">{extra} more tags</span>
        </li>
      )}
    </ul>
  )
}

export function ProviderCounter({ counter }: { counter: components['schemas']['Counter'] | null }) {
  return (
    <div className="browse-counter">
      <strong>
        <BrowseIcon name="location" />
        Counter
      </strong>
      {counter ? (
        <>
          <span>{counter.place_name}</span>
          <span className="muted">{counter.location_guidance}</span>
        </>
      ) : (
        <span className="muted">Counter not configured.</span>
      )}
    </div>
  )
}

export function BrowsePagination({
  page,
  page_size,
  total,
  onPage,
}: {
  page: number
  page_size: number
  total: number
  onPage: (next: number) => void
}) {
  const lastPage = Math.max(1, Math.ceil(total / page_size))
  if (lastPage === 1 && page === 1) return null

  return (
    <nav className="catalog-pagination" aria-label="Results pages">
      <button type="button" disabled={page <= 1} onClick={() => onPage(page - 1)}>
        Previous
      </button>
      <span>
        Page {page} of {lastPage}
      </span>
      <button type="button" disabled={page >= lastPage} onClick={() => onPage(page + 1)}>
        Next
      </button>
    </nav>
  )
}

export function LendingTargetLabel({ target }: { target: components['schemas']['LendingTarget'] }) {
  return target === 'both'
    ? 'Individuals and organizations'
    : target === 'individuals_only'
      ? 'Individuals only'
      : 'Organizations only'
}
