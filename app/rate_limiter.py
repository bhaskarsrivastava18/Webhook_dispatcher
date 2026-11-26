import time
from urllib.parse import urlparse

_buckets: dict[str, dict] = {}

CAPACITY = 10       # max tokens per domain
REFILL_RATE = 10    # tokens added per second


def _domain(url: str) -> str:
    return urlparse(url).netloc


def consume(url: str) -> bool:
    """
    Try to take one token for the destination domain.
    Returns True  → token available, proceed with delivery.
    Returns False → bucket empty, caller should defer the job.
    """
    domain = _domain(url)
    now = time.monotonic()

    if domain not in _buckets:
        _buckets[domain] = {"tokens": float(CAPACITY), "last_refill": now}

    bucket = _buckets[domain]

    elapsed = now - bucket["last_refill"]
    bucket["tokens"] = min(CAPACITY, bucket["tokens"] + elapsed * REFILL_RATE)
    bucket["last_refill"] = now

    if bucket["tokens"] >= 1:
        bucket["tokens"] -= 1
        return True

    return False
