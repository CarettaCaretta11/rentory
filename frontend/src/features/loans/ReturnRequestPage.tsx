import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type ChangeEvent, type FormEvent } from 'react'
import { useParams } from 'react-router'
import { api } from '../../api/client'
import type { components } from '../../api/schema'
import { useMe } from '../auth/useMe'
import { orgKey, useActiveOrg } from '../orgs'
import { formatKst } from '../orgs/applications'
import { STATE, check, messageOf, thumb, toggle } from './shared'
import { CorrectionsList } from './Corrections'

/**
 * M4: the borrower asks to return some or all units, with 1-5 photos (RETURN-REQUEST-01..07,
 * BR-RETURN-01/02). Sending photos is not collection: the units stay on loan until an
 * operator collects them. M9: or asks for a later return time (LOAN-EXTEND-01..07). Owner: Minh.
 */

type ReturnView = components['schemas']['ReturnView']
type ExtensionView = components['schemas']['ExtensionView']
type Photo = { file: File; url: string; shows: number[] }

const MAX_PHOTOS = 5
const MAX_BYTES = 16 * 1024 * 1024 // BR-FILE-01; the server checks again
const OUT = ['on_loan', 'partially_returned']
const DECISION: Record<string, string> = {
  pending: 'waiting for the operator',
  approved: 'approved',
  rejected: 'not approved',
  cancelled: 'cancelled',
  expired: 'expired: not decided before the deadline',
}

/** KST wall time as <input type="datetime-local"> wants it, e.g. 2026-12-04T18:00 */
const localKst = (iso: string) =>
  new Date(iso).toLocaleString('sv-SE', { timeZone: 'Asia/Seoul' }).slice(0, 16).replace(' ', 'T')

/** M9: ask for a later return time. Nothing changes until an operator approves. */
function Extend({ base, queryKey }: { base: string; queryKey: readonly unknown[] }) {
  const client = useQueryClient()
  const view = useQuery({
    queryKey,
    queryFn: ({ signal }) => api.get<ExtensionView>(`${base}/extension`, { signal }),
  })
  const [at, setAt] = useState('')
  const [error, setError] = useState('')
  const done = (updated: ExtensionView) => {
    client.setQueryData(queryKey, updated)
    setAt('')
    setError('')
  }
  const ask = useMutation({
    mutationFn: () =>
      api.post<ExtensionView>(`${base}/extension-requests`, { new_end_at: `${at}:00+09:00` }),
    onSuccess: done,
    onError: (e) => setError(messageOf(e)),
  })
  const cancel = useMutation({
    mutationFn: (id: number) => api.post<ExtensionView>(`${base}/extension-requests/${id}/cancel`),
    onSuccess: done,
    onError: (e) => setError(messageOf(e)),
  })

  if (view.isPending) return null
  if (view.isError) return <p className="error">{messageOf(view.error)}</p>
  const v = view.data

  function submit(e: FormEvent) {
    e.preventDefault()
    if (at && !ask.isPending) ask.mutate()
  }

  return (
    <section className="card">
      <h2>Need it longer?</h2>
      {v.why_not ? (
        <p className="muted">{v.why_not}.</p>
      ) : (
        <form className="form" onSubmit={submit} noValidate>
          <label>
            New return time, KST (latest {formatKst(v.latest_end_at)})
            <input
              type="datetime-local"
              step={1800}
              min={localKst(v.end_at)}
              max={localKst(v.latest_end_at)}
              value={at}
              onChange={(e) => setAt(e.target.value)}
            />
          </label>
          <p className="muted">
            An operator decides. Until then, return by {formatKst(v.end_at)} KST. A loan can be
            extended once.
          </p>
          <div className="actions">
            <button type="submit" disabled={!at || ask.isPending}>
              {ask.isPending ? 'Sending…' : 'Ask for more time'}
            </button>
          </div>
        </form>
      )}
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {v.requests.length > 0 && (
        <ul>
          {v.requests.map((q) => (
            <li key={q.id}>
              Until {formatKst(q.new_end_at)} KST: {DECISION[q.status]}
              {q.rejection_reason && <p className="muted">{q.rejection_reason}</p>}
              {q.status === 'pending' && (
                <div className="actions">
                  <button
                    type="button"
                    disabled={cancel.isPending}
                    onClick={() => cancel.mutate(q.id)}
                  >
                    Cancel request
                  </button>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

export default function ReturnRequestPage() {
  const reservationId = Number(useParams().reservationId)
  const { activeOrg, canBorrow } = useActiveOrg()
  const me = useMe().data
  const client = useQueryClient()
  const orgId = activeOrg?.org.id ?? 0
  const base = `/orgs/${orgId}/reservations/${reservationId}`
  const queryKey = orgKey(orgId, 'return', reservationId)
  const view = useQuery({
    queryKey,
    queryFn: ({ signal }) => api.get<ReturnView>(`${base}/return`, { signal }),
    enabled: orgId > 0 && canBorrow,
  })

  const [selected, setSelected] = useState<number[]>([])
  const [photos, setPhotos] = useState<Photo[]>([])
  const [description, setDescription] = useState('')
  const [error, setError] = useState('')

  const send = useMutation({
    mutationFn: () => {
      const data = new FormData()
      selected.forEach((id) => data.append('asset_ids', String(id)))
      photos.forEach((p) => data.append('photos', p.file))
      const links = photos.map((p) => p.shows.filter((id) => selected.includes(id)))
      data.set('photo_assets', JSON.stringify(links))
      data.set('description', description)
      return api.post<ReturnView>(`${base}/return-requests`, data)
    },
    onSuccess: (updated) => {
      client.setQueryData(queryKey, updated)
      photos.forEach((p) => URL.revokeObjectURL(p.url))
      setSelected([])
      setPhotos([])
      setDescription('')
      setError('')
    },
    onError: (e) => setError(messageOf(e)),
  })
  const cancel = useMutation({
    mutationFn: (v: { requestId: number; assetId: number }) =>
      api.post<ReturnView>(`${base}/return-requests/${v.requestId}/cancel`, {
        asset_ids: [v.assetId],
      }),
    onSuccess: (updated) => client.setQueryData(queryKey, updated),
    onError: (e) => setError(messageOf(e)),
  })

  if (!activeOrg) return <div className="page narrow">Loading…</div>
  if (!canBorrow) {
    return (
      <div className="page narrow">
        <p>Only Owners, Admins and Editors of {activeOrg.org.name} can return items.</p>
      </div>
    )
  }
  if (view.isPending) return <div className="page narrow">Loading…</div>
  if (view.isError) {
    return (
      <div className="page narrow">
        <p className="error">{messageOf(view.error)}</p>
      </div>
    )
  }

  const v = view.data
  const numberOf = new Map(v.units.map((u) => [u.asset_id, u.asset_number]))
  const returnable = v.units.filter((u) => u.state === 'on_loan')
  const missing = selected.filter((id) => !photos.some((p) => p.shows.includes(id)))
  const unlinked = photos.some((p) => !p.shows.some((id) => selected.includes(id)))
  const ready = selected.length > 0 && photos.length > 0 && missing.length === 0 && !unlinked

  function addPhotos(e: ChangeEvent<HTMLInputElement>) {
    const files = [...(e.target.files ?? [])]
    e.target.value = '' // so the same file can be picked again
    const tooBig = files.find((f) => f.size > MAX_BYTES)
    if (tooBig) return setError(`${tooBig.name} is larger than 16 MiB.`)
    const room = MAX_PHOTOS - photos.length
    setError(files.length > room ? `At most ${MAX_PHOTOS} photos.` : '')
    const added = files.slice(0, room).map((file) => ({
      file,
      url: URL.createObjectURL(file),
      shows: selected, // usually one photo shows everything; untick what it doesn't show
    }))
    setPhotos((current) => [...current, ...added])
  }

  function removePhoto(index: number) {
    URL.revokeObjectURL(photos[index].url)
    setPhotos((current) => current.filter((_, i) => i !== index))
  }

  function toggleShows(index: number, id: number) {
    setPhotos((current) =>
      current.map((p, i) => (i === index ? { ...p, shows: toggle(p.shows, id) } : p)),
    )
  }

  function submit(e: FormEvent) {
    e.preventDefault()
    if (ready && !send.isPending) send.mutate()
  }

  return (
    <div className="page narrow">
      <h1>Return {v.number}</h1>
      <p className="muted">
        {v.item_name} · return by {formatKst(v.return_by)} KST
      </p>

      {returnable.length > 0 ? (
        <form className="form card" onSubmit={submit} noValidate>
          <h2>Request a return</h2>
          <fieldset>
            <legend>Items you are returning</legend>
            {returnable.map((u) => (
              <label key={u.asset_id} style={check}>
                <input
                  type="checkbox"
                  checked={selected.includes(u.asset_id)}
                  onChange={() => setSelected((s) => toggle(s, u.asset_id))}
                />{' '}
                {u.asset_number}
              </label>
            ))}
          </fieldset>

          <fieldset>
            <legend>
              Photos ({photos.length}/{MAX_PHOTOS})
            </legend>
            <p className="muted">
              Every item needs at least one photo. One photo can show several items.
            </p>
            {photos.map((p, i) => (
              <div key={p.url} className="card">
                <img src={p.url} alt={`Photo ${i + 1}`} style={thumb} />
                <div>
                  Shows:{' '}
                  {selected.map((id) => (
                    <label key={id} style={check}>
                      <input
                        type="checkbox"
                        checked={p.shows.includes(id)}
                        onChange={() => toggleShows(i, id)}
                      />{' '}
                      {numberOf.get(id)}{' '}
                    </label>
                  ))}
                </div>
                <button type="button" onClick={() => removePhoto(i)}>
                  Remove
                </button>
              </div>
            ))}
            {photos.length < MAX_PHOTOS && (
              <>
                <label>
                  Take a photo
                  <input type="file" accept="image/*" capture="environment" onChange={addPhotos} />
                </label>
                <label>
                  Or choose photos
                  <input
                    type="file"
                    accept="image/jpeg,image/png,image/webp"
                    multiple
                    onChange={addPhotos}
                  />
                </label>
              </>
            )}
          </fieldset>

          {missing.length > 0 && photos.length > 0 && (
            <p className="muted">
              No photo shows {missing.map((id) => numberOf.get(id)).join(', ')} yet.
            </p>
          )}
          {unlinked && <p className="muted">Tick which items each photo shows.</p>}

          <label>
            Note for the operator (optional)
            <textarea
              maxLength={1000}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
          </label>
          {error && (
            <p className="error" role="alert">
              {error}
            </p>
          )}
          <div className="actions">
            <button type="submit" disabled={!ready || send.isPending}>
              {send.isPending ? 'Sending…' : 'Send return request'}
            </button>
          </div>
          <p className="muted">
            Sending photos doesn't count as returned: the items stay on loan until the operator
            collects them.
          </p>
        </form>
      ) : (
        <p>Nothing left to return on this reservation.</p>
      )}

      {OUT.includes(v.status) && (
        <Extend base={base} queryKey={orgKey(orgId, 'extension', reservationId)} />
      )}

      <h2>Items</h2>
      <ul className="list">
        {v.units.map((u) => (
          <li key={u.asset_id} className="card">
            <p>
              {u.asset_number}: {STATE[u.state]}
            </p>
            {u.collected_at && <p className="muted">Collected {formatKst(u.collected_at)} KST</p>}
            {u.inspection_reason && <p className="muted">{u.inspection_reason}</p>}
            {u.inspection_photos.map((p) => (
              <a key={p.id} href={p.url} target="_blank" rel="noreferrer">
                <img src={p.url} alt={`Inspection photo ${p.id}`} style={thumb} />
              </a>
            ))}
          </li>
        ))}
      </ul>
      <CorrectionsList corrections={v.corrections ?? []} />

      {v.requests.length > 0 && (
        <>
          <h2>Return requests</h2>
          <ul className="list">
            {v.requests.map((q) => (
              <li key={q.id} className="card">
                <p>Sent {formatKst(q.created_at)} KST</p>
                <p>
                  {q.assets
                    .map((a) => {
                      const n = numberOf.get(a.asset_id)
                      return a.outcome ? `${n} (${a.outcome})` : n
                    })
                    .join(', ')}
                </p>
                {q.description && <p className="muted">{q.description}</p>}
                {q.rejection_reason && <p className="muted">Not accepted: {q.rejection_reason}</p>}
                <div>
                  {q.photos.map((p) => (
                    <a key={p.id} href={p.url} target="_blank" rel="noreferrer">
                      <img src={p.url} alt={`Return photo ${p.id}`} style={thumb} />
                    </a>
                  ))}
                </div>
                {q.requester_id === me?.id && (
                  <div className="actions">
                    {q.assets
                      .filter((a) => a.outcome === null)
                      .map((a) => (
                        <button
                          type="button"
                          key={a.asset_id}
                          disabled={cancel.isPending}
                          onClick={() => cancel.mutate({ requestId: q.id, assetId: a.asset_id })}
                        >
                          Cancel {numberOf.get(a.asset_id)}
                        </button>
                      ))}
                  </div>
                )}
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  )
}
