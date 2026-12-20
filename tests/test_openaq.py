from email.utils import formatdate

from caw.openaq import retry_seconds


def test_openaq_reset_header_accepts_documented_delta_example():
    assert retry_seconds({"x-ratelimit-reset": "60"}, attempt=0, now=1_800_000_000) == 60


def test_openaq_reset_header_accepts_absolute_unix_timestamp():
    assert retry_seconds({"x-ratelimit-reset": "1800000060"}, attempt=0, now=1_800_000_000) == 60


def test_retry_after_http_date_is_honored_over_backoff():
    now = 1_700_000_000
    assert retry_seconds({"Retry-After": formatdate(now + 30, usegmt=True)}, attempt=0, now=now) == 30


def test_invalid_reset_header_uses_bounded_backoff():
    assert retry_seconds({"x-ratelimit-reset": "unknown"}, attempt=2, now=1_800_000_000) == 20
