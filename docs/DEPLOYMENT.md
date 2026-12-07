# Deployment

Target layout, all on free tiers. Nothing here buys infrastructure.

| Part | Host | Notes |
|---|---|---|
| Frontend | Vercel (Hobby) | Static Vite build from `frontend/`, configured by `frontend/vercel.json` |
| Backend | Render web service, Docker runtime (Free) | `backend/Dockerfile`, gunicorn threaded worker, configured by `render.yaml` |
| Database | MongoDB Atlas (M0 Free) | Also stores uploaded documents (no container disk is used) |

The browser calls the backend directly at `VITE_SERVER_URL` (HTTPS), and the live-voice stream uses `wss://` on the same
host. Vercel only serves static files, so there are no API rewrites and no clash between frontend pages such as
`/vendors` and backend routes such as `GET /vendors`.

## How the backend runs in production

- **Server:** `gunicorn --config gunicorn.conf.py server:app`, one worker process with 32 threads (`gthread`). One
  process is required because negotiation sessions and the evaluation thread pool live in memory. Each open Deepgram
  WebSocket holds one thread. `preload_app` is off, so the supervisor thread starts inside the worker, never in the
  gunicorn master.
- **Agent Mode supervisor:** starts once per process (process lock) and sweeps only while it holds the
  `runtime_leases/agent-supervisor` lease in MongoDB. A second instance (for example during a deploy) waits. The lease
  is released when the worker exits and expires 30 s after its holder stops renewing it.
- **Restart recovery:** every process writes a heartbeat (`worker_heartbeats`) each sweep. Work belonging to a process
  whose heartbeat is older than 90 s is marked interrupted, and an interrupted supplier-submission evaluation is
  started again once, reusing completed stages from the stage cache. Agent Mode state, leases, activity events and
  stage gates were already derived from MongoDB, so the agent simply continues. Benchmarks are not restarted.
- **Uploads:** tender attachments, quotations and supplier messages are stored in MongoDB (`stored_files`,
  `stored_file_chunks`, 4 MiB chunks so 24 MiB tender PDFs fit). URLs keep their old form (`/static/tender/...`,
  `/submissions/<id>/attachments/<file>`). Files left under `backend/static/` by older local runs are still read.
- **Database initialization:** at startup a background thread creates the indexes (idempotent) and seeds the synthetic
  demo tender `TND-2026-001` (100 m CBL-4-FRLS, Rs 15,000 ceiling incl. GST, Agent Mode) once per database. A marker
  in `app_settings` prevents re-seeding, including after a user deletes the tender. `python bootstrap.py` runs the same
  step by hand. `BIDTRUST_SEED_DEMO=0` disables the seed.
- **Authentication:** `POST /api/auth/login` checks `DEMO_LOGIN_EMAIL`/`DEMO_LOGIN_PASSWORD` on the server and returns
  a signed token (HMAC with `AUTH_SECRET_KEY`, 12 h). Every other route except `/`, `/healthz`, `/readyz`, sample assets
  and the Vapi webhook requires `Authorization: Bearer <token>`. GET requests that cannot send headers (PDF iframes,
  download links, the WebSocket upgrade) send `?access_token=`. Sign-out revokes the token. The password is not in
  the frontend bundle.
- **Abuse and spend protection:** 300 requests per minute per client, 10 failed sign-ins per 15 minutes per client,
  60 inference calls per client per hour and 500 per day for the whole deployment (Render values), plus the
  administrator pause switch (Admin › System). The client address is the first `X-Forwarded-For` entry, which Render
  sets to the real client.
- **Fail-fast configuration:** with `BIDTRUST_ENV=production` (set in the Dockerfile) the server refuses to start
  unless `AUTH_SECRET_KEY` (32+ characters), `DEMO_LOGIN_PASSWORD` (8+), a non-local `MONGODB_URI` and HTTPS
  `APP_ORIGINS` are set. The error lists variable names only.
- **HTTP headers:** HSTS, `X-Content-Type-Options`, `Referrer-Policy: no-referrer` (token URLs never leak),
  `frame-ancestors` limited to `APP_ORIGINS` (PDF previews). Access logs omit query strings.

## Step 1: MongoDB Atlas

1. Sign in at https://cloud.mongodb.com and create a project (for example `bidtrust`).
2. **Create cluster → M0 (Free)**. Provider AWS, region **Singapore (ap-southeast-1)**, the closest M0 region to the
   Render Singapore region. Name it `bidtrust`.
3. **Database Access → Add New Database User.** Authentication: password. Username `bidtrust_app`, generate a strong
   password and keep it for step 5. Built-in role: **Read and write to any database** (or, under Specific Privileges,
   `readWrite` on database `bidtrust`).
4. **Network Access → Add IP Address → Allow access from anywhere (`0.0.0.0/0`).** Render's free plan has no static
   outbound IP. Access is still protected by the database user's password and TLS.
5. **Connect → Drivers → Python.** Copy the `mongodb+srv://` string and insert the password:
   `mongodb+srv://bidtrust_app:<password>@bidtrust.xxxxx.mongodb.net/?retryWrites=true&w=majority&appName=bidtrust`.
   URL-encode special characters in the password (`@` → `%40`, `/` → `%2F`, `:` → `%3A`).
6. Nothing else is needed. The backend creates the `bidtrust` database, its collections, indexes and the demo tender
   on first start.

## Step 2: Render backend

1. Sign in at https://dashboard.render.com with GitHub and allow access to `TirthC27/Procurement_agents`.
2. **New → Blueprint**, select the repository, branch `main`. Render reads `render.yaml` and proposes the web service
   `bidtrust-backend` (Docker, Free, Singapore, health check `/healthz`).
3. Enter the values Render asks for (`sync: false`):

   | Variable | Value |
   |---|---|
   | `MONGODB_URI` | The Atlas string from step 1.5 |
   | `APP_ORIGINS` | `https://<vercel-project>.vercel.app` for now (update in step 4 if the name differs). No trailing slash; comma-separate several origins |
   | `DEMO_LOGIN_PASSWORD` | A password you choose for the demo account (8+ characters). Share it with your demo users |
   | `SIE_API_KEY`, `GROQ_API_KEY`, `DEEPGRAM_API_KEY` | Provider keys. Leave a key empty to disable that provider; without `DEEPGRAM_API_KEY` live streaming is off and voice falls back to SIE Whisper |

   Set by the blueprint, no input needed: `BIDTRUST_ENV=production`, `MONGODB_DB=bidtrust`,
   `DEMO_LOGIN_EMAIL=admin@demo.com`, `AUTH_SECRET_KEY` (generated by Render), `AUTH_TOKEN_HOURS=12`,
   `INFERENCE_HOURLY_LIMIT=60`, `INFERENCE_DAILY_LIMIT=500`, `API_RATE_LIMIT_PER_MINUTE=300`, `LOGIN_MAX_FAILURES=10`,
   `CLIENT_IP_SOURCE=xff-first`, `GUNICORN_THREADS=32`, `WEB_CONCURRENCY=1`. `PORT` is set by Render (10000).
4. **Apply.** Render builds `backend/Dockerfile` with context `backend/` and starts
   `gunicorn --config gunicorn.conf.py server:app`. Build and start commands come from the Dockerfile; there is nothing
   to enter in the dashboard.
5. When the deploy is live, note the URL, for example `https://bidtrust-backend.onrender.com`, and open
   `https://bidtrust-backend.onrender.com/readyz`. Expect `"database": "ok"`, `"initialization": "ready"` and
   `"supervisor": {"running": true, "leader": true}`.
   If the deploy fails with `Production configuration is incomplete`, the log names the missing variable.

Manual alternative without the blueprint: **New → Web Service →** the repository, Language **Docker**, Root Directory
`backend`, Dockerfile path `./Dockerfile`, Instance type **Free**, Health Check Path `/healthz`, and add every variable
from the table above plus the fixed ones listed under it (`AUTH_SECRET_KEY`: generate with
`python -c "import secrets; print(secrets.token_urlsafe(48))"`).

Free-plan behaviour: the service sleeps after 15 minutes without traffic and takes about a minute to wake. While it
sleeps, Agent Mode does not run; on wake-up it resumes from MongoDB and restarts interrupted evaluations. Keep
`WEB_CONCURRENCY=1` and one instance.

## Step 3: Vercel frontend

1. Sign in at https://vercel.com with GitHub. **Add New → Project →** import `TirthC27/Procurement_agents`.
2. **Root Directory: `frontend`** (Edit → select `frontend`). Framework preset: Vite. `frontend/vercel.json` sets
   install `npm ci`, build `npm run build`, output `dist`, SPA rewrites and security headers. Leave the build
   settings at their defaults.
3. **Environment Variables** (Production, and Preview if you use previews):

   | Variable | Value |
   |---|---|
   | `VITE_SERVER_URL` | `https://bidtrust-backend.onrender.com` (your Render URL, `https://`, no trailing slash) |
   | `VITE_DEMO_EMAIL` | Optional, only if you changed `DEMO_LOGIN_EMAIL` |

   Do not add `VITE_INFERENCE_ACCESS_TOKEN` or any provider key: `VITE_` values are public. The build stops with an
   error if `VITE_SERVER_URL` is missing or not `https://` on Vercel.
4. **Deploy.** Note the production domain, for example `https://bidtrust.vercel.app`.
5. If that domain differs from what you entered in `APP_ORIGINS`, change `APP_ORIGINS` in Render (Environment →
   Save, rebuild and deploy). Preview deployments have other domains; add them to `APP_ORIGINS` only if you need them.

The root of the repository no longer has a `vercel.json`. The previous two-service file routed only four path
prefixes to Flask and could not carry WebSockets, long agent runs or uploads.

## Step 4: Connectivity checks

From a machine with Python (the backend's requirements installed, or `pip install requests websockets`):

```powershell
$env:DEMO_LOGIN_PASSWORD = Read-Host "Demo password"
python scripts/check_deployment.py --backend https://bidtrust-backend.onrender.com `
  --origin https://bidtrust.vercel.app --frontend https://bidtrust.vercel.app
```

The script makes no inference calls. It checks liveness and readiness (database), the agent supervisor, HSTS, CORS
for your origin (and refusal of others), sign-in, rejection without a token, the tender, submission, vendor,
operations, voice, demo and file routes, the `wss://` upgrade of the live-voice stream (expects the server's
"No active live negotiation" or "Deepgram streaming is not configured" message over the open socket), refusal of the
socket without a token, SPA routing on Vercel, the microphone permission policy, and token revocation on sign-out.
Expected result: all checks pass.

Then in a browser:

1. Open the Vercel URL, sign in with `admin@demo.com` and your `DEMO_LOGIN_PASSWORD`.
2. Tender Manager lists `TND-2026-001`. Open it; the activity timeline shows "Synthetic demonstration tender created".
3. Procure OS › Validated Live Negotiation: the browser asks for the microphone (HTTPS origin). With
   `DEEPGRAM_API_KEY` set, the stream connects over `wss://`.
4. Admin › System shows the inference limits and the pause switch.

## Environment variable reference

Backend (`backend/.env.example` lists them with defaults):

| Variable | Required in production | Purpose |
|---|---|---|
| `BIDTRUST_ENV` | yes (`production`, set in Dockerfile) | Enables sign-in enforcement, rate limits, configuration checks |
| `MONGODB_URI` | yes | Atlas connection string |
| `MONGODB_DB` | no (`db`; blueprint `bidtrust`) | Database name |
| `APP_ORIGINS` | yes | Allowed browser origins (CORS, WebSocket and paid-call origin checks, PDF framing) |
| `AUTH_SECRET_KEY` | yes | Token signing key, 32+ characters |
| `DEMO_LOGIN_EMAIL` | no (`admin@demo.com`) | Demo account email |
| `DEMO_LOGIN_PASSWORD` | yes | Demo account password (server side only) |
| `AUTH_TOKEN_HOURS` | no (12) | Token lifetime |
| `AUTH_REQUIRED` | no | Force sign-in on or off (default on in production) |
| `SIE_API_KEY`, `GROQ_API_KEY`, `DEEPGRAM_API_KEY` | for the respective features | Provider keys |
| `INFERENCE_HOURLY_LIMIT`, `INFERENCE_DAILY_LIMIT` | no (120 / 1,500; blueprint 60 / 500) | Inference quotas |
| `INFERENCE_ACCESS_TOKEN` | no | Extra shared header token for inference routes (visible to visitors if set in the frontend) |
| `API_RATE_LIMIT_PER_MINUTE` | no (300 in production) | Requests per client per minute |
| `LOGIN_MAX_FAILURES`, `LOGIN_WINDOW_MINUTES` | no (10 / 15) | Failed sign-in limit |
| `CLIENT_IP_SOURCE` | no (`xff-first` in production) | `remote`, `xff-first` or `xff-last` |
| `TRUST_PROXY_HOPS` | no (1 in production) | Proxy hops trusted for `X-Forwarded-Proto/Host` |
| `GUNICORN_THREADS`, `WEB_CONCURRENCY`, `GUNICORN_TIMEOUT` | no (32 / 1 / 120) | Server sizing. Keep one worker |
| `AGENT_SWEEP_SECONDS`, `WORKER_HEARTBEAT_STALE_S` | no (10 / 90) | Supervisor interval and dead-process threshold |
| `BIDTRUST_SEED_DEMO`, `BIDTRUST_RESUME_INTERRUPTED`, `BIDTRUST_AGENT_SUPERVISOR`, `BIDTRUST_BOOTSTRAP` | no (all on) | Switches |
| `MAX_UPLOAD_MB` | no (64) | Global request size cap; routes apply their own lower limits |

Frontend (build time, public):

| Variable | Purpose |
|---|---|
| `VITE_SERVER_URL` | Backend origin, `https://` on Vercel |
| `VITE_DEMO_EMAIL` | Email shown on the sign-in page |
| `VITE_AUTH_MODE=demo` | Offline UI work only: the old client-side gate, no backend sign-in |
| `VITE_INFERENCE_ACCESS_TOKEN` | Only with backend `INFERENCE_ACCESS_TOKEN` |

## Local production test (Docker)

```powershell
docker build -t bidtrust-backend backend
docker run --rm -p 8090:10000 -e PORT=10000 `
  -e MONGODB_URI="mongodb://host.docker.internal:27017/?directConnection=true" -e MONGODB_DB=bidtrust_local `
  -e APP_ORIGINS=https://example.vercel.app -e AUTH_SECRET_KEY=<32+ random chars> -e DEMO_LOGIN_PASSWORD=<password> `
  bidtrust-backend
python scripts/check_deployment.py --backend http://127.0.0.1:8090 --origin https://example.vercel.app
```

## Verified before release

Checked locally against the production Docker image (gunicorn) and a separate MongoDB 8.0 test database:

- Startup refuses an incomplete production configuration and names the missing variables.
- `scripts/check_deployment.py`: 31 of 31 checks passed (health, readiness, CORS, sign-in, 401 without a token, every
  route group, WebSocket upgrade with token and refusal without, token revocation).
- A 9 MiB attachment was stored as 3 chunks and downloaded byte-identical; 401 without a token.
- Restart recovery: an evaluation owned by a process that was killed (`docker kill`) was left alone while that
  process's heartbeat was fresh, then marked interrupted and restarted once after 90 s. The new run read the
  quotation from MongoDB.
- Two instances on one database: one supervisor leader; after a graceful stop of the leader the other took over
  within 8 seconds.
- The demo tender was seeded once; a restart reported "unchanged".
- Microphone (headless Chrome, fake device, `frontend/vercel.json` headers): granted on an HTTPS origin; on plain HTTP
  at a non-localhost address `navigator.mediaDevices` is unavailable.
- Frontend production build and typecheck; the bundle contains the configured backend URL and no demo password.

Not verified here: the actual Render, Vercel and Atlas services (no accounts were used), live provider calls and a
live Deepgram session.

## Safety of a public demo

- **No real commitments.** Purchase orders, receipts, GST checks and supplier messages are simulated records.
- **One shared account.** Anyone with the demo password has full (admin) access. Rotate `DEMO_LOGIN_PASSWORD` and
  `AUTH_SECRET_KEY` (which signs everyone out) if it leaks.
- **Provider spend** is bounded by the quotas above and the pause switch.
- **Uploaded data** is sent to model providers. Use the synthetic files in `test_data/`.

## Known limitations

- One backend instance and one worker process. Rate-limit counters are per process and reset on restart; inference
  quotas are in MongoDB and survive restarts.
- Live negotiation sessions in progress are lost when the backend restarts or sleeps; start a new session.
- Free Atlas M0 has 512 MB storage. Each stored quotation also keeps a copy in its evaluation run.
- The image has no `ffmpeg` or Windows speech tools; they are only needed to regenerate voice test audio.
