export function placeCatalogPopover(trigger: HTMLElement, menu: HTMLElement) {
  const anchor = trigger.getBoundingClientRect()
  const { offsetWidth, offsetHeight } = menu
  const bounds = document.documentElement
  const top =
    anchor.bottom + 4 + offsetHeight <= bounds.clientHeight - 8
      ? anchor.bottom + 4
      : anchor.top - offsetHeight - 4
  menu.style.left = `${Math.max(8, Math.min(anchor.right - offsetWidth, bounds.clientWidth - offsetWidth - 8))}px`
  menu.style.top = `${Math.max(8, top)}px`
}
