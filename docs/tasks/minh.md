<!-- Changed by client QA (Nov 20): #1 eligible operator needs no TOTP; #3 reminders by email; #4 pickup never blocked, partial/swap handover with comments (M3, M5); #6 history per active org (M8); #7 English only. -->

# Minh: Loan lifecycle (review, pickup, return, inspection), jobs, history

**You own:** `backend/app/loans/`, `backend/app/jobs/`, `frontend/src/features/loans/`, and the
pickup/return parts of the reservation detail page
**SRS to read first:** 4.10 (state table), 4.11, 4.12, 4.13, BR-03, BR-LOAN-01..03,
BR-RETURN-01..04, BR-RES-05, BR-MAIL-01, Appendix B.1

## Already in the repo (build on it, don't rebuild)

- The worker process (`python -m app.jobs.worker`, own container) with the email job
- `notify()` for every "tell the borrower" step; use `event_key` so retries don't duplicate
- `require_provider_role()` for operator routes; `usePolling()` on the frontend for task lists
- `check_availability(..., exclude_reservation_id=...)` (Lull's; stub until Nov 25)

## Client decisions that affect you (QA, Nov 20; details in docs/decisions.md)

- **Pickup must not block the people at the counter** (M3): if a unit is broken or missing,
  the operator records a comment and hands over what's there (or swaps in another unit)
  instead of being forced to cancel and rebook.
- **Comments on operator actions:** handover, collection and inspection each take an optional
  free-text note, shown in history.
- **One active org at a time** (Slack/Discord style): borrower history is per active org (M8).
- **TOTP is not required for operators**, so the "eligible operator" for BR-03 is any active
  operator of the provider who isn't a party to the loan.
- **Reminders go by email** (plus the notification tab). **English only.**

## Your call

How you model per-asset progress (one row per reservation-asset with a status column is the
simple route), the task-list layout, photo viewer, job intervals, whether history is an event
table or derived from timestamps.

## Contracts other people code against

- The `Reservation` / `ReservationAsset` columns: **agree with Lull by Nov 23**, before either
  of you writes endpoints.
- `compute_transaction_status(asset_states) -> TransactionStatus` (M1): pure function, Lull's
  list page shows its result.
- `blocked_asset_ids(db, at)` or equivalent: assets that are overdue or awaiting inspection,
  so Lull's availability excludes them (M5).

---

### [Must] M1 · State machine, as pure tested code

**Due:** Nov 24 · **SRS:** 4.10 state table, RES-STATE-01..06, BR-RETURN-03

Done when:
- [ ] Enums for transaction status (pending approval, confirmed, on loan, partially returned,
      awaiting inspection, returned, closed including loss, rejected, cancelled, expired) and
      per-asset progress (on loan, awaiting online confirmation, awaiting inspection,
      inspected normal, inspected damaged, loss closed)
- [ ] `compute_transaction_status(asset_states)` follows BR-RETURN-03 exactly: some uncollected
      + some collected/lost -> partially returned; none uncollected but some awaiting
      inspection -> awaiting inspection; all resolved -> returned, or closed including loss if any
      was loss-closed
- [ ] `can_transition(from, to)` rejects everything not in the 4.10 table
- [ ] Unit tests for every row of the table (no DB needed; you can start tonight)

### [Must] M2 · Operator review: approve / reject

**Due:** Nov 27 · **SRS:** RES-REQUEST-06/07/11, BR-03, BR-RES-05

API sketch: `GET /providers/{provider_id}/reservations?status=pending_approval`,
`POST /providers/{provider_id}/reservations/{id}/approve`,
`POST /providers/{provider_id}/reservations/{id}/reject {reason}`

Done when:
- [ ] Rejected once `now >= approval_deadline`, judged by the **current time**, even if the
      expiry job hasn't run yet (RES-STATE-04)
- [ ] Self-transaction rule: an operator who is the applicant, person in charge, or a current
      member of the borrower org can't approve/reject it (403 with a clear reason)
- [ ] Reject reason 1-500 chars; rejection releases assignments in the same transaction
- [ ] Person in charge notified (approved / rejected + reason)
- [ ] Tests: deadline edge (exactly at deadline = expired), self-transaction block

### [Must] M3 · Pickup (handover)

**Due:** Nov 29 · **SRS:** LOAN-PICKUP-01..08, BR-LOAN-01, BR-RES-05, BR-RETURN-04

Done when:
- [ ] Allowed only when confirmed and `start <= now < pickup_deadline`, where
      `pickup_deadline = min(start + 60 min, end, that day's closing time)`; operating day and
      not a closure day
- [ ] Recipient = a logged-in account: the individual, or a current Owner/Admin/Editor of the
      borrower org. Operator picks them from that list; no student ID / phone collected
- [ ] Unit-level problems never hard-block the handover (client QA #4, deviates from
      BR-LOAN-01 / LOAN-PICKUP-05). If an assigned asset isn't Normal, is still out, or is inside
      its re-lend buffer `max(collection + 60 min, inspection done)`, show which one and why as a
      **warning**. The operator can then:
    - swap in another free Normal unit of the same type, or
    - hand over fewer units than reserved,
  either way with a **required comment** (1-1000 chars). Units not handed over are released
  from the reservation in the same transaction, and the loan records reserved vs handed-over
  quantity
- [ ] Hard errors stay only for things that make the action meaningless: wrong provider,
      reservation not confirmed or already handed over, pickup window closed, recipient not
      allowed, zero units handed over
- [ ] Only the first confirmation counts (a retry returns the same result)
- [ ] Stores handover time, recipient, operator, asset numbers, comment; status -> on loan
- [ ] Recipient + person in charge notified with the return deadline
- [ ] Self-transaction rule applies (operator can't hand over to themselves / their own org)

### [Must] M4 · Return request with photos

**Due:** Dec 1 · **SRS:** RETURN-REQUEST-01..07, BR-RETURN-01/02, BR-LOAN-03

Done when:
- [ ] Borrower (individual or Owner/Admin/Editor) selects some or all uncollected assets
- [ ] 1-5 photos, each selected asset linked to >= 1 photo; one photo may cover several assets
- [ ] Camera capture **and** file picker (`<input type="file" accept="image/*" capture>` plus a
      plain picker fallback)
- [ ] One open request per asset; requester can cancel before collection
- [ ] Request is saved only after all photos are stored (Lull's `storage`); otherwise nothing
- [ ] Photos visible only to the provider's operators and current editors of the borrower org
- [ ] Submitting is **not** collection: assets show "awaiting online confirmation"

### [Must] M5 · Collection and inspection

**Due:** Dec 2 · **SRS:** RETURN-INSPECT-01..07, BR-RETURN-02/03/04, NFR-SAFETY-04

Done when:
- [ ] Collection and inspection are separate actions with separate times; collection time is in
      `[handover time, now]`, inspection time in `[collection time, now]`
- [ ] Per asset: Normal or Damaged (reason 1-1000); Damaged -> `set_asset_status(...,
      under_repair)` and blocked from new handovers, but the transaction can still close
- [ ] On-site return without an online request: photos optional for Normal, 1-5 required for
      Damaged
- [ ] Before collection an operator can reject an online request (reason 1-1000); assets stay
      on loan
- [ ] Optional operator comment (<= 1000 chars) on collection and on each inspection,
      shown in history
- [ ] Transaction status recomputed with M1 after every action; retries don't double-count
- [ ] Early return shortens the asset's assignment so the next reservation can start sooner
- [ ] `blocked_asset_ids()` (or equivalent) exported for Lull's availability

### [Must] M6 · Operator task list

**Due:** Dec 3 · **SRS:** MAIL-EVENT-03, UI-OPERATOR-01, INT-COMM-06

Done when:
- [ ] One screen per provider: pending reviews, today's pickups, awaiting online confirmation,
      awaiting inspection (flag > 24 h), overdue
- [ ] Refreshes with `usePolling` every 30 s; each row links to the action
- [ ] Works on a phone-sized screen (operators use it at the counter)

### [Must] M7 · Background jobs: expiry and reminders

**Due:** Dec 3 · **SRS:** RES-REQUEST-06, RES-STATE-03/04, MAIL-EVENT-04..06, BR-MAIL-01

Done when:
- [ ] Pending reservations expire at the approval deadline; confirmed ones at the pickup
      deadline; assignments released in the same transaction
- [ ] Reminders 24 h and 1 h before the return deadline; overdue reminders from 24 h after it,
      every 24 h; counts only uncollected assets
- [ ] No retroactive "advance" reminders; after a restart only the most recent missed overdue
      reminder per loan
- [ ] Each reminder uses an `event_key` like `loan:42:overdue:3` so a rerun never duplicates
- [ ] Jobs are safe if two workers run at once (`FOR UPDATE SKIP LOCKED`, or idempotent writes)

### [Must] M8 · History

**Due:** Dec 4 · **SRS:** LOAN-HISTORY-01..05, BR-LOAN-03

Done when:
- [ ] Borrower history for the **active org only** (client QA #6: Slack/Discord-style
      switching, so no consolidated cross-org view, unlike LOAN-HISTORY-01); operator history per
      provider; 20 per page, newest first
- [ ] Filters: status, reservation period, item
- [ ] Detail shows every event in order (requested, approved, picked up, return requested,
      collected, inspected...) with actor, time, reason and operator comments
- [ ] Overdue is judged by actual collection time; "awaiting inspection" is not overdue

### [Stretch] M9 · Loan extension

**SRS:** LOAN-EXTEND-01..07, BR-LOAN-02. One approval max, new deadline within +168 h and
start + 336 h by default, conflict check with `check_availability(..., exclude_reservation_id)`.

### [Stretch] M10 · Loss closure and repair lifecycle

**SRS:** ITEM-LIFECYCLE-01..07. Loss needs re-auth (`consume_reauth`) and a reason; recovery is
a new event, never reopens a closed transaction.

### [Stretch] M11 · Factual corrections

**SRS:** RETURN-INSPECT-08, BR-06. Re-auth + reason, original kept, can't revert an asset already
handed to the next borrower.

### [Stretch] M12 · CSV export

**SRS:** LOAN-HISTORY-06. Max 10,000 rows in the caller's scope, no photos/private comments,
`text/csv`, ask to narrow the range when exceeded.