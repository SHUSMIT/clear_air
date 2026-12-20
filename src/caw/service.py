"""Loads a snapshot once and answers the three API questions. Used by the local FastAPI app and by the Lambda handler."""
from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from . import model as M
from .common import load_config, parse_asof, read_json, snapshot_dir
from .features import Panel, WeatherTable, build_panel
from .grounds import load_grounds
from .recommend import evidence_from_panel, recommend

SNAPSHOT_FILES = ["stations.parquet", "hourly_pm25.parquet", "weather.parquet", "daily.parquet", "grounds.csv",
                  "model_meta.json", "moments.json", "backtest.json", "snapshot_meta.json", "weather_meta.json",
                  "grounds_report.md", "stations_report.json", "clean_log.json", "manifest.json",
                  "model_q10.txt", "model_q50.txt", "model_q90.txt"] + [
    f"model_{family}_{name}.{M.EXTENSIONS[family]}" for family in M.FAMILIES for name in M.ALPHAS]


def resolve_snapshot(src: str | None = None) -> Path:
    """A local directory, or s3://bucket/prefix which is copied to /tmp once per cold start."""
    src = src or os.environ.get("CAW_SNAPSHOT_S3") or str(snapshot_dir())
    if not src.startswith("s3://"):
        return Path(src)
    import boto3
    bucket, _, prefix = src[5:].partition("/")
    dest = Path(os.environ.get("CAW_SNAPSHOT_CACHE", "/tmp/caw_snapshot"))
    dest.mkdir(parents=True, exist_ok=True)
    s3 = boto3.client("s3")
    for name in SNAPSHOT_FILES:
        key = f"{prefix.rstrip('/')}/{name}".lstrip("/")
        try:
            s3.download_file(bucket, key, str(dest / name))
        except Exception as e:  # optional files are simply absent
            if name in ("stations.parquet", "hourly_pm25.parquet", "weather.parquet", "model_meta.json", "grounds.csv"):
                raise RuntimeError(f"required snapshot file missing in s3://{bucket}/{key}: {e}")
    os.environ["CAW_SNAPSHOT_DIR"] = str(dest)
    return dest


@dataclass
class Context:
    cfg: dict
    dir: Path
    stations: pd.DataFrame
    grounds: pd.DataFrame
    panel: Panel
    wt: WeatherTable
    daily: pd.DataFrame | None
    models: dict
    meta: dict
    moments: list
    backtest: dict | None
    snap_meta: dict

    @property
    def synthetic(self) -> bool:
        return self.snap_meta.get("source") == "synthetic"


def load_context(snap: Path | None = None, cfg: dict | None = None) -> Context:
    cfg = cfg or load_config()
    snap = Path(snap) if snap else snapshot_dir()
    os.environ.setdefault("CAW_SNAPSHOT_DIR", str(snap))
    st = pd.read_parquet(snap / "stations.parquet")
    hourly = pd.read_parquet(snap / "hourly_pm25.parquet")
    weather = pd.read_parquet(snap / "weather.parquet")
    panel = build_panel(hourly, st)
    stations = st.set_index("location_id").loc[panel.ids].reset_index()
    models, meta = M.load(snap)
    daily = pd.read_parquet(snap / "daily.parquet") if (snap / "daily.parquet").exists() else None
    if daily is not None and "date" in daily:
        daily["date"] = pd.to_datetime(daily["date"]).dt.date
    rj = lambda n, d: read_json(snap / n) if (snap / n).exists() else d  # noqa: E731
    return Context(cfg, snap, stations, load_grounds(cfg), panel, WeatherTable(weather), daily, models, meta,
                   rj("moments.json", []), rj("backtest.json", None), rj("snapshot_meta.json", {"source": "openaq"}))


def parse_list(v) -> list[str]:
    if v is None or v == "":
        return []
    if isinstance(v, (list, tuple)):
        return [str(x) for x in v]
    return [x.strip() for x in str(v).split(",") if x.strip()]


class Service:
    def __init__(self, snapshot: str | None = None, cfg: dict | None = None):
        self.cfg = cfg or load_config()
        self.ctx = load_context(resolve_snapshot(snapshot), self.cfg)
        self._live_wx = None

    # ---- meta
    def meta(self) -> dict:
        c = self.ctx
        p = c.panel
        live = bool(os.environ.get(self.cfg["live"]["dynamodb_table_env"]))
        return {"name": "Clear Air Window", "source": c.snap_meta.get("source", "openaq"), "synthetic": c.synthetic,
                "snapshot_window": [str(p.ts[0]), str(p.ts[-1])], "n_stations": int(p.S), "live_available": live,
                "moments": c.moments, "slots": self.cfg["slots"], "minutes_options": self.cfg["practice_minutes_options"],
                "policy": self.cfg["policy"],
                "grounds": [{"ground_id": g.ground_id, "name": g.name, "campus": g.campus, "city": g.city, "lat": float(g.lat),
                             "lon": float(g.lon)} for g in c.grounds.itertuples()],
                "stations": [{"location_id": int(s.location_id), "name": s.name, "lat": float(s.lat), "lon": float(s.lon)}
                             for s in c.stations.itertuples()],
                "has_backtest": c.backtest is not None, "calibration_factor": c.meta.get("calibration_factor"),
                "staleness_delay": c.meta.get("staleness_delay")}

    def backtest(self) -> dict:
        if self.ctx.backtest is None:
            raise FileNotFoundError("no backtest.json in the snapshot; run `make snapshot`")
        # Family scores and weights stay in the local snapshot for evaluation;
        # the public dashboard API only needs the presentation metrics.
        presentation = dict(self.ctx.backtest)
        presentation.pop("model_comparison", None)
        return {"synthetic": self.ctx.synthetic, **presentation}

    # ---- recommend
    def recommend(self, q: dict) -> dict:
        c = self.ctx
        mode = (q.get("mode") or "replay").lower()
        minutes = int(q["minutes"]) if q.get("minutes") else None
        hide_n, hide_s = parse_list(q.get("hide_nearest")), parse_list(q.get("hide_station"))
        if mode == "live":
            return self._live(minutes, hide_n, hide_s)
        asof = self._asof(q)
        lo, hi = c.panel.ts[96], c.panel.ts[-1] + pd.Timedelta(hours=1)
        if not (lo <= asof <= hi):
            raise ValueError(f"asof {asof} is outside the snapshot window {lo} to {hi}")
        readings = evidence_from_panel(c.panel, asof, self.cfg["features"]["max_age_h"])
        out = recommend(asof, c.grounds, c.stations, readings, c.wt, c.models, c.meta, self.cfg, minutes=minutes,
                        hide_nearest=hide_n, hide_stations=hide_s, daily=c.daily,
                        mode={"kind": "REPLAY", "label": f"REPLAY (snapshot, {asof:%Y-%m-%d %H:%M})", "synthetic": c.synthetic,
                              "weather": "reanalysis stands in for the forecast in replay"})
        return out

    def _asof(self, q) -> pd.Timestamp:
        c = self.ctx
        if q.get("moment"):
            m = next((m for m in c.moments if m["id"] == q["moment"]), None)
            if not m:
                raise ValueError(f"unknown moment {q['moment']}")
            return parse_asof(m["asof"])
        if q.get("asof"):
            return parse_asof(q["asof"])
        if c.moments:
            return parse_asof(c.moments[0]["asof"])
        return c.panel.ts[-1] - pd.Timedelta(days=2)

    def _live(self, minutes, hide_n, hide_s) -> dict:
        from . import live as L
        from .weather import build_points, fetch_recent, WEATHER_COLS
        c = self.ctx
        if not os.environ.get(self.cfg["live"]["dynamodb_table_env"]):
            raise ValueError("live mode is not configured (CAW_LIVE_TABLE unset)")
        now = pd.Timestamp.now(tz="Asia/Kolkata").tz_localize(None)
        readings, newest = L.read_readings(c.stations)
        if self._live_wx is None or time.time() - self._live_wx[0] > 900:
            pts = build_points(c.stations.iloc[0:0], c.grounds)
            h, _ = fetch_recent(pts, self.cfg, with_blh=c.meta["use_blh"])
            self._live_wx = (time.time(), WeatherTable(h[["point_id", "ts"] + [x for x in WEATHER_COLS if x in h]]), h)
        _, wt, h = self._live_wx
        vis = None
        if "vis" in h:
            def vis(gid, hours):
                d = h[(h["point_id"] == f"g:{gid}") & (h["ts"].isin(hours))]["vis"]
                return float(d.min()) if len(d) and d.notna().any() else None
        ago = "unknown" if newest is None else f"{int((pd.Timestamp.now(tz='UTC') - newest).total_seconds() // 60)} min ago"
        return recommend(now, c.grounds, c.stations, readings, wt, c.models, c.meta, self.cfg, minutes=minutes,
                         hide_nearest=hide_n, hide_stations=hide_s, daily=None, visibility=vis,
                         mode={"kind": "LIVE", "label": f"LIVE (updated {ago})", "synthetic": False})
