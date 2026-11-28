import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useId, useRef, useState, type FormEvent } from 'react'
import { ApiError, api } from '../../api/client'
import type { components } from '../../api/schema'
import { formatKst } from '../orgs/applications'
import { CharacterCount, FieldError, RequiredMark, AutoTextarea } from './CatalogFormFields'

type Asset = components['schemas']['AssetOut']
type Entry = components['schemas']['AssetCreate']
type Status = components['schemas']['AssetOperatingStatus']
type InventoryItem = components['schemas']['InventoryItem']
type HistoryEntry = components['schemas']['AssetHistoryOut']
type Page<T> = { items: T[]; page: number; page_size: number; total: number }
type Metadata = { serial: string; remarks: string }
type Editor =
  | { kind: 'batch' }
  | { kind: 'metadata'; asset: Asset; values: Metadata }
  | {
      kind: 'status'
      asset: Asset
      status: Status
      reason: string
      mode?: 'retire' | 'reactivate'
      inspected?: boolean
    }
  | { kind: 'history'; asset: Asset }
type WriteResult = { message: string; affected: components['schemas']['AffectedReservation'][] }

const statuses: Record<Status, string> = {
  normal: 'Normal',
  under_repair: 'Under repair',
  lost: 'Lost',
  retired: 'Retired',
}
const counts = [
  ['normal', 'Normal'],
  ['under_repair', 'Under repair'],
  ['lost', 'Lost'],
  ['retired', 'Retired'],
  ['on_loan', 'On loan'],
  ['awaiting_inspection', 'Awaiting inspection'],
] as const
const metadataFields = [
  ['serial', 'Serial number', 100],
  ['remarks', 'Remarks', 1000],
] as const

function messageFor(error: unknown) {
  if (error instanceof ApiError && Array.isArray(error.detail)) {
    return error.detail
      .map((entry: { loc?: unknown[]; msg?: string }) => {
        const row = entry.loc?.find((part) => typeof part === 'number')
        const field = entry.loc?.at(-1)
        const label = metadataFields.find(([key]) => key === field)?.[1]
        return [
          typeof row === 'number' ? `Unit ${row + 1}` : null,
          label,
          entry.msg ?? 'Invalid value.',
        ]
          .filter(Boolean)
          .join(': ')
      })
      .join(' ')
  }
  return error instanceof Error ? error.message : 'Something went wrong.'
}

function currentAsset(error: unknown): Asset | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null
  const detail = error.detail as Partial<components['schemas']['AssetConflictDetail']> | null
  return detail?.code === 'asset_version_conflict' ? (detail.current ?? null) : null
}

function metadata(asset: Asset): Metadata {
  return { serial: asset.serial ?? '', remarks: asset.remarks ?? '' }
}

function metadataChanges(values: Metadata, asset: Asset): Entry {
  return {
    ...(values.serial !== (asset.serial ?? '') ? { serial: values.serial || null } : {}),
    ...(values.remarks !== (asset.remarks ?? '') ? { remarks: values.remarks || null } : {}),
  }
}

function loanLabel(progress: Asset['loan_progress']) {
  if (progress === 'on_loan') return 'On loan'
  if (progress === 'awaiting_online_confirmation') return 'Awaiting online confirmation'
  if (progress === 'awaiting_inspection') return 'Awaiting inspection'
  return '—'
}

function AssetActionMenu({ asset, onOpen }: { asset: Asset; onOpen: (editor: Editor) => void }) {
  const id = useId()
  const trigger = useRef<HTMLButtonElement>(null)
  const menu = useRef<HTMLDivElement>(null)
  const focusLast = useRef(false)
  const [expanded, setExpanded] = useState(false)
  const actions = [
    {
      label: 'Change status',
      icon: 'M4 7h12m-5-3 5 3-5 3M16 13H4m5-3-5 3 5 3',
      editor: { kind: 'status', asset, status: asset.operating_status, reason: '' },
    },
    {
      label: 'View history',
      icon: 'M4 6a7 7 0 1 1-1 7M4 2v4h4m2 0v4l3 2',
      editor: { kind: 'history', asset },
    },
    ...(asset.operating_status !== 'retired'
      ? ([
          {
            label: 'Retire unit',
            icon: 'M4 7h12v10H4zM3 3h14v4H3zm5 8h4',
            editor: { kind: 'status', asset, status: 'retired', reason: '', mode: 'retire' },
            destructive: true,
          },
        ] as const)
      : ([
          {
            label: 'Reactivate asset',
            icon: 'M16 7a6 6 0 1 0 0 6m0-10v4h-4',
            editor: { kind: 'status', asset, status: 'normal', reason: '', mode: 'reactivate' },
          },
        ] as const)),
  ] satisfies { label: string; icon: string; editor: Editor; destructive?: boolean }[]

  function placeMenu() {
    if (!trigger.current || !menu.current) return
    const anchor = trigger.current.getBoundingClientRect()
    const { offsetWidth, offsetHeight } = menu.current
    const bounds = document.documentElement
    const top =
      anchor.bottom + 4 + offsetHeight <= bounds.clientHeight - 8
        ? anchor.bottom + 4
        : anchor.top - offsetHeight - 4
    menu.current.style.left = `${Math.max(8, Math.min(anchor.right - offsetWidth, bounds.clientWidth - offsetWidth - 8))}px`
    menu.current.style.top = `${Math.max(8, top)}px`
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
        aria-label={`More actions for ${asset.asset_number}`}
        aria-haspopup="menu"
        aria-expanded={expanded}
        aria-controls={id}
        popoverTarget={id}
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
        aria-label={`Actions for ${asset.asset_number}`}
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
            {'destructive' in action && <hr role="separator" />}
            <button
              type="button"
              role="menuitem"
              tabIndex={-1}
              className={'destructive' in action ? 'asset-menu-destructive' : undefined}
              onClick={() => {
                closeMenu()
                onOpen(action.editor)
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

function StatusBadge({ status }: { status: Status | null }) {
  return (
    <span className={`asset-status asset-status-${status ?? 'initial'}`}>
      {status ? statuses[status] : 'Initial status'}
    </span>
  )
}

function StatusTransition({ from, to }: { from: Status | null; to: Status }) {
  return (
    <div className="asset-status-transition">
      <StatusBadge status={from} />
      <span className="sr-only">to</span>
      <span aria-hidden="true">→</span>
      <StatusBadge status={to} />
    </div>
  )
}

function InventoryInfo() {
  const id = useId()
  return (
    <details
      className="asset-info"
      onKeyDown={(event) => {
        if (event.key === 'Escape' && event.currentTarget.open) {
          event.currentTarget.open = false
          event.currentTarget.querySelector('summary')?.focus()
        }
      }}
    >
      <summary aria-label="How inventory counts overlap" aria-describedby={id}>
        i
      </summary>
      <p id={id}>
        Assets on loan or awaiting inspection are also included in their respective operating status
        counts.
      </p>
    </details>
  )
}

function Pagination({
  data,
  page,
  onPage,
}: {
  data: Page<unknown>
  page: number
  onPage: (page: number) => void
}) {
  const last = Math.max(1, Math.ceil(data.total / data.page_size))
  if (last <= 1) return null
  return (
    <div className="catalog-pagination">
      <button type="button" disabled={page <= 1} onClick={() => onPage(page - 1)}>
        Previous
      </button>
      <span>
        Page {page} of {last}
      </span>
      <button type="button" disabled={page >= last} onClick={() => onPage(page + 1)}>
        Next
      </button>
    </div>
  )
}

function MetadataFields({
  values,
  onChange,
}: {
  values: Metadata
  onChange: (field: keyof Metadata, value: string) => void
}) {
  const id = useId()
  return metadataFields.map(([field, label, maxLength]) => (
    <label key={field}>
      <span className="field-label">
        {label} <span className="muted">(optional)</span>
      </span>
      {field === 'remarks' ? (
        <AutoTextarea
          aria-describedby={`${id}-${field}-count`}
          rows={2}
          maxLength={maxLength}
          value={values[field]}
          onChange={(event) => onChange(field, event.target.value)}
        />
      ) : (
        <input
          aria-describedby={`${id}-${field}-count`}
          maxLength={maxLength}
          value={values[field]}
          onChange={(event) => onChange(field, event.target.value)}
        />
      )}
      <CharacterCount value={values[field]} limit={maxLength} id={`${id}-${field}-count`} />
    </label>
  ))
}

function AssetHistory({ path, queryKey }: { path: string; queryKey: readonly unknown[] }) {
  const [page, setPage] = useState(1)
  const history = useQuery({
    queryKey: [...queryKey, page],
    queryFn: ({ signal }) =>
      api.get<Page<HistoryEntry>>(`${path}/history?page=${page}`, { signal }),
  })
  if (history.isPending) return <p role="status">Loading history…</p>
  if (history.isError)
    return (
      <p className="error" role="alert">
        {messageFor(history.error)}
      </p>
    )
  if (!history.data.total) return <p className="muted">No status changes recorded.</p>
  return (
    <>
      <ol className="asset-history">
        {history.data.items.map((entry, index) => (
          <li key={index}>
            <div className="asset-history-meta">
              <strong>{entry.actor_name || 'Name unavailable'}</strong>
              <time className="muted" dateTime={entry.changed_at}>
                {formatKst(entry.changed_at)} KST
              </time>
            </div>
            <StatusTransition from={entry.before_status} to={entry.after_status} />
            <div className="asset-history-reason">
              <strong>Reason</strong>
              <p>{entry.reason}</p>
            </div>
          </li>
        ))}
      </ol>
      <Pagination data={history.data} page={page} onPage={setPage} />
    </>
  )
}

export default function AssetInventoryPanel({ providerId }: { providerId: number }) {
  const root = ['provider', providerId, 'catalog'] as const
  const base = `/providers/${providerId}`
  const client = useQueryClient()
  const dialog = useRef<HTMLDialogElement>(null)
  const originalEditor = useRef<Editor | null>(null)
  const unitsHeading = useRef<HTMLHeadingElement>(null)
  const [inventoryPage, setInventoryPage] = useState(1)
  const [unitsPage, setUnitsPage] = useState(1)
  const [selected, setSelected] = useState<Pick<InventoryItem, 'item_type_id' | 'name'> | null>(
    null,
  )
  const [editor, setEditor] = useState<Editor | null>(null)
  const [quantity, setQuantity] = useState('1')
  const [entries, setEntries] = useState<Partial<Record<number, Metadata>>>({})
  const [conflict, setConflict] = useState<Asset | null>(null)
  const [notice, setNotice] = useState<WriteResult | null>(null)
  const [attempted, setAttempted] = useState(false)
  const unitsPath = `${base}/item-types/${selected?.item_type_id}/assets`
  const count = Number(quantity)
  const validCount = Number.isInteger(count) && count >= 1 && count <= 100

  const inventory = useQuery({
    queryKey: [...root, 'inventory', inventoryPage],
    queryFn: ({ signal }) =>
      api.get<Page<InventoryItem>>(`${base}/inventory?page=${inventoryPage}`, { signal }),
  })
  const units = useQuery({
    queryKey: [...root, 'assets', selected?.item_type_id, unitsPage],
    queryFn: ({ signal }) => api.get<Page<Asset>>(`${unitsPath}?page=${unitsPage}`, { signal }),
    enabled: selected !== null,
  })

  useEffect(() => {
    if (editor && !dialog.current?.open) dialog.current?.showModal()
    if (!editor && dialog.current?.open) dialog.current.close()
  }, [editor])

  useEffect(() => {
    if (selected) unitsHeading.current?.focus()
  }, [selected])

  const write = useMutation({
    mutationFn: async (draft: Exclude<Editor, { kind: 'history' }>): Promise<WriteResult> => {
      if (draft.kind === 'batch') {
        const body: Entry[] = Array.from({ length: count }, (_, index) => ({
          serial: entries[index]?.serial || null,
          remarks: entries[index]?.remarks || null,
        }))
        const created = await api.post<Asset[]>(unitsPath, body)
        return {
          message: `${created.length} ${created.length === 1 ? 'unit' : 'units'} added.`,
          affected: [],
        }
      }
      const url = `${base}/assets/${draft.asset.id}`
      if (draft.kind === 'metadata') {
        await api.patch<Asset>(url, {
          version: draft.asset.version,
          ...metadataChanges(draft.values, draft.asset),
        })
        return { message: `${draft.asset.asset_number} updated.`, affected: [] }
      }
      const result = await api.patch<components['schemas']['AssetStatusOut']>(`${url}/status`, {
        version: draft.asset.version,
        status: draft.status,
        reason: draft.reason.trim(),
      })
      return {
        message: `${result.asset.asset_number}: ${statuses[result.asset.operating_status]}.`,
        affected: result.affected_reservations,
      }
    },
    onSuccess: async (result) => {
      setNotice(result)
      setEditor(null)
      await client.invalidateQueries({ queryKey: root })
    },
    onError: (error) => {
      const latest = currentAsset(error)
      if (latest) {
        setConflict(latest)
        void client.invalidateQueries({ queryKey: root })
      }
    },
  })

  function open(draft: Editor) {
    originalEditor.current = draft
    setAttempted(false)
    write.reset()
    setConflict(null)
    setNotice(null)
    setEditor(draft)
  }

  function close() {
    if (!write.isPending) setEditor(null)
  }

  function resolveConflict(keepDraft: boolean) {
    if (!conflict || !editor || editor.kind === 'batch' || editor.kind === 'history') return
    if (editor.kind === 'metadata') {
      const values = metadata(conflict)
      originalEditor.current = { kind: 'metadata', asset: conflict, values: { ...values } }
      if (keepDraft) {
        for (const [field] of metadataFields) {
          if (editor.values[field] !== (editor.asset[field] ?? ''))
            values[field] = editor.values[field]
        }
      }
      setEditor({ kind: 'metadata', asset: conflict, values })
    } else {
      const refreshed = {
        ...editor,
        asset: conflict,
        inspected: false,
        mode: keepDraft ? editor.mode : undefined,
      }
      originalEditor.current = {
        ...refreshed,
        status: refreshed.mode ? editor.status : conflict.operating_status,
        reason: '',
      }
      setEditor({
        ...refreshed,
        status: keepDraft ? editor.status : conflict.operating_status,
        reason: keepDraft ? editor.reason : '',
      })
    }
    setConflict(null)
    write.reset()
  }

  function reset() {
    setEditor(originalEditor.current)
    setQuantity('1')
    setEntries({})
    setAttempted(false)
    write.reset()
  }

  const quantityError = !validCount ? 'Enter a whole number from 1 to 100.' : undefined
  const statusError =
    editor?.kind === 'status' && editor.status === editor.asset.operating_status
      ? 'Choose a different operating status.'
      : undefined
  const reasonError =
    editor?.kind === 'status' && !editor.reason.trim()
      ? 'Reason is required and cannot be blank.'
      : undefined
  const inspectionRequired =
    editor?.kind === 'status' &&
    editor.status !== editor.asset.operating_status &&
    editor.status !== 'retired' &&
    (editor.asset.operating_status === 'retired' ||
      editor.asset.operating_status === 'lost' ||
      (editor.asset.operating_status === 'under_repair' && editor.status === 'normal'))
  const inspectionError =
    editor?.kind === 'status' && inspectionRequired && !editor.inspected
      ? 'Confirm that you inspected the unit.'
      : undefined
  const retiring = editor?.kind === 'status' && editor.mode === 'retire'
  const reactivating = editor?.kind === 'status' && editor.mode === 'reactivate'
  const metadataUnchanged =
    editor?.kind === 'metadata' &&
    Object.keys(metadataChanges(editor.values, editor.asset)).length === 0

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setAttempted(true)
    if (!editor || editor.kind === 'history' || write.isPending || conflict) return
    if (
      (editor.kind === 'batch' && quantityError) ||
      statusError ||
      reasonError ||
      inspectionError ||
      metadataUnchanged
    )
      return
    write.mutate(editor)
  }

  const title =
    editor?.kind === 'batch'
      ? 'Add units'
      : editor?.kind === 'metadata'
        ? 'Edit asset metadata'
        : editor?.kind === 'status'
          ? retiring
            ? 'Retire asset'
            : reactivating
              ? 'Reactivate asset'
              : 'Change operating status'
          : editor?.kind === 'history'
            ? 'Status history'
            : ''

  return (
    <>
      <div className="asset-inventory-heading">
        <h2>Inventory</h2>
        <InventoryInfo />
      </div>
      {inventory.isPending && <p role="status">Loading inventory…</p>}
      {inventory.isError && (
        <p className="error" role="alert">
          {messageFor(inventory.error)}
        </p>
      )}
      {inventory.data && (
        <>
          {inventory.data.items.length === 0 ? (
            <p>No items yet.</p>
          ) : (
            <div className="catalog-table-wrap">
              <table className="catalog-table asset-table" aria-label="Inventory by item">
                <thead>
                  <tr>
                    <th scope="col">Item</th>
                    {counts.map(([key, label]) => (
                      <th scope="col" key={key}>
                        {label}
                      </th>
                    ))}
                    <th scope="col" className="asset-inventory-action-cell">
                      <span className="sr-only">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {inventory.data.items.map((item) => {
                    const managing = selected?.item_type_id === item.item_type_id
                    const action = managing ? 'Hide units' : 'Manage units'
                    return (
                      <tr
                        key={item.item_type_id}
                        className={managing ? 'asset-inventory-active' : undefined}
                      >
                        <th scope="row">{item.name}</th>
                        {counts.map(([key]) => (
                          <td key={key}>{item.counts[key]}</td>
                        ))}
                        <td className="asset-inventory-action-cell">
                          <button
                            type="button"
                            className="catalog-inline-add asset-inventory-action"
                            aria-label={`${action} for ${item.name}`}
                            aria-controls="catalog-asset-units"
                            aria-expanded={managing}
                            onClick={() => {
                              setSelected(managing ? null : item)
                              setUnitsPage(1)
                              setNotice(null)
                            }}
                          >
                            {managing ? 'Hide' : 'Manage'}
                            <svg
                              width="14"
                              height="14"
                              viewBox="0 0 14 14"
                              fill="none"
                              stroke="currentColor"
                              strokeWidth="1.5"
                              strokeLinecap="round"
                              strokeLinejoin="round"
                              aria-hidden="true"
                            >
                              <path d={managing ? 'm3 9 4-4 4 4' : 'm3 5 4 4 4-4'} />
                            </svg>
                          </button>
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}
          <Pagination data={inventory.data} page={inventoryPage} onPage={setInventoryPage} />
        </>
      )}

      <div id="catalog-asset-units">
        {selected && (
          <section className="asset-units" aria-labelledby="catalog-asset-units-title">
            <div className="catalog-heading">
              <h3 id="catalog-asset-units-title" tabIndex={-1} ref={unitsHeading}>
                {selected.name} units
              </h3>
              <button
                type="button"
                className="primary-button"
                onClick={() => {
                  setQuantity('1')
                  setEntries({})
                  open({ kind: 'batch' })
                }}
              >
                Add units
              </button>
            </div>
            {notice && (
              <div role="status">
                <p>{notice.message}</p>
                {notice.affected.length > 0 && (
                  <p>
                    Review affected reservations before pickup:{' '}
                    {notice.affected.map(({ number }) => number).join(', ')}.
                  </p>
                )}
              </div>
            )}
            {units.isPending && <p role="status">Loading units…</p>}
            {units.isError && (
              <p className="error" role="alert">
                {messageFor(units.error)}
              </p>
            )}
            {units.data && (
              <>
                {units.data.total === 0 ? (
                  <p>No units registered.</p>
                ) : (
                  <div className="catalog-table-wrap">
                    <table
                      className="catalog-table asset-table"
                      aria-label={`${selected.name} units`}
                    >
                      <thead>
                        <tr>
                          <th scope="col">Asset number</th>
                          <th scope="col">Serial number</th>
                          <th scope="col">Remarks</th>
                          <th scope="col">Operating status</th>
                          <th scope="col">Loan progress</th>
                          <th scope="col">
                            <span className="sr-only">Actions</span>
                          </th>
                        </tr>
                      </thead>
                      <tbody>
                        {units.data.items.map((asset) => (
                          <tr key={asset.id}>
                            <th scope="row">{asset.asset_number}</th>
                            <td>{asset.serial || '—'}</td>
                            <td className="asset-remarks-cell">
                              {asset.remarks &&
                              (asset.remarks.length > 60 || asset.remarks.includes('\n')) ? (
                                <details className="asset-remarks">
                                  <summary aria-label={`Remarks for ${asset.asset_number}`}>
                                    {asset.remarks}
                                  </summary>
                                  <p>{asset.remarks}</p>
                                </details>
                              ) : (
                                asset.remarks || '—'
                              )}
                            </td>
                            <td>
                              <StatusBadge status={asset.operating_status} />
                            </td>
                            <td>{loanLabel(asset.loan_progress)}</td>
                            <td>
                              <div className="asset-unit-actions">
                                <button
                                  type="button"
                                  className="catalog-inline-add"
                                  aria-label={`Edit ${asset.asset_number}`}
                                  onClick={() =>
                                    open({ kind: 'metadata', asset, values: metadata(asset) })
                                  }
                                >
                                  Edit
                                </button>
                                <AssetActionMenu asset={asset} onOpen={open} />
                              </div>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
                <Pagination data={units.data} page={unitsPage} onPage={setUnitsPage} />
              </>
            )}
          </section>
        )}
      </div>

      <dialog
        className="catalog-dialog"
        ref={dialog}
        aria-labelledby="catalog-asset-dialog-title"
        onCancel={(event) => {
          event.preventDefault()
          close()
        }}
      >
        {editor && (
          <>
            <div className="dialog-heading">
              <div className="asset-dialog-heading-content">
                <h2 id="catalog-asset-dialog-title">{title}</h2>
                {editor.kind === 'history' && (
                  <dl className="asset-dialog-summary">
                    <dt>Asset number</dt>
                    <dd>{editor.asset.asset_number}</dd>
                    <dt>Current operating status</dt>
                    <dd>
                      <StatusBadge status={editor.asset.operating_status} />
                    </dd>
                  </dl>
                )}
              </div>
              <button
                type="button"
                className="dialog-close"
                aria-label="Close"
                disabled={write.isPending}
                onClick={close}
              >
                ×
              </button>
            </div>
            {editor.kind === 'history' ? (
              <div className="catalog-form">
                <AssetHistory
                  path={`${base}/assets/${editor.asset.id}`}
                  queryKey={[...root, 'asset-history', editor.asset.id]}
                />
              </div>
            ) : (
              <form className="catalog-form" noValidate onSubmit={submit}>
                {(editor.kind === 'metadata' || editor.kind === 'status') && (
                  <dl className="asset-dialog-summary">
                    <dt>Asset number</dt>
                    <dd>{editor.asset.asset_number}</dd>
                  </dl>
                )}
                <fieldset className="asset-editor-fields" disabled={write.isPending}>
                  {editor.kind === 'batch' && (
                    <>
                      <label>
                        <span className="field-label">
                          Number of units (1–100) <RequiredMark />
                        </span>
                        <input
                          type="number"
                          min={1}
                          max={100}
                          step={1}
                          required
                          aria-invalid={attempted && Boolean(quantityError)}
                          aria-describedby={
                            attempted && quantityError ? 'asset-quantity-error' : undefined
                          }
                          value={quantity}
                          onChange={(event) => setQuantity(event.target.value)}
                        />
                        <FieldError
                          id="asset-quantity-error"
                          message={attempted ? quantityError : undefined}
                        />
                      </label>
                      {validCount && (
                        <details>
                          <summary>Add serial numbers or remarks</summary>
                          {Array.from({ length: count }, (_, index) => (
                            <div className="asset-batch-unit" key={index}>
                              <fieldset className="asset-editor-fields">
                                <legend>Unit {index + 1}</legend>
                                <MetadataFields
                                  values={entries[index] ?? { serial: '', remarks: '' }}
                                  onChange={(field, value) =>
                                    setEntries((previous) => ({
                                      ...previous,
                                      [index]: {
                                        serial: '',
                                        remarks: '',
                                        ...previous[index],
                                        [field]: value,
                                      },
                                    }))
                                  }
                                />
                              </fieldset>
                            </div>
                          ))}
                        </details>
                      )}
                    </>
                  )}
                  {editor.kind === 'metadata' && (
                    <MetadataFields
                      values={editor.values}
                      onChange={(field, value) =>
                        setEditor({ ...editor, values: { ...editor.values, [field]: value } })
                      }
                    />
                  )}
                  {editor.kind === 'status' && (
                    <>
                      <div className="asset-status-summary">
                        {editor.mode ? (
                          <StatusTransition
                            from={editor.asset.operating_status}
                            to={editor.status}
                          />
                        ) : (
                          <div className="asset-status-choice">
                            <div className="asset-status-current">
                              <span className="muted asset-form-help">
                                Current operating status
                              </span>
                              <StatusBadge status={editor.asset.operating_status} />
                            </div>
                            <label>
                              <span className="field-label">
                                New operating status <RequiredMark />
                              </span>
                              <select
                                required
                                aria-invalid={attempted && Boolean(statusError)}
                                aria-describedby={
                                  attempted && statusError ? 'asset-status-error' : undefined
                                }
                                value={editor.status}
                                onChange={(event) =>
                                  setEditor({
                                    ...editor,
                                    status: event.target.value as Status,
                                    inspected: false,
                                  })
                                }
                              >
                                {Object.entries(statuses)
                                  .filter(
                                    ([value]) =>
                                      value !== 'retired' ||
                                      editor.asset.operating_status === 'retired',
                                  )
                                  .map(([value, label]) => (
                                    <option key={value} value={value}>
                                      {label}
                                    </option>
                                  ))}
                              </select>
                              <FieldError
                                id="asset-status-error"
                                message={attempted ? statusError : undefined}
                              />
                            </label>
                          </div>
                        )}
                        {retiring && (
                          <p className="muted asset-form-help">
                            The asset will no longer be available for lending. Its asset number and
                            reservation history will be preserved.
                          </p>
                        )}
                        {inspectionRequired && (
                          <p className="muted asset-form-help" id="asset-inspection-help">
                            {editor.status === 'normal'
                              ? 'Inspect the unit and describe its current condition before reactivating it.'
                              : 'Inspect the unit and describe its current condition before saving.'}
                          </p>
                        )}
                        {editor.mode && attempted && statusError && (
                          <FieldError
                            id="asset-status-error"
                            message="This asset already has the target status."
                          />
                        )}
                      </div>
                      <label>
                        <span className="field-label">
                          Reason <RequiredMark />
                        </span>
                        <AutoTextarea
                          required
                          rows={3}
                          maxLength={1000}
                          aria-invalid={attempted && Boolean(reasonError)}
                          aria-describedby={[
                            inspectionRequired && 'asset-inspection-help',
                            'asset-reason-count',
                            attempted && reasonError && 'asset-reason-error',
                          ]
                            .filter(Boolean)
                            .join(' ')}
                          value={editor.reason}
                          onChange={(event) => setEditor({ ...editor, reason: event.target.value })}
                        />
                        <CharacterCount
                          value={editor.reason}
                          limit={1000}
                          id="asset-reason-count"
                        />
                        <FieldError
                          id="asset-reason-error"
                          message={attempted ? reasonError : undefined}
                        />
                      </label>
                      {inspectionRequired && (
                        <div>
                          <label className="catalog-checkbox">
                            <input
                              type="checkbox"
                              required
                              checked={editor.inspected ?? false}
                              aria-invalid={attempted && Boolean(inspectionError)}
                              aria-describedby={
                                attempted && inspectionError ? 'asset-inspection-error' : undefined
                              }
                              onChange={(event) =>
                                setEditor({ ...editor, inspected: event.target.checked })
                              }
                            />
                            <span>
                              I inspected the unit and recorded its condition in the reason.{' '}
                              <RequiredMark />
                            </span>
                          </label>
                          <FieldError
                            id="asset-inspection-error"
                            message={attempted ? inspectionError : undefined}
                          />
                        </div>
                      )}
                    </>
                  )}
                </fieldset>
                {conflict && (
                  <div className="asset-conflict">
                    <p role="alert">
                      This unit changed while you were editing. Review the current values before
                      saving.
                    </p>
                    <dl>
                      <dt>Operating status</dt>
                      <dd>{statuses[conflict.operating_status]}</dd>
                      <dt>Serial number</dt>
                      <dd>{conflict.serial || '—'}</dd>
                      <dt>Remarks</dt>
                      <dd>{conflict.remarks || '—'}</dd>
                    </dl>
                    <div className="asset-row-actions">
                      <button type="button" onClick={() => resolveConflict(false)}>
                        Use current values
                      </button>
                      <button type="button" onClick={() => resolveConflict(true)}>
                        Keep my edits
                      </button>
                    </div>
                  </div>
                )}
                {write.isError && !conflict && (
                  <p className="error" role="alert">
                    {messageFor(write.error)}
                  </p>
                )}
                <div className="dialog-actions">
                  {conflict && (
                    <button type="button" disabled={write.isPending} onClick={close}>
                      Cancel
                    </button>
                  )}
                  <button
                    type="button"
                    disabled={write.isPending || Boolean(conflict)}
                    onClick={reset}
                  >
                    Reset
                  </button>
                  <button
                    type="submit"
                    className={retiring ? 'primary-button asset-retire-submit' : 'primary-button'}
                    disabled={metadataUnchanged || write.isPending || Boolean(conflict)}
                  >
                    {write.isPending
                      ? 'Saving…'
                      : editor.kind === 'batch'
                        ? 'Add units'
                        : retiring
                          ? 'Retire asset'
                          : reactivating
                            ? 'Reactivate asset'
                            : 'Save changes'}
                  </button>
                </div>
              </form>
            )}
          </>
        )}
      </dialog>
    </>
  )
}
