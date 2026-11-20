<!-- Changed by client QA (Nov 20): #1 TOTP optional (team table), #4 non-blocking pickup (Minh's row), #5 terms/privacy text (Kamran's row), #6 Slack-style org scoping, #7 auth + orgs first and English only. -->

# Rentory: Dev Guide

How we build Rentory together: the plan, who owns what, and how we use Git so nobody steps on anyone's toes.
The full requirements live in the SRS; section numbers like `4.10` or `BR-RES-06` below point there.

## Timeline

We've got 18 days until the Dec 7 presentation. The plan is two one-week sprints, then two days of freeze. The goal is one complete borrow-to-return flow that actually works live, not 30 half-done features.

| Phase | Dates | What happens |
| --- | --- | --- |
| Sprint 0: Setup | Nov 19 – 22 | Repo, CI, Docker · agree DB schema · auth and role stubs |
| Sprint 1: Core | Nov 23 – 29 | Auth, orgs, catalog · search + availability · create reservation |
| Sprint 2: Loans | Nov 30 – Dec 4 | Approve and pickup · return + inspection · notifications, jobs |
| Freeze and demo | Dec 5 – 6 | Bug fixes only · seed demo data · slides + rehearsal |

| Gate | Date | Meaning |
| --- | --- | --- |
| Schema + stubs | Nov 22 | Shared DB schema and stub dependencies merged |
| `v0.1` | Nov 29 | A reservation works end to end |
| `v0.2` | Dec 4 | Feature freeze |
| `v1.0-demo` | Dec 6 | What we present |
| Presentation | Dec 7 | Showtime |

At each gate, Kamran merges `develop` into `main` and tags it. From Dec 5 on, only bug-fix PRs get merged. No new features, no matter how tempting.

## Who does what

Each of you owns one slice of the app end to end: its FastAPI routes, its DB models and its React pages. Owning a whole slice means you rarely touch anyone else's files, so we get way fewer merge conflicts. Kamran (Misc) floats across all slices and keeps the whole thing moving.

"Must" is what the Dec 7 demo needs. "Stretch" is only for after your must-haves are merged.

| Who | Area (SRS) | Must have by Dec 4 | Stretch |
| --- | --- | --- | --- |
| Dat | Auth, accounts, email and notifications (4.1–4.5, 4.14, 5.3) | KAIST-email signup with email code, login/logout with lockouts and the 5-session cap, terms + privacy consent at signup, the shared re-auth helper, notification tab, profile + password change | Optional TOTP, new-device email check, password reset, withdrawal grace period, email prefs + web push |
| Son | Organizations and permissions (4.6, 4.9) | Org switcher + provider selector, group/provider applications + Platform Admin review, invitations and member roles, provider settings (counter, calendar, lending policy: BR-RES-02, BR-RES-08), provider staff | Ownership transfer, termination, bookmarks, optional TOTP switch |
| Lull | Catalog, search and reservations (4.7, 4.8, 4.10) | Item types, assets + status history, operator inventory dashboard, shared photo storage, availability (BR-RES-06), provider directory + search, reservation create with every policy check, my reservations + cancel | Categories/tags, impact warnings, change person in charge |
| Minh | Loan lifecycle and jobs (4.10 review, 4.11–4.13) | State machine (BR-RETURN-03), approve/reject, pickup handover (never blocked: partial/swap with a comment), return request with photos, collection + inspection, operator task list, expiry + reminder jobs, history | Extensions, loss/repair lifecycle, factual corrections, CSV export |
| Kamran | Misc: lead, manages everything, helps everywhere | Repo, CI and branch rules; Docker scaffold and seed data; shared frontend layout and API client; reviews; merges `develop` → `main`; end-to-end testing across slices; pairing with whoever is behind; terms of service + privacy policy text; demo and presentation prep | Cut features (inquiries, announcements, Korean UI) |

**Priority (client QA, Nov 20):** authentication and organizations come first, so Dat's and Son's Sprint 1 items get reviewed and merged before anything else. The UI is **English only** for v1.0.

**Cut from the demo for now:** inquiries (4.15), announcements (4.16), data retention/erasure jobs (4.17) and the Korean UI. The SRS says these are mandatory, so we'll ask the TA how they're graded. If there's time, Kamran picks them up first.

**Client decisions that change the SRS** are listed in [docs/decisions.md](docs/decisions.md). Read it once; it's short.

**Stuff other people are waiting on.** The shared pieces already exist as working code or stubs with their final signatures, so nobody is blocked on day one. Owners make them real by these dates:

- **Nov 23:** Lull + Minh agree the `Reservation` / `ReservationAsset` columns (30-min call). Son decides whether providers keep sharing the `organizations` table.
- **Nov 24:** Son merges `get_lending_policy()` (returning the defaults is fine). Minh merges the state machine (pure functions + tests).
- **Nov 25:** Lull replaces the `check_availability()` stub with the real rule.
- **Nov 27:** Lull's shared `storage` module (photo upload/serve) lands, so Minh can do return photos.
- **Nov 28:** Dat's `consume_reauth()` lands for Son and Minh.

Each person's full list, with "done when" checklists, is in `docs/tasks/<name>.md` and on the GitHub board.

## Where the code lives

Everything's in one repo, `rentory`, with backend and frontend side by side. Every folder has an owner. GitHub automatically asks that person to review any PR that touches it (that's what the `CODEOWNERS` file does).

```
rentory/
├── backend/
│   ├── app/
│   │   ├── core/            # config, DB session, security utils   (Kamran)
│   │   ├── auth/            # Dat
│   │   ├── notifications/   # Dat
│   │   ├── orgs/            # Son
│   │   ├── catalog/         # Lull
│   │   ├── reservations/    # Lull
│   │   ├── loans/           # Minh
│   │   ├── jobs/            # Minh  (expiry, reminders)
│   │   └── main.py
│   ├── alembic/             # DB migrations
│   └── tests/<area>/
├── frontend/src/
│   ├── api/ components/ layout/          # shared (Kamran)
│   └── features/<area>/                   # same owners as backend
├── docker-compose.yml       # postgres, mailpit, backend, frontend
└── .github/                 # CI, PR template, CODEOWNERS
```

- Every backend area has the same 4 files: `router.py` (endpoints), `models.py` (DB tables), `schemas.py` (Pydantic request/response shapes) and `service.py` (the actual logic).
- To use another area's logic, call its `service.py`, never its router. Importing its models for foreign keys and relationships is fine.
- Need to touch a file outside your folder? Totally fine. Just keep the change small and tag the owner in your PR.

## Your daily Git routine

The short version: never work on `develop` or `main` directly. Make a branch, do your thing, open a PR. GitHub blocks direct pushes to both anyway.

- `main` is always demo-ready. Only Kamran merges into it, at the end of each sprint.
- `develop` is where everyone's work comes together. Every PR goes here.
- Your branch is `feat/<issue#>-<short-name>` or `fix/<issue#>-<short-name>`, e.g. `feat/23-reservation-create`.

1. Grab an issue on the GitHub Project board. Assign yourself and drag it to **In progress**.
2. Branch off the latest `develop`:
   ```bash
   git switch develop && git pull
   git switch -c feat/23-reservation-create
   ```
3. Commit small and often, and push at least once a day so your work isn't only on your laptop:
   ```bash
   git push -u origin feat/23-reservation-create
   ```
4. Stay in sync with `develop` at least daily, and always right before opening a PR:
   ```bash
   git fetch origin
   git rebase origin/develop
   git push --force-with-lease
   ```
   Rebasing rewrites your branch's history, so the plain push gets rejected. `--force-with-lease` overwrites only if nobody else pushed to your branch in the meantime.
5. Open a PR into `develop`. Opening it early as a draft is totally fine. Fill in the template and request a review.
6. Once it's squash-merged, GitHub deletes the branch for you. Run `git switch develop && git pull` and pick your next issue.

Stuck for 2+ hours, or a merge conflict looks scary? Just ping the chat; that's what it's for. Never use plain `git push --force` on a shared branch. `--force-with-lease` on your own branch is fine.

## Pull requests

A PR gets merged into `develop` once CI is green and one other dev has approved it. Then you, the author, hit **Squash and merge**.

- **Keep it small:** under ~400 changed lines. Big feature? Split it into a few PRs; your reviewer will thank you.
- **Title:** use the commit format below, because the title becomes the commit message on `develop`.
- **Reviewing:** try to respond within 24 hours. Phrase comments as suggestions, and approve if what's left is just nitpicks.
- **CI:** it runs backend lint + tests and frontend lint + build. Red CI means it can't merge.

Before you click "Ready for review", check these (they're in the PR template too):

- [ ] Says `Closes #<issue>`
- [ ] Rebased on the latest `develop`, no conflicts
- [ ] If you changed models: exactly one Alembic migration, and it runs on a fresh DB
- [ ] Tests for any business rule you touched: availability, state transitions, limits, permissions
- [ ] Every new endpoint checks the current user and role on the server. Hiding a button in the UI doesn't count (AUTH-PERM-08)
- [ ] No secrets, `.env` files or leftover debug prints
- [ ] A screenshot or short GIF if you changed the UI

## House rules

These are small habits that save us from the classic "5 people, 1 repo" headaches. The migrations one matters most.

- **Commit messages:** `type(area): what you did`, where type is one of `feat`, `fix`, `refactor`, `test`, `docs`, `chore`. Example: `feat(reservations): reject requests over the org limit`.
- **DB migrations (Alembic):** one autogenerated migration per PR (`docker compose exec backend alembic revision --autogenerate -m "add item types"`), and read it before committing because autogenerate misses things. CI runs `alembic check`, so a model change without a migration fails the build. If two people add migrations in parallel, Alembic ends up with two "heads" and refuses to upgrade. So after rebasing, run `alembic heads`. If it shows two, delete your migration file and run `alembic revision --autogenerate` again on top. Never edit a migration that's already on `develop`.
- **API contract:** agree on the endpoint and its request/response shape in the issue before anyone codes it. Routes live under `/api/v1/<area>`. FastAPI's `/docs` page is the source of truth, and the frontend regenerates its TypeScript types with `npm run gen:api`. Errors are 4xx/5xx with a `{"detail": ...}` body (INT-COMM-03).
- **Time:** store everything as `timestamptz` in UTC and only convert to KST for display. Reservation times snap to 30-minute steps (OE-06).
- **Secrets:** never commit `.env`; copy `.env.example` instead. In dev, all emails land in Mailpit at `localhost:8025`, so no real inbox gets spammed.
- **Code style:** run `pip install pre-commit && pre-commit install` once. After that, `ruff` (backend) and Prettier (frontend) run automatically on every commit. CI also runs `oxlint` on the frontend.
- **Running locally:** `docker compose up` starts the DB, Mailpit, backend, worker and frontend. `docker compose exec backend python -m app.seed` loads demo users and orgs. See README.md.
- **Daily check-in:** every day by 10:00, drop one line in the chat: done / next / blocked.