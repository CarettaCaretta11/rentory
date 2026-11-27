import { useEffect, useLayoutEffect, useRef, type ComponentProps } from 'react'

export function RequiredMark() {
  return (
    <span className="required-mark" aria-label="required">
      *
    </span>
  )
}

export function CharacterCount({ value, limit, id }: { value: string; limit: number; id: string }) {
  return (
    <span className="character-count" id={id}>
      {value.length} / {limit}
    </span>
  )
}

export function FieldError({ id, message }: { id: string; message?: string }) {
  if (!message) return null
  return (
    <span className="field-error" id={id} role="alert">
      {message}
    </span>
  )
}

function resizeCatalogTextarea(textarea: HTMLTextAreaElement) {
  textarea.style.height = 'auto'
  textarea.style.height =
    String(textarea.scrollHeight + textarea.offsetHeight - textarea.clientHeight) + 'px'
}

export function AutoTextarea({ value, ...props }: ComponentProps<'textarea'>) {
  const ref = useRef<HTMLTextAreaElement>(null)
  useLayoutEffect(() => {
    if (ref.current?.clientWidth) resizeCatalogTextarea(ref.current)
  }, [value])
  useEffect(() => {
    const textarea = ref.current
    if (!textarea) return
    let width = 0
    const observer = new ResizeObserver(() => {
      if (width === textarea.clientWidth) return
      width = textarea.clientWidth
      if (width) resizeCatalogTextarea(textarea)
    })
    observer.observe(textarea)
    return () => observer.disconnect()
  }, [])
  return <textarea {...props} ref={ref} value={value} className="catalog-autogrow" />
}
