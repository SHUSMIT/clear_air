"""Minimal OpenAQ v3 client: key header, rate limit, retry with backoff, on-disk cache."""
from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import requests

from .common import cache_dir, log, openaq_key

BASE = "https://api.openaq.org/v3"


class OpenAQError(RuntimeError):
    pass


def retry_seconds(headers: dict, attempt: int, now: float | None = None) -> float:
    """Honor Retry-After and OpenAQ reset headers in either delta or timestamp form."""
    now = time.time() if now is None else now
    delays = [min(60.0, 5.0 * 2 ** attempt)]
    raw_retry = headers.get("Retry-After")
    if raw_retry:
        try:
            delays.append(max(0.0, float(raw_retry)))
        except ValueError:
            try:
                until = parsedate_to_datetime(raw_retry).timestamp()
                delays.append(max(0.0, until - now))
            except (TypeError, ValueError, OverflowError):
                try:
                    parsed = datetime.fromisoformat(raw_retry.replace("Z", "+00:00"))
                    if parsed.tzinfo is None:
                        parsed = parsed.replace(tzinfo=timezone.utc)
                    until = parsed.timestamp()
                    delays.append(max(0.0, until - now))
                except (TypeError, ValueError, OverflowError):
                    pass
    raw_reset = headers.get("x-ratelimit-reset")
    if raw_reset:
        try:
            reset = float(raw_reset)
            delays.append(max(0.0, reset - now if reset > now else reset))
        except ValueError:
            try:
                until = parsedate_to_datetime(raw_reset).timestamp()
                delays.append(max(0.0, until - now))
            except (TypeError, ValueError, OverflowError):
                try:
                    parsed = datetime.fromisoformat(raw_reset.replace("Z", "+00:00"))
                    if parsed.tzinfo is None:
                        parsed = parsed.replace(tzinfo=timezone.utc)
                    until = parsed.timestamp()
                    delays.append(max(0.0, until - now))
                except (TypeError, ValueError, OverflowError):
                    pass
    return min(3600.0, max(delays))


class OpenAQClient:
    def __init__(self, api_key: str | None = None, min_interval: float = 1.85, cache: Path | None = None,
                 session: requests.Session | None = None):
        self.key = api_key or openaq_key()
        self.min_interval = min_interval
        self.cache = cache or (cache_dir() / "openaq")
        self.cache.mkdir(parents=True, exist_ok=True)
        self.session = session or requests.Session()
        self.session.headers.update({"X-API-Key": self.key, "Accept": "application/json"})
        self._last = 0.0

    def _wait(self):
        dt = time.monotonic() - self._last
        if dt < self.min_interval:
            time.sleep(self.min_interval - dt)
        self._last = time.monotonic()

    def get(self, path: str, params: dict | None = None, use_cache: bool = True, retries: int = 6) -> dict:
        params = {k: v for k, v in (params or {}).items() if v is not None}
        ck = hashlib.sha1((path + json.dumps(params, sort_keys=True)).encode()).hexdigest()
        cp = self.cache / f"{ck}.json"
        if use_cache and cp.exists():
            return json.loads(cp.read_text())
        url = BASE + path
        for attempt in range(retries):
            self._wait()
            try:
                r = self.session.get(url, params=params, timeout=60)
            except requests.RequestException as e:
                wait = 2 ** attempt
                log(f"openaq network error {e!r}; retry in {wait}s")
                time.sleep(wait)
                continue
            if r.status_code == 200:
                data = r.json()
                if use_cache:
                    cp.write_text(json.dumps(data))
                return data
            if r.status_code == 401:
                raise OpenAQError("401 from OpenAQ: the API key is missing or wrong (check .env)")
            if r.status_code == 429:
                wait = retry_seconds(r.headers, attempt)
                log(f"openaq 429 rate limited; sleeping {wait:.0f}s")
                time.sleep(wait)
                continue
            if r.status_code >= 500:
                wait = 2 ** attempt
                log(f"openaq {r.status_code}; retry in {wait}s")
                time.sleep(wait)
                continue
            raise OpenAQError(f"{r.status_code} for {url} {params}: {r.text[:300]}")
        raise OpenAQError(f"gave up after {retries} tries: {url} {params}")

    def pages(self, path: str, params: dict | None = None, limit: int = 1000, use_cache: bool = True, max_pages: int = 200):
        """Yield result rows across pages until a short page comes back."""
        params = dict(params or {})
        params["limit"] = limit
        for page in range(1, max_pages + 1):
            params["page"] = page
            data = self.get(path, params, use_cache=use_cache)
            rows = data.get("results", [])
            yield from rows
            if len(rows) < limit:
                break


def utc_of(node) -> str | None:
    """OpenAQ timestamps arrive as {'utc': ..., 'local': ...}."""
    if isinstance(node, dict):
        return node.get("utc") or node.get("local")
    return node


def is_pm25_units(units: str | None) -> bool:
    if not units:
        return False
    u = units.lower().replace("\u03bc", "\u00b5")  # Greek mu -> micro sign
    return u.startswith("\u00b5g")
