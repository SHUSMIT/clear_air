"""Candidate grounds, the selection rule, and a checker that geocodes and looks for cricket pitches (needs internet)."""
from __future__ import annotations

import time

import numpy as np
import pandas as pd
import requests

from pathlib import Path

from .common import ROOT, load_config, log, snapshot_dir
from .geo import distance_matrix, haversine_km

UA = {"User-Agent": "clear-air-window-hackathon/1.0 (student project)"}
NEAR_KM, FAR_KM = 2.0, 8.0


def grounds_path(cfg: dict) -> "Path":
    p = snapshot_dir() / "grounds.csv"          # the snapshot copy wins (Lambda, tests, committed snapshot)
    return p if p.exists() else ROOT / cfg["grounds"]["file"]


def load_grounds(cfg: dict | None = None, only_active: bool = True) -> pd.DataFrame:
    cfg = cfg or load_config()
    p = grounds_path(cfg)
    df = pd.read_csv(p, dtype={"ground_id": str})
    ids = cfg["grounds"].get("ids") or []
    if ids:
        df = df[df["ground_id"].isin(ids)]
    elif only_active and "active" in df:
        df = df[df["active"].fillna(1).astype(int) == 1]
    return df.reset_index(drop=True)


def nearest_station_km(grounds: pd.DataFrame, stations: pd.DataFrame) -> pd.DataFrame:
    D = distance_matrix(grounds["lat"].values, grounds["lon"].values, stations["lat"].values, stations["lon"].values)
    j = D.argmin(axis=1)
    out = grounds[["ground_id", "name", "lat", "lon"]].copy()
    out["nearest_station"] = stations["name"].values[j]
    out["nearest_km"] = D.min(axis=1).round(2)
    return out


def selection_rule(near: pd.DataFrame) -> dict:
    """The set must hold a ground under 2 km from a station and one over 8 km from every station."""
    return {"has_near": bool((near["nearest_km"] < NEAR_KM).any()), "has_far": bool((near["nearest_km"] > FAR_KM).any()),
            "n_near": int((near["nearest_km"] < NEAR_KM).sum()), "n_far": int((near["nearest_km"] > FAR_KM).sum())}


def suggest_active(near: pd.DataFrame, n: int = 12) -> list[str]:
    """Keep up to 3 nearest-station grounds, up to 3 far ones, fill the middle with the spread of the rest."""
    s = near.sort_values("nearest_km")
    pick = list(s[s["nearest_km"] < NEAR_KM]["ground_id"][:3]) + list(s[s["nearest_km"] > FAR_KM]["ground_id"][-3:])
    rest = s[~s["ground_id"].isin(pick)]
    need = max(0, n - len(pick))
    if need and len(rest):
        idx = np.linspace(0, len(rest) - 1, min(need, len(rest))).round().astype(int)
        pick += list(rest.iloc[sorted(set(idx))]["ground_id"])
    return pick


def geocode_check(grounds: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for _, g in grounds.iterrows():
        res = {"ground_id": g.ground_id, "geocode_km": np.nan, "cricket_ways_800m": np.nan}
        try:
            r = requests.get("https://nominatim.openstreetmap.org/search", params={"q": f"{g.campus}, {g.city}, India", "format": "json", "limit": 1},
                             headers=UA, timeout=30).json()
            if r:
                res["geocode_km"] = float(haversine_km(g.lat, g.lon, float(r[0]["lat"]), float(r[0]["lon"])))
        except Exception as e:
            log(f"nominatim failed for {g.ground_id}: {e!r}")
        time.sleep(1.1)
        rows.append(res)

    # One union query is much quicker and kinder to Overpass than one request
    # per campus. Count returned cricket-way centers within 800 m of each seed.
    clauses = "".join(f'way["sport"="cricket"](around:800,{g.lat},{g.lon});' for g in grounds.itertuples())
    try:
        q = f"[out:json][timeout:45];({clauses});out center;"
        response = requests.post("https://overpass-api.de/api/interpreter", data={"data": q}, headers=UA, timeout=60)
        response.raise_for_status()
        elements = response.json().get("elements", [])
        for row, (_, g) in zip(rows, grounds.iterrows()):
            row["cricket_ways_800m"] = sum(
                1 for el in elements if el.get("center") and
                float(haversine_km(g.lat, g.lon, el["center"].get("lat"), el["center"].get("lon"))) <= 0.8
            )
    except Exception as e:
        log(f"combined overpass pitch query failed: {e!r}")
    return pd.DataFrame(rows)


def run(cfg: dict | None = None, online: bool = True, apply: bool = False):
    cfg = cfg or load_config()
    gr = load_grounds(cfg, only_active=False)
    st = pd.read_parquet(snapshot_dir() / "stations.parquet")
    near = nearest_station_km(gr, st)
    if online:
        near = near.merge(geocode_check(gr), on="ground_id")
    active_ids = load_grounds(cfg)["ground_id"]
    if "facility_verified" in gr:
        verified_ids = gr.loc[gr["facility_verified"].fillna(0).astype(int) == 1, "ground_id"]
    else:  # older candidate files predate the evidence column
        verified_ids = gr["ground_id"]
    eligible = near[near["ground_id"].isin(verified_ids)]
    rule = selection_rule(eligible[eligible["ground_id"].isin(active_ids)])
    pick = suggest_active(eligible)
    lines = ["# Grounds check", "", f"Stations considered: {len(st)}", "",
             near.to_markdown(index=False) if hasattr(near, "to_markdown") and _has_tabulate() else near.to_string(index=False), "",
             f"Selection rule on the active set: {rule}", f"Suggested active set: {pick}", "",
             "Only grounds marked facility_verified are eligible for the suggested active set. geocode_km is the gap between the seed point and the campus found by Nominatim; cricket_ways_800m counts OSM cricket pitches within 800 m. Source citations and coordinate limits are in data/ground_verification.md; pins without field-level GPS evidence still need visual confirmation before being treated as exact pitch locations."]
    (snapshot_dir() / "grounds_report.md").write_text("\n".join(lines))
    print("\n".join(lines))
    if apply:
        gp = grounds_path(cfg)
        raw = pd.read_csv(gp, dtype={"ground_id": str})
        raw["active"] = raw["ground_id"].isin(pick).astype(int)
        raw.to_csv(gp, index=False)
        log(f"active set updated: {pick}")


def _has_tabulate() -> bool:
    try:
        import tabulate  # noqa: F401
        return True
    except Exception:
        return False
