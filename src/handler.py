"""AWS Lambda entry points.

recommend_handler: Function URL for /api/meta, /api/recommend, /api/backtest (CORS is configured on the Function URL itself).
ingest_handler:    live-mode ingest. Called step by step by Step Functions (action fetch / validate / write) or all at once.
"""
from __future__ import annotations

import json
import mimetypes
import os
from pathlib import Path

_svc = None


def _service():
    global _svc
    if _svc is None:
        from caw.service import Service
        _svc = Service()
    return _svc


def _resp(code: int, body) -> dict:
    return {"statusCode": code, "headers": {"content-type": "application/json", "cache-control": "no-store"},
            "body": json.dumps(body, default=str)}


def _static(path: str) -> dict | None:
    files = {"/": "index.html", "/index.html": "index.html", "/style.css": "style.css",
             "/app.js": "app.js", "/config.js": "config.js"}
    name = files.get(path)
    if name is None:
        return None
    here = Path(__file__).resolve().parent
    web = here / "web"
    if not web.is_dir():  # source checkout; Lambda image copies web/ beside handler.py
        web = here.parent / "web"
    content_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
    return {"statusCode": 200, "headers": {"content-type": content_type, "cache-control": "public, max-age=300"},
            "body": (web / name).read_text(encoding="utf-8")}


def recommend_handler(event, context):
    path = (event.get("rawPath") or event.get("path") or "/").rstrip("/") or "/"
    q = event.get("queryStringParameters") or {}
    try:
        if path.endswith("/api/meta"):
            return _resp(200, _service().meta())
        if path.endswith("/api/recommend"):
            return _resp(200, _service().recommend(q))
        if path.endswith("/api/backtest"):
            return _resp(200, _service().backtest())
        if path.endswith("/api/health"):
            return _resp(200, {"ok": True})
        static = _static(path)
        if static is not None:
            return static
        return _resp(404, {"error": f"no route {path}"})
    except (ValueError, KeyError) as e:
        return _resp(400, {"error": str(e)})
    except FileNotFoundError as e:
        return _resp(404, {"error": str(e)})
    except Exception as e:  # keep the real reason visible in CloudWatch and to the caller
        print(f"unhandled: {e!r}")
        return _resp(500, {"error": "internal error", "detail": repr(e)})


def ingest_handler(event, context):
    import pandas as pd
    from caw import live
    from caw.common import load_config
    from caw.openaq import OpenAQClient
    from caw.service import resolve_snapshot

    cfg = load_config()
    action = (event or {}).get("action", "all")
    out = dict(event or {})
    if action in ("fetch", "all"):
        st = pd.read_parquet(resolve_snapshot() / "stations.parquet")
        client = OpenAQClient(live.get_openaq_key(), cache=__import__("pathlib").Path("/tmp/openaq"))
        if action == "fetch":
            # Fetch and validate each row in-process rather than returning up to
            # 59 readings as a Step Functions state payload.
            ok, bad = live.fetch_and_validate(client, st, cfg)
            out["items"], out["n_fetched"], out["n_valid"], out["n_dropped"] = ok, len(ok) + len(bad), len(ok), len(bad)
        else:
            out["items"] = live.fetch_latest(client, st)
            out["n_fetched"] = len(out["items"])
    if action in ("validate", "all"):
        ok, bad = live.validate(out.get("items", []), cfg)
        out["items"], out["n_valid"], out["n_dropped"] = ok, len(ok), len(bad)
    if action in ("write", "all"):
        out["n_written"] = live.write(out.get("items", []), live.table(os.environ.get(cfg["live"]["dynamodb_table_env"])))
        out.pop("items", None)
    return out
