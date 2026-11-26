from app.rate_limiter import CAPACITY, _buckets, consume

URL = "https://rate-limiter-test.example.com/hook"


def setup_function():
    _buckets.clear()


def test_allows_requests_up_to_capacity():
    for _ in range(CAPACITY):
        assert consume(URL) is True


def test_blocks_when_bucket_empty():
    for _ in range(CAPACITY):
        consume(URL)
    assert consume(URL) is False


def test_different_domains_have_independent_buckets():
    url_a = "https://domain-a.example.com/hook"
    url_b = "https://domain-b.example.com/hook"

    for _ in range(CAPACITY):
        consume(url_a)

    # domain-a is empty, domain-b should still be full
    assert consume(url_a) is False
    assert consume(url_b) is True
