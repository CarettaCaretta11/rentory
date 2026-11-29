import { useEffect, useRef, useState } from 'react'
import placeholder from './photo-placeholder.svg'
import './ItemTypePhotos.css'

export function CatalogPhotoImage({
  url,
  alt,
  eager = false,
}: {
  url: string | null
  alt: string
  eager?: boolean
}) {
  const [failedUrl, setFailedUrl] = useState<string | null>(null)
  const [coverUrl, setCoverUrl] = useState<string | null>(null)
  const showPlaceholder = !url || url === failedUrl
  return (
    <img
      src={showPlaceholder ? placeholder : url}
      data-cover={!showPlaceholder && coverUrl === url ? true : undefined}
      data-placeholder={showPlaceholder || undefined}
      alt={showPlaceholder && url && alt ? `${alt} (image unavailable)` : alt}
      loading={eager ? 'eager' : 'lazy'}
      decoding="async"
      onLoad={({ currentTarget: image }) => {
        if (showPlaceholder || eager) return
        const ratio = image.naturalWidth / image.naturalHeight
        setCoverUrl(ratio >= 0.8 && ratio <= 1.25 ? url : null)
      }}
      onError={() => setFailedUrl(url)}
    />
  )
}

export function CatalogPhotoPreview({
  photos,
  initialIndex = 0,
  onClose,
}: {
  photos: { url: string; label: string }[]
  initialIndex?: number
  onClose: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const close = useRef<HTMLButtonElement>(null)
  const [index, setIndex] = useState(initialIndex)
  const photo = photos[index]

  useEffect(() => {
    if (dialog.current && !dialog.current.open) dialog.current.showModal()
    close.current?.focus()
  }, [])

  function step(direction: number) {
    setIndex((current) => (current + direction + photos.length) % photos.length)
  }

  return (
    <dialog
      className="catalog-photo-preview"
      ref={dialog}
      aria-label={photo.label}
      onClick={(event) => {
        if (event.target === event.currentTarget) event.currentTarget.close()
      }}
      onClose={(event) => {
        event.stopPropagation()
        onClose()
      }}
      onKeyDown={(event) => {
        if (photos.length < 2 || (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight')) return
        event.preventDefault()
        step(event.key === 'ArrowLeft' ? -1 : 1)
      }}
    >
      <button
        ref={close}
        className="catalog-lightbox-close"
        type="button"
        aria-label="Close photo preview"
        onClick={() => dialog.current?.close()}
      >
        <svg
          viewBox="0 0 24 24"
          width="24"
          height="24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          aria-hidden="true"
        >
          <path d="m6 6 12 12M18 6 6 18" />
        </svg>
      </button>
      <CatalogPhotoImage key={photo.url} url={photo.url} alt={photo.label} eager />
      {photos.length > 1 && (
        <div className="catalog-lightbox-navigation">
          <button type="button" onClick={() => step(-1)}>
            Previous photo
          </button>
          <span aria-live="polite">
            {index + 1} / {photos.length}
          </span>
          <button type="button" onClick={() => step(1)}>
            Next photo
          </button>
        </div>
      )}
    </dialog>
  )
}
