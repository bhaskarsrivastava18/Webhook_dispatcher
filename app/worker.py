import asyncio
import time
from datetime import datetime, timedelta

import httpx

from app.config import settings
from app.db import SessionLocal
from app.models import DeliveryAttempt, Job, JobStatus
from app.rate_limiter import consume


def reset_stuck_jobs() -> int:
    """On startup, reset jobs stuck in 'processing' so they get retried."""
    with SessionLocal() as db:
        stuck = db.query(Job).filter(Job.status == JobStatus.PROCESSING).all()
        for job in stuck:
            job.status = JobStatus.RETRYING
            job.updated_at = datetime.utcnow()
        db.commit()
        return len(stuck)


def _claim_due_jobs() -> list[dict]:
    """Mark due jobs as processing and return their data for delivery."""
    with SessionLocal() as db:
        now = datetime.utcnow()
        jobs = (
            db.query(Job)
            .filter(
                Job.status.in_([JobStatus.QUEUED, JobStatus.RETRYING]),
                Job.next_attempt_at <= now,
            )
            .limit(20)
            .all()
        )
        claimed = []
        for job in jobs:
            original_status = job.status
            job.status = JobStatus.PROCESSING
            job.updated_at = datetime.utcnow()
            claimed.append({
                "id": job.id,
                "destination_url": job.destination_url,
                "payload": job.payload,
                "original_status": original_status,
            })
        db.commit()
        return claimed


def _decide(
    status_code: int | None,
    error: str | None,
    attempt_number: int,
) -> tuple[str, int | None]:
    """
    Pure function: map an HTTP outcome + attempt count to a final decision.
    Returns (outcome, delay_seconds).
    outcome is "success" | "retrying" | "failed".
    delay_seconds is None for terminal outcomes.

    Retry conditions: 429, 5xx, or any network/timeout error.
    Non-retryable 4xx fails immediately — retrying a 400/401/403/404 won't help.
    """
    if status_code is not None and 200 <= status_code < 300:
        return "success", None

    if (
        status_code == 429
        or (status_code is not None and status_code >= 500)
        or error is not None
    ):
        if attempt_number > settings.max_retries:
            return "failed", None
        return "retrying", 2**attempt_number  # 2s, 4s, 8s

    return "failed", None  # non-retryable 4xx


def _apply_outcome(
    job_id: str,
    status_code: int | None,
    error: str | None,
    duration_ms: float,
) -> None:
    with SessionLocal() as db:
        job = db.query(Job).filter(Job.id == job_id).first()
        if not job:
            return

        attempt_number = job.attempts + 1
        job.attempts = attempt_number

        outcome, delay = _decide(status_code, error, attempt_number)

        if outcome == "success":
            job.status = JobStatus.SUCCESS
            job.last_error = None
        elif outcome == "retrying":
            job.status = JobStatus.RETRYING
            job.next_attempt_at = datetime.utcnow() + timedelta(seconds=delay)
            job.last_error = error or f"HTTP {status_code}"
        else:
            job.status = JobStatus.FAILED
            job.last_error = error or f"HTTP {status_code}"

        db.add(DeliveryAttempt(
            job_id=job_id,
            attempt_number=attempt_number,
            status_code=status_code,
            error=error,
            duration_ms=duration_ms,
            outcome=outcome,
        ))
        job.updated_at = datetime.utcnow()
        db.commit()


def _defer_job(job_id: str, original_status: str) -> None:
    """Put a rate-limited job back in the queue with a short delay."""
    with SessionLocal() as db:
        job = db.query(Job).filter(Job.id == job_id).first()
        if job:
            job.status = original_status
            job.next_attempt_at = datetime.utcnow() + timedelta(seconds=2)
            job.updated_at = datetime.utcnow()
            db.commit()


async def _deliver(job: dict) -> None:
    if not consume(job["destination_url"]):
        await asyncio.to_thread(_defer_job, job["id"], job["original_status"])
        return

    start = time.monotonic()
    status_code = None
    error = None

    try:
        async with httpx.AsyncClient(timeout=settings.request_timeout_seconds) as client:
            resp = await client.post(job["destination_url"], json=job["payload"])
            status_code = resp.status_code
    except httpx.TimeoutException:
        error = "timeout"
    except httpx.RequestError as e:
        error = str(e)

    duration_ms = (time.monotonic() - start) * 1000
    await asyncio.to_thread(_apply_outcome, job["id"], status_code, error, duration_ms)


async def worker_loop() -> None:
    while True:
        try:
            due = await asyncio.to_thread(_claim_due_jobs)
            if due:
                await asyncio.gather(*[_deliver(job) for job in due])
        except Exception as exc:
            print(f"[worker] unexpected error: {exc}")
        await asyncio.sleep(1)
