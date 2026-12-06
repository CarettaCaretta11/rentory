import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { ApiError, api } from '../../api/client'
import type { components } from '../../api/schema'
import { useActiveOrg } from '../orgs'
import AssetInventoryPanel from './AssetInventoryPanel'
import CatalogActionMenu from './CatalogActionMenu'
import { CatalogPhotoImage, CatalogPhotoPreview } from './CatalogPhoto'
import ItemTypePhotos from './ItemTypePhotos'
import CatalogNamePicker from './CatalogNamePicker'
import { CharacterCount, FieldError, RequiredMark, AutoTextarea } from './CatalogFormFields'

type ItemType = components['schemas']['ItemTypeOut']
type ItemTypePageResult = components['schemas']['ItemTypePage']
type Category = components['schemas']['CategoryOut']
type CategoryUsage = components['schemas']['CategoryUsageOut']
type Tag = components['schemas']['TagOut']
type LendingTarget = components['schemas']['LendingTarget']

type ItemTypeValues = {
  name: string
  description: string
  precautions: string
  category_id: number | ''
  tag_ids: number[]
  lending_target: LendingTarget
}

const emptyValues: ItemTypeValues = {
  name: '',
  description: '',
  precautions: '',
  category_id: '',
  tag_ids: [],
  lending_target: 'both',
}

type ItemField = keyof ItemTypeValues
type ItemErrors = { fields: Partial<Record<ItemField, string>>; general: string }
type CatalogTab = 'item-types' | 'inventory' | 'categories-tags'
const catalogSections = [
  ['item-types', 'Items'],
  ['inventory', 'Inventory'],
  ['categories-tags', 'Categories & tags'],
] as const satisfies ReadonlyArray<readonly [CatalogTab, string]>
type CatalogModal = { kind: 'item'; editing: boolean } | { kind: 'category' } | { kind: 'tag' }
type TaxonomyEdit = {
  kind: 'category' | 'tag'
  action: 'rename' | 'delete'
  label: Category | Tag
  providerId: number
}

function pruneDraft(
  draft: ItemTypeValues,
  categories: CategoryUsage[] | undefined,
  tags: Tag[] | undefined,
): ItemTypeValues {
  const category_id =
    categories && !categories.some(({ id }) => id === draft.category_id) ? '' : draft.category_id
  const tag_ids = tags
    ? draft.tag_ids.filter((id) => tags.some((tag) => tag.id === id))
    : draft.tag_ids
  return category_id === draft.category_id && tag_ids.length === draft.tag_ids.length
    ? draft
    : { ...draft, category_id, tag_ids }
}

const itemFieldLabels: Record<ItemField, string> = {
  name: 'Item name',
  description: 'Description',
  precautions: 'Precautions',
  category_id: 'Category',
  tag_ids: 'Tags',
  lending_target: 'Lending target',
}

function formErrors(
  error: unknown,
  validFields: string[],
  labels?: Record<string, string>,
): { fields: Record<string, string>; general: string } {
  const fields: Record<string, string> = {}
  if (error instanceof ApiError && Array.isArray(error.detail)) {
    const general: string[] = []
    for (const entry of error.detail) {
      if (typeof entry !== 'object' || entry === null) continue
      const location = 'loc' in entry && Array.isArray(entry.loc) ? entry.loc : []
      const field = location.at(-1)
      const message = 'msg' in entry ? String(entry.msg) : 'Invalid value.'
      if (typeof field === 'string' && validFields.includes(field)) {
        fields[field] = validationMessage(field, message, labels)
      } else {
        general.push(message)
      }
    }
    return { fields, general: general.join(' ') }
  }
  return { fields, general: errorMessage(error) }
}

function validationMessage(
  field: string,
  message: string,
  labels?: Record<string, string>,
): string {
  const label = labels?.[field] ?? fieldLabel(field)
  if (/at least 1 character|too_short/i.test(message)) {
    return `${label} is required and cannot be blank.`
  }
  return `${label}: ${message}`
}

function fieldLabel(field: string): string {
  return itemFieldLabels[field as ItemField] ?? field
}

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    const detail = error.detail
    if (typeof detail === 'string') return detail
    if (Array.isArray(detail)) {
      return detail
        .map((entry) => {
          if (typeof entry === 'object' && entry !== null && 'msg' in entry) {
            return String(entry.msg)
          }
          return 'The submitted data is invalid.'
        })
        .join(' ')
    }
    if (typeof detail === 'object' && detail !== null && 'message' in detail) {
      return String(detail.message)
    }
    return error.message
  }
  return error instanceof Error ? error.message : 'Something went wrong.'
}

export default function ItemTypeManagementPage() {
  const { providerMemberships, isPending: membershipsPending } = useActiveOrg()
  const [providerId, setProviderId] = useState<number | ''>('')
  const [page, setPage] = useState(1)
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [draft, setValues] = useState<ItemTypeValues>(emptyValues)
  const [categoryName, setCategoryName] = useState('')
  const [tagName, setTagName] = useState('')
  const [itemErrors, setItemErrors] = useState<ItemErrors>({ fields: {}, general: '' })
  const [categoryError, setCategoryError] = useState('')
  const [tagError, setTagError] = useState('')
  const [tab, setTab] = useState<CatalogTab>('item-types')
  const [representativePreview, setRepresentativePreview] = useState<{
    providerId: number
    url: string
    label: string
  } | null>(null)
  const [photoItem, setPhotoItem] = useState<{ providerId: number; item: ItemType } | null>(null)
  const [modal, setModal] = useState<CatalogModal | null>(null)
  const [taxonomyEdit, setTaxonomyEdit] = useState<TaxonomyEdit | null>(null)
  const [originalValues, setOriginalValues] = useState<ItemTypeValues>(emptyValues)
  const [pickerReset, setPickerReset] = useState(0)
  const dialogRef = useRef<HTMLDialogElement>(null)
  const queryClient = useQueryClient()
  const activeProviderId = providerId || providerMemberships[0]?.org.id || 0
  const root = ['provider', activeProviderId, 'catalog'] as const

  const itemTypes = useQuery({
    queryKey: [...root, 'item-types', page],
    queryFn: ({ signal }) =>
      api.get<ItemTypePageResult>(`/providers/${activeProviderId}/item-types?page=${page}`, {
        signal,
      }),
    enabled: activeProviderId > 0,
  })
  const categories = useQuery({
    queryKey: [...root, 'categories'],
    queryFn: ({ signal }) =>
      api.get<CategoryUsage[]>(`/providers/${activeProviderId}/categories`, { signal }),
    enabled: activeProviderId > 0,
  })
  const tags = useQuery({
    queryKey: [...root, 'tags'],
    queryFn: ({ signal }) => api.get<Tag[]>(`/providers/${activeProviderId}/tags`, { signal }),
    enabled: activeProviderId > 0,
  })
  const defaultCategoryId = categories.data?.[0]?.id ?? ''
  const values = pruneDraft(draft, categories.data, tags.data)

  useEffect(() => {
    const dialog = dialogRef.current
    if (modal && dialog && !dialog.open) dialog.showModal()
    if (!modal && dialog?.open) dialog.close()
  }, [modal])

  const refreshCatalog = () => queryClient.invalidateQueries({ queryKey: root })
  const saveItemType = useMutation({
    mutationFn: (payload: ItemTypeValues) => {
      const body = {
        ...payload,
        category_id: Number(payload.category_id),
        precautions: payload.precautions || null,
      }
      return selectedId
        ? api.patch<ItemType>(`/providers/${activeProviderId}/item-types/${selectedId}`, body)
        : api.post<ItemType>(`/providers/${activeProviderId}/item-types`, body)
    },
    onSuccess: async (saved) => {
      setSelectedId(saved.id)
      setValues(fromItemType(saved))
      setItemErrors({ fields: {}, general: '' })
      await refreshCatalog()
      setModal(null)
    },
    onError: (reason) => {
      if (reason instanceof ApiError && (reason.status === 404 || reason.status === 409)) {
        setItemErrors({
          fields: {},
          general: 'Could not save the item. Check the current category and tags, then try again.',
        })
        void refreshCatalog()
        return
      }
      setItemErrors(formErrors(reason, Object.keys(itemFieldLabels)))
    },
  })
  const setPublication = useMutation({
    mutationFn: (item: ItemType) =>
      api.patch<ItemType>(`/providers/${activeProviderId}/item-types/${item.id}/publication`, {
        is_public: !item.is_public,
      }),
    onSuccess: refreshCatalog,
    onError: (reason) =>
      setItemErrors((current) => ({ ...current, general: errorMessage(reason) })),
  })
  const createCategory = useMutation({
    mutationFn: () =>
      api.post<Category>(`/providers/${activeProviderId}/categories`, { name: categoryName }),
    onSuccess: async () => {
      setCategoryName('')
      setCategoryError('')
      await refreshCatalog()
      setModal(null)
    },
    onError: (reason) =>
      setCategoryError(
        formErrors(reason, ['name'], { name: 'Category name' }).fields.name ??
          formErrors(reason, []).general,
      ),
  })
  const createTag = useMutation({
    mutationFn: () => api.post<Tag>(`/providers/${activeProviderId}/tags`, { name: tagName }),
    onSuccess: async () => {
      setTagName('')
      setTagError('')
      await refreshCatalog()
      setModal(null)
    },
    onError: (reason) =>
      setTagError(
        formErrors(reason, ['name'], { name: 'Tag name' }).fields.name ??
          formErrors(reason, []).general,
      ),
  })
  const createInlineName = useMutation({
    mutationFn: ({ kind, name }: { kind: 'category' | 'tag'; name: string }) =>
      api.post<Category | Tag>(
        `/providers/${activeProviderId}/${kind === 'category' ? 'categories' : 'tags'}`,
        { name },
      ),
    onMutate: ({ kind }) =>
      queryClient.cancelQueries({
        queryKey: [...root, kind === 'category' ? 'categories' : 'tags'],
      }),
    onSuccess: (created, { kind }) => {
      const key = [...root, kind === 'category' ? 'categories' : 'tags']
      const entry = kind === 'category' ? { ...created, item_type_count: 0 } : created
      queryClient.setQueryData<(CategoryUsage | Tag)[]>(key, (previous) =>
        [...(previous ?? []).filter(({ id }) => id !== created.id), entry].sort((a, b) =>
          a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }),
        ),
      )
    },
    onError: async (error, { kind }) => {
      if (error instanceof ApiError && error.status === 409) {
        await queryClient.invalidateQueries({
          queryKey: [...root, kind === 'category' ? 'categories' : 'tags'],
        })
      }
    },
  })

  function chooseItem(item: ItemType) {
    setSelectedId(item.id)
    const itemValues = fromItemType(item)
    setValues(itemValues)
    setOriginalValues(itemValues)
    setItemErrors({ fields: {}, general: '' })
    setModal({ kind: 'item', editing: true })
  }

  function openNewItem() {
    const initial: ItemTypeValues = {
      ...emptyValues,
      category_id: defaultCategoryId as number | '',
    }
    setSelectedId(null)
    setValues(initial)
    setOriginalValues(initial)
    setItemErrors({ fields: {}, general: '' })
    setModal({ kind: 'item', editing: false })
  }

  function openNewCategory() {
    setCategoryName('')
    setCategoryError('')
    setModal({ kind: 'category' })
  }

  function openNewTag() {
    setTagName('')
    setTagError('')
    setModal({ kind: 'tag' })
  }

  function closeModal() {
    if (
      saveItemType.isPending ||
      createCategory.isPending ||
      createTag.isPending ||
      createInlineName.isPending
    )
      return
    setModal(null)
    setSelectedId(null)
    setValues({ ...emptyValues, category_id: defaultCategoryId })
    setItemErrors({ fields: {}, general: '' })
    setCategoryName('')
    setTagName('')
    setCategoryError('')
    setTagError('')
  }

  function submitItemType(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (saveItemType.isPending || createInlineName.isPending) return
    const fields: Partial<Record<ItemField, string>> = {}
    if (!values.name.trim()) fields.name = 'Item name is required and cannot be blank.'
    if (!values.description.trim()) {
      fields.description = 'Description is required and cannot be blank.'
    }
    const categoryId = values.category_id
    if (categoryId === '') fields.category_id = 'Choose a category.'
    if (Object.keys(fields).length) {
      setItemErrors({ fields, general: '' })
      return
    }
    setItemErrors({ fields: {}, general: '' })
    saveItemType.mutate({ ...values, category_id: categoryId })
  }

  function resetItemForm() {
    setValues(pruneDraft(originalValues, categories.data, tags.data))
    setItemErrors({ fields: {}, general: '' })
    setPickerReset((value) => value + 1)
  }

  function submitCategory(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setCategoryError('')
    if (!categoryName.trim()) {
      setCategoryError('Category name is required and cannot be blank.')
      return
    }
    createCategory.mutate()
  }

  function submitTag(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setTagError('')
    if (!tagName.trim()) {
      setTagError('Tag name is required and cannot be blank.')
      return
    }
    createTag.mutate()
  }

  if (membershipsPending) return <p>Loading provider memberships…</p>
  if (providerMemberships.length === 0) {
    return (
      <section>
        <h1>Manage catalog</h1>
        <p className="muted">You need an active provider membership to manage catalog items.</p>
      </section>
    )
  }

  const totalPages = Math.max(
    1,
    Math.ceil((itemTypes.data?.total ?? 0) / (itemTypes.data?.page_size ?? 20)),
  )

  const editingItem = itemTypes.data?.items.find((item) => item.id === selectedId)
  const submitting =
    saveItemType.isPending ||
    createCategory.isPending ||
    createTag.isPending ||
    createInlineName.isPending
  const modalTitle =
    modal?.kind === 'item'
      ? modal.editing
        ? 'Edit item'
        : 'Add item'
      : modal?.kind === 'category'
        ? 'New category'
        : 'New tag'

  return (
    <section className="catalog-page">
      <div className="catalog-heading catalog-provider-heading">
        <div>
          <h1>Catalog management</h1>
          <p className="muted">Manage items, inventory, categories and tags.</p>
        </div>
        <label className="provider-select">
          <span>Provider</span>
          <select
            value={activeProviderId}
            onChange={(event) => {
              setProviderId(Number(event.target.value))
              setPhotoItem(null)
              setRepresentativePreview(null)
              setSelectedId(null)
              setModal(null)
              setValues({ ...emptyValues, category_id: defaultCategoryId })
              setPage(1)
              setItemErrors({ fields: {}, general: '' })
              setCategoryError('')
              setTagError('')
            }}
          >
            {providerMemberships.map((membership) => (
              <option key={membership.org.id} value={membership.org.id}>
                {membership.org.name}
              </option>
            ))}
          </select>
        </label>
      </div>

      <div className="catalog-workspace">
        <label className="catalog-section-menu">
          <span>Catalog section</span>
          <select value={tab} onChange={(event) => setTab(event.target.value as CatalogTab)}>
            {catalogSections.map(([id, label]) => (
              <option key={id} value={id}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <div
          className="catalog-tabs"
          role="tablist"
          aria-label="Catalog sections"
          aria-orientation="vertical"
        >
          {catalogSections.map(([id, label], index) => (
            <button
              key={id}
              id={`catalog-tab-${id}`}
              type="button"
              role="tab"
              aria-selected={tab === id}
              aria-controls={tab === id ? `catalog-panel-${id}` : undefined}
              tabIndex={tab === id ? 0 : -1}
              onKeyDown={(event) => {
                if (!['ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key)) return
                event.preventDefault()
                const nextIndex =
                  event.key === 'Home'
                    ? 0
                    : event.key === 'End'
                      ? catalogSections.length - 1
                      : (index + (event.key === 'ArrowDown' ? 1 : catalogSections.length - 1)) %
                        catalogSections.length
                const nextTab = catalogSections[nextIndex][0]
                setTab(nextTab)
                document.getElementById(`catalog-tab-${nextTab}`)?.focus()
              }}
              onClick={() => setTab(id)}
            >
              <CatalogSectionIcon section={id} />
              {label}
            </button>
          ))}
        </div>

        <section
          id={`catalog-panel-${tab}`}
          role="tabpanel"
          aria-label={catalogSections.find(([id]) => id === tab)?.[1]}
          className={tab === 'categories-tags' ? 'catalog-panel' : 'card catalog-panel'}
        >
          {tab === 'item-types' && (
            <>
              <div className="catalog-heading">
                <h2>Items</h2>
                <button className="primary-button" type="button" onClick={openNewItem}>
                  <PlusIcon />
                  Add item
                </button>
              </div>
              {itemTypes.isPending && <p>Loading items…</p>}
              {itemTypes.isError && (
                <p className="error" role="alert">
                  {errorMessage(itemTypes.error)}
                </p>
              )}
              <ul className="catalog-item-grid">
                {(itemTypes.data?.items ?? []).map((item) => (
                  <li className="catalog-item-card" key={item.id}>
                    {item.representative_thumbnail_url ? (
                      <button
                        type="button"
                        className="catalog-item-photo-button"
                        aria-label={`Preview cover photo for ${item.name}`}
                        aria-haspopup="dialog"
                        onClick={() => {
                          const url = item.representative_thumbnail_url
                          if (url) {
                            setRepresentativePreview({
                              providerId: activeProviderId,
                              url: url.replace(/\/thumbnail(?=\?|$)/, ''),
                              label: `Cover photo for ${item.name}`,
                            })
                          }
                        }}
                      >
                        <CatalogPhotoImage url={item.representative_thumbnail_url} alt="" />
                      </button>
                    ) : (
                      <div className="catalog-item-photo-button">
                        <CatalogPhotoImage url={null} alt="No cover photo" />
                      </div>
                    )}
                    <div className="catalog-item-card-details">
                      <h3>{item.name}</h3>
                      <CatalogActionMenu
                        subject={item.name}
                        actions={[
                          {
                            label: 'Edit item',
                            icon: 'M4 12v4h4l8-8-4-4zM10 6l4 4',
                            onSelect: () => chooseItem(item),
                          },
                          {
                            label: 'Edit photos',
                            icon: 'M3 4h14v12H3zM3 13l4-4 4 4 2-2 4 4M13 8h.01',
                            onSelect: () => setPhotoItem({ providerId: activeProviderId, item }),
                          },
                        ]}
                      />
                      <div className="catalog-item-card-meta">
                        <span>
                          {item.normal_quantity} normal{' '}
                          {item.normal_quantity === 1 ? 'unit' : 'units'}
                        </span>
                        <span
                          className={`visibility-badge ${item.is_public ? 'is-public' : 'is-private'}`}
                        >
                          {item.is_public ? 'Public' : 'Private'}
                        </span>
                      </div>
                    </div>
                  </li>
                ))}
              </ul>
              {!itemTypes.isPending && !itemTypes.isError && !itemTypes.data?.items.length && (
                <p className="muted">No items yet.</p>
              )}
              <div className="catalog-pagination">
                <button
                  type="button"
                  disabled={page <= 1}
                  onClick={() => setPage((current) => current - 1)}
                >
                  Previous
                </button>
                <span>
                  Page {page} of {totalPages}
                </span>
                <button
                  type="button"
                  disabled={page >= totalPages}
                  onClick={() => setPage((current) => current + 1)}
                >
                  Next
                </button>
              </div>
            </>
          )}
          {tab === 'item-types' && representativePreview?.providerId === activeProviderId && (
            <CatalogPhotoPreview
              photos={[representativePreview]}
              onClose={() => setRepresentativePreview(null)}
            />
          )}
          {tab === 'item-types' && photoItem?.providerId === activeProviderId && (
            <ItemTypePhotos
              key={`${activeProviderId}-${photoItem.item.id}`}
              providerId={activeProviderId}
              itemId={photoItem.item.id}
              itemName={photoItem.item.name}
              onClose={() => setPhotoItem(null)}
            />
          )}
          {tab === 'inventory' && (
            <AssetInventoryPanel key={activeProviderId} providerId={activeProviderId} />
          )}
          {tab === 'categories-tags' && (
            <>
              <h2>Categories &amp; tags</h2>
              <div className="catalog-names-grid">
                <CatalogNamesCard
                  kind="category"
                  items={categories.data ?? []}
                  pending={categories.isPending}
                  error={categories.isError ? categories.error : undefined}
                  onAdd={openNewCategory}
                  onAction={(action, label) =>
                    setTaxonomyEdit({
                      action,
                      label,
                      kind: 'category',
                      providerId: activeProviderId,
                    })
                  }
                />
                <CatalogNamesCard
                  kind="tag"
                  items={tags.data ?? []}
                  pending={tags.isPending}
                  error={tags.isError ? tags.error : undefined}
                  onAdd={openNewTag}
                  onAction={(action, label) =>
                    setTaxonomyEdit({ action, label, kind: 'tag', providerId: activeProviderId })
                  }
                />
              </div>
            </>
          )}
        </section>
      </div>

      {taxonomyEdit?.providerId === activeProviderId && (
        <CatalogTaxonomyDialog
          edit={taxonomyEdit}
          categories={categories.data ?? []}
          onClose={() => setTaxonomyEdit(null)}
        />
      )}

      <dialog
        ref={dialogRef}
        className="catalog-dialog"
        aria-labelledby="catalog-dialog-title"
        onCancel={(event) => {
          event.preventDefault()
          closeModal()
        }}
      >
        {modal && (
          <>
            <div className="dialog-heading">
              <h2 id="catalog-dialog-title">{modalTitle}</h2>
              <button
                type="button"
                className="dialog-close"
                aria-label="Close dialog"
                disabled={submitting}
                onClick={closeModal}
              >
                ×
              </button>
            </div>
            {modal.kind === 'item' && (
              <form className="catalog-form" noValidate onSubmit={submitItemType}>
                {itemErrors.general && (
                  <p className="error" role="alert">
                    {itemErrors.general}
                  </p>
                )}
                <label>
                  <span className="field-label">
                    Item name <RequiredMark />
                  </span>
                  <input
                    autoFocus
                    aria-invalid={Boolean(itemErrors.fields.name)}
                    aria-describedby={
                      itemErrors.fields.name ? 'item-name-error item-name-count' : 'item-name-count'
                    }
                    required
                    minLength={1}
                    maxLength={100}
                    value={values.name}
                    onChange={(event) => {
                      setValues({ ...values, name: event.target.value })
                      setItemErrors((current) => ({
                        ...current,
                        fields: { ...current.fields, name: undefined },
                      }))
                    }}
                  />
                  <CharacterCount value={values.name} limit={100} id="item-name-count" />
                  <FieldError id="item-name-error" message={itemErrors.fields.name} />
                </label>
                <label>
                  <span className="field-label">
                    Description <RequiredMark />
                  </span>
                  <AutoTextarea
                    aria-invalid={Boolean(itemErrors.fields.description)}
                    aria-describedby={
                      itemErrors.fields.description
                        ? 'item-description-error item-description-count'
                        : 'item-description-count'
                    }
                    required
                    minLength={1}
                    maxLength={5000}
                    rows={1}
                    value={values.description}
                    onChange={(event) => {
                      setValues({ ...values, description: event.target.value })
                      setItemErrors((current) => ({
                        ...current,
                        fields: { ...current.fields, description: undefined },
                      }))
                    }}
                  />
                  <CharacterCount
                    value={values.description}
                    limit={5000}
                    id="item-description-count"
                  />
                  <FieldError id="item-description-error" message={itemErrors.fields.description} />
                </label>
                <label>
                  <span className="field-label">Precautions</span>
                  <AutoTextarea
                    aria-invalid={Boolean(itemErrors.fields.precautions)}
                    aria-describedby={
                      itemErrors.fields.precautions
                        ? 'item-precautions-error item-precautions-count'
                        : 'item-precautions-count'
                    }
                    maxLength={3000}
                    rows={1}
                    value={values.precautions}
                    onChange={(event) => {
                      setValues({ ...values, precautions: event.target.value })
                      setItemErrors((current) => ({
                        ...current,
                        fields: { ...current.fields, precautions: undefined },
                      }))
                    }}
                  />
                  <CharacterCount
                    value={values.precautions}
                    limit={3000}
                    id="item-precautions-count"
                  />
                  <FieldError id="item-precautions-error" message={itemErrors.fields.precautions} />
                </label>
                <CatalogNamePicker
                  key={`category-${pickerReset}`}
                  kind="category"
                  choices={categories.data ?? []}
                  selected={values.category_id ? [values.category_id] : []}
                  disabled={
                    saveItemType.isPending ||
                    (createInlineName.isPending && createInlineName.variables?.kind !== 'category')
                  }
                  unavailable={categories.isError || categories.isPending}
                  error={itemErrors.fields.category_id}
                  onChange={(ids) => {
                    setValues((current) => ({ ...current, category_id: ids[0] ?? '' }))
                    setItemErrors((current) => ({
                      ...current,
                      fields: { ...current.fields, category_id: undefined },
                    }))
                  }}
                  onCreate={(name) => createInlineName.mutateAsync({ kind: 'category', name })}
                />
                <CatalogNamePicker
                  key={`tag-${pickerReset}`}
                  kind="tag"
                  choices={tags.data ?? []}
                  selected={values.tag_ids}
                  disabled={
                    saveItemType.isPending ||
                    (createInlineName.isPending && createInlineName.variables?.kind !== 'tag')
                  }
                  unavailable={tags.isError || tags.isPending}
                  error={itemErrors.fields.tag_ids}
                  onChange={(ids) => {
                    setValues((current) => ({ ...current, tag_ids: ids }))
                    setItemErrors((current) => ({
                      ...current,
                      fields: { ...current.fields, tag_ids: undefined },
                    }))
                  }}
                  onCreate={(name) => createInlineName.mutateAsync({ kind: 'tag', name })}
                />
                <label>
                  <span className="field-label">
                    Lending target <RequiredMark />
                  </span>
                  <select
                    value={values.lending_target}
                    onChange={(event) =>
                      setValues({ ...values, lending_target: event.target.value as LendingTarget })
                    }
                  >
                    <option value="both">Individuals and organizations</option>
                    <option value="individuals_only">Individuals only</option>
                    <option value="organizations_only">Organizations only</option>
                  </select>
                </label>
                {modal.editing && editingItem && (
                  <div className="publication-action">
                    <span>Visibility: {editingItem.is_public ? 'Public' : 'Private'}</span>
                    <button
                      type="button"
                      disabled={setPublication.isPending || submitting}
                      onClick={() => setPublication.mutate(editingItem)}
                    >
                      {setPublication.isPending
                        ? 'Updating…'
                        : editingItem.is_public
                          ? 'Make private'
                          : 'Publish'}
                    </button>
                  </div>
                )}
                <div className="dialog-actions">
                  <button type="button" disabled={submitting} onClick={resetItemForm}>
                    Reset
                  </button>
                  <button
                    className="primary-button"
                    type="submit"
                    disabled={submitting || !categories.data?.length}
                  >
                    {saveItemType.isPending ? 'Saving…' : modal.editing ? 'Save changes' : 'Create'}
                  </button>
                </div>
              </form>
            )}
            {modal.kind === 'category' && (
              <form
                className="catalog-form catalog-taxonomy-form"
                noValidate
                onSubmit={submitCategory}
              >
                <label>
                  <span className="field-label">
                    Category name <RequiredMark />
                  </span>
                  <input
                    autoFocus
                    aria-invalid={Boolean(categoryError)}
                    aria-describedby={
                      categoryError ? 'category-error category-count' : 'category-count'
                    }
                    required
                    minLength={1}
                    maxLength={30}
                    value={categoryName}
                    onChange={(event) => {
                      setCategoryName(event.target.value)
                      setCategoryError('')
                    }}
                  />
                  <CharacterCount value={categoryName} limit={30} id="category-count" />
                  <FieldError id="category-error" message={categoryError} />
                </label>
                <div className="dialog-actions">
                  <button
                    type="button"
                    disabled={submitting}
                    onClick={() => {
                      setCategoryName('')
                      setCategoryError('')
                    }}
                  >
                    Reset
                  </button>
                  <button className="primary-button" type="submit" disabled={submitting}>
                    {createCategory.isPending ? 'Creating…' : 'Create'}
                  </button>
                </div>
              </form>
            )}
            {modal.kind === 'tag' && (
              <form className="catalog-form catalog-taxonomy-form" noValidate onSubmit={submitTag}>
                <label>
                  <span className="field-label">
                    Tag name <RequiredMark />
                  </span>
                  <input
                    autoFocus
                    aria-invalid={Boolean(tagError)}
                    aria-describedby={tagError ? 'tag-error tag-count' : 'tag-count'}
                    required
                    minLength={1}
                    maxLength={30}
                    value={tagName}
                    onChange={(event) => {
                      setTagName(event.target.value)
                      setTagError('')
                    }}
                  />
                  <CharacterCount value={tagName} limit={30} id="tag-count" />
                  <FieldError id="tag-error" message={tagError} />
                </label>
                <div className="dialog-actions">
                  <button
                    type="button"
                    disabled={submitting}
                    onClick={() => {
                      setTagName('')
                      setTagError('')
                    }}
                  >
                    Reset
                  </button>
                  <button className="primary-button" type="submit" disabled={submitting}>
                    {createTag.isPending ? 'Creating…' : 'Create'}
                  </button>
                </div>
              </form>
            )}
          </>
        )}
      </dialog>
    </section>
  )
}

function fromItemType(item: ItemType): ItemTypeValues {
  return {
    name: item.name,
    description: item.description,
    precautions: item.precautions ?? '',
    category_id: item.category_id,
    tag_ids: item.tag_ids,
    lending_target: item.lending_target,
  }
}

function CatalogTaxonomyDialog({
  edit,
  categories,
  onClose,
}: {
  edit: TaxonomyEdit
  categories: CategoryUsage[]
  onClose: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const queryClient = useQueryClient()
  const [name, setName] = useState(edit.label.name)
  const [replacement, setReplacement] = useState('')
  const [reportedCount, setReportedCount] = useState<number | null>(null)
  const deleting = edit.action === 'delete'
  const category = edit.kind === 'category'
  const count =
    reportedCount ?? categories.find(({ id }) => id === edit.label.id)?.item_type_count ?? 0
  const requiresReplacement = deleting && category && count > 0
  const choices = categories.filter(({ id }) => id !== edit.label.id)
  const validReplacement = choices.some(({ id }) => String(id) === replacement)

  async function refreshTaxonomy() {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['provider', edit.providerId, 'catalog'] }),
      ...['provider', 'items', 'item'].map((key) =>
        queryClient.invalidateQueries({ queryKey: ['catalog-browse', key, edit.providerId] }),
      ),
    ])
  }

  const save = useMutation({
    mutationFn: async () => {
      const path = `/providers/${edit.providerId}/${category ? 'categories' : 'tags'}/${edit.label.id}`
      if (!deleting) return api.patch<Category | Tag>(path, { name })
      const params = validReplacement ? `?replacement_category_id=${replacement}` : ''
      return api.delete<void>(path + params)
    },
    onSuccess: refreshTaxonomy,
    onError: (error) => {
      if (!(error instanceof ApiError)) return
      const detail = error.detail
      if (
        typeof detail === 'object' &&
        detail !== null &&
        'item_type_count' in detail &&
        typeof detail.item_type_count === 'number'
      ) {
        setReportedCount(detail.item_type_count)
      }
      if (error.status === 404 || error.status === 409) void refreshTaxonomy()
    },
  })

  useEffect(() => {
    if (!dialog.current?.open) dialog.current?.showModal()
  }, [])

  const title = `${deleting ? 'Delete' : 'Rename'} ${edit.kind}`
  return (
    <dialog
      ref={dialog}
      className="catalog-dialog"
      aria-labelledby="taxonomy-dialog-title"
      onCancel={(event) => {
        event.preventDefault()
        if (!save.isPending) dialog.current?.close()
      }}
      onClose={onClose}
    >
      <div className="dialog-heading">
        <h2 id="taxonomy-dialog-title">{title}</h2>
      </div>
      <form
        className="catalog-form catalog-taxonomy-form"
        aria-busy={save.isPending}
        onSubmit={(event) => {
          event.preventDefault()
          if (
            save.isPending ||
            (requiresReplacement && !validReplacement) ||
            (!deleting && !name.trim())
          )
            return
          save.mutate(undefined, { onSuccess: () => dialog.current?.close() })
        }}
      >
        {deleting ? (
          <>
            <div className="catalog-taxonomy-copy">
              <p>
                {requiresReplacement ? (
                  <>
                    The category <strong>“{edit.label.name}”</strong> is currently assigned to{' '}
                    {count} {count === 1 ? 'item' : 'items'}.
                  </>
                ) : (
                  <>
                    Are you sure you want to delete <strong>“{edit.label.name}”</strong>?
                  </>
                )}
              </p>
              {requiresReplacement && (
                <p>
                  Select a replacement category before deleting it. Existing items, assets, and
                  reservations will be preserved.
                </p>
              )}
              {!category && (
                <p>
                  This tag will be removed from all associated items. The items themselves will
                  remain in your catalog.
                </p>
              )}
            </div>
            {requiresReplacement && (
              <label>
                <span className="field-label">
                  Replacement category <RequiredMark />
                </span>
                <select
                  required
                  value={validReplacement ? replacement : ''}
                  onChange={(event) => setReplacement(event.target.value)}
                >
                  <option value="">Choose a category</option>
                  {choices.map((choice) => (
                    <option key={choice.id} value={choice.id}>
                      {choice.name}
                    </option>
                  ))}
                </select>
                {!choices.length && (
                  <span className="muted">Create another category before deleting this one.</span>
                )}
              </label>
            )}
          </>
        ) : (
          <label>
            <span className="field-label">
              {category ? 'Category' : 'Tag'} name <RequiredMark />
            </span>
            <input
              autoFocus
              required
              maxLength={30}
              aria-describedby="taxonomy-name-count"
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
            <CharacterCount value={name} limit={30} id="taxonomy-name-count" />
          </label>
        )}
        {save.isError && (
          <p role="alert" className="error">
            {errorMessage(save.error)}
          </p>
        )}
        <div className="dialog-actions">
          <button
            type="button"
            autoFocus={deleting}
            disabled={save.isPending}
            onClick={() => dialog.current?.close()}
          >
            Cancel
          </button>
          <button
            type="submit"
            className={deleting ? 'catalog-taxonomy-delete' : 'primary-button'}
            disabled={
              save.isPending ||
              (requiresReplacement && !validReplacement) ||
              (!deleting && !name.trim())
            }
          >
            {save.isPending
              ? deleting
                ? 'Deleting…'
                : 'Saving…'
              : requiresReplacement
                ? 'Replace and delete'
                : deleting
                  ? title
                  : 'Save changes'}
          </button>
        </div>
      </form>
    </dialog>
  )
}

function CatalogNamesCard({
  kind,
  items,
  pending,
  error,
  onAdd,
  onAction,
}: {
  kind: 'category' | 'tag'
  items: Array<CategoryUsage | Tag>
  pending: boolean
  error?: Error
  onAdd: () => void
  onAction: (action: TaxonomyEdit['action'], label: Category | Tag) => void
}) {
  const [search, setSearch] = useState('')
  const title = kind === 'category' ? 'Categories' : 'Tags'
  const visible = items.filter(({ name }) =>
    name.toLowerCase().includes(search.trim().toLowerCase()),
  )
  return (
    <section className="card catalog-names-card" aria-labelledby={`catalog-${kind}-heading`}>
      <div className="catalog-heading">
        <h3 id={`catalog-${kind}-heading`}>{title}</h3>
        <button className="catalog-inline-add" type="button" onClick={onAdd}>
          + Add {kind}
        </button>
      </div>
      <label>
        <span className="sr-only">Search {title.toLowerCase()}</span>
        <input
          type="search"
          placeholder={`Search ${title.toLowerCase()}`}
          value={search}
          onChange={(event) => setSearch(event.target.value)}
        />
      </label>
      {pending && <p role="status">Loading {title.toLowerCase()}?</p>}
      {error && (
        <p className="error" role="alert">
          {errorMessage(error)}
        </p>
      )}
      {visible.length > 0 ? (
        <ul className={kind === 'category' ? 'category-list' : 'tag-list'}>
          {visible.map((label) => (
            <li key={label.id}>
              {kind === 'category' ? <FolderIcon /> : <TagIcon />}
              <span>{label.name}</span>
              {'item_type_count' in label && (
                <span className="muted">
                  {label.item_type_count} {label.item_type_count === 1 ? 'item' : 'items'}
                </span>
              )}
              <CatalogActionMenu
                subject={`${kind} ${label.name}`}
                actions={[
                  {
                    label: 'Rename',
                    icon: 'M4 12v4h4l8-8-4-4zM10 6l4 4',
                    onSelect: () => onAction('rename', label),
                  },
                  {
                    label: 'Delete',
                    icon: 'M3 6h14M7 6V3h6v3M5 6l1 11h8l1-11M8 9v5m4-5v5',
                    destructive: true,
                    onSelect: () => onAction('delete', label),
                  },
                ]}
              />
            </li>
          ))}
        </ul>
      ) : (
        !pending &&
        !error && (
          <p className="catalog-empty">
            {items.length
              ? `No matching ${title.toLowerCase()}.`
              : `No ${title.toLowerCase()} yet.`}
          </p>
        )
      )}
    </section>
  )
}

function CatalogSectionIcon({ section }: { section: CatalogTab }) {
  if (section === 'categories-tags') return <TagIcon />
  return (
    <svg
      width="20"
      height="20"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {section === 'item-types' ? (
        <path d="M4 6h16v12H4zM4 10h16m-10 4h4" />
      ) : (
        <path d="M4 5h16v14H4zM4 12h16M9 8.5h6m-6 7h6" />
      )}
    </svg>
  )
}

function PlusIcon() {
  return (
    <svg aria-hidden="true" viewBox="0 0 16 16" width="16" height="16" fill="none">
      <path d="M8 3v10M3 8h10" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
    </svg>
  )
}

function FolderIcon() {
  return (
    <svg aria-hidden="true" viewBox="0 0 20 20" width="18" height="18" fill="none">
      <path
        d="M2.5 5.5h6l1.7 1.8h7.3v7.2a1 1 0 0 1-1 1H3.5a1 1 0 0 1-1-1z"
        stroke="currentColor"
        strokeWidth="1.4"
        strokeLinejoin="round"
      />
      <path d="M2.5 7.3h15" stroke="currentColor" strokeWidth="1.4" />
    </svg>
  )
}

function TagIcon() {
  return (
    <svg aria-hidden="true" viewBox="0 0 16 16" width="14" height="14" fill="none">
      <path
        d="M2 2.5h5.2l6.3 6.2-4.8 4.8-6.7-6.4z"
        stroke="currentColor"
        strokeWidth="1.2"
        strokeLinejoin="round"
      />
      <circle cx="5.1" cy="5.1" r=".8" fill="currentColor" />
    </svg>
  )
}
