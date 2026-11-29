import { useEffect, useId, useRef, useState } from 'react'

import { placeCatalogPopover } from './catalogPopover'

export default function CatalogActionMenu({
  subject,
  actions,
  disabled = false,
}: {
  subject: string
  disabled?: boolean
  actions: { label: string; icon: string; onSelect: () => void; destructive?: boolean }[]
}) {
  const id = useId()
  const trigger = useRef<HTMLButtonElement>(null)
  const menu = useRef<HTMLDivElement>(null)
  const focusLast = useRef(false)
  const [expanded, setExpanded] = useState(false)
  function placeMenu() {
    if (!trigger.current || !menu.current) return
    placeCatalogPopover(trigger.current, menu.current)
  }

  useEffect(() => {
    if (!expanded) return
    window.addEventListener('resize', placeMenu)
    window.addEventListener('scroll', placeMenu, true)
    return () => {
      window.removeEventListener('resize', placeMenu)
      window.removeEventListener('scroll', placeMenu, true)
    }
  }, [expanded])

  function closeMenu() {
    menu.current?.hidePopover()
    trigger.current?.focus()
  }

  return (
    <>
      <button
        ref={trigger}
        type="button"
        className="asset-menu-trigger"
        aria-label={`More actions for ${subject}`}
        aria-haspopup="menu"
        aria-expanded={expanded}
        aria-controls={id}
        popoverTarget={id}
        disabled={disabled}
        onKeyDown={(event) => {
          if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
          event.preventDefault()
          focusLast.current = event.key === 'ArrowUp'
          menu.current?.showPopover({ source: event.currentTarget })
        }}
      >
        <svg width="20" height="20" viewBox="0 0 20 20" fill="currentColor" aria-hidden="true">
          <circle cx="4" cy="10" r="1.6" />
          <circle cx="10" cy="10" r="1.6" />
          <circle cx="16" cy="10" r="1.6" />
        </svg>
      </button>
      <div
        id={id}
        ref={menu}
        popover="auto"
        role="menu"
        aria-label={`Actions for ${subject}`}
        className="asset-action-menu"
        onToggle={(event) => {
          const isOpen = event.currentTarget.matches(':popover-open')
          setExpanded(isOpen)
          if (!isOpen) return
          placeMenu()
          const buttons = event.currentTarget.querySelectorAll('button')
          buttons[focusLast.current ? buttons.length - 1 : 0]?.focus()
          focusLast.current = false
        }}
        onKeyDown={(event) => {
          if (event.key === 'Escape' || event.key === 'Tab') {
            if (event.key === 'Escape') event.preventDefault()
            closeMenu()
            return
          }
          if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return
          event.preventDefault()
          const buttons = Array.from(event.currentTarget.querySelectorAll('button'))
          const index = buttons.findIndex((button) => button === document.activeElement)
          const next =
            event.key === 'Home'
              ? 0
              : event.key === 'End'
                ? buttons.length - 1
                : (index + (event.key === 'ArrowDown' ? 1 : buttons.length - 1)) % buttons.length
          buttons[next]?.focus()
        }}
      >
        {actions.map((action) => (
          <div key={action.label} role="presentation">
            {action.destructive && <hr role="separator" />}
            <button
              type="button"
              role="menuitem"
              tabIndex={-1}
              className={action.destructive ? 'asset-menu-destructive' : undefined}
              onClick={() => {
                closeMenu()
                action.onSelect()
              }}
            >
              <svg
                width="18"
                height="18"
                viewBox="0 0 20 20"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.4"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <path d={action.icon} />
              </svg>
              {action.label}
            </button>
          </div>
        ))}
      </div>
    </>
  )
}
