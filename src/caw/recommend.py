"""recommend(): one pure function. Same inputs give identical JSON. No I/O, no clock, no randomness."""
from __future__ import annotations

from datetime import timedelta

import numpy as np
import pandas as pd

from . import naqi
from .features import WX_RAW, WeatherTable, assemble, neighbour_block
from .geo import haversine_km
from .model import apply_calibration, predict_log
from .sun import sunrise_sunset


def evidence_from_panel(panel, asof: pd.Timestamp, max_age: float) -> pd.DataFrame:
    """Replay mode: what each station had reported by `asof`. A reading for hour H is known from H+1."""
    ti = int(panel.ts.searchsorted(asof.floor("h"), side="right")) - 1
    rows = []
    for j in range(panel.S):
        li = int(panel.lastidx[ti, j]) if 0 <= ti < panel.T else -1
        if li < 0:
            rows.append((int(panel.ids[j]), np.nan, np.nan, np.nan, None))
            continue
        age = ti - li - 1 + (asof - asof.floor("h")).total_seconds() / 3600.0
        v = float(panel.vals[li, j])
        v3 = float(panel.vals[li - 3, j]) if li >= 3 else np.nan
        rows.append((int(panel.ids[j]), v, age if age <= max_age else np.nan, v - v3 if v3 == v3 else np.nan,
                     str(panel.ts[li] + pd.Timedelta(hours=1))))
    return pd.DataFrame(rows, columns=["location_id", "val", "age_h", "trend", "reported_through"])


def _slot_hours(start: pd.Timestamp, end: pd.Timestamp) -> list[pd.Timestamp]:
    out, h = [], start.floor("h")
    while h <= end:
        if start <= h + pd.Timedelta(minutes=30) <= end:
            out.append(h)
        h += pd.Timedelta(hours=1)
    return out


def _sun(date, lat, lon, daily: pd.DataFrame | None, pid: str):
    if daily is not None and len(daily):
        r = daily[(daily["point_id"] == pid) & (daily["date"] == date)]
        if len(r):
            return pd.Timestamp(r.iloc[0]["sunrise"]), pd.Timestamp(r.iloc[0]["sunset"])
    a, b = sunrise_sunset(date, lat, lon)
    return (pd.Timestamp(a) if a else None), (pd.Timestamp(b) if b else None)


def plan_slots(asof: pd.Timestamp, ground, cfg: dict, minutes: int | None, daily) -> list[dict]:
    issue = asof.floor("h")
    out = []
    for day_off in (0, 1):
        day = (issue + pd.Timedelta(days=day_off)).date()
        sr, ss = _sun(day, float(ground.lat), float(ground.lon), daily, f"g:{ground.ground_id}")
        for s in cfg["slots"]:
            hh, mm = map(int, s["start"].split(":"))
            start = pd.Timestamp(day) + pd.Timedelta(hours=hh, minutes=mm)
            end = start + pd.Timedelta(minutes=int(minutes or s["minutes"]))
            if sr is not None:
                start = max(start, sr)
            if ss is not None:
                end = min(end, ss)
            if end - start < pd.Timedelta(minutes=30):
                continue
            hours = [h for h in _slot_hours(start, end) if h >= issue and (h - issue) <= pd.Timedelta(hours=cfg["features"]["horizon_max"])]
            if not hours:
                continue
            out.append({"name": s["name"], "date": str(day), "start": start, "end": end, "hours": hours})
    return out


def _predict_hours(dist_row, ev, hours, issue, ground_pid, wt: WeatherTable, models, meta, cfg, hide_mask):
    k = meta["k"]
    nh = len(hours)
    D = np.tile(np.where(hide_mask, np.inf, dist_row)[None, :], (nh, 1))
    VAL = np.tile(ev["val"][None, :], (nh, 1))
    AGE = np.tile(ev["age_h"][None, :], (nh, 1))
    TR = np.tile(ev["trend"][None, :], (nh, 1))
    nb = neighbour_block(D, VAL, AGE, TR, k, cfg["features"]["max_age_h"])
    h = np.array([(x - issue) / pd.Timedelta(hours=1) for x in hours], dtype="float64")
    pidx = wt.idx([ground_pid] * nh) if wt is not None else np.full(nh, -1)
    wx = wt.get(pidx, pd.DatetimeIndex(hours)) if wt is not None else np.full((nh, len(WX_RAW)), np.nan, np.float32)
    X = assemble(nb, wx, pd.DatetimeIndex(hours), h, k, meta["use_blh"])
    base = np.log1p(np.where(np.isfinite(nb["idw"]), nb["idw"], 0.0))
    if meta.get("estimator", "lgbm") in ("lgbm", "ensemble") and models:
        q = predict_log(models, X, meta["feature_names"], meta.get("ensemble_weights"))
        c = apply_calibration(q, base, meta["calibration_factor"])
        lo, med, hi = c["q10"], c["q50"], c["q90"]
    else:  # plain IDW with an empirical interval by distance
        tab = meta["idw_interval_table"]
        lo, med, hi = np.zeros(nh), np.zeros(nh), np.zeros(nh)
        for i in range(nh):
            md = nb["min_dist"][i]
            row = next((r for r in tab if r["lo"] <= (md if md == md else 1e9) < r["hi"]), tab[-1])
            b = base[i]
            lo[i], med[i], hi[i] = (np.expm1(b + row[q]) for q in ("q10", "q50", "q90"))
    wx_missing = bool(np.isnan(wx[:, : len(WX_RAW) - 1]).any()) if wx.size else True
    return lo, med, hi, nb, wx_missing


def recommend(asof, grounds: pd.DataFrame, stations: pd.DataFrame, readings: pd.DataFrame, weather: WeatherTable | None,
              models: dict, meta: dict, cfg: dict, *, minutes: int | None = None, hide_nearest=(), hide_stations=(),
              daily: pd.DataFrame | None = None, mode: dict | None = None, visibility: dict | None = None) -> dict:
    """asof: IST timestamp. readings: location_id, val, age_h, trend. weather: WeatherTable covering the ground points."""
    asof = pd.Timestamp(asof)
    issue = asof.floor("h")
    st = stations.set_index("location_id")
    ev = readings.set_index("location_id").reindex(stations["location_id"])
    evd = {c: ev[c].to_numpy("float64") for c in ("val", "age_h", "trend")}
    sid = stations["location_id"].to_numpy()
    hide_nearest = set(hide_nearest)
    hide_stations = {int(x) for x in hide_stations}
    glob_hide = np.isin(sid, list(hide_stations))
    rows, hidden_log = [], {}

    for g in grounds.itertuples():
        dist = haversine_km(g.lat, g.lon, stations["lat"].to_numpy(), stations["lon"].to_numpy())
        usable = np.isfinite(evd["val"]) & np.isfinite(evd["age_h"]) & (evd["age_h"] <= cfg["features"]["max_age_h"]) & ~glob_hide
        masks = {"base": glob_hide.copy()}
        if g.ground_id in hide_nearest and usable.any():
            j = int(np.argmin(np.where(usable, dist, np.inf)))
            masks["hidden"] = glob_hide.copy(); masks["hidden"][j] = True
            hidden_log[g.ground_id] = {"location_id": int(sid[j]), "name": str(stations["name"].iloc[j]), "distance_km": round(float(dist[j]), 2)}
        slots = plan_slots(asof, g, cfg, minutes, daily)
        if not slots:
            continue
        union = sorted({h for sl in slots for h in sl["hours"]})
        pos = {h: i for i, h in enumerate(union)}
        per_mask = {}
        for key, hm in masks.items():   # one model call per ground and mask, not per slot
            lo, med, hi, nb, wxm = _predict_hours(dist, evd, union, issue, f"g:{g.ground_id}", weather, models, meta, cfg, hm)
            per_mask[key] = (lo, med, hi, nb, wxm)
        for slot in slots:
            ix = [pos[h] for h in slot["hours"]]
            res = {key: (float(np.mean(v[0][ix])), float(np.mean(v[1][ix])), float(np.mean(v[2][ix])), v[3], v[4])
                   for key, v in per_mask.items()}
            use = "hidden" if "hidden" in masks else "base"
            p10, p50, p90, nb, wxm = res[use]
            vis = visibility(g.ground_id, slot["hours"]) if callable(visibility) else None
            row = _row(g, slot, p10, p50, p90, nb, sid, stations, evd, cfg, vis, wxm, "hidden" in masks)
            if "hidden" in masks:
                b10, b50, b90, bnb, _ = res["base"]
                row["without_hide"] = _brief(b10, b50, b90, bnb, cfg)
            rows.append(row)

    rows.sort(key=lambda r: (naqi.DECISION_RANK[r["decision"]], r["pm25"]["median"], r["ground_name"], r["slot"]["start"]))
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    return {"asof": str(asof), "mode": mode or {}, "minutes": minutes, "rows": rows, "advice": _advice(rows),
            "stations": _station_view(stations, evd, glob_hide, hidden_log, grounds, cfg),
            "grounds": [{"ground_id": g.ground_id, "name": g.name, "lat": float(g.lat), "lon": float(g.lon)} for g in grounds.itertuples()],
            "hidden": hidden_log}


def _evidence(nb, sid, stations, evd, cfg):
    """Which stations the estimate used, nearest first (evidence does not vary by hour, so row 0 is representative)."""
    out = []
    names = dict(zip(stations["location_id"], stations["name"]))
    for i in range(nb["d"].shape[1]):
        j = int(nb["idx"][0, i])
        if j < 0:
            continue
        out.append({"location_id": int(sid[j]), "name": str(names[sid[j]]), "distance_km": round(float(nb["d"][0, i]), 2),
                    "age_h": round(float(nb["a"][0, i]), 2), "value": round(float(nb["v"][0, i]), 1),
                    "reported": naqi.ago_text(float(nb["a"][0, i]))})
    return out


def _brief(p10, p50, p90, nb, cfg):
    nd = float(nb["min_dist"][0]) if np.isfinite(nb["min_dist"][0]) else None
    na = float(nb["a"][0, 0]) if np.isfinite(nb["a"][0, 0]) else None
    return {"p10": round(p10, 1), "median": round(p50, 1), "p90": round(p90, 1),
            "decision": naqi.decision(p50, p90, cfg["policy"]), "confidence": naqi.confidence(nd, na, p90 - p10, cfg["confidence"], p50),
            "nearest_km": None if nd is None else round(nd, 2)}


def _row(g, slot, p10, p50, p90, nb, sid, stations, evd, cfg, vis, wxm, was_hidden):
    nd = float(nb["min_dist"][0]) if np.isfinite(nb["min_dist"][0]) else None
    na = float(nb["a"][0, 0]) if np.isfinite(nb["a"][0, 0]) else None
    ev = _evidence(nb, sid, stations, evd, cfg)
    nearest = ev[0] if ev else None
    conf = naqi.confidence(nd, na, p90 - p10, cfg["confidence"], p50)
    dec = naqi.decision(p50, p90, cfg["policy"], vis)
    if nearest:
        sentence = f"Nearest reading: {nearest['name']}, {nearest['distance_km']:.1f} km, {nearest['reported']}."
    else:
        sentence = "No station has reported recently enough to use."
    if was_hidden:
        sentence += " The station next door is hidden for this estimate."
    return {"ground_id": g.ground_id, "ground_name": g.name, "campus": g.campus, "city": g.city,
            "slot": {"name": slot["name"], "date": slot["date"], "start": str(slot["start"]), "end": str(slot["end"]), "hours": len(slot["hours"])},
            "pm25": {"median": round(p50, 1), "p10": round(p10, 1), "p90": round(p90, 1)},
            "category": naqi.category(p50), "colour": naqi.colour(p50), "decision": dec, "confidence": conf,
            "nearest_station": nearest, "evidence": ev, "sentence": sentence, "weather_missing": wxm}


def _advice(rows) -> str:
    if not rows:
        return "No practice slot falls inside the forecast window for this time."
    best = rows[0]
    return (f"Best available window: {best['ground_name']}, {best['slot']['name']} on {best['slot']['date']} "
            f"— {best['pm25']['median']:.0f} µg/m³ median, {naqi.category(best['pm25']['median'])} air band, {best['decision']}.")


def _station_view(stations, evd, glob_hide, hidden_log, grounds, cfg):
    hid = {v["location_id"] for v in hidden_log.values()}
    out = []
    for i, r in enumerate(stations.itertuples()):
        v, a = evd["val"][i], evd["age_h"][i]
        has = np.isfinite(v) and np.isfinite(a)
        out.append({"location_id": int(r.location_id), "name": r.name, "lat": float(r.lat), "lon": float(r.lon),
                    "value": round(float(v), 1) if has else None, "age_h": round(float(a), 2) if has else None,
                    "category": naqi.category(v) if has else None, "colour": naqi.colour(v) if has else "#9aa39c",
                    "freshness": float(np.clip(1 - a / 24.0, 0.15, 1.0)) if has else 0.15,
                    "reported": naqi.ago_text(float(a)) if has else "no recent reading",
                    "hidden": bool(glob_hide[i] or r.location_id in hid)})
    return out
