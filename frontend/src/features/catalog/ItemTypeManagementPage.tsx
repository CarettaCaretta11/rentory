import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useLayoutEffect, useRef, useState, type FormEvent } from 'react'
import { ApiError, api } from '../../api/client'
import type { components } from '../../api/schema'
import { useActiveOrg } from '../orgs'

type ItemType = components['schemas']['ItemTypeOut']
type ItemTypePageResult = components['schemas']['ItemTypePage']
type Category = components['schemas']['CategoryOut']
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
type CatalogTab = 'item-types' | 'categories' | 'tags'
type CatalogModal = { kind: 'item'; editing: boolean } | { kind: 'category' } | { kind: 'tag' }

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
  const [values, setValues] = useState<ItemTypeValues>(emptyValues)
  const [categoryName, setCategoryName] = useState('')
  const [tagName, setTagName] = useState('')
  const [itemErrors, setItemErrors] = useState<ItemErrors>({ fields: {}, general: '' })
  const [categoryError, setCategoryError] = useState('')
  const [tagError, setTagError] = useState('')
  const [tab, setTab] = useState<CatalogTab>('item-types')
  const [modal, setModal] = useState<CatalogModal | null>(null)
  const [originalValues, setOriginalValues] = useState<ItemTypeValues>(emptyValues)
  const dialogRef = useRef<HTMLDialogElement>(null)
  const descriptionRef = useRef<HTMLTextAreaElement>(null)
  const precautionsRef = useRef<HTMLTextAreaElement>(null)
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
      api.get<Category[]>(`/providers/${activeProviderId}/categories`, { signal }),
    enabled: activeProviderId > 0,
  })
  const tags = useQuery({
    queryKey: [...root, 'tags'],
    queryFn: ({ signal }) => api.get<Tag[]>(`/providers/${activeProviderId}/tags`, { signal }),
    enabled: activeProviderId > 0,
  })
  const defaultCategoryId = categories.data?.[0]?.id ?? ''
  const selectedCategoryId = values.category_id || (!selectedId ? defaultCategoryId : '')

  useEffect(() => {
    const dialog = dialogRef.current
    if (modal && dialog && !dialog.open) dialog.showModal()
    if (!modal && dialog?.open) dialog.close()
  }, [modal])

  useLayoutEffect(() => {
    for (const textarea of [descriptionRef.current, precautionsRef.current]) {
      if (!textarea) continue
      textarea.style.height = 'auto'
      textarea.style.height = `${textarea.scrollHeight}px`
    }
  }, [values.description, values.precautions, modal])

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
    onError: (reason) => setItemErrors(formErrors(reason, Object.keys(itemFieldLabels))),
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
    if (saveItemType.isPending || createCategory.isPending || createTag.isPending) return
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
    const fields: Partial<Record<ItemField, string>> = {}
    if (!values.name.trim()) fields.name = 'Item name is required and cannot be blank.'
    if (!values.description.trim()) {
      fields.description = 'Description is required and cannot be blank.'
    }
    const categoryId = values.category_id || defaultCategoryId
    if (categoryId === '') fields.category_id = 'Choose a category.'
    if (Object.keys(fields).length) {
      setItemErrors({ fields, general: '' })
      return
    }
    setItemErrors({ fields: {}, general: '' })
    saveItemType.mutate({ ...values, category_id: categoryId })
  }

  function resetItemForm() {
    if (modal?.kind === 'item' && modal.editing) setValues(originalValues)
    else setValues({ ...emptyValues, category_id: defaultCategoryId })
    setItemErrors({ fields: {}, general: '' })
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
        <h1>Item type management</h1>
        <p className="muted">You need an active provider membership to manage catalog items.</p>
      </section>
    )
  }

  const totalPages = Math.max(
    1,
    Math.ceil((itemTypes.data?.total ?? 0) / (itemTypes.data?.page_size ?? 20)),
  )

  const editingItem = itemTypes.data?.items.find((item) => item.id === selectedId)
  const submitting = saveItemType.isPending || createCategory.isPending || createTag.isPending
  const modalTitle =
    modal?.kind === 'item'
      ? modal.editing
        ? 'Edit item type'
        : 'New item type'
      : modal?.kind === 'category'
        ? 'New category'
        : 'New tag'

  return (
    <section className="catalog-page">
      <div className="catalog-heading">
        <div>
          <h1>Catalog management</h1>
          <p className="muted">Manage item types and provider-owned categories and tags.</p>
        </div>
        <label className="provider-select">
          <span>Provider</span>
          <select
            value={activeProviderId}
            onChange={(event) => {
              setProviderId(Number(event.target.value))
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

      <div className="catalog-tabs" role="tablist" aria-label="Catalog sections">
        {(
          [
            ['item-types', 'Item types'],
            ['categories', 'Categories'],
            ['tags', 'Tags'],
          ] as const
        ).map(([id, label], index, tabs) => (
          <button
            key={id}
            id={`catalog-tab-${id}`}
            type="button"
            role="tab"
            aria-selected={tab === id}
            aria-controls={`catalog-panel-${id}`}
            tabIndex={tab === id ? 0 : -1}
            onKeyDown={(event) => {
              if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return
              event.preventDefault()
              const nextIndex =
                event.key === 'Home'
                  ? 0
                  : event.key === 'End'
                    ? tabs.length - 1
                    : (index + (event.key === 'ArrowRight' ? 1 : tabs.length - 1)) % tabs.length
              const nextTab = tabs[nextIndex][0]
              setTab(nextTab)
              document.getElementById(`catalog-tab-${nextTab}`)?.focus()
            }}
            onClick={() => setTab(id)}
          >
            {label}
          </button>
        ))}
      </div>

      <section
        id={`catalog-panel-${tab}`}
        role="tabpanel"
        aria-labelledby={`catalog-tab-${tab}`}
        className="card catalog-panel"
      >
        {tab === 'item-types' && (
          <>
            <div className="catalog-heading">
              <h2>Item types</h2>
              <button className="primary-button" type="button" onClick={openNewItem}>
                <PlusIcon />
                New item type
              </button>
            </div>
            {itemTypes.isPending && <p>Loading item types…</p>}
            {itemTypes.isError && (
              <p className="error" role="alert">
                {errorMessage(itemTypes.error)}
              </p>
            )}
            <div className="catalog-table-wrap">
              <table className="catalog-table">
                <thead>
                  <tr>
                    <th scope="col">Item type</th>
                    <th scope="col" title="Counts assets in normal operating condition">
                      Quantity
                    </th>
                    <th scope="col">Visibility</th>
                    <th scope="col">
                      <span className="sr-only">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {(itemTypes.data?.items ?? []).map((item) => (
                    <tr key={item.id}>
                      <td className="catalog-item-name">{item.name}</td>
                      <td className="catalog-quantity">{item.normal_quantity}</td>
                      <td>
                        <span
                          className={`visibility-badge ${item.is_public ? 'is-public' : 'is-private'}`}
                        >
                          {item.is_public ? 'Public' : 'Private'}
                        </span>
                      </td>
                      <td>
                        <button
                          type="button"
                          className="text-button"
                          onClick={() => chooseItem(item)}
                          aria-label={`Edit ${item.name}`}
                        >
                          Edit
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {!itemTypes.isPending && !itemTypes.isError && !itemTypes.data?.items.length && (
              <p className="muted">No item types yet.</p>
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
        {tab === 'categories' && (
          <>
            <div className="catalog-heading">
              <h2>Categories</h2>
              <button className="primary-button" type="button" onClick={openNewCategory}>
                <PlusIcon />
                New category
              </button>
            </div>
            <p className="catalog-count">{categories.data?.length ?? 0} categories</p>
            {categories.isError && (
              <p className="error" role="alert">
                {errorMessage(categories.error)}
              </p>
            )}
            {categories.data?.length ? (
              <ul className="category-list">
                {categories.data.map((category) => (
                  <li key={category.id}>
                    <FolderIcon />
                    <span>{category.name}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="catalog-empty">
                No categories yet. Create a category to organize item types.
              </p>
            )}
          </>
        )}
        {tab === 'tags' && (
          <>
            <div className="catalog-heading">
              <h2>Tags</h2>
              <button className="primary-button" type="button" onClick={openNewTag}>
                <PlusIcon />
                New tag
              </button>
            </div>
            <p className="catalog-count">{tags.data?.length ?? 0} tags</p>
            {tags.isError && (
              <p className="error" role="alert">
                {errorMessage(tags.error)}
              </p>
            )}
            {tags.data?.length ? (
              <ul className="tag-list">
                {tags.data.map((tag) => (
                  <li key={tag.id}>
                    <TagIcon />
                    <span>{tag.name}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="catalog-empty">
                No tags yet. Create a tag to make item types easier to find.
              </p>
            )}
          </>
        )}
      </section>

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
                    Name <RequiredMark />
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
                  <textarea
                    ref={descriptionRef}
                    className="catalog-autogrow"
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
                  <textarea
                    ref={precautionsRef}
                    className="catalog-autogrow"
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
                <label>
                  <span className="field-label">
                    Category <RequiredMark />
                  </span>
                  <select
                    aria-invalid={Boolean(itemErrors.fields.category_id)}
                    aria-describedby={
                      itemErrors.fields.category_id ? 'item-category-error' : undefined
                    }
                    required
                    value={selectedCategoryId}
                    onChange={(event) => {
                      setValues({
                        ...values,
                        category_id: event.target.value ? Number(event.target.value) : '',
                      })
                      setItemErrors((current) => ({
                        ...current,
                        fields: { ...current.fields, category_id: undefined },
                      }))
                    }}
                  >
                    <option value="">Select a category</option>
                    {(categories.data ?? []).map((category) => (
                      <option key={category.id} value={category.id}>
                        {category.name}
                      </option>
                    ))}
                  </select>
                  <FieldError id="item-category-error" message={itemErrors.fields.category_id} />
                </label>
                <fieldset>
                  <legend>Tags (up to 10)</legend>
                  {(tags.data ?? []).map((tag) => (
                    <label className="catalog-checkbox" key={tag.id}>
                      <input
                        type="checkbox"
                        checked={values.tag_ids.includes(tag.id)}
                        disabled={!values.tag_ids.includes(tag.id) && values.tag_ids.length >= 10}
                        onChange={(event) =>
                          setValues({
                            ...values,
                            tag_ids: event.target.checked
                              ? [...values.tag_ids, tag.id]
                              : values.tag_ids.filter((id) => id !== tag.id),
                          })
                        }
                      />
                      {tag.name}
                    </label>
                  ))}
                </fieldset>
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
                {!categories.data?.length && (
                  <p className="muted">Create a category before saving an item type.</p>
                )}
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
                    {modal.editing ? 'Reset' : 'Clear'}
                  </button>
                  <button type="button" disabled={submitting} onClick={closeModal}>
                    Cancel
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
              <form className="catalog-form" noValidate onSubmit={submitCategory}>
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
                    Clear
                  </button>
                  <button type="button" disabled={submitting} onClick={closeModal}>
                    Cancel
                  </button>
                  <button className="primary-button" type="submit" disabled={submitting}>
                    {createCategory.isPending ? 'Creating…' : 'Create'}
                  </button>
                </div>
              </form>
            )}
            {modal.kind === 'tag' && (
              <form className="catalog-form" noValidate onSubmit={submitTag}>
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
                    Clear
                  </button>
                  <button type="button" disabled={submitting} onClick={closeModal}>
                    Cancel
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

function RequiredMark() {
  return (
    <span className="required-mark" aria-label="required">
      *
    </span>
  )
}

function CharacterCount({ value, limit, id }: { value: string; limit: number; id: string }) {
  return (
    <span className="character-count" id={id}>
      {value.length} / {limit}
    </span>
  )
}

function FieldError({ id, message }: { id: string; message?: string }) {
  if (!message) return null
  return (
    <span className="field-error" id={id} role="alert">
      {message}
    </span>
  )
}
