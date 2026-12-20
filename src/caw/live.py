"""LIVE mode plumbing: ingest the latest OpenAQ reading per station into DynamoDB, and read it back."""
from __future__ import annotations

import os
from datetime import datetime, timezone
from decimal import Decimal

import numpy as np
import pandas as pd

from .common import PLACEHOLDER_KEYS, load_config, load_env, log
from .openaq import OpenAQClient, OpenAQError, is_pm25_units, utc_of


def get_openaq_key() -> str:
    load_env()
    key = os.environ.get("OPENAQ_API_KEY", "").strip()
    if key not in PLACEHOLDER_KEYS:
        return key
    # Lambda receives the parameter name from the template. Prefer resolving it
    # directly in Lambda so the execution role never needs ssm:GetParameter.
    param = os.environ.get("CAW_OPENAQ_KEY_PARAM")
    if param:
        import boto3
        r = boto3.client("ssm").get_parameter(Name=param, WithDecryption=True)
        return r["Parameter"]["Value"]
    raise RuntimeError("no OpenAQ key: set OPENAQ_API_KEY or CAW_OPENAQ_KEY_PARAM (SSM SecureString)")


def fetch_latest(client: OpenAQClient, stations: pd.DataFrame) -> list[dict]:
    """One call per station: /v3/locations/{id}/latest; select this station's PM2.5 sensor."""
    items, fetched = [], datetime.now(timezone.utc).isoformat()
    for r in stations.itertuples():
        try:
            data = client.get(f"/locations/{int(r.location_id)}/latest", use_cache=False)
        except OpenAQError as e:
            log(f"latest failed for {r.location_id}: {e}")
            continue
        for x in data.get("results", []):
            sid = x.get("sensorsId", x.get("sensors_id"))
            if sid is not None and int(sid) != int(r.sensor_id):
                continue
            units = (x.get("parameter") or {}).get("units")
            # Latest records in v3 may omit parameter metadata; in that case
            # sensor id matching is the reliable pollutant discriminator.
            if units is not None and not is_pm25_units(units):
                continue
            ts = utc_of(x.get("datetime"))
            if ts is None or x.get("value") is None:
                continue
            item = {"location_id": int(r.location_id), "value": float(x["value"]), "ts_utc": ts, "fetched_at": fetched}
            valid, _bad = validate([item], load_config())
            items.extend(valid)
            break
    return items


def fetch_and_validate(client: OpenAQClient, stations: pd.DataFrame, cfg: dict) -> tuple[list[dict], list[dict]]:
    """Fetch and validate each monitor independently so Step Functions payloads stay small."""
    ok, bad = [], []
    for r in stations.itertuples():
        try:
            data = client.get(f"/locations/{int(r.location_id)}/latest", use_cache=False)
        except OpenAQError as e:
            log(f"latest failed for {r.location_id}: {e}")
            continue
        item = None
        for x in data.get("results", []):
            sid = x.get("sensorsId", x.get("sensors_id"))
            if sid is not None and int(sid) != int(r.sensor_id):
                continue
            units = (x.get("parameter") or {}).get("units")
            if units is not None and not is_pm25_units(units):
                continue
            ts = utc_of(x.get("datetime"))
            if ts is not None and x.get("value") is not None:
                item = {"location_id": int(r.location_id), "value": float(x["value"]),
                        "ts_utc": ts, "fetched_at": datetime.now(timezone.utc).isoformat()}
                break
        if item is None:
            continue
        good, rejected = validate([item], cfg)
        ok.extend(good); bad.extend(rejected)
    return ok, bad


def validate(items: list[dict], cfg: dict, now: datetime | None = None) -> tuple[list[dict], list[dict]]:
    now = now or datetime.now(timezone.utc)
    ok, bad = [], []
    for it in items:
        try:
            ts = pd.Timestamp(it["ts_utc"])
            ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")
            v = float(it["value"])
        except Exception:
            bad.append({**it, "why": "unparseable"}); continue
        if not (cfg["cleaning"]["min_pm25"] < v <= cfg["cleaning"]["max_value"]):
            bad.append({**it, "why": "value out of range"}); continue
        if ts > pd.Timestamp(now) + pd.Timedelta(hours=1):
            bad.append({**it, "why": "timestamp in the future"}); continue
        ok.append({**it, "ts_utc": ts.isoformat()})
    return ok, bad


def table(name: str | None = None):
    import boto3
    return boto3.resource("dynamodb").Table(name or os.environ[load_config()["live"]["dynamodb_table_env"]])


def write(items: list[dict], tbl=None) -> int:
    tbl = tbl or table()
    with tbl.batch_writer() as bw:
        for it in items:
            bw.put_item(Item={"location_id": int(it["location_id"]), "last_value": Decimal(str(round(it["value"], 2))),
                              "last_ts": it["ts_utc"], "fetched_at": it["fetched_at"]})
    return len(items)


def read_readings(stations: pd.DataFrame, tbl=None, now: pd.Timestamp | None = None) -> tuple[pd.DataFrame, pd.Timestamp | None]:
    """Evidence frame (location_id, val, age_h, trend) for the station list, plus when the newest item was fetched."""
    tbl = tbl or table()
    rows, resp = [], tbl.scan()
    rows += resp["Items"]
    while "LastEvaluatedKey" in resp:
        resp = tbl.scan(ExclusiveStartKey=resp["LastEvaluatedKey"])
        rows += resp["Items"]
    now = now or pd.Timestamp.now(tz="UTC")
    by = {int(r["location_id"]): r for r in rows}
    out, newest = [], None
    for lid in stations["location_id"]:
        r = by.get(int(lid))
        if r is None:
            out.append((int(lid), np.nan, np.nan, np.nan)); continue
        ts = pd.Timestamp(r["last_ts"])
        age = max(0.0, (now - ts).total_seconds() / 3600.0)
        out.append((int(lid), float(r["last_value"]), age, np.nan))   # no trend in live mode; the model was trained with it masked
        f = pd.Timestamp(r["fetched_at"])
        newest = f if newest is None or f > newest else newest
    return pd.DataFrame(out, columns=["location_id", "val", "age_h", "trend"]), newest
