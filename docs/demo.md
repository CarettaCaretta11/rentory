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

## Running on a server (for the client to test over several days)

The laptop link only works while the laptop is on. For a link that stays up, run the same stack on a
small cloud server. It gets a fixed `https://` address based on its IP through the free
[sslip.io](https://sslip.io) service, so no domain is needed.

**1. Create the server** (for example a DigitalOcean Droplet; new accounts get trial credit):
Ubuntu 24.04, **2 GB RAM** (1 GB is too small to build the frontend), Singapore region (closest to
Korea), log in with an SSH key. Note its IP address, e.g. `203.0.113.7`.
If the provider has a firewall, allow only ports 22, 80 and 443.

**2. Install Docker and get the code** (on the server, over SSH):
```
ssh root@203.0.113.7
curl -fsSL https://get.docker.com | sh
git clone https://github.com/CarettaCaretta11/rentory.git && cd rentory
cp deploy/demo/.env.demo.example .env.demo
nano .env.demo
```
The repository is private, so `git clone` asks for your GitHub user name and a personal access token
(GitHub, Settings, Developer settings, Personal access tokens, with read access to the repo).

In `.env.demo`: set **new** passwords (not ones that were shared in a chat or a slide), and:
```
DEMO_SITE=203-0-113-7.sslip.io
DEMO_URL=https://203-0-113-7.sslip.io
```
(your IP with dashes instead of dots).

**3. Start it:**
```
docker compose -f docker-compose.demo.yml -f docker-compose.server.yml --env-file .env.demo up -d --build
```
After a few minutes, `https://203-0-113-7.sslip.io` works from anywhere. The first visit can take a few
seconds longer while Caddy gets the HTTPS certificate.

**Updating** after new merges: `git pull`, then the start command again.
**Starting over** with fresh demo data: the same command with `down -v` instead of `up -d --build`, then start.
**When testing is over**, delete the server in the provider's dashboard so it stops costing money.

Good to know for testers: pickup only opens at a reservation's start time, and the default lending
policy allows reservations only on weekdays, 12:00 to 18:00 KST, at least 1 hour ahead. As the Provider
Admin (`clubs.op1@kaist.ac.kr`), they can widen the opening days and hours on the **Lending policy** page
to test the whole flow at any time.
