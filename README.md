# Webhook Dispatcher

A production-style webhook delivery service. Accepts a destination URL + payload, queues the job, and delivers it asynchronously with automatic retries, exponential backoff, per-domain rate limiting, and a full audit trail of every attempt.

Live URL: **https://webhook-dispatcher-41np.onrender.com**

---

## What it does

| Endpoint | Description |
|---|---|
| `POST /api/webhooks/dispatch` | Queue a webhook job. Returns `202` immediately with a `jobId`. |
| `GET /api/webhooks/jobs/{jobId}` | Inspect a job and its full delivery attempt history. |
| `GET /health` | Health check. |
| `POST /test/receiver/ok` | Always returns 200 — use as a delivery target. |
| `POST /test/receiver/flaky` | Returns 500 ~50% of the time — good for watching retries. |
| `POST /test/receiver/rate-limited` | Always returns 429 — exhausts all retries. |
| `POST /test/receiver/slow` | Sleeps 10s — triggers the 5s timeout on every attempt. |

---

## Architecture

```
Client
  │
  │  POST /api/webhooks/dispatch
  ▼
FastAPI (single process on Render)
  │
  ├── Validates request (Pydantic)
  ├── Writes Job row (status=queued) to Postgres
  └── Returns 202 { status, jobId }   ← does NOT wait for delivery

Background worker (asyncio task, same process)
  │
  │  polls every 1s
  ▼
Jobs table  ──► claim due jobs (status=processing)
                │
                ├── Token bucket check (per domain, in-memory)
                │     empty → defer next_attempt_at +2s, skip
                │
                └── HTTP POST to destinationUrl (httpx, 5s timeout)
                      │
                      ├── 2xx          → status=success
                      ├── 429 / 5xx    → status=retrying, next_attempt_at = now + 2^n s
                      ├── timeout/err  → status=retrying, next_attempt_at = now + 2^n s
                      ├── 4 attempts   → status=failed
                      └── other 4xx    → status=failed immediately
                      
                      Every attempt logged to DeliveryAttempts table
```

**The database is the queue.** No Redis, no Celery. The `jobs` table has `status` + `next_attempt_at`; the worker polls for rows where `status IN (queued, retrying) AND next_attempt_at <= now`. This survives Render's free-tier restarts — any jobs in-flight when the process dies get reset to `retrying` on the next startup.

---

## Design decisions and tradeoffs

**DB as queue**
Keeps the stack to one service and one database. Polling every 1s adds minor DB load but is negligible at this scale. The tradeoff vs. Redis/SQS is throughput — this won't scale to thousands of jobs/second, but it's perfectly correct for moderate load and survives restarts for free.

**Retry rules**
- `2xx` → success
- `429`, `5xx`, timeout, network error → retry with backoff `2^n` seconds (2s, 4s, 8s), up to 3 retries (4 total attempts)
- Any other `4xx` → fail immediately. A `400`/`401`/`403`/`404` from the destination won't be fixed by retrying — it's a client-side error. This is a deliberate choice.

**Exponential backoff**
Delay after attempt `n` = `2^n` seconds. Gives the destination time to recover without flooding it immediately.

**Idempotency**
Unique constraint on `(event_id, destination_url)`. A duplicate dispatch returns the existing `jobId` instead of creating a second job. A race between two simultaneous duplicates is handled by catching `IntegrityError` on commit and re-querying.

**Per-domain rate limiter**
Token bucket keyed by domain, stored in an in-memory dict. Capacity: 10 tokens, refill rate: 10/s. If a domain's bucket is empty the job's `next_attempt_at` is pushed forward 2s and the worker moves on — no sleeping, so other domains are never blocked. Tradeoff: state is lost on restart and won't work across multiple instances. Acceptable for a single-process deployment.

**Single process**
Worker runs as an `asyncio.create_task` inside the FastAPI lifespan. DB calls go through `asyncio.to_thread` so they don't block the event loop. HTTP delivery uses `httpx.AsyncClient` (non-blocking). This means one Render instance handles both API traffic and delivery without a separate worker dyno.

**No Alembic**
Tables are created with `Base.metadata.create_all` on startup. Fast to iterate on; tradeoff is no migration history. Alembic would be the right call in a production codebase with an existing dataset.

**SQLite locally, Postgres on Render**
`db.py` rewrites `postgres://` / `postgresql://` to `postgresql+psycopg://` at startup so the Render-provided `DATABASE_URL` works with psycopg3 without any manual config.

---

## Running locally

```bash
git clone https://github.com/bhaskarsrivastava18/Webhook_dispatcher.git
cd Webhook_dispatcher
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Swagger UI: http://localhost:8000/docs

No `.env` needed locally — defaults to SQLite (`webhook_dispatcher.db` in the project root).

---

## Running tests

```bash
pytest -v
```

Tests cover:
- Status rules: 2xx → success, 429/5xx/timeout → retry, other 4xx → fail immediately
- Backoff sequence: delays are 2s, 4s, 8s
- Rate limiter: bucket drains correctly, domains are independent

---

## Live curl examples

**Dispatch a job (returns 202 immediately)**
```bash
curl -s -X POST https://webhook-dispatcher-41np.onrender.com/api/webhooks/dispatch \
  -H 'Content-Type: application/json' \
  -d '{
    "destinationUrl": "https://webhook-dispatcher-41np.onrender.com/test/receiver/flaky",
    "eventId": "demo-1",
    "payload": {"hello": "world"}
  }' | python3 -m json.tool
```

**Watch retries in real time (paste jobId from above)**
```bash
curl -s https://webhook-dispatcher-41np.onrender.com/api/webhooks/jobs/JOB_ID | python3 -m json.tool
```

**Force 4 timeout attempts then fail**
```bash
curl -s -X POST https://webhook-dispatcher-41np.onrender.com/api/webhooks/dispatch \
  -H 'Content-Type: application/json' \
  -d '{
    "destinationUrl": "https://webhook-dispatcher-41np.onrender.com/test/receiver/slow",
    "eventId": "timeout-demo-1",
    "payload": {}
  }' | python3 -m json.tool
```

**Idempotency — same eventId + destinationUrl returns the same jobId**
```bash
curl -s -X POST https://webhook-dispatcher-41np.onrender.com/api/webhooks/dispatch \
  -H 'Content-Type: application/json' \
  -d '{
    "destinationUrl": "https://webhook-dispatcher-41np.onrender.com/test/receiver/ok",
    "eventId": "idempotency-test-1",
    "payload": {"n": 1}
  }' | python3 -m json.tool

# Run the exact same command again — jobId will be identical
```

---

## Note on Render free tier

The service spins down after 15 minutes of inactivity. The first request after a cold start takes ~30 seconds to respond while the instance boots. Any jobs that were queued before the spin-down are picked up immediately once the worker restarts — nothing is lost because the queue lives in Postgres.
