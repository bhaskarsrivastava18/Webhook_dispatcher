from app.worker import _decide


# ── success ──────────────────────────────────────────────────────────────────

def test_2xx_is_success():
    for code in [200, 201, 204]:
        outcome, delay = _decide(code, None, attempt_number=1)
        assert outcome == "success"
        assert delay is None


# ── retryable failures ────────────────────────────────────────────────────────

def test_5xx_retries_with_exponential_backoff():
    assert _decide(500, None, 1) == ("retrying", 2)   # 2^1
    assert _decide(500, None, 2) == ("retrying", 4)   # 2^2
    assert _decide(500, None, 3) == ("retrying", 8)   # 2^3


def test_429_retries():
    outcome, delay = _decide(429, None, attempt_number=1)
    assert outcome == "retrying"
    assert delay == 2


def test_timeout_retries():
    outcome, delay = _decide(None, "timeout", attempt_number=1)
    assert outcome == "retrying"


def test_network_error_retries():
    outcome, delay = _decide(None, "connection refused", attempt_number=1)
    assert outcome == "retrying"


# ── exhausted retries ─────────────────────────────────────────────────────────

def test_5xx_fails_after_max_retries():
    # max_retries=3 → attempt 4 is the last allowed; attempt 5 would exceed it
    outcome, delay = _decide(500, None, attempt_number=4)
    assert outcome == "failed"
    assert delay is None


def test_timeout_fails_after_max_retries():
    outcome, delay = _decide(None, "timeout", attempt_number=4)
    assert outcome == "failed"
    assert delay is None


# ── non-retryable 4xx ────────────────────────────────────────────────────────

def test_4xx_fails_immediately():
    for code in [400, 401, 403, 404, 422]:
        outcome, delay = _decide(code, None, attempt_number=1)
        assert outcome == "failed", f"expected failed for HTTP {code}"
        assert delay is None


# ── backoff sequence ──────────────────────────────────────────────────────────

def test_backoff_sequence_doubles():
    delays = [_decide(500, None, n)[1] for n in range(1, 4)]
    assert delays == [2, 4, 8]
