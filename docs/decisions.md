<!-- Created from client QA (Nov 20), answers #1-#7: records every SRS deviation and open question. -->

# Client decisions (QA session, Nov 20 2026)

Where the client's answers change or override the SRS. When code deviates from an SRS rule
because of this file, the code comment says so. Open questions are listed at the end.

| # | Topic | Client answer | What we do | SRS rules affected | Owner |
| --- | --- | --- | --- | --- | --- |
| 1 | Operators and TOTP | Operators manage their club inventory without an authenticator app and edit the numbers from their dashboard | TOTP is optional for everyone, operators included. Operators get an inventory dashboard with per-type counts and quick add/retire/status actions | BR-ORG-02, SEC-POLICY-08 (TOTP mandatory for operators) relaxed; BR-03 eligibility no longer needs TOTP | Dat (D3 now Stretch), Son (S6 now Stretch), Lull (L2) |
| 2 | Session length | 3 hours instead of 30 min, extended as you keep using the site | Idle timeout 180 min, sliding with every real request; background polling still doesn't extend it. 12 h absolute cap kept | SEC-POLICY-13 (30 min idle) changed | Done in `backend/app/core/config.py` |
| 3 | Notifications | Email, if iOS web push is too hard | Email + in-app notification tab are the channels we rely on. Web push only if it works on iOS cheaply. No KakaoTalk | WEB-PUSH-01..03 become optional | Dat (D10) |
| 4 | Broken unit at pickup | Add comments; the system shouldn't block the human-to-human handover | Operator can hand over fewer units or swap a unit, with a required comment; unit problems are warnings, not errors. Operator actions (handover, collection, inspection) take free-text comments | BR-LOAN-01 and LOAN-PICKUP-05 (full quantity only) relaxed | Minh (M3, M5) |
| 5 | After the course, privacy | Not maintained after the course. Terms of service: users agree to photo collection and to data being visible to other students | No production hosting, backups or retention jobs beyond the demo. Signup requires accepting the Terms + Privacy Policy, which state photo collection and visibility to other students; acceptance is stored | 4.17 retention stays cut; DOC-04 terms/privacy pages required | Dat (D1 consent + pages), Kamran (text) |
| 6 | Org switching | Like Slack / Discord | One active org at a time; every borrower screen shows only that org; no combined cross-org views | LOAN-HISTORY-01 "consolidated borrower-organization history" narrowed to the active org | Son (S1), Lull (L7), Minh (M8), `AppLayout.tsx` |
| 7 | v1.0 priorities | English first. Authentication and organizations first | English-only UI. Dat's and Son's Sprint 1 items are reviewed and merged first | I18N-01..03 (Korean + English) deferred | Everyone |

## Still open: ask the client or TA

- **Self-transaction rule (BR-03):** answer #1 didn't say whether an operator may approve or
  hand over a loan for their own club. Until told otherwise we **keep the block**: the seed data
  has two operators so the demo always works.
- **12 h absolute session cap:** kept as a safety net. If a counter shift runs longer, staff
  log in again.
- **Two-factor for staff (S6):** TOTP stays optional for everyone, but a Provider Admin can switch on
  "require two-factor" for their own provider (Lending policy page, off by default). Then every
  staff member of that provider without two-factor gets 403 from the provider's routes until they
  set it up, and can't turn it off while it is required. This keeps BR-ORG-02 / SEC-POLICY-08
  available for providers that want it without forcing it on operators who don't.
- **"Edit the number on their dashboard":** we read it as adjusting unit counts through
  add/retire/status actions (so availability and history stay correct), not free-typing a
  total. Confirm with the client during the next demo.
- **Grading:** confirm with the TA how the cut SRS items (4.15-4.17, Korean UI, mandatory TOTP)
  are graded given these client decisions.