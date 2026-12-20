"""Freeze the snapshot: features -> train -> backtest -> moments -> manifest with file hashes."""
from __future__ import annotations

import hashlib

import pandas as pd

from .common import load_config, log, read_json, snapshot_dir, write_json


def sha(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def manifest() -> dict:
    d = snapshot_dir()
    files = {p.name: {"sha256_16": sha(p), "bytes": p.stat().st_size} for p in sorted(d.iterdir())
             if p.is_file() and p.name not in ("manifest.json",)}
    st = pd.read_parquet(d / "stations.parquet")
    hourly = pd.read_parquet(d / "hourly_pm25.parquet")
    synthetic = bool((st.get("provider") == "synthetic").all())
    meta = {"source": "synthetic" if synthetic else "openaq", "n_stations": int(len(st)),
            "data_from": str(hourly["ts"].min()), "data_to": str(hourly["ts"].max()),
            "note": "SYNTHETIC TEST DATA, not real air quality" if synthetic else "OpenAQ (CPCB monitors) and Open-Meteo; see README for licences"}
    old = read_json(d / "snapshot_meta.json") if (d / "snapshot_meta.json").exists() else {}
    old.update(meta)
    write_json(d / "snapshot_meta.json", old)
    files["snapshot_meta.json"] = {"sha256_16": sha(d / "snapshot_meta.json"), "bytes": (d / "snapshot_meta.json").stat().st_size}
    return {"files": files, **meta}


def run(cfg: dict | None = None):
    cfg = cfg or load_config()
    from . import backtest, features, model, moments
    features.run(cfg)
    model.run(cfg)
    backtest.run(cfg)
    m, chk = moments.run(cfg)
    snap = read_json(snapshot_dir() / "snapshot_meta.json") if (snapshot_dir() / "snapshot_meta.json").exists() else {}
    snap["moments_check"] = chk
    write_json(snapshot_dir() / "snapshot_meta.json", snap)
    man = manifest()
    write_json(snapshot_dir() / "manifest.json", man)
    log(f"snapshot frozen: {len(man['files'])} files, source={man['source']}")
