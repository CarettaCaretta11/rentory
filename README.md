<!-- Changed by client QA (Nov 20): #2 sessions are now 3 h sliding idle; link to docs/decisions.md for #1-#7. -->

# Rentory

A shared lending platform for KAIST organizations: providers (e.g. the Clubs Union) publish
their items, and students and clubs reserve, pick up and return them. KAIST CS350 Team 5.

- **How we work:** [DEV.md](DEV.md): timeline, who owns what, Git routine, PR rules
- **Your tasks:** [docs/tasks/](docs/tasks/): one brief per person, also on the GitHub board
- **Client decisions:** [docs/decisions.md](docs/decisions.md): where we deliberately differ from the SRS
- **Requirements:** the SRS (section IDs like `BR-RES-06` in code and issues point there)

## Stack

FastAPI · SQLAlchemy 2 · Alembic · PostgreSQL 16 · APScheduler worker · React 19 + Vite +
TypeScript · TanStack Query · React Router · Docker Compose · Mailpit for dev email

## Run it (5 minutes)

You need Docker Desktop and Git.

```bash
git clone <repo-url> && cd rentory
cp .env.example .env
docker compose up --build            # first run takes a few minutes
docker compose exec backend python -m app.seed
```

| What | Where |
| --- | --- |
| App | http://localhost:5173 |
| API docs (Swagger) | http://localhost:8000/docs |
| Dev mailbox | http://localhost:8025 |

Open the app and pick a seeded user under **Dev login**: Alice (club Owner), Bob (club
Viewer), Jiwoo (Clubs Union Provider Admin), Minseo (Clubs Union Operator) or Platform Admin.
The real login form is Dat's first task.

## Everyday commands

```bash
# backend (runs inside the container, so nobody needs a local Python setup)
docker compose exec backend pytest -q
docker compose exec backend ruff check . && docker compose exec backend ruff format .
docker compose exec backend alembic revision --autogenerate -m "add item types"
docker compose exec backend alembic upgrade head

# frontend (needs Node 22 locally, or prefix with: docker compose exec frontend)
cd frontend && npm ci
npm run gen:api        # regenerate src/api/schema.d.ts from the running backend
npm run lint && npm run format && npm run build
```

Prefer running the backend outside Docker? `cd backend && python -m venv .venv &&
source .venv/bin/activate && pip install -e ".[dev]"`, keep only `db` and `mailpit` in Docker
(`docker compose up db mailpit`), then `uvicorn app.main:app --reload`.

## What's already built

| Piece | Where | Status |
| --- | --- | --- |
| Cookie sessions (3 h sliding idle / 12 h max), `CurrentUser` | `backend/app/auth/` | working, tested |
| Dev login (`/api/v1/dev/login-as/{id}`) | `backend/app/auth/router.py` | dev only |
| Role checks: `require_org_role`, `require_provider_role` | `backend/app/orgs/deps.py` | working, tested |
| Orgs + memberships (personal / group / provider) | `backend/app/orgs/models.py` | working |
| `notify()` + email outbox with retries, worker | `backend/app/notifications/`, `jobs/` | working, tested |
| CSRF header check on every write | `backend/app/core/csrf.py` | working, tested |
| `check_availability()` | `backend/app/reservations/service.py` | **stub** (Lull) |
| API client (cookies, CSRF, errors), 30 s polling hook | `frontend/src/api/` | working |
| App shell, routes, placeholder pages per area | `frontend/src/` | placeholders |
| CI: ruff, `alembic check`, pytest, oxlint, prettier, build | `.github/workflows/ci.yml` | working |

## Open team decision

**UI component library**, decided by Nov 22 so all four slices look the same (UI-GENERAL-03).
Reasonable picks: Mantine (most built in, quickest), shadcn/ui + Tailwind (most flexible), or
plain CSS modules. Until then, keep screens functional and unstyled.