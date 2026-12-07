# Deployment

This guide covers a public demonstration deployment. It creates no paid infrastructure by itself.

## What you need

| Part | Requirement |
|---|---|
| Backend | Python 3.11 container or VM with a long-running process, outbound HTTPS and WebSocket support |
| Database | MongoDB reachable from the backend. A hosted cluster (for example MongoDB Atlas) is needed in production. The bundled `backend/.local-mongodb` is for local development only and is not part of the repository |
| Frontend | Any static host. `npm run build` writes `frontend/dist/` |
| Keys | `SIE_API_KEY`, `GROQ_API_KEY`, `DEEPGRAM_API_KEY` (live voice). Optional: `VAPI_PRIVATE_API_KEY`, `ELEVENLABS_API_KEY` |
| HTTPS | Required on the frontend origin. Browsers allow microphone access only on HTTPS or `localhost` |

## Environment variables

Backend (`backend/.env.example` lists all of them; never commit the real file):

| Variable | Purpose |
|---|---|
| `MONGODB_URI` | Database connection string |
| `SIE_API_KEY`, `GROQ_API_KEY`, `DEEPGRAM_API_KEY` | Provider keys, server side only |
| `APP_ORIGINS` | Comma-separated browser origins allowed by CORS (set to your frontend URL) |
| `PORT` | Listen port (default 8080 in `server.py` and the Dockerfile) |
| `INFERENCE_HOURLY_LIMIT`, `INFERENCE_DAILY_LIMIT` | Spend guard (defaults 120 per client, 1,500 per day) |
| `INFERENCE_ACCESS_TOKEN` | Optional. Requires the `X-BidTrust-Access` header on inference endpoints |

Frontend (`frontend/.env.example`):

| Variable | Purpose |
|---|---|
| `VITE_SERVER_URL` | Public backend URL, set at build time. If empty in a production build, the app calls its own origin |
| `VITE_INFERENCE_ACCESS_TOKEN` | Only if the backend sets `INFERENCE_ACCESS_TOKEN`. It is visible to visitors |

Localhost addresses appear only as development defaults (`import.meta.env.DEV` in the frontend, `APP_ORIGINS` in the
backend).

## Recommended layout

1. **Backend:** build `backend/Dockerfile` and run it on a container host that supports long-lived requests and
   WebSockets (for example Google Cloud Run, which the Dockerfile targets, or Render, Railway, Fly.io). Set the
   environment variables above, including `APP_ORIGINS`. Health check: `GET /` returns `200`.
2. **Frontend:** build with `VITE_SERVER_URL=https://<backend-host>` and publish `frontend/dist/` to any static host
   (Vercel, Netlify, Cloud Storage). `frontend/Dockerfile` serves it with `serve` on port 8080 if you prefer a container.
3. **Database:** create a hosted MongoDB database, allow the backend's address and set `MONGODB_URI`. Collections and
   the demo dataset are created by the application on first use.

## Vercel

The repository root has a `vercel.json` that declares two services (`backend` Flask, `frontend` Vite) and routes
`/api`, `/demo-api`, `/voice-api` and `/operations` to the backend. **It will not give a fully working app**, for
these reasons:

- **Unrouted API paths.** The backend also serves `/tenders`, `/submissions`, `/bids`, `/vendors`, `/portal`,
  `/vapi`, `/runs` and others. Without rewrites these requests reach the frontend and return HTML. `/vendors` is also
  a frontend page, so it cannot simply be rewritten.
- **WebSockets.** Live Deepgram streaming uses a Flask WebSocket (`/voice-api/negotiations/<id>/stream`). Vercel
  functions do not hold WebSocket connections.
- **Long-running work.** Agent evaluation can take up to 240 s (`AGENT_TIMEOUT_S`) and Agent Mode runs a background
  supervisor thread. Serverless functions are short-lived.
- **Local files.** Uploads are stored under `backend/static/`, which is not persistent on serverless.

Supported pattern: host the frontend on Vercel and the backend on a container host, with `VITE_SERVER_URL` pointing
at the backend and `APP_ORIGINS` set to the Vercel URL. For that, deploy `frontend/` as a normal Vite project
(root directory `frontend`) and remove or replace the root `vercel.json`.

## Checklist before going public

- [ ] `APP_ORIGINS` lists only your frontend origin.
- [ ] Provider keys exist only in the host's secret store.
- [ ] `INFERENCE_HOURLY_LIMIT` and `INFERENCE_DAILY_LIMIT` are set to values you accept, and you know where the pause
      switch is (Admin › System).
- [ ] The frontend is served over HTTPS (microphone).
- [ ] The backend WebSocket path works through your host's proxy.
- [ ] Decide whether to expose live voice publicly. Without `DEEPGRAM_API_KEY` the voice path falls back to SIE Whisper
      turn-level transcription.

## Safety of a public demo

- **No real commitments.** Purchase orders, receipts, GST checks and supplier messages are simulated records. Nothing
  is sent to a supplier.
- **Provider spend.** Inference endpoints count against per-client and daily limits. A token header is optional.
- **Demo sign-in.** The login (`admin@demo.com` / `demo123`) is a client-side demo gate, not authentication, and its
  credentials are in the frontend bundle. Do not put real data in a public deployment.
- **Public data.** Anything a visitor uploads is sent to model providers. Say so on the demo page, or restrict access.

## Known limitations

- `backend/server.py` starts the Flask development server (`app.run`). It handles the demo load and the WebSocket
  route is written for it. For heavier traffic use a production WSGI server with threads (the process holds
  in-memory state, so run one worker process).
- The Dockerfile image has no `ffmpeg` and no Windows speech tools. They are only needed to regenerate voice test
  audio, not to run the app.
- The deployed stack has not been exercised on a hosted platform in this repository. Local checks covered the frontend
  production build, backend startup, health and CORS behaviour.
