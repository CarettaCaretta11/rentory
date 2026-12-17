import { useQuery } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { Link, useParams } from 'react-router'
import { api } from '../../api/client'
import type { components } from '../../api/schema'
import { orgKey, useActiveOrg } from '../orgs'
import { formatKst } from '../orgs/applications'
import ReservationStatusPill from '../reservations/ReservationStatusPill'
import { STATE, messageOf, operatorTasksPath, thumb } from './shared'
import './HistoryPage.css'

/**
 * M8: history with filters (LOAN-HISTORY-01..05). /history is the active org's (client QA #6),
 * /operator/:providerId/history the provider's. Opening a row shows every event in order and
 * how each unit came back. M12: the searched list as a CSV file (LOAN-HISTORY-06). Owner: Minh.
 */

type Row = components['schemas']['HistoryRow']
type Detail = components['schemas']['HistoryDetail']
type Status = components['schemas']['TransactionStatus']

const PAGE_SIZE = 20
const STATUSES: Status[] = [
  'pending_approval',
  'confirmed',
  'on_loan',
  'partially_returned',
  'awaiting_inspection',
  'returned',
  'closed_including_loss',
  'rejected',
  'cancelled',
  'expired',
]
const EVENT: Record<string, string> = {
  requested: 'Requested',
  approved: 'Approved',
  rejected: 'Rejected',
  cancelled: 'Cancelled',
  expired: 'Expired',
  picked_up: 'Handed over',
  return_requested: 'Return requested',
  return_cancelled: 'Return request cancelled',
  return_rejected: 'Return request not accepted',
  collected: 'Collected',
  inspected: 'Inspected',
  extension_requested: 'Extension requested',
  extension_approved: 'Extension approved',
  extension_rejected: 'Extension not approved',
  extension_cancelled: 'Extension request cancelled',
  extension_expired: 'Extension request expired',
  person_in_charge_changed: 'Person in charge changed',
  corrected: 'Factual correction',
  loss_closed: 'Closed as lost',
}
const words = (s: string) => s.replaceAll('_', ' ')
const EMPTY = { status: '', start: '', end: '', item: '' }

function Events({ path, queryKey }: { path: string; queryKey: readonly unknown[] }) {
  const detail = useQuery({
    queryKey,
    queryFn: ({ signal }) => api.get<Detail>(path, { signal }),
  })
  if (detail.isPending) return <p>Loading…</p>
  if (detail.isError) return <p className="error">{messageOf(detail.error)}</p>
  const { events, units } = detail.data
  return (
    <>
      <ol>
        {events.map((e, i) => (
          <li key={i}>
            {EVENT[e.kind] ?? words(e.kind)} · {formatKst(e.at)} KST
            {e.actor && ` · ${e.actor}`}
            {e.comment && <p className="muted">{e.comment}</p>}
          </li>
        ))}
      </ol>
      {units.length > 0 && (
        <>
          <h3>Units</h3>
          <ul>
            {units.map((u) => (
              <li key={u.asset_id}>
                {u.asset_number}: {STATE[u.state]}
                {u.collected_at && ` · collected ${formatKst(u.collected_at)} KST`}
                {u.inspection_reason && <p className="muted">{u.inspection_reason}</p>}
                {u.inspection_photos.map((p) => (
                  <a key={p.id} href={p.url} target="_blank" rel="noreferrer">
                    <img src={p.url} alt={`Inspection photo ${p.id}`} style={thumb} />
                  </a>
                ))}
              </li>
            ))}
          </ul>
        </>
      )}
    </>
  )
}

function Entry({
  row,
  base,
  keyOf,
  operatorLink,
}: {
  row: Row
  base: string
  keyOf: (...rest: unknown[]) => readonly unknown[]
  operatorLink?: string
}) {
  const [opened, setOpened] = useState(false) // load the events only once someone looks
  return (
    <li className={operatorLink ? 'card operator-history-card' : undefined}>
      <details
        className={operatorLink ? undefined : 'card'}
        onToggle={(e) => setOpened(opened || e.currentTarget.open)}
      >
        {operatorLink ? (
          <summary className="operator-history-summary">
            <span className="operator-history-identity">
              <strong>{row.number}</strong>
              <ReservationStatusPill status={row.status} />
              {row.overdue && (
                <span className="error">
                  {row.status === 'returned'
                    ? 'Returned late'
                    : row.status === 'closed_including_loss'
                      ? 'Late collection'
                      : 'Overdue'}
                </span>
              )}
            </span>
            <span>{row.org}</span>
            <span>
              {row.quantity} x {row.item_name}
            </span>
            <span className="muted">
              {formatKst(row.start_at)} to {formatKst(row.end_at)} KST
            </span>
          </summary>
        ) : (
          <summary>
            <strong>{row.number}</strong> · {row.org} · {words(row.status)}
            {row.overdue && <span className="error"> · overdue</span>}
            <br />
            {row.quantity} x {row.item_name} · {formatKst(row.start_at)} to {formatKst(row.end_at)}{' '}
            KST
          </summary>
        )}
        {opened && (
          <Events
            path={`${base}/reservations/${row.id}/history`}
            queryKey={keyOf('detail', row.id)}
          />
        )}
      </details>
      {operatorLink && (
        <Link
          className="operator-history-counter-link"
          to={operatorLink}
          aria-label={`Open ${row.number} at the counter`}
        >
          Open at the counter <span aria-hidden="true">›</span>
        </Link>
      )}
    </li>
  )
}

export default function HistoryPage() {
  const providerId = Number(useParams().providerId ?? 0)
  const { activeOrg, role, canBorrow, providerMemberships } = useActiveOrg()
  const orgId = activeOrg?.org.id ?? 0
  const base = providerId ? `/providers/${providerId}` : `/orgs/${orgId}`
  const keyOf = (...rest: unknown[]) =>
    providerId ? ['provider', providerId, 'history', ...rest] : orgKey(orgId, 'history', ...rest)

  const [form, setForm] = useState(EMPTY)
  const [query, setQuery] = useState({ ...EMPTY, page: 1 })
  const [exporting, setExporting] = useState(false)
  const [exportError, setExportError] = useState('')
  const params = new URLSearchParams(
    Object.entries(query)
      .filter(([, v]) => v !== '')
      .map(([k, v]) => [k, String(v)]),
  )
  const rows = useQuery({
    queryKey: keyOf(query),
    queryFn: ({ signal }) =>
      api.get<Row[]>(`${base}/${providerId ? 'reservations' : 'history'}?${params}`, { signal }),
    enabled: providerId > 0 || (orgId > 0 && canBorrow),
  })

  const name = providerId
    ? providerMemberships.find((m) => m.org.id === providerId)?.org.name
    : activeOrg?.org.name
  if (!providerId && !activeOrg) return <div className="page narrow">Loading…</div>
  if (!providerId && !canBorrow) {
    return (
      <div className="page narrow">
        <p>
          Only Owners, Admins and Editors of {name} can see the history. My reservations lists them.
        </p>
      </div>
    )
  }

  function search(e: FormEvent) {
    e.preventDefault()
    setQuery({ ...form, page: 1 })
  }
  // BR-LOAN-03: operators, Owners and Admins. The server checks too.
  const canExport = providerId > 0 || role === 'owner' || role === 'admin'
  async function download() {
    setExporting(true)
    setExportError('')
    try {
      const text = await api.get<string>(`${base}/history.csv?${params}`)
      const a = document.createElement('a')
      // reading the text drops the server's BOM; put it back so Excel reads Korean names
      a.href = URL.createObjectURL(new Blob(['﻿', text], { type: 'text/csv' }))
      a.download = 'history.csv'
      a.click()
      URL.revokeObjectURL(a.href)
    } catch (err) {
      setExportError(messageOf(err))
    } finally {
      setExporting(false)
    }
  }
  const field = (key: keyof typeof EMPTY) => ({
    value: form[key],
    onChange: (e: { target: { value: string } }) => setForm({ ...form, [key]: e.target.value }),
  })

  return (
    <div className={providerId ? 'page operator-history' : 'page narrow'}>
      {providerId > 0 && <Link to={operatorTasksPath(providerId)}>← Operator tasks</Link>}
      {providerId ? (
        <header className="operator-history-heading">
          <h1>All reservations</h1>
          {name && <p className="muted">{name}</p>}
        </header>
      ) : (
        <h1>History{name && `: ${name}`}</h1>
      )}
      <form className="form card" onSubmit={search}>
        <label>
          Status
          <select {...field('status')}>
            <option value="">Any</option>
            {STATUSES.map((s) => (
              <option key={s} value={s}>
                {words(s)}
              </option>
            ))}
          </select>
        </label>
        <div className={providerId ? 'operator-history-dates' : 'borrower-history-dates'}>
          <label>
            From
            <input type="date" {...field('start')} />
          </label>
          <label>
            To
            <input type="date" {...field('end')} />
          </label>
        </div>
        <label>
          Item
          <input maxLength={100} {...field('item')} />
        </label>
        <div className="actions">
          <button type="submit">Search</button>
          {canExport && (
            <button type="button" disabled={exporting} onClick={download}>
              {exporting ? 'Preparing…' : 'Download CSV'}
            </button>
          )}
        </div>
        {exportError && <p className="error">{exportError}</p>}
      </form>

      {rows.isPending ? (
        <p>Loading…</p>
      ) : rows.isError ? (
        <p className="error">{messageOf(rows.error)}</p>
      ) : rows.data.length === 0 ? (
        <p className="muted">Nothing found.</p>
      ) : (
        <ul className="list">
          {rows.data.map((r) => (
            <Entry
              key={r.id}
              row={r}
              base={base}
              keyOf={keyOf}
              operatorLink={providerId ? `/operator/${providerId}/reservations/${r.id}` : undefined}
            />
          ))}
        </ul>
      )}
      <div className="actions">
        <button
          type="button"
          disabled={query.page === 1}
          onClick={() => setQuery({ ...query, page: query.page - 1 })}
        >
          Previous
        </button>
        <button
          type="button"
          disabled={(rows.data?.length ?? 0) < PAGE_SIZE}
          onClick={() => setQuery({ ...query, page: query.page + 1 })}
        >
          Next
        </button>
      </div>
    </div>
  )
}
