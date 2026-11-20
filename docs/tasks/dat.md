<!-- Changed by client QA (Nov 20): #1 TOTP optional, D3 moved to Stretch; #2 3 h sliding sessions; #3 email is the main channel, web push only if iOS works (D10); #5 terms/privacy consent at signup (D1); #7 auth first, English only. -->

# Dat: Auth, accounts, email + notifications

**You own:** `backend/app/auth/`, `backend/app/notifications/`, `frontend/src/features/auth/`,
`frontend/src/features/notifications/`
**SRS to read first:** 4.1-4.5, 4.14, 5.3 (SEC-POLICY-01..19), BR-ACCOUNT-01/02, BR-MAIL-01/02

## Already in the repo (build on it, don't rebuild)

- `User`, `UserSession` models; argon2 `hash_password` / `verify_password`
- Cookie sessions with a **3 h sliding idle timeout** (client decision) and a 12 h absolute cap
  (`resolve_session`); polling requests with `X-Rentory-Background: 1` don't extend the session
- `CurrentUser` dependency, `/auth/me`, `/auth/logout`, the dev-only `/dev/login-as/{id}`
- `notify()` + an email outbox that the worker sends with 1 min / 5 min retries
- CSRF header check for every POST/PUT/PATCH/DELETE (`app/core/csrf.py`)

## Client decisions that affect you (QA, Nov 20; details in docs/decisions.md)

- **Auth is top priority** together with Son's org features. Ship D1, D2, D4 first.
- **TOTP is optional for everyone, operators included.** It moved to Stretch (D3).
- **Email is the notification channel we rely on.** Web push only if iOS works without pain.
  No KakaoTalk.
- **Signup must collect consent:** terms of service covering return-photo collection and
  that other students can see some of your data (D1).
- **English only** for v1.0.

## Your call

Library for TOTP (`pyotp` is the obvious pick) and QR codes (backend PNG or a frontend lib),
how you store email codes, endpoint names inside `/api/v1/auth/...`, every screen's design,
how many steps signup takes in the UI.

## Contracts other people code against

- `CurrentUser`, `CurrentSession` (exists): keep the import path `app.auth.deps`.
- `notify(db, user_id=..., event_type=..., title=..., link=..., event_key=...)` (exists).
- `consume_reauth(db, session, action: str, target: str)` in `app/auth/service.py`: raises
  `HTTPException(403, "reauth_required")` unless the session re-authenticated for exactly this
  action + target in the last 5 minutes; marks the grant used. Needed by Son and Minh (D4).

---

### [Must] D1 · Signup with KAIST email code

**Due:** Nov 24 · **SRS:** AUTH-USER-07..10, SEC-POLICY-01/02/03/05/06/07, BR-ACCOUNT-01

API sketch:
- `POST /auth/signup/code {email}` -> 202 always (don't reveal whether the account exists)
- `POST /auth/signup/verify {email, code}` -> `{signup_ticket}` (single use, valid 10 min)
- `POST /auth/signup/complete {signup_ticket, name, student_id, password}` -> 201 + session cookie

Done when:
- [ ] Only `kaist.ac.kr` / `*.kaist.ac.kr` emails accepted (`is_allowed_email` already exists)
- [ ] 6-digit code, stored hashed, expires after 10 min; resend keeps the original deadline
- [ ] Issue limit: 1 per 60 s and 3 per 60 min per email; reissue invalidates the old code
- [ ] 5 wrong codes ends the attempt; 10 failures in 10 min -> 10 min lock (SEC-POLICY-07)
- [ ] Password 12-128 Unicode code points, no composition rules, rejects digits-only and
      passwords containing the email local part / name (pick a common-password list lib, e.g.
      `zxcvbn` or a top-10k list)
- [ ] Name 1-30 chars, student ID 1-20 chars, both trimmed, whitespace-only rejected
- [ ] User + personal org (`create_personal_org`) created in **one** transaction
- [ ] Code email goes through `queue_email` and shows up in Mailpit
- [ ] Required, unticked-by-default checkbox: "I agree to the Terms of Service and Privacy
      Policy". The terms must say that return photos are collected and that your name, org and
      reservation status are visible to other students who share an org or provider with you
      (client QA #5). Store `terms_version` + `terms_accepted_at` on the user. No checkbox -> 400
- [ ] `/terms` and `/privacy` pages readable without login and linked from signup (DOC-04).
      Kamran writes the text; you build the pages
- [ ] Frontend: signup screen(s) reachable from `/login`; field errors shown next to the field
- [ ] Tests: code expiry, rate limit, wrong-code lockout, duplicate email, missing consent

### [Must] D2 · Login and logout

**Due:** Nov 25 · **SRS:** AUTH-SESSION-01..07, SEC-POLICY-11/13

API sketch: `POST /auth/login {email, password}` -> 200 + cookie, or `{next: "totp", pending_id}`
when the account has TOTP, then `POST /auth/login/totp {pending_id, code}`.

Done when:
- [ ] One generic error for wrong email or wrong password
- [ ] Password failures counted per email over 15 min; from the 5th failure a 60 s lock that
      doesn't block existing sessions (SEC-POLICY-11)
- [ ] Max 5 sessions per account: a 6th login ends the one with the oldest last activity
- [ ] Idle timeout is 3 h and slides with real use (already in `resolve_session`; don't
      shorten it)
- [ ] Pending TOTP step expires after 10 min
- [ ] Frontend: real form on `LoginPage` above the dev picker (keep the picker, it's dev-only)
- [ ] Tests: lockout timing, 6th-session eviction, TOTP-required path

### [Stretch] D3 · TOTP and recovery codes (optional for everyone)

**SRS:** AUTH-TOTP-01..12, SEC-POLICY-08/09/10/16. Client QA #1: operators work without an
authenticator app, so TOTP is opt-in for all users and nothing may require it. Do this after
D1, D2, D4, D5, D6.

Done when:
- [ ] Setup shows a QR + manual key; activates only after a fresh valid code
- [ ] 6 digits, 30 s step, current step only, a successful code can't be reused
- [ ] TOTP secret stored **encrypted** (e.g. `cryptography.Fernet`, key from env
      `TOTP_ENC_KEY`), never returned again after setup
- [ ] On first activation: 10 recovery codes x 8 digits, single use, shown with copy/download
- [ ] TOTP + recovery failures share one counter: 5 ends the attempt, 10 in 10 min -> 10 min lock
- [ ] Your call: let users view recovery codes again later (needs them stored encrypted,
      SEC-POLICY-16), or show once + "reissue" only. Both are compliant.

### [Must] D4 · Re-authentication for sensitive actions

**Due:** Nov 28 · **SRS:** SEC-POLICY-14, AUTH-SESSION-10/12

API sketch: `POST /auth/reauth {password, totp_code?, action, target}` -> 204.
Other areas call `consume_reauth(db, session, action, target)` before the sensitive write.

Done when:
- [ ] Password + TOTP (if the user has one) verified; grant valid 5 min, bound to
      session + action + target, single use
- [ ] Re-auth does not extend the session's idle or absolute expiry
- [ ] Frontend helper (e.g. `withReauth(fn)`): on `403 reauth_required` it opens a
      password/TOTP modal, calls `/auth/reauth`, then retries the original request once
- [ ] Short note in the PR description showing Son and Minh how to use it

### [Must] D5 · Notification tab

**Due:** Dec 2 · **SRS:** WEB-ALERT-01..04, MAIL-EVENT-02, BR-LIST-01

API sketch: `GET /notifications?page=1`, `GET /notifications/unread-count`,
`POST /notifications/{id}/read`, `POST /notifications/read-all`

Done when:
- [ ] 20 per page, newest first; only the caller's own notifications (others -> 404)
- [ ] Unread badge in the header, refreshed with `usePolling` (30 s, background header)
- [ ] Clicking an entry marks it read and navigates to its `link`
- [ ] Tests: pagination, can't read someone else's notification

### [Must] D6 · Profile and password change

**Due:** Dec 2 · **SRS:** AUTH-USER-01/04/12, AUTH-SESSION-06/11, AUTH-NOTICE-03

Done when:
- [ ] View/edit name and student ID (same validation as signup); email shown read-only
- [ ] Password change needs re-auth, new != current, revokes all **other** sessions
- [ ] "Your password was changed" email queued (no secrets in it)
- [ ] List own sessions (created / last active / expires, no IPs) with "revoke"

### [Stretch] D7 · New-device email check and trusted browsers

**SRS:** AUTH-SESSION-08, SEC-POLICY-15. Without a trusted-browser cookie, login also needs an
emailed code; "remember this browser" lasts 90 days, not extended by use.

### [Stretch] D8 · Password reset

**SRS:** AUTH-USER-13. One-time link, 10 min, revokes sessions and trusted devices, keeps TOTP,
doesn't log the user in automatically.

### [Stretch] D9 · Withdrawal with the 720-hour grace period

**SRS:** AUTH-USER-15..20, BR-ACCOUNT-02. Needs blockers from Son (ownership) and Minh
(unresolved loans), so coordinate before starting.

### [Stretch] D10 · Email preferences and web push

**SRS:** MAIL-PREF-01/02, WEB-PUSH-01..03. Email on/off per account; security emails can't be
turned off. Client QA #3: email is the channel we rely on. Add web push only if it works on iOS
(home-screen PWA) without a big detour; otherwise skip it and say so in the demo.