# Running the demo

The demo runs on one laptop with Docker and is shared through a free Cloudflare tunnel, which
gives a public `https://….trycloudflare.com` link. No server, account or domain is needed. The
link only works while the laptop is on and the stack is running.

What runs (`docker-compose.demo.yml`):

| Part | What it does |
|---|---|
| `web` | Caddy: serves the built React app and forwards `/api` to the backend and `/mail/` to the inbox |
| `backend` | FastAPI in production mode. On start: runs migrations, adds the demo data if it's missing |
| `worker` | Sends queued emails and runs the timed jobs |
| `db` | PostgreSQL. Data stays in a Docker volume between restarts |
| `mailpit` | The demo email inbox at `/mail/`. Every email the app sends lands here |
| `tunnel` | Cloudflare quick tunnel: the public https link |

Production mode means: no "log in as" picker, secure cookies, no auto-reload.

## 1. One-time setup

1. Install Docker Desktop and start it.
2. In the repo root, copy the settings file and change the three passwords in it:
   ```
   cp deploy/demo/.env.demo.example .env.demo
   ```
   (Windows PowerShell: `Copy-Item deploy/demo/.env.demo.example .env.demo`)

`.env.demo` is git-ignored. Never commit it.

## 2. Start

```
docker compose -f docker-compose.demo.yml --env-file .env.demo up -d --build
```

The first build takes a few minutes. Then:

- On the laptop: http://localhost:8080
- Public link: run `docker compose -f docker-compose.demo.yml logs tunnel` and look for the line
  with `https://….trycloudflare.com`. **The link changes every time the tunnel restarts**, so
  check it again after a restart.
- Email inbox: `<link>/mail/`, with the user name and password you set in `DEMO_MAIL_LOGIN`

Optional: paste the public link into `DEMO_URL` in `.env.demo` and run the start command again.
Then links inside emails point to the public site instead of localhost.

## 3. Demo accounts

Every account uses the password `DEMO_ACCOUNT_PASSWORD` from `.env.demo` (on Render:
`SEED_PASSWORD`).

| Email | Who |
|---|---|
| `admin@kaist.ac.kr` | Platform Admin (reviews organization applications) |
| `clubs.op1@kaist.ac.kr` | KAIST Clubs Union, Provider Admin |
| `clubs.op2@kaist.ac.kr` | KAIST Clubs Union, Provider Operator |
| `sports.op1@kaist.ac.kr` | KAIST Sports Center, Provider Admin |
| `sports.op2@kaist.ac.kr` | KAIST Sports Center, Provider Operator |
| `alice@kaist.ac.kr` | KAIST Climbing Club, Owner |
| `carol@kaist.ac.kr` | KAIST Climbing Club, Editor |
| `bob@kaist.ac.kr` | KAIST Climbing Club, Viewer |
| `dave@kaist.ac.kr` | KAIST Film Society, Owner |

New signups also work: the 6-digit code arrives in the `/mail/` inbox (login `MP_UI_AUTH` /
`DEMO_MAIL_LOGIN`).

**Catalogs.** KAIST Clubs Union: folding chairs, folding tables, camping tents and Bluetooth
speakers (17 units, counter "Clubs Union office", Student Center 2F). KAIST Sports Center:
basketballs (everyone), badminton sets (individuals only) and team bibs (organizations only), with
tags, counter "Sports Center front desk".

**Reservations in every stage** (`app/demo_data.py`). Their purpose starts with `[Demo]`:

| Stage | Borrower | Try this as |
|---|---|---|
| Pending approval (Clubs Union and Sports Center) | Climbing Club, Film Society | clubs.op2 / sports.op2: approve or reject |
| Confirmed, ready for pickup | Climbing Club (Alice) | clubs.op2: hand over during counter hours (weekdays 12:00-18:00 KST) |
| On loan | Film Society (Dave) | dave: return request with photos or an extension; clubs.op2: collect and inspect |
| Partly returned | Alice (personal) | clubs.op2: collect and inspect the second speaker |
| Overdue | Film Society (Dave) | clubs.op2: Overdue list, collect late |

The ready-for-pickup one keeps its pickup window open until an hour before its return time, so
it can be handed over on any counter day that week. When none of the `[Demo]` reservations is
still open, the next start adds a fresh set.

## 4. Stop, update, reset

| Task | Command |
|---|---|
| Stop (keeps the data) | `docker compose -f docker-compose.demo.yml down` |
| Update to the latest `develop` | `git pull`, then the start command again |
| Start over with fresh demo data | `docker compose -f docker-compose.demo.yml down -v`, then start |
| See what's wrong | `docker compose -f docker-compose.demo.yml logs backend` (or `worker`, `web`) |

## 5. Before presenting

- [ ] Start the stack at least 15 minutes early and open the public link on a phone (mobile data,
      not the same Wi-Fi) to check it works from outside.
- [ ] Log in once with each account you'll use.
- [ ] Run the whole flow once: reserve, approve, pickup, return with photos, inspect.
- [ ] Keep the laptop plugged in, and turn off sleep.
- [ ] Have the local address http://localhost:8080 ready as a fallback if the tunnel drops.

## Troubleshooting

- **Can't log in on http://localhost:8080 (but the public link works):** some browsers refuse
  secure cookies on plain http. Set `DEMO_COOKIE_SECURE=false` in `.env.demo` and start again.
  Use this only for local testing.
- **No tunnel link in the logs:** the network may block Cloudflare (some campus networks do). Try a
  phone hotspot.

## Free online demo (Render)

For a link that works without any laptop, costs nothing, and **updates itself after every merge into
`develop`**, the repo includes a Render Blueprint (`render.yaml`).

What you get:
- One free Render web service running everything in one container (`deploy/render/`): Caddy, the
  backend, the background jobs and the demo inbox at `/mail/`, plus Render's free PostgreSQL.
- An address like `https://rentory-demo.onrender.com`, with HTTPS.
- Every push or merge to `develop` rebuilds and redeploys it automatically (about 5 to 10 minutes).

Limits of the free plan, good to tell testers:
- After 15 minutes without visitors it goes to sleep, and the next visit takes about a minute to load.
- Uploaded photos are lost on every redeploy or restart (the database is kept).
- The free database expires 30 days after it's created.

**Set it up once:**
1. Sign up at render.com with your GitHub account (Free plan).
2. In the Render Dashboard: **New → Blueprint**, and give Render access to the `rentory` repository.
3. Pick the repo. Render reads `render.yaml` and asks for two values:
   - `SEED_PASSWORD`: the password of every demo account (admin@kaist.ac.kr, alice@kaist.ac.kr, ...)
   - `MP_UI_AUTH`: the inbox login, written as `user:password` (e.g. `demo:something-long`)
4. Click **Apply**. The first build takes about 10 minutes; the address is shown at the top of the
   `rentory-demo` service.

To start over with fresh demo data, delete the `rentory-db` database in Render and run the Blueprint
again (or create a new free database and point the service to it).
