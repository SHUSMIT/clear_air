"""SYNTHETIC test data in the exact schema of the real snapshot, so the whole stack can be exercised without a key or network.

This is NOT real air quality data. Stations are named SYN-xx, the provider column says 'synthetic', and the UI shows a banner.
Replace it with `make data` (real OpenAQ + Open-Meteo) before any real use. The raw table includes deliberate dirt
(outages, flat-lines, spikes, zero values, wrong units, a 15-minute source) so the cleaning code is exercised for real.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .clean import clean
from .common import load_config, log, snapshot_dir, write_json
from .geo import distance_matrix
from .grounds import load_grounds


def _ar1(rng, n, phi, sigma, shape_tail=()):
    e = rng.normal(0, sigma, (n,) + shape_tail)
    x = np.zeros_like(e)
    for t in range(1, n):
        x[t] = phi * x[t - 1] + e[t]
    return x


def make(cfg: dict | None = None, n_stations: int = 30, start="2025-10-01", end="2026-12-18 23:00", seed: int | None = None,
         out_dir=None):
    cfg = cfg or load_config()
    rng = np.random.default_rng(cfg["seed"] if seed is None else seed)
    snap = out_dir or snapshot_dir()
    snap.mkdir(parents=True, exist_ok=True)
    ts = pd.date_range(start, end, freq="h")
    T = len(ts)
    hod = ts.hour.to_numpy()
    doy = ts.dayofyear.to_numpy()
    grounds = load_grounds(cfg, only_active=False)

    # ---- stations: a dense urban core, plus two stations deliberately next to grounds, none in the far north or east
    lat = rng.uniform(28.38, 28.80, n_stations)
    lon = rng.uniform(76.97, 77.45, n_stations)
    g1, g4 = grounds.iloc[0], grounds.iloc[3]
    lat[0], lon[0] = g1.lat + 0.006, g1.lon + 0.004       # about 0.8 km from the first ground
    lat[1], lon[1] = g4.lat - 0.010, g4.lon + 0.006       # about 1.3 km from the fourth
    ids = 7000 + np.arange(n_stations) * 7
    stations = pd.DataFrame({"location_id": ids, "sensor_id": ids + 100000, "name": [f"SYN-{i + 1:02d}" for i in range(n_stations)],
                             "lat": lat, "lon": lon, "provider": "synthetic",
                             "datetime_first": pd.Timestamp(start, tz="UTC"), "datetime_last": pd.Timestamp(end, tz="UTC")})

    # ---- regional weather
    day = (ts.normalize() - ts[0].normalize()).days.to_numpy()
    nd = day.max() + 1
    d_ws = _ar1(rng, nd, 0.7, 0.35)[day]
    d_rh = _ar1(rng, nd, 0.8, 6)[day]
    d_blh = _ar1(rng, nd, 0.75, 0.3)[day]
    season = np.cos((doy - 355) / 365.25 * 2 * np.pi)          # +1 at the winter solstice
    ws = np.clip(np.exp(np.log(7) + 0.35 * d_ws + 0.25 * np.sin((hod - 9) / 24 * 2 * np.pi) - 0.15 * season + rng.normal(0, .1, T)), 0.5, 40)
    daylight = np.clip(np.sin((hod - 6) / 12 * np.pi), 0, None)
    blh = np.clip(np.exp(np.log(250) + 0.4 * d_blh - 0.35 * season) * (0.35 + 2.2 * daylight) * (1 + rng.normal(0, .05, T)), 40, 3000)
    temp = 24 - 11 * season + 7 * np.sin((hod - 9) / 24 * 2 * np.pi) + rng.normal(0, .6, T)
    rh = np.clip(62 + 14 * season + d_rh - 14 * np.sin((hod - 9) / 24 * 2 * np.pi) + rng.normal(0, 2, T), 15, 100)
    wdir = (180 + 120 * np.sin(day / 6.0) + rng.normal(0, 25, T)) % 360
    monsoon = (ts.month.to_numpy() >= 7) & (ts.month.to_numpy() <= 9)
    rain_day = rng.random(nd) < np.where(monsoon[np.searchsorted(day, np.arange(nd))], 0.35, 0.03)
    precip = np.where(rain_day[day] & (rng.random(T) < 0.25), rng.exponential(1.8, T), 0.0)
    wash = pd.Series(precip > 0.2).astype(float).ewm(halflife=8).mean().to_numpy()

    # ---- regional PM and spatial structure
    regional = (np.log(38) + 0.72 * season - 0.55 * (np.log(ws) - np.log(7)) - 0.45 * (np.log(blh) - np.log(500)) * (0.5 + 0.5 * season)
                + 0.012 * (rh - 60) - 1.1 * wash + 0.18 * np.cos((hod - 9) / 12 * 2 * np.pi) + _ar1(rng, T, 0.985, 0.045))
    centres = np.column_stack([rng.uniform(28.45, 28.75, 4), rng.uniform(77.0, 77.4, 4)])
    modes = _ar1(rng, T, 0.96, 0.07, (4,))
    Dc = distance_matrix(lat, lon, centres[:, 0], centres[:, 1])
    load = np.exp(-(Dc ** 2) / (2 * 9.0 ** 2)) - 0.35
    hot = np.column_stack([rng.uniform(28.5, 28.75, 3), rng.uniform(77.0, 77.35, 3)])
    static = (0.35 * np.exp(-(distance_matrix(lat, lon, hot[:, 0], hot[:, 1]) ** 2) / (2 * 10.0 ** 2))).sum(1) + rng.normal(0, 0.08, n_stations)
    logpm = regional[:, None] + static[None, :] + modes @ load.T + _ar1(rng, T, 0.7, 0.05, (n_stations,))
    raw_pm = 3.0 + np.exp(logpm)
    pm = raw_pm / (1 + raw_pm / 1100.0)          # soft ceiling, so no long runs of an identical clipped value

    # ---- weather per point (regional plus a small local part)
    pts = pd.concat([pd.DataFrame({"point_id": "g:" + grounds["ground_id"], "lat": grounds["lat"], "lon": grounds["lon"]}),
                     pd.DataFrame({"point_id": "s:" + stations["location_id"].astype(str), "lat": lat, "lon": lon})], ignore_index=True)
    wparts = []
    for _, p in pts.iterrows():
        f = 1 + rng.normal(0, 0.05)
        wparts.append(pd.DataFrame({"point_id": p.point_id, "ts": ts, "temp": (temp + rng.normal(0, .3, T)).astype("float32"),
                                    "rh": np.clip(rh + rng.normal(0, 1, T), 5, 100).astype("float32"),
                                    "wind_speed": (ws * f * (1 + rng.normal(0, .03, T))).astype("float32"),
                                    "wind_dir": ((wdir + rng.normal(0, 5, T)) % 360).astype("float32"),
                                    "precip": precip.astype("float32"), "blh": (blh * f).astype("float32")}))
    weather = pd.concat(wparts, ignore_index=True)

    # ---- raw table with dirt, then through the real cleaning code
    raw_parts = []
    ts_utc = (ts - pd.Timedelta(hours=5, minutes=30)).tz_localize("UTC")
    subhourly = {ids[2], ids[3]}
    for j, loc in enumerate(ids):
        v = pm[:, j].copy()
        keep = np.ones(T, bool)
        for _ in range(4):                                         # short outages
            a = rng.integers(0, T - 60); keep[a:a + int(rng.geometric(1 / 20))] = False
        for _ in range(2):                                         # multi-day outages
            a = rng.integers(0, T - 200); keep[a:a + int(rng.integers(60, 130))] = False
        for _ in range(2):                                         # flat-lines
            a = rng.integers(0, T - 30); L = int(rng.integers(7, 14)); v[a:a + L] = v[a]
        for a in rng.integers(5, T - 5, 3):                        # spikes
            v[a] = 950
        z = rng.integers(0, T, 4); v[z] = 0.0                      # zero readings
        df = pd.DataFrame({"location_id": loc, "ts_utc": ts_utc, "units": "\u00b5g/m\u00b3", "value": v})[keep]
        bad = rng.integers(0, len(df), 5); df.iloc[bad, df.columns.get_loc("units")] = "ppm"
        if loc in subhourly:
            q = []
            for m in (0, 15, 30, 45):
                x = df.copy(); x["ts_utc"] = x["ts_utc"] + pd.Timedelta(minutes=m); x["value"] = x["value"] * (1 + rng.normal(0, .02, len(x)))
                q.append(x)
            df = pd.concat(q)
            df = df[rng.random(len(df)) > 0.04]                    # a few missing quarters
        raw_parts.append(df)
    raw = pd.concat(raw_parts, ignore_index=True)
    hourly, counters = clean(raw, stations, cfg)

    stations.to_parquet(snap / "stations.parquet", index=False)
    hourly.to_parquet(snap / "hourly_pm25.parquet", index=False, compression="zstd")
    weather.to_parquet(snap / "weather.parquet", index=False, compression="zstd")
    write_json(snap / "clean_log.json", counters)
    write_json(snap / "weather_meta.json", {"has_blh": True, "blh_source": "synthetic"})
    write_json(snap / "snapshot_meta.json", {"source": "synthetic", "note": "SYNTHETIC TEST DATA, not real air quality"})
    log(f"synthetic snapshot written to {snap}: {len(stations)} stations, {len(hourly):,} hourly rows, clean log {counters}")
    return stations, hourly, weather


def run(cfg: dict | None = None, n_stations: int = 30):
    make(cfg, n_stations)
