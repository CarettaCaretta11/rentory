# Son: Organizations, roles, provider settings, platform admin

**You own:** `backend/app/orgs/`, `frontend/src/features/orgs/`, and the two selectors in the
header (`frontend/src/layout/AppLayout.tsx`, coordinate with Kamran)
**SRS to read first:** 4.6, 4.9, BR-01..03, BR-ACCESS-01/02, BR-ORG-01..03, BR-RES-02, BR-RES-08

## Already in the repo (build on it, don't rebuild)

- `Organization` (kind: personal / group / provider), `Membership`, the `Role` enum,
  `CAN_BORROW`, `BORROWER_ROLES`, `PROVIDER_ROLES`
- `require_org_role(*roles)`, `require_provider_role(*roles)`, `require_platform_admin`:
  non-member -> 404, wrong role -> 403, terminated org -> 404 (tested)
- `create_personal_org()` (Dat's signup calls it), seed data with the Clubs Union provider,
  two operators, and a climbing club with an Owner and a Viewer

## Your call

Whether providers stay in the shared `organizations` table or get their own (decide **before
Nov 23**, since Lull and Minh add foreign keys to it), how invitations are delivered (link in
email is enough), the admin screens' design, how the active org is stored on the client.

## Contracts other people code against

- `require_org_role`, `require_provider_role` (exist): keep names and behaviour.
- `get_lending_policy(db, provider_id) -> LendingPolicy` (S4): a frozen dataclass/Pydantic model
  with every BR-RES-08 field + `version` + operating days/hours + closure dates + counter. Lull
  snapshots it into each reservation. **Merge a version returning the defaults by Nov 24**,
  then make it real.
- `useActiveOrg()` and `useSelectedProvider()` React hooks (S1). Lull and Minh read them.

---

### [Must] S1 · My organizations + the two header selectors

**Due:** Nov 24 · **SRS:** AUTH-USER-03, UI-GENERAL-04, PROVIDER-DIR-03, UI-ORG-03

API sketch: `GET /orgs/mine` -> `[{org: {id, name, kind}, role}]`, personal org first.

Done when:
- [ ] Header shows two **separate** controls: selected provider and active borrower org
      ("Acting as")
- [ ] Hooks `useActiveOrg()` / `useSelectedProvider()` exported from `features/orgs/`
- [ ] Switching org never auto-submits a half-filled form in the new scope
- [ ] Terminated orgs don't appear in the selector
- [ ] Viewer roles are visible as such (so the UI can hide edit buttons, while the server still
      enforces it)

### [Must] S2 · Group / provider applications + Platform Admin review

**Due:** Nov 26 · **SRS:** ORG-PROVIDER-01..03, ORG-MANAGE-02..04, BR-ORG-01, BR-02

API sketch: `POST /orgs/applications {kind, name, description}`, `GET /orgs/applications/mine`,
`POST /orgs/applications/{id}/cancel`, `GET /admin/applications?status=pending`,
`POST /admin/applications/{id}/approve`, `POST /admin/applications/{id}/reject {reason}`

Done when:
- [ ] Name 1-50 (trimmed), description 1-1000, rejection reason 1-500
- [ ] Applicant sees own applications; nobody else except Platform Admins
- [ ] Approve: group -> applicant becomes **Owner**; provider -> applicant becomes **Provider Admin**
- [ ] Approving twice is idempotent: same result, no second Owner (ORG-MANAGE-04)
- [ ] Applicant notified of the result via `notify()`
- [ ] Admin approve/reject requires re-auth once Dat's `consume_reauth` lands (D4)
- [ ] Frontend: application form + "My applications"; admin review queue at `/admin`

### [Must] S3 · Invitations and member management

**Due:** Nov 28 · **SRS:** ORG-MEMBER-01..09, BR-ORG-03, BR-ACCESS-01

Done when:
- [ ] Invite by email + role; Admins can invite Editors/Viewers only, the Owner can also
      designate Admins
- [ ] Link valid 7 days, accepted once, only by a logged-in user whose email matches
- [ ] Reissue to the same email invalidates the old one; max 3 per 60 min, 60 s apart
- [ ] On accept: re-check inviter still has permission and org still active
- [ ] Personal orgs can't invite (`kind == personal` -> 400/404)
- [ ] Member list, role change, removal; role changes need re-auth (SEC-POLICY-14)
- [ ] Tests: wrong-email accept, expired link, Admin trying to create an Admin

### [Must] S4 · Provider settings: counter, calendar, lending policy

**Due:** Nov 29 (defaults-only `get_lending_policy` by Nov 24) · **SRS:** RES-POLICY-01..08,
BR-RES-01/02/08, ORG-PROVIDER-04

Done when:
- [ ] Counter: place name 1-100 + location guidance 1-200; a provider can't be public without it
- [ ] Operating days (weekday set) + hours, opening < closing, on 30-min boundaries, KST
- [ ] Closure days: add/remove (Provider Admin only)
- [ ] Policy fields with these defaults: max initial period 168 h, min lead time 1 h, advance
      limit 720 h, per-reservation qty 5, active reservations per borrower org 5, extension
      +168 h, extension total 336 h
- [ ] Validation exactly as BR-RES-08 (positive, 30-min units, lead >= 1 h, advance >= lead,
      extension total > initial max); invalid values not saved, error explains why
- [ ] Every save creates a new policy **version**; old versions kept (existing reservations
      keep theirs)
- [ ] Publish/unpublish toggle (unpublish only blocks new browsing/reservations)
- [ ] Frontend: provider settings page for Provider Admins

### [Must] S5 · Provider staff management

**Due:** Dec 2 · **SRS:** ORG-ADMIN-03..06, BR-ORG-02, AUTH-SESSION-11

Done when:
- [ ] Provider Admin adds an existing account as Operator/Admin by email, changes role, removes
- [ ] The last Provider Admin can't be removed or demoted
- [ ] A role change revokes that user's sessions
- [ ] Re-auth required for role changes

### [Must] S6 · TOTP required for operators

**Due:** Dec 3 · **SRS:** BR-ORG-02, SEC-POLICY-08

Done when:
- [ ] `require_provider_role` rejects operators without active TOTP (`user_has_active_totp`
      from Dat), with a clear "set up TOTP first" error the frontend can act on
- [ ] Seed operators get TOTP (or a dev-only bypass flag, clearly marked)

### [Stretch] S7 · Ownership transfer

**SRS:** BR-ORG-03, ORG-MEMBER-05. Owner requests, member accepts within 7 days, both
re-authenticate, old Owner becomes Admin.

### [Stretch] S8 · Organization termination

**SRS:** BR-ORG-01/02, ORG-PROVIDER-07/08, ORG-MANAGE-07/08. Blocked while any loan is
unresolved after pickup (ask Minh for a helper); cancels pre-pickup reservations.

### [Stretch] S9 · Bookmarks

**SRS:** 4.9, BR-BOOKMARK-01. One per borrower org x provider x item, max 200; Viewers read only.
