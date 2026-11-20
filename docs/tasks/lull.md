<!-- Changed by client QA (Nov 20): #1 operators edit inventory numbers from a dashboard (L2); #6 My reservations shows the active org only (L7); #7 auth + orgs ship first, English only. -->

# Lull: Catalog, search, availability, reservation creation

**You own:** `backend/app/catalog/`, `backend/app/reservations/`,
`frontend/src/features/catalog/`, `frontend/src/features/reservations/` (creation side)
**SRS to read first:** 4.7, 4.8, 4.10, BR-ITEM-01, BR-LIST-01, BR-RES-01..08, BR-FILE-01,
Appendix B.1 (state model)

## Already in the repo (build on it, don't rebuild)

- `check_availability(db, *, item_type_id, start, end, exclude_reservation_id=None) -> int`
  (stub returning 10; **the signature is the contract**, Minh calls it)
- `assignment_interval()` (adds the 60-min re-lending buffer) and `intervals_overlap()`
  (half-open), both tested
- `require_provider_role()` for operator routes, `require_org_role(*CAN_BORROW)` for borrowers
- `is_half_hour_step()` and `KST` in `app/core/time.py`

## Client decisions that affect you (QA, Nov 20; details in docs/decisions.md)

- **Operators edit inventory numbers straight from their dashboard** (L2): no extra approval
  step, and no authenticator app needed.
- **One active org at a time** (Slack/Discord style): "My reservations" shows only the
  active org's reservations.
- Auth + orgs ship first, so build L1, L2, L4 against the dev login and the seeded Clubs Union
  before the real login lands. **English only.**

## Your call

Table layout, asset number format (e.g. `TENT-001`), where uploaded files live (local
`backend/storage/` is fine for the demo), search implementation (`ILIKE` is enough), whether
you use a Postgres advisory lock or `SELECT ... FOR UPDATE` against double booking, every screen.

## Contracts other people code against

- `check_availability(...)` (exists, stub).
- The `Reservation` + `ReservationAsset` models: **agree the columns with Minh by Nov 23**
  (30-min call), then merge the migration first, before any endpoints.
- `storage.save_upload(file) -> FileRef` / `storage.open(ref)` with the BR-FILE-01 checks
  (L3). Minh uses it for return photos.
- `set_asset_status(db, asset, status, reason, actor)` (L2). Minh calls it on damage/loss.

Suggested reservation columns (adjust with Minh): `id`, `number` (human-readable, e.g.
`R-2026-0042`), `provider_id`, `borrower_org_id`, `applicant_id`, `person_in_charge_id`,
`item_type_id`, `quantity`, `start_at`, `end_at`, `purpose`, `status`, `approval_deadline`,
`policy_version` + `policy_snapshot` (JSON), `item_name_snapshot`, `counter_snapshot`,
`idempotency_key`, `created_at`. `ReservationAsset`: `reservation_id`, `asset_id`,
`blocked_from`, `blocked_until`, `released_at`.

---

### [Must] L1 · Item types (catalog)

**Due:** Nov 25 · **SRS:** ITEM-CATALOG-01/04/05/06/07, BR-ITEM-01

Done when:
- [ ] Operators of the provider create/edit types: name 1-100, description 1-5000,
      precautions <= 3000, lending target (individuals + orgs / individuals only / orgs only),
      public flag
- [ ] A type with no assets has available quantity 0
- [ ] Making a type non-public keeps existing reservations working
- [ ] Routes under `/providers/{provider_id}/...` guarded by `require_provider_role()`
- [ ] Frontend: operator item list + create/edit form

### [Must] L2 · Assets and operating status

**Due:** Nov 26 · **SRS:** ITEM-ASSET-01..07, BR-ITEM-01

Done when:
- [ ] Add 1-100 assets at once; numbers unique per provider, **never reused** (even after
      retirement); optional serial (<= 100) and remarks (<= 1000)
- [ ] Status: normal / under repair / lost / retired; each change stores before, after, actor,
      time, reason (1-1000)
- [ ] No hard delete of an asset that was ever in a reservation (retire instead)
- [ ] Optimistic concurrency: a `version` column; stale edit -> 409 with current values
- [ ] `set_asset_status()` exported for Minh
- [ ] Operator dashboard (client QA #1): per item type, the counts of normal / on loan /
      under repair / lost / retired, with inline actions to add N units, retire a unit or change
      its status. The operator "edits the number" this way; every change still goes through the
      asset rows so availability and history stay correct (no free-typed total)

### [Must] L3 · Photos and file storage (shared)

**Due:** Nov 27 · **SRS:** ITEM-CATALOG-03, BR-FILE-01, INT-SOFTWARE-03, CO-07

Done when:
- [ ] Only real JPEG/PNG/WebP (check magic bytes, not the extension), <= 16 MiB each
- [ ] Item types: up to 5 photos, one representative; default image when none
- [ ] Files are served **through the backend** with a permission check on every request
      (no public static folder); correct `image/*` MIME type
- [ ] Upload response in < 5 s for a 16 MiB file (NFR-PERF-03)
- [ ] `storage` module documented in its docstring so Minh can reuse it

### [Must] L4 · Availability calculation (the core rule)

**Due:** Nov 25 · **SRS:** ITEM-AVAIL-01..06, BR-RES-06, BR-RETURN-04

Done when:
- [ ] Counts Normal assets that can be assigned for the **whole** interval: no unreleased
      assignment overlapping `[start, end + 60 min)`
- [ ] Excludes assets that are overdue, under repair/lost/retired, or awaiting inspection
      (ask Minh for a `blocked_asset_ids(db, at=...)` helper, or query his tables directly)
- [ ] Touching intervals are fine: a booking ending 12:00 (blocked to 13:00) and one starting
      13:00 don't conflict
- [ ] `exclude_reservation_id` ignores that reservation's own assignments (extensions)
- [ ] Tests: boundaries, buffer, partially overlapping bookings, the "2 left but not over the
      whole period" case

### [Must] L5 · Provider directory, item search and detail

**Due:** Nov 27 · **SRS:** PROVIDER-DIR-01..03, ITEM-SEARCH-01..07, BR-LIST-01

API sketch: `GET /providers?q=&page=`, `GET /providers/{id}`,
`GET /providers/{id}/items?q=&category=&target=&start=&end=&page=`, `GET /items/{id}`

Done when:
- [ ] Only active + public providers and public types are listed
- [ ] Search: partial match, case-insensitive, trimmed, max 100 chars; empty = everything
- [ ] 20 per page; sort by name, ties by id
- [ ] Quantity shown = current Normal count without a period, or the whole-period available
      count with one
- [ ] Other orgs' names, purposes and people are never shown in availability info
- [ ] Non-public or nonexistent item -> 404
- [ ] Frontend: Providers -> provider page (counter, items) -> item detail with a period
      picker in 30-min steps (KST)

### [Must] L6 · Create a reservation

**Due:** Nov 28 · **SRS:** RES-REQUEST-01..05, RES-POLICY-01..07, BR-RES-01..05, UI-BROWSE-03

API sketch: `POST /orgs/{org_id}/reservations {item_type_id, quantity, start_at, end_at,
purpose}` with an `Idempotency-Key` header

Done when, all checked **at save time** against Son's `get_lending_policy()`:
- [ ] Caller can borrow for `org_id` (`require_org_role(*CAN_BORROW)`)
- [ ] Times on :00/:30 KST, length >= 30 min and <= max period, start between
      `now + min lead` and `now + advance limit`
- [ ] Start and end fall on operating days (closure days count as closed); start in
      `[open, close)`, end in `[open, close]`; weekends **inside** the period are fine
- [ ] 1 <= quantity <= per-reservation limit; one item type per reservation
- [ ] Borrower org x provider active count (pending + confirmed + unresolved loans) < limit
- [ ] Lending target matches (personal org vs group org)
- [ ] Full quantity assigned atomically or nothing: no partial reservations
- [ ] Two concurrent requests for the last unit -> exactly one succeeds (test it with threads)
- [ ] Same `Idempotency-Key` again -> same reservation back, no duplicate
- [ ] `approval_deadline = min(created + 24 h, start)`; status `pending_approval`
- [ ] Policy snapshot + version, item name, counter stored on the reservation
- [ ] Frontend: confirmation screen shows provider, borrowing identity (personal / org name),
      item, quantity, period, purpose and a policy summary before submitting

### [Must] L7 · My reservations + cancel before pickup

**Due:** Dec 1 · **SRS:** RES-REQUEST-09, UI-LOAN-01/02, BR-ACCESS-01

Done when:
- [ ] List for the **active org only** (Slack-style switching), newest first, 20 per page;
      Viewers see only number, provider, item, period, quantity, status
- [ ] Cancel (Owner/Admin/Editor) only before pickup; releases assignments in the same transaction
- [ ] Detail page that Minh extends with pickup/return info

### [Stretch] L8 · Categories and tags

**SRS:** ITEM-CATALOG-02, BR-ITEM-01. One category per type, up to 10 tags, 1-30 chars,
case-insensitive unique per provider; tag filter is AND.

### [Stretch] L9 · Impact warnings when conditions change

**SRS:** RES-REQUEST-10, BR-RES-07, RES-POLICY-04. When a closure day or asset status change
breaks a later reservation: warn, offer reassignment (same type/qty/period) or cancel with reason.

### [Stretch] L10 · Change the person in charge

**SRS:** RES-REQUEST-08, BR-RES-03. Must be an active editing member; history kept; notify them.