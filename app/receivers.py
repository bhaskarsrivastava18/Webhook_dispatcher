import asyncio
import random

from fastapi import APIRouter, Response

router = APIRouter(prefix="/test/receiver", tags=["test-receivers"])


@router.post("/ok")
async def receiver_ok():
    return {"status": "ok"}


@router.post("/flaky")
async def receiver_flaky():
    """Returns 500 roughly half the time — good for watching retries."""
    if random.random() < 0.5:
        return Response(status_code=500)
    return {"status": "ok"}


@router.post("/rate-limited")
async def receiver_rate_limited():
    """Always returns 429 — job will retry 3 times then fail."""
    return Response(status_code=429)


@router.post("/slow")
async def receiver_slow():
    """Sleeps 10s — exceeds the 5s httpx timeout, so the worker sees a timeout error."""
    await asyncio.sleep(10)
    return {"status": "ok"}
