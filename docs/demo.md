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

Every account uses the password `DEMO_ACCOUNT_PASSWORD` from `.env.demo`.

| Email | Who |
|---|---|
| `admin@kaist.ac.kr` | Platform Admin |
| `clubs.op1@kaist.ac.kr` | Clubs Union, Provider Admin |
| `clubs.op2@kaist.ac.kr` | Clubs Union, Provider Operator |
| `alice@kaist.ac.kr` | Climbing club, Owner |
| `bob@kaist.ac.kr` | Climbing club, Viewer |

New signups also work: the 6-digit code arrives in the `/mail/` inbox.

The demo data also includes the KAIST Clubs Union catalog (folding chairs, folding tables, camping
tents and Bluetooth speakers, 17 units in total) and its counter ("Clubs Union office", Student
Center 2F), so reservations work right away.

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
