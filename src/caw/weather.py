"""Open-Meteo weather: reanalysis history for training, forecast for live use. No key. CC BY 4.0."""
from __future__ import annotations

import hashlib
import json
import time

import numpy as np
import pandas as pd
import requests

from .common import cache_dir, load_config, log, snapshot_dir, write_json

ARCHIVE = "https://archive-api.open-meteo.com/v1/archive"
FORECAST = "https://api.open-meteo.com/v1/forecast"
HIST_FORECAST = "https://historical-forecast-api.open-meteo.com/v1/forecast"
RENAME = {"temperature_2m": "temp", "relative_humidity_2m": "rh", "wind_speed_10m": "wind_speed",
          "wind_direction_10m": "wind_dir", "precipitation": "precip", "boundary_layer_height": "blh",
          "visibility": "vis"}
WEATHER_COLS = ["temp", "rh", "wind_speed", "wind_dir", "precip", "blh"]


def _get(url: str, params: dict, sleep_s: float, tries: int = 6) -> dict | list:
    key = hashlib.sha1((url + json.dumps(params, sort_keys=True)).encode()).hexdigest()
    cp = cache_dir() / "openmeteo" / f"{key}.json"
    cp.parent.mkdir(parents=True, exist_ok=True)
    live = "past_days" in params or "forecast_days" in params
    if cp.exists() and not live:
        return json.loads(cp.read_text())
    for a in range(tries):
        time.sleep(sleep_s)
        r = requests.get(url, params=params, timeout=90)
        if r.status_code == 200:
            data = r.json()
            if not live:
                cp.write_text(json.dumps(data))
            return data
        if r.status_code == 429:
            wait = min(120, 20 * (a + 1))
            log(f"open-meteo 429; sleeping {wait}s")
            time.sleep(wait)
            continue
        if r.status_code == 400:
            raise ValueError(r.text[:300])
        time.sleep(2 ** a)
    raise RuntimeError(f"open-meteo failed: {url}")


def _frame(block: dict, point_id: str) -> pd.DataFrame:
    h = block["hourly"]
    df = pd.DataFrame({"ts": pd.to_datetime(h["time"])})
    for k, v in h.items():
        if k != "time":
            df[RENAME.get(k, k)] = pd.to_numeric(pd.Series(v), errors="coerce").astype("float32")
    df.insert(0, "point_id", point_id)
    return df


def _daily(block: dict, point_id: str) -> pd.DataFrame:
    d = block.get("daily")
    if not d:
        return pd.DataFrame(columns=["point_id", "date", "sunrise", "sunset"])
    return pd.DataFrame({"point_id": point_id, "date": pd.to_datetime(d["time"]).date,
                         "sunrise": pd.to_datetime(d["sunrise"]), "sunset": pd.to_datetime(d["sunset"])})


def fetch_points(url: str, points: pd.DataFrame, start: str | None, end: str | None, hourly: list[str],
                 daily: bool, batch: int, sleep_s: float, extra: dict | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    hs, ds = [], []
    for i in range(0, len(points), batch):
        sub = points.iloc[i:i + batch]
        p = {"latitude": ",".join(f"{x:.4f}" for x in sub["lat"]), "longitude": ",".join(f"{x:.4f}" for x in sub["lon"]),
             "hourly": ",".join(hourly), "timezone": "Asia/Kolkata"}
        if daily:
            p["daily"] = "sunrise,sunset"
        if start:
            p["start_date"], p["end_date"] = start, end
        p.update(extra or {})
        data = _get(url, p, sleep_s)
        blocks = data if isinstance(data, list) else [data]
        for blk, pid in zip(blocks, sub["point_id"]):
            hs.append(_frame(blk, pid))
            if daily:
                ds.append(_daily(blk, pid))
    hdf = pd.concat(hs, ignore_index=True) if hs else pd.DataFrame()
    ddf = pd.concat(ds, ignore_index=True) if ds else pd.DataFrame()
    return hdf, ddf


def build_points(stations: pd.DataFrame, grounds: pd.DataFrame) -> pd.DataFrame:
    g = pd.DataFrame({"point_id": "g:" + grounds["ground_id"].astype(str), "lat": grounds["lat"], "lon": grounds["lon"]})
    s = pd.DataFrame({"point_id": "s:" + stations["location_id"].astype(str), "lat": stations["lat"], "lon": stations["lon"]})
    return pd.concat([g, s], ignore_index=True)


def fetch_history(points: pd.DataFrame, cfg: dict, start: str, end: str) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    w = cfg["weather"]
    chunks = pd.date_range(start, end, freq=f"{w['chunk_days']}D").to_list()
    chunks = [(c, min(c + pd.Timedelta(days=w["chunk_days"] - 1), pd.Timestamp(end))) for c in chunks]
    hs, ds = [], []
    for a, b in chunks:
        h, d = fetch_points(ARCHIVE, points, a.strftime("%Y-%m-%d"), b.strftime("%Y-%m-%d"), w["hourly"], True,
                            w["batch_points"], w["sleep_s"])
        hs.append(h); ds.append(d)
        log(f"weather archive {a.date()}..{b.date()} done")
    hist = pd.concat(hs, ignore_index=True)
    daily = pd.concat(ds, ignore_index=True)
    meta = {"has_blh": False, "blh_source": w["blh_source"]}
    if cfg["features"].get("use_blh") and w["blh_source"] != "none":
        url = HIST_FORECAST if w["blh_source"] == "historical_forecast" else ARCHIVE
        try:  # Some dates/endpoints may omit boundary-layer height; drop it consistently if unavailable.
            bs = []
            for a, b in chunks:
                h, _ = fetch_points(url, points, a.strftime("%Y-%m-%d"), b.strftime("%Y-%m-%d"),
                                    ["boundary_layer_height"], False, w["batch_points"], w["sleep_s"])
                bs.append(h)
            blh = pd.concat(bs, ignore_index=True)[["point_id", "ts", "blh"]]
            hist = hist.drop(columns=["blh"], errors="ignore").merge(blh, on=["point_id", "ts"], how="left")
            meta["has_blh"] = bool(hist["blh"].notna().mean() > 0.5)
        except Exception as e:
            log(f"boundary layer height unavailable ({e}); training without it")
    if "blh" not in hist:
        hist["blh"] = np.float32("nan")
    return hist, daily, meta


def fetch_recent(points: pd.DataFrame, cfg: dict, past_days: int = 5, forecast_days: int = 3, with_blh: bool = True):
    """Forecast endpoint: fills the last ~2 days the archive lacks, and the days ahead for live use."""
    w = cfg["weather"]
    hv = list(w["hourly"]) + (["boundary_layer_height"] if with_blh else []) + ["visibility"]
    return fetch_points(FORECAST, points, None, None, hv, True, w["batch_points"], 0.2,
                        {"past_days": past_days, "forecast_days": forecast_days})


def run(cfg: dict | None = None):
    cfg = cfg or load_config()
    from .grounds import load_grounds
    snap = snapshot_dir()
    st = pd.read_parquet(snap / "stations.parquet")
    gr = load_grounds(cfg, only_active=False)
    pts = build_points(st, gr)
    hourly = pd.read_parquet(snap / "hourly_pm25.parquet")
    start = hourly["ts"].min().strftime("%Y-%m-%d")
    end = hourly["ts"].max().strftime("%Y-%m-%d")
    hist, daily, meta = fetch_history(pts, cfg, start, end)
    rec, rec_daily = fetch_recent(pts, cfg, with_blh=meta["has_blh"] or cfg["weather"]["blh_source"] != "none")
    cols = ["point_id", "ts"] + WEATHER_COLS
    for df in (hist, rec):
        for c in WEATHER_COLS:
            if c not in df:
                df[c] = np.float32("nan")
    allw = pd.concat([hist[cols], rec[cols]], ignore_index=True).drop_duplicates(["point_id", "ts"], keep="first")
    # forecast rows fill only where the reanalysis has nothing. has_blh describes the HISTORY (what the model trains on).
    allw = allw.sort_values(["point_id", "ts"])
    allw.to_parquet(snap / "weather.parquet", index=False, compression="zstd")
    dd = pd.concat([daily, rec_daily], ignore_index=True).drop_duplicates(["point_id", "date"], keep="first")
    dd.to_parquet(snap / "daily.parquet", index=False)
    write_json(snap / "weather_meta.json", meta)
    log(f"weather: {len(allw):,} rows, points={allw['point_id'].nunique()}, meta={meta}")
