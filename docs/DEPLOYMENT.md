# Deployment

> **Scope:** the deployed site is **public pages only**: scores, games, players, teams, analytics
> and the read-only Lab views. Sign-in, picks, bankroll, the interactive Lab and admin are not
> offered on the deployed site. They work in a local checkout.
> The earlier same-domain sign-in plan is kept only under [Deferred](#deferred-custom-domain-and-sign-in).

## 1. Overview and architecture

```
 Browser
   |  https://<project>.vercel.app          (static SPA, Vercel)
   |  https://<service>.up.railway.app      (FastAPI, public GET routes + SSE)
   v
 Vercel ---- serves frontend/dist, rewrites deep links to index.html
 FastAPI --- one long-running process: API, SSE streams, APScheduler jobs, provider job runner
   |
   v
 Railway Postgres 17 (Alembic migrations, private network)
```

| Piece | Where | Why |
|---|---|---|
| React SPA | Vercel, free `*.vercel.app` URL | Static build with CDN caching |
| FastAPI + scheduler | Railway, free `*.up.railway.app` URL | APScheduler jobs and SSE need a persistent process; serverless would stop both |
| PostgreSQL | Railway Postgres 17 in the same project | Row locks for the job queue, advisory locks for scheduler leadership |

There is no custom domain and no OAuth app. The session cookie is `SameSite=Lax`, so a browser on
`*.vercel.app` never sends it to `*.up.railway.app` (different sites; `vercel.app` is on the Public
Suffix List). Rather than fake it, the public build hides sign-in, picks, the interactive Lab and
admin (`VITE_PUBLIC_DEMO=true`) and shows a "not available in the public demo" page on those
routes. Those features work when you run the app locally.

Keep the backend at **one instance**. The scheduler uses a database lease plus PostgreSQL advisory
locks (`src/jobs/leader.py`) so a second instance would not run jobs twice, but one instance is
simpler and cheaper.

## 2. Build

Railway builds the **root `Dockerfile`** (auto-detected). There is no `railway.json`: config as
code is deprecated for new services (hard cutoff 2026-12-01), so every setting below is a dashboard
setting.

The Dockerfile has two stages. The builder stage uses uv to install locked dependencies
(`uv sync --locked --no-dev`). The runtime stage is `python:3.12-slim-trixie` with `libgomp1`
(LightGBM needs it), a non-root `app` user (uid 1000), and a writable `/app/exports`. The image
contains `main.py`, `alembic.ini`, `alembic/` and `src/`. **uv is not in the final image**, so the
pre-deploy command is plain `alembic upgrade head`, not the uv-wrapped form.

The container starts uvicorn with `--proxy-headers --forwarded-allow-ips='*'` and `exec`, so
SIGTERM reaches the server and the lifespan shutdown releases the scheduler lease. Use
`--forwarded-allow-ips='*'` only because the process is reachable solely through Railway's proxy.

Fallback if the pre-deploy container cannot reach `postgres.railway.internal` (reported by some
users): change the Start Command to

```sh
sh -c "alembic upgrade head && exec uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"
```

(safe with one replica), or run `alembic upgrade head` once from a workstation against the
database's public URL. The database copy already carries `alembic_version`, so on the first
deploy `alembic upgrade head` is a no-op.

## 3. Railway service settings

| Setting | Value |
|---|---|
| Source | the public GitHub repository, branch `main`, root directory `/` |
| Builder | Dockerfile (auto-detected) |
| Pre-deploy command | `alembic upgrade head`; Pre-deploy Timeout `600` seconds. A failure stops the deploy with no retry |
| Custom start command | leave empty; the Dockerfile `CMD` starts uvicorn on `$PORT`. Do not put `alembic upgrade head` here |
| Cron schedule | leave empty. A schedule turns the service into a cron job that builds but never serves traffic (no deploy logs, 502) |
| Health check path | `/health` (returns 200 once the app is up; the app refuses to start behind the Alembic head, so a pass also proves the schema is current) |
| Replicas | 1 |
| Serverless / app sleeping | **Off** |
| Draining | variable `RAILWAY_DEPLOYMENT_DRAINING_SECONDS=15`, so the old deployment can finish shutdown and release the lease |
| Public networking | Generate Domain (`<service>.up.railway.app`); Railway injects `$PORT` (8080 at the time of writing), do not set it. The domain's target port must equal the port in the deploy log line `Uvicorn running on http://0.0.0.0:<port>`; a mismatch gives 502 |
| Watch paths (optional) | exclude `/frontend/**` and `/docs/**`, so frontend-only commits do not restart the API |
| Memory | no cap needed; cost follows actual use |
| Postgres | 17 or newer; run `SELECT version();` before restoring. A `pg_dump` 17 archive restores cleanly into Railway's default Postgres 18. The volume must hold the restored database plus indexes (about 1 GB here); the trial plan's small volume ran out of space, Hobby did not |

Pricing is usage based (Hobby plan: RAM, CPU, volume, egress). The first-week estimate is
unmeasured; see [Operations](#11-operations).

## 4. Production variables (API service)

Set these in the Railway dashboard (names from `.env.example`). Never commit real values.

| Variable | Value |
|---|---|
| `ENVIRONMENT` | `production` |
| `DATABASE_URL` | `${{Postgres.DATABASE_URL}}`, with `Postgres` replaced by the exact name of your database service (for example `${{Postgres-abcd.DATABASE_URL}}`). Use the reference picker so the braces are not doubled. Private URL; a `postgresql://` URL works as is |
| `JWT_SECRET_KEY` | 48+ random characters, still required outside development even though sign-in is unused. Generate with `python -c "import secrets; print(secrets.token_urlsafe(48))"` and paste it only into the Railway dashboard |
| `FRONTEND_URL` | the exact Vercel origin, no trailing slash |
| `CORS_ORIGINS` | `["https://<project>.vercel.app"]` (JSON list, must include `FRONTEND_URL`; startup refuses `*` and localhost) |
| `ODDS_API_KEY` | pasted by the owner in the dashboard |
| `NFLVERSE_ENABLED` | `true` |
| `SPORTRADAR_ENABLED` | `false` (i.e. `SPORTRADAR_ENABLED=false`; leave `SPORTRADAR_API_KEY` unset) |
| `NBA_STATS_ENABLED` | `false` (stats.nba.com commonly blocks cloud servers) |
| `LAB_PROP_SNAPSHOT_ENABLED` | `false` (spends Odds API credits) |
| `RAILWAY_DEPLOYMENT_DRAINING_SECONDS` | `15` |
| `AUTH_DEV_BYPASS` | unset (startup refuses true outside development) |
| `ADMIN_EMAILS`, `OAUTH_*`, `SESSION_SECRET_KEY` | unset |

`/auth/providers` returns every provider as `enabled:false` in this setup, which is expected.
Secrets are generated and pasted only in the owner's terminal and the Railway dashboard, never in
the repository, an issue or a chat log.

## 5. Vercel

| Setting | Value |
|---|---|
| Root directory | `frontend` |
| Framework preset | Vite (also pinned in `frontend/vercel.json`) |
| Node.js version | 22.x (Vercel's default is newer; CI uses 22) |
| `VITE_API_URL` | `https://<service>.up.railway.app`, no trailing slash. A production build fails if it is missing or not `https://` |
| `VITE_PUBLIC_DEMO` | `true` (only the literal `true` enables the public-demo build) |
| `VITE_DEMO_VIDEO_URL` | optional; link to the demo video, shown on the unavailable-feature pages |

`VITE_*` values are compiled into the bundle, so **redeploy after editing them**. Preview
deployments get a different origin that the API's CORS list does not allow, so previews fail API
calls by design; leave Preview variables unset or accept that.

`frontend/vercel.json` provides the SPA fallback (deep links such as `/games/nba/<id>` load in a
fresh tab; `npm run check:rewrites` tests the rule), immutable caching for hashed assets,
`no-cache` for `index.html`, and security headers.

## 6. Deployment order

1. Create the Railway project and the Postgres 17 service.
2. Copy the database and purge Sportradar data (section 7), then close Public Access.
3. Create the API service with the settings and variables above, using **provisional**
   `FRONTEND_URL` and `CORS_ORIGINS` (any consistent `https://` value passes startup validation).
   Generate its domain.
4. Create the Vercel project with `VITE_API_URL` and `VITE_PUBLIC_DEMO=true`; note the final
   `*.vercel.app` URL.
5. Set the real `FRONTEND_URL` and `CORS_ORIGINS` on Railway and redeploy.
6. Smoke test: `/health`, a public page per sport, a fresh-tab deep link, an SSE game page, the
   Railway logs.

## 7. Database copy and Sportradar purge

The local database (about 850 MB) is copied once instead of re-importing everything. Sportradar
rows are removed from the copy, because Sportradar licensed data must not be served publicly.
`scripts/prod_db_copy.py` wraps the steps (it needs Docker; the host has no `pg_dump`). The
remote URL is read only from the environment variable `RAILWAY_DATABASE_PUBLIC_URL`, never from the
command line, and every remote subcommand needs `--confirm-host` with the exact host of that URL.

1. Stop the local app (the database container keeps running) so the dump is consistent.
2. `python scripts/prod_db_copy.py dump` dumps through a `postgres:17` container (the dump is
   written inside the container and copied out, because redirecting binary output in PowerShell
   corrupts it).
3. On the Postgres service, enable Public Access (TCP proxy), set `RAILWAY_DATABASE_PUBLIC_URL`
   in your shell, then `python scripts/prod_db_copy.py restore --confirm-host <proxy host>`.
   Add `--rerun` only for a repeat restore (`--clean --if-exists`).
4. `python scripts/prod_db_copy.py analyze --confirm-host <proxy host>` (restore does not carry
   planner statistics).
5. Purge Sportradar data: `python scripts/prod_db_copy.py purge-sportradar --confirm-host <proxy host>`.
   It runs the equivalent of
   `python -m src.admin --db-url "$DATABASE_URL" purge-sportradar --yes` against the remote
   database (`--db-url` goes before the subcommand, with an explicit URL; no `ENVIRONMENT`
   override is needed).
6. `python scripts/prod_db_copy.py verify --confirm-host <proxy host>` and
   `counts --target remote --confirm-host <proxy host>`; `alembic current` against the new
   database must print the head revision.
7. **Remove Public Access** from the Postgres service. The TCP proxy is reachable from the internet
   with only a password, and the copy contains the owner's real user rows.

Writes during the copy are lost, and egress through the proxy is billed. Keep the local dump as a
backup.

## 8. Odds API credits

Cost is `markets x regions` credits per request, so the default `h2h,spreads,totals` in region `us`
costs 3 credits per league request. The free plan has 500 credits a month. The scheduled spender is
`lab_odds_snapshot` (NFL only, every 30 minutes, at most about one request per run), controlled by
`LAB_ODDS_SNAPSHOT_ENABLED`. Player-prop snapshots stay off. NBA and MLB have no scheduled
Odds API job, and the user-triggered routes are not reachable on the public site.

The scheduler lease is per database, so the local app and Railway would both spend credits. **After
go-live, set `LAB_ODDS_SNAPSHOT_ENABLED=false` in your local `.env`** (or use a separate dev key),
so only Railway runs the NFL odds snapshot. Lowering `LAB_ODDS_SNAPSHOT_INTERVAL_MINUTES` is not
needed; raising it to `720` roughly halves in-season use if credits run short.

Read real use from the `x-requests-used` and `x-requests-remaining` response headers of the Odds
API (any one request shows them) and check them after the first week.

## 9. Release loop

The private repository is the source of truth; the public repository is a mirror produced by
`scripts/export_public.py` and `scripts/sync_public.py`. See [RELEASING.md](RELEASING.md). Railway
and Vercel both deploy from `main` of the public repository. `.gitattributes` keeps
`scripts/` shell files and the `Dockerfile` on LF line endings so the image builds from a Windows
checkout.

## 10. Backend CI

`.github/workflows/backend.yml` runs on backend changes against a Postgres 17 service container.
The tests run in four batches (`a-l`, `m-o`, `p-z` by file name, and `lab`), and a guard step
(`scripts/check_ci_batches.py`) fails the build if any test file belongs to no batch.
`.github/workflows/frontend.yml` runs `npm ci`, typecheck, the rewrite check and a production
build against a placeholder API origin. Neither workflow deploys.

## 11. Operations

- **Scheduled jobs** run inside the API process whenever the service is up: interval jobs (live
  predictions every 10 minutes, grading every 15, settlement, odds), daily jobs such as the nflverse
  check (18:30 UTC), and Lab jobs on their own runner (one at a time).
- **Restarts and deploys:** an interval timer restarts with the process, and a daily job does not
  fire for a day the process was down at its time. Two minutes after start the app queues an
  nflverse check if the last success is over a day old and runs the NFL and NBA ratings refreshes
  once. So every deploy triggers some work, which is why watch paths are worth setting.
- **Draining:** the old and new containers overlap briefly. Jobs are leader-gated (lease plus
  advisory locks) and the old process releases the lease on SIGTERM.
- **Local disk** is wiped on every deploy. Nothing served depends on it: the nflverse download
  folder only archives files (imported data lives in Postgres), and Lab exports expire after 24
  hours.
- **Backups:** Railway volume backups are configured on the Postgres service Backups tab and billed
  like storage; whether the Hobby plan includes them is not documented. Keep the local dump and take
  an occasional manual `pg_dump` through the proxy as a fallback.
- **Cost check:** look at the Railway usage page and the Odds API credits after about a week and
  adjust.

## Deferred: custom domain and sign-in

**Not implemented.** This is the earlier plan, kept for a future phase that adds a domain and
OAuth. Nothing in the current deployment depends on it.

Sign-in uses an `httpOnly` session cookie set by the API (`src/core/session_cookie.py`):
`SameSite=Lax`, `Secure` outside development, host-only on the API host. `SameSite=Lax` cookies
reach cross-origin XHR only when the page and the API share a registrable domain, so the frontend
and API would need subdomains of one domain, for example `app.example.com` (Vercel) and
`api.example.com` (backend). Proxying `/api` through Vercel does not work with the OAuth flow,
because the callback URL and the OAuth-state cookie are tied to the host that started the flow.

Additional steps that plan would need:

1. Add the app subdomain to Vercel and the API subdomain as a custom domain on Railway (both HTTPS).
2. Set `FRONTEND_URL` and `CORS_ORIGINS` to the app origin, and unset `VITE_PUBLIC_DEMO`.
3. Register OAuth redirect URIs per provider: `https://api.example.com/auth/callback/google`,
   `/github` and `/discord`; set `OAUTH_<PROVIDER>_CLIENT_ID` and `_SECRET`.
4. Set `ADMIN_EMAILS` to the owner's provider-verified address to bootstrap the first admin.
5. Re-run an end-to-end check: sign-in, a pick, settlement, SSE, deep links, Analytics and Lab.
