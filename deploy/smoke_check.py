"""Verify the public API and static dashboard after deployment."""
from __future__ import annotations

import json
import sys
from urllib.request import urlopen


def get(url: str) -> tuple[object, str]:
    with urlopen(url, timeout=45) as response:
        content_type = response.headers.get("content-type", "")
        body = response.read()
    if "json" in content_type:
        return json.loads(body), content_type
    return body.decode("utf-8", errors="replace"), content_type


def main(api: str, ui: str) -> None:
    api, ui = api.rstrip("/"), ui.rstrip("/")
    health, _ = get(f"{api}/api/health")
    assert health.get("ok") is True, f"API health check failed: {health}"
    meta, _ = get(f"{api}/api/meta")
    assert meta.get("source") == "openaq", f"Expected real OpenAQ snapshot: {meta.get('source')}"
    assert meta.get("n_stations", 0) >= 1, "API returned no stations"
    bt, _ = get(f"{api}/api/backtest")
    assert not bt.get("synthetic", True), "Backtest is marked synthetic"
    assert bt.get("notes", {}).get("n_rows", 0) > 0, "Backtest returned no held-out evaluation rows"
    rows, _ = get(f"{api}/api/recommend?moment=smog")
    assert rows.get("rows"), "Recommendation endpoint returned no rows"
    html, _ = get(ui)
    assert "Clear Air Window" in html, "Static UI did not return the dashboard"
    config, _ = get(f"{ui}/config.js")
    assert 'window.CAW_API_BASE = ""' in config or api in config, "UI config points to a different API"
    css, _ = get(f"{ui}/style.css")
    js, _ = get(f"{ui}/app.js")
    assert "#map" in css and "api/recommend" in js, "Dashboard assets are missing"
    print(f"API health: ok; source={meta['source']}; stations={meta['n_stations']}")
    print(f"API backtest: real data; held-out rows={bt['notes']['n_rows']}")
    print(f"Recommendation: {len(rows['rows'])} rows")
    print(f"UI: HTML, CSS and JavaScript served from the same Function URL: {ui}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: python deploy/smoke_check.py <api-url> <ui-url>")
    main(sys.argv[1], sys.argv[2])
