"""Discover PM2.5 stations in the bbox, keep the PM2.5 sensor per station, drop dead or short ones."""
from __future__ import annotations

import pandas as pd

from .common import load_config, log, snapshot_dir, write_json
from .openaq import OpenAQClient, is_pm25_units, utc_of


def _pm25_sensor(client: OpenAQClient, loc: dict, parameter_id: int):
    sensors = loc.get("sensors")
    if not sensors:  # list endpoint did not embed sensors
        sensors = client.get(f"/locations/{loc['id']}/sensors").get("results", [])
    for s in sensors:
        p = s.get("parameter") or {}
        if p.get("id") == parameter_id or p.get("name") == "pm25":
            if is_pm25_units(p.get("units")):
                return s["id"]
    return None


def discover(client: OpenAQClient, cfg: dict, now: pd.Timestamp | None = None) -> tuple[pd.DataFrame, dict]:
    now = now or pd.Timestamp.now(tz="UTC")
    r = cfg["region"]
    bbox = ",".join(str(x) for x in r["bbox"])
    rows, report = [], {"found": 0, "no_pm25_sensor": 0, "not_monitor": 0, "silent": 0, "short_history": 0}
    # These query fields match the v3 /locations schema; see data/openaq_v3_report.md.
    for loc in client.pages("/locations", {"bbox": bbox, "parameters_id": r["parameter_id"]},
                            limit=cfg["openaq"]["page_limit"]):
        report["found"] += 1
        if r.get("monitors_only") and loc.get("isMonitor") is False:
            report["not_monitor"] += 1
            continue
        sid = _pm25_sensor(client, loc, r["parameter_id"])
        if sid is None:
            report["no_pm25_sensor"] += 1
            continue
        coords = loc.get("coordinates") or {}
        rows.append({
            "location_id": int(loc["id"]), "sensor_id": int(sid), "name": loc.get("name") or f"location {loc['id']}",
            "lat": coords.get("latitude"), "lon": coords.get("longitude"),
            "provider": (loc.get("provider") or {}).get("name"),
            "datetime_first": utc_of(loc.get("datetimeFirst")), "datetime_last": utc_of(loc.get("datetimeLast")),
        })
    df = pd.DataFrame(rows)
    if df.empty:
        return df, report
    for c in ("datetime_first", "datetime_last"):
        df[c] = pd.to_datetime(df[c], utc=True)
    # Some locations have coordinates/sensors but no location-level date range.
    # NaT comparisons evaluate False, which otherwise lets these unusable rows
    # through both the silent and history filters.
    df = df.dropna(subset=["lat", "lon", "datetime_first", "datetime_last"])
    start = pd.Timestamp(cfg["window"]["start"], tz="UTC")
    silent = df["datetime_last"] < now - pd.Timedelta(days=cfg["stations"]["max_last_age_days"])
    report["silent"] = int(silent.sum())
    df = df[~silent]
    hist = (df["datetime_last"] - df["datetime_first"].clip(lower=start)).dt.days
    short = hist < cfg["stations"]["min_history_days"]
    report["short_history"] = int(short.sum())
    df = df[~short].sort_values("location_id").reset_index(drop=True)
    report["kept"] = int(len(df))
    return df, report


def run(cfg: dict | None = None):
    cfg = cfg or load_config()
    client = OpenAQClient(min_interval=cfg["openaq"]["rate_min_interval_s"])
    df, report = discover(client, cfg)
    log(f"stations: {report}")
    if df.empty:
        raise SystemExit("no stations found; check the key, bbox and parameter id")
    out = snapshot_dir() / "stations.parquet"
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out, index=False)
    write_json(snapshot_dir() / "stations_report.json", report)
    log(f"wrote {out} ({len(df)} stations)")
