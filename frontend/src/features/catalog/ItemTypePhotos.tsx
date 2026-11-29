import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useId, useRef, useState, type ComponentProps, type FormEvent } from 'react'
import { ApiError, api } from '../../api/client'
import type { components } from '../../api/schema'
import CatalogActionMenu from './CatalogActionMenu'
import placeholder from './photo-placeholder.svg'
import './ItemTypePhotos.css'

type Photo = components['schemas']['ItemTypePhotoOut']
type Upload = {
  file: File
  status: 'pending' | 'uploading' | 'saved' | 'failed' | 'skipped'
  error?: string
}
type Change =
  | { kind: 'upload'; uploads: Upload[]; slots: number; run: number }
  | { kind: 'representative' | 'delete'; id: number }

const maxFileSize = 16 * 1024 * 1024

const photoLimit = 5

function messageFor(error: unknown) {
  if (error instanceof ApiError) {
    if (typeof error.detail === 'string') return error.detail
    if (Array.isArray(error.detail)) return 'Choose a valid image file.'
  }
  return error instanceof Error ? error.message : 'Could not save the photo.'
}

function prepareUpload(file: File): Upload {
  if (file.size === 0) return { file, status: 'failed', error: 'The file is empty.' }
  if (file.size > maxFileSize) {
    return { file, status: 'failed', error: 'Images must be 16 MiB or smaller.' }
  }
  return { file, status: 'pending' }
}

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

function thumbnailUrl(photo: Photo) {
  return photo.content_url.replace(/(?=\?|$)/, '/thumbnail')
}

export default function ItemTypePhotos({
  providerId,
  itemId,
  itemName,
  onClose,
}: {
  providerId: number
  itemId: number
  itemName: string
  onClose: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const removalDialog = useRef<HTMLDialogElement>(null)
  const galleryHeading = useRef<HTMLHeadingElement>(null)
  const removalOpener = useRef<HTMLElement | null>(null)
  const [removal, setRemoval] = useState<Photo | null>(null)
  const removalTitle = useId()
  const removalDescription = useId()
  const input = useRef<HTMLInputElement>(null)
  const title = useId()
  const fileId = useId()
  const client = useQueryClient()
  const run = useRef(0)
  const [uploads, setUploads] = useState<Upload[]>([])
  const [preview, setPreview] = useState<Omit<
    ComponentProps<typeof CatalogPhotoPreview>,
    'onClose'
  > | null>(null)
  const path = `/providers/${providerId}/item-types/${itemId}/photos`
  const queryKey = ['provider', providerId, 'catalog', 'photos', itemId] as const
  const itemQueryKey = ['provider', providerId, 'catalog', 'item-types'] as const
  const photos = useQuery({
    queryKey,
    queryFn: ({ signal }) => api.get<Photo[]>(path, { signal }),
  })

  useEffect(() => {
    const element = dialog.current
    if (element && !element.open) element.showModal()
    // Native dialog dismissal restores focus to the button that opened it.
  }, [])

  useEffect(() => {
    if (removal && removalDialog.current && !removalDialog.current.open) {
      removalDialog.current.showModal()
    }
  }, [removal])

  function isCurrent(id: number) {
    return id === run.current && Boolean(dialog.current?.open)
  }

  function updateUpload(id: number, index: number, result: Partial<Upload>) {
    if (isCurrent(id)) {
      setUploads((current) =>
        current.map((entry, i) => (i === index ? { ...entry, ...result } : entry)),
      )
    }
  }

  const change = useMutation({
    mutationFn: async (action: Change) => {
      if (action.kind === 'upload') {
        let remaining = action.slots
        for (const [index, entry] of action.uploads.entries()) {
          // Let a request already sent settle, but stop sending queued files on dismissal.
          if (!isCurrent(action.run)) break
          if (entry.status !== 'pending') continue
          if (remaining === 0) {
            updateUpload(action.run, index, {
              status: 'skipped',
              error: 'The item already has five photos.',
            })
            continue
          }
          updateUpload(action.run, index, { status: 'uploading' })
          const data = new FormData()
          data.set('file', entry.file)
          try {
            await api.post<Photo>(path, data)
            remaining -= 1
            updateUpload(action.run, index, { status: 'saved' })
          } catch (error) {
            if (error instanceof ApiError && error.status === 409) remaining = 0
            updateUpload(action.run, index, { status: 'failed', error: messageFor(error) })
          }
        }
      } else if (action.kind === 'representative') {
        return api.patch<Photo>(`${path}/${action.id}/representative`)
      } else {
        await api.delete(`${path}/${action.id}`)
      }
    },
    onSuccess: (updated, action) => {
      if (updated) {
        client.setQueryData<Photo[]>(queryKey, (current) =>
          current?.map((photo) => ({ ...photo, is_representative: photo.id === updated.id })),
        )
        client.setQueriesData<components['schemas']['ItemTypePage']>(
          { queryKey: itemQueryKey },
          (page) =>
            page && {
              ...page,
              items: page.items.map((item) =>
                item.id === itemId
                  ? { ...item, representative_thumbnail_url: thumbnailUrl(updated) }
                  : item,
              ),
            },
        )
      }
      if (action.kind === 'upload' && isCurrent(action.run)) {
        if (input.current) input.current.value = ''
      }
    },
    onSettled: async (_, error, action) => {
      await Promise.all([
        client.invalidateQueries({ queryKey, exact: true }),
        client.invalidateQueries({ queryKey: itemQueryKey }),
      ])
      if (action.kind === 'delete' && !error && removalDialog.current?.open) {
        removalDialog.current.close()
        galleryHeading.current?.focus()
      }
    },
  })
  const rows = (photos.data ?? []).toSorted(
    (left, right) => Number(right.is_representative) - Number(left.is_representative),
  )
  const previewPhotos = rows.map((photo, index) => ({
    url: photo.content_url,
    label: photo.is_representative
      ? `Cover photo for ${itemName}`
      : `${itemName}, photo ${index + 1}`,
  }))
  const slots = Math.max(0, photoLimit - rows.length)
  const awaitingUpload = uploads.filter(({ status }) => status === 'pending').length
  const completed = uploads.filter(
    ({ status }) => status !== 'pending' && status !== 'uploading',
  ).length
  const removing = change.isPending && change.variables?.kind === 'delete'
  const uploading = change.isPending && change.variables?.kind === 'upload'

  const batch = uploading && change.variables?.kind === 'upload' ? change.variables : null
  const reserved = batch
    ? Math.min(
        batch.slots,
        uploads.filter(
          ({ status }) => status === 'pending' || status === 'uploading' || status === 'saved',
        ).length,
      )
    : 0
  const remaining = batch ? Math.min(slots, batch.slots - reserved) : slots

  function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!awaitingUpload || !slots || change.isPending) return
    change.mutate({ kind: 'upload', uploads, slots, run: ++run.current })
  }

  return (
    <dialog
      className="catalog-dialog"
      ref={dialog}
      aria-labelledby={title}
      onClose={() => {
        run.current += 1
        onClose()
      }}
    >
      <div className="dialog-heading">
        <h2 id={title} ref={galleryHeading} tabIndex={-1}>
          Photos for {itemName}
        </h2>
        <button
          type="button"
          className="dialog-close"
          aria-label="Close"
          onClick={() => dialog.current?.close()}
        >
          ×
        </button>
      </div>
      <div className="catalog-form catalog-photos">
        {photos.isPending && <p role="status">Loading photos…</p>}
        {photos.isError && (
          <p className="error" role="alert">
            {messageFor(photos.error)}
          </p>
        )}
        {photos.data && (
          <>
            <form className="catalog-form" onSubmit={upload}>
              <div className="catalog-photo-toolbar">
                <p className="muted">
                  {rows.length} / {photoLimit} photos
                </p>
                <button
                  className="primary-button"
                  type="button"
                  aria-describedby={`${fileId}-help`}
                  disabled={!remaining || change.isPending}
                  onClick={() => input.current?.click()}
                >
                  Add photos
                </button>
              </div>
              <input
                ref={input}
                id={fileId}
                type="file"
                hidden
                multiple
                accept="image/jpeg,image/png,image/webp"
                aria-describedby={`${fileId}-help`}
                disabled={!remaining || change.isPending}
                onChange={(event) => {
                  setUploads(Array.from(event.target.files ?? [], prepareUpload))
                  change.reset()
                }}
              />
              <small className="muted" id={`${fileId}-help`}>
                {slots === 0
                  ? 'Maximum of five photos reached. Remove one to add another.'
                  : uploading
                    ? `${remaining} upload slots remaining during this batch.`
                    : `${slots} ${slots === 1 ? 'slot' : 'slots'} remaining. JPEG, PNG or WebP. Up to 16 MiB and 40 megapixels per photo.`}
              </small>
              {!uploading && awaitingUpload > slots && (
                <p className="muted">
                  Uploads run in selection order. Files beyond the available slots will be skipped.
                </p>
              )}
              {uploads.length > 0 && (
                <ul className="catalog-photo-uploads" aria-label="Upload results">
                  {uploads.map(({ file, status, error }, index) => (
                    <li key={`${index}:${file.name}`}>
                      <span>{file.name}</span>
                      {error ? (
                        <span className="field-error">{error}</span>
                      ) : (
                        <span className="muted">
                          {status === 'saved'
                            ? 'Uploaded'
                            : status === 'uploading'
                              ? 'Uploading…'
                              : 'Ready'}
                        </span>
                      )}
                    </li>
                  ))}
                </ul>
              )}
              {uploading && (
                <p role="status">
                  {completed} of {uploads.length} selected files processed.
                </p>
              )}
              {awaitingUpload > 0 && (
                <div className="dialog-actions">
                  <button
                    className="primary-button"
                    type="submit"
                    disabled={!awaitingUpload || !slots || change.isPending}
                  >
                    Upload photos
                  </button>
                </div>
              )}
            </form>
            {rows.length === 0 ? (
              <figure className="catalog-photo-placeholder">
                <CatalogPhotoImage url={null} alt="" />
                <figcaption className="muted">No photos uploaded.</figcaption>
              </figure>
            ) : (
              <ul className="catalog-photo-list">
                {rows.map((photo, index) => (
                  <li key={photo.id} className={photo.is_representative ? 'is-cover' : undefined}>
                    <button
                      type="button"
                      className="catalog-item-photo-button"
                      aria-haspopup="dialog"
                      aria-label={`Preview ${photo.is_representative ? 'cover photo' : `photo ${index + 1}`}`}
                      onClick={() => setPreview({ photos: previewPhotos, initialIndex: index })}
                    >
                      <CatalogPhotoImage url={thumbnailUrl(photo)} alt="" />
                    </button>
                    <div className="catalog-photo-card-actions">
                      {photo.is_representative && <span>Cover photo</span>}
                      <CatalogActionMenu
                        subject={photo.is_representative ? 'cover photo' : `photo ${index + 1}`}
                        disabled={change.isPending}
                        actions={[
                          ...(!photo.is_representative
                            ? [
                                {
                                  label: 'Set as cover',
                                  icon: 'M7 3h6l-1 6 3 3v2H5v-2l3-3zM10 14v4',
                                  onSelect: () =>
                                    change.mutate({ kind: 'representative', id: photo.id }),
                                },
                              ]
                            : []),
                          {
                            label: 'Remove photo',
                            icon: 'M3 6h14M7 6V3h6v3m2 0-1 11H6L5 6m3 3v5m4-5v5',
                            destructive: true,
                            onSelect: () => {
                              removalOpener.current =
                                document.activeElement instanceof HTMLElement
                                  ? document.activeElement
                                  : null
                              change.reset()
                              setRemoval(photo)
                            },
                          },
                        ]}
                      />
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </>
        )}
        {change.isPending && !uploading && <p role="status">Saving photo changes…</p>}
        {change.isError && !removal && (
          <p className="error" role="alert">
            {messageFor(change.error)}
          </p>
        )}
      </div>
      {removal && (
        <dialog
          ref={removalDialog}
          className="catalog-dialog catalog-photo-remove-dialog"
          aria-labelledby={removalTitle}
          aria-describedby={removalDescription}
          onCancel={(event) => {
            if (removing) event.preventDefault()
          }}
          onClose={(event) => {
            event.stopPropagation()
            if (!removalOpener.current?.isConnected) galleryHeading.current?.focus()
            setRemoval(null)
          }}
        >
          <div className="dialog-heading">
            <h2 id={removalTitle}>Remove photo?</h2>
          </div>
          <div className="catalog-form">
            <div className="catalog-photo-remove-summary">
              <CatalogPhotoImage
                url={thumbnailUrl(removal)}
                alt="Photo selected for removal"
                eager
              />
              <div id={removalDescription}>
                <p>This photo will be permanently removed.</p>
                {removal.is_representative && rows.some((photo) => photo.id !== removal.id) && (
                  <p>Another remaining photo will automatically become the cover.</p>
                )}
              </div>
            </div>
            {change.isError && (
              <p className="error" role="alert">
                {messageFor(change.error)}
              </p>
            )}
            <div className="dialog-actions">
              <button
                type="button"
                className="catalog-photo-remove-cancel"
                disabled={removing}
                onClick={() => removalDialog.current?.close()}
              >
                Cancel
              </button>
              <button
                type="button"
                className="primary-button asset-retire-submit"
                disabled={removing}
                onClick={() => {
                  if (!removing) change.mutate({ kind: 'delete', id: removal.id })
                }}
              >
                {removing ? 'Removing?' : 'Remove photo'}
              </button>
            </div>
          </div>
        </dialog>
      )}
      {preview && <CatalogPhotoPreview {...preview} onClose={() => setPreview(null)} />}
    </dialog>
  )
}
