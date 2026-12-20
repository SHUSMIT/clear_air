"""Leave-one-station-out backtest on held-out stations x test period. Reports honestly, including where the model loses.

Evidence in every row already includes simulated staleness and 'no station next door' removals (see features.py), so the
distance and age bins are populated. Baselines see exactly the same evidence as the model.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import model as M
from .common import load_config, log, read_json, snapshot_dir, work_dir, write_json

DIST_BINS = [(0, 2, "<2 km"), (2, 5, "2-5 km"), (5, 10, "5-10 km"), (10, 1e9, ">10 km")]
AGE_BINS = [(0, 2, "<2 h"), (2, 6, "2-6 h"), (6, 12, "6-12 h"), (12, 1e9, ">12 h")]
H_BINS = [(0, 6, "0-5 h"), (6, 12, "6-11 h"), (12, 24, "12-23 h"), (24, 99, "24-36 h")]


def diurnal_profile(hourly: pd.DataFrame, upto: str, station_ids) -> np.ndarray:
    d = hourly[(hourly["ts"] < pd.Timestamp(upto)) & hourly["location_id"].isin(station_ids)]
    prof = d.groupby(d["ts"].dt.hour)["pm25"].mean().reindex(range(24)).interpolate().bfill().ffill()
    return prof.to_numpy("float64")


def predictions(df: pd.DataFrame, models: dict, meta: dict, prof: np.ndarray, cams=None) -> pd.DataFrame:
    feats = meta["feature_names"]
    family_q = M.predict_families_log(models, df, feats)
    q = M.predict_log(models, df, feats, meta.get("ensemble_weights"))
    cal = M.apply_calibration(q, np.log1p(df["idw_mean"].to_numpy("float64")), meta["calibration_factor"])
    base = np.log1p(df["idw_mean"].to_numpy("float64"))
    out = pd.DataFrame({"y": df["y"].to_numpy("float64"), "model": cal["q50"], "lo": cal["q10"], "hi": cal["q90"],
                        "nearest": df["val_1"].to_numpy("float64"), "idw": df["idw_mean"].to_numpy("float64"),
                        "persist_hod": df["idw_mean"].to_numpy("float64") * prof[df["tgt_hod"].to_numpy()] / np.maximum(prof[df["issue_hod"].to_numpy()], 1e-6),
                        "dist": df["min_dist"].to_numpy("float64"), "age": df["age_1"].to_numpy("float64"),
                        "h": df["h"].to_numpy("float64"), "hide_n": df["hide_n"].to_numpy()})
    for family, preds in family_q.items():
        out[family] = np.expm1(base + preds["q50"]).clip(min=0)
    return out


def _mae(p: pd.DataFrame, cols, mask) -> dict:
    sub = p[mask]
    return {c: (float(np.mean(np.abs(sub[c] - sub["y"]))) if len(sub) else None) for c in cols} | {"n": int(len(sub))}


def _by(p: pd.DataFrame, col: str, bins, cols) -> list[dict]:
    rows = []
    for lo, hi, label in bins:
        m = (p[col] >= lo) & (p[col] < hi)
        r = _mae(p, cols, m)
        sub = p[m]
        r["label"] = label
        r["coverage"] = float(np.mean((sub["y"] >= sub["lo"]) & (sub["y"] <= sub["hi"]))) if len(sub) else None
        r["width"] = float(np.mean(sub["hi"] - sub["lo"])) if len(sub) else None
        rows.append(r)
    return rows


def evaluate(p: pd.DataFrame, cfg: dict) -> dict:
    cols = ["model"] + [name for name in ("lgbm", "xgboost", "catboost") if name in p]
    cols += ["nearest", "idw", "persist_hod"] + (["cams"] if "cams" in p else [])
    allm = np.ones(len(p), bool)
    res = {"overall": _mae(p, cols, allm), "by_distance": _by(p, "dist", DIST_BINS, cols), "by_age": _by(p, "age", AGE_BINS, cols),
           "by_horizon": _by(p, "h", H_BINS, cols)}
    far = p["dist"] > cfg["model"]["gate_distance_km"]
    res["model_comparison"] = {
        name: {"mae": float(np.mean(np.abs(p[name] - p["y"]))),
               "far_mae": float(np.mean(np.abs(p.loc[far, name] - p.loc[far, "y"]))) if far.any() else None}
        for name in ("lgbm", "xgboost", "catboost") if name in p
    }
    res["overall"]["coverage"] = float(np.mean((p["y"] >= p["lo"]) & (p["y"] <= p["hi"])))
    res["overall"]["width"] = float(np.mean(p["hi"] - p["lo"]))
    g = cfg["model"]
    far = p["dist"] > g["gate_distance_km"]
    gate = {"distance_km": g["gate_distance_km"], "n_far": int(far.sum())}
    if far.sum() >= g["gate_min_rows"]:
        gate["model_mae"] = float(np.mean(np.abs(p.loc[far, "model"] - p.loc[far, "y"])))
        gate["nearest_mae"] = float(np.mean(np.abs(p.loc[far, "nearest"] - p.loc[far, "y"])))
        gate["idw_mae"] = float(np.mean(np.abs(p.loc[far, "idw"] - p.loc[far, "y"])))
        gate["scope"] = f"rows with nearest reading > {g['gate_distance_km']} km"
    else:
        gate["scope"] = "all rows (too few far rows for a stable far-only test)"
        gate["model_mae"], gate["nearest_mae"], gate["idw_mae"] = (float(np.mean(np.abs(p[c] - p["y"]))) for c in ("model", "nearest", "idw"))
    gate["passed"] = bool(gate["model_mae"] < gate["nearest_mae"])
    res["gate"] = gate
    return res


def run(cfg: dict | None = None):
    cfg = cfg or load_config()
    wd = work_dir()
    models, meta = M.load()
    st, hourly = pd.read_parquet(snapshot_dir() / "stations.parquet"), pd.read_parquet(snapshot_dir() / "hourly_pm25.parquet")
    test = pd.read_parquet(wd / "features_test.parquet")
    test_time = pd.read_parquet(wd / "features_test_time.parquet")
    prof = diurnal_profile(hourly, cfg["splits"]["train_end"], meta["train_station_ids"])
    p = predictions(test, models, meta, prof)
    res = evaluate(p, cfg)
    p_time = predictions(test_time, models, meta, prof)
    res["train_stations_test_period"] = evaluate(p_time, cfg)["overall"]
    res["notes"] = {
        "evaluation": "held-out stations x test period (never targets in training)",
        "test_from": cfg["splits"]["val_end"], "n_rows": int(len(p)),
        "n_heldout_stations": len(meta["holdout_station_ids"]),
        "staleness_delay": meta["staleness_delay"], "hide_nearest": meta["hide_nearest"],
        "calibration_factor": meta["calibration_factor"], "validation_coverage": meta["validation_coverage"],
        "ensemble_weights": meta.get("ensemble_weights"), "weight_tuning": meta.get("weight_tuning"),
        "baselines": {"nearest": "last value of the nearest available station", "idw": "inverse distance squared mean of the last values",
                      "persist_hod": "IDW value scaled by the training-period diurnal profile (target hour / issue hour)"},
    }
    # CAMS comparison line: only if cams.parquet was built (make cams). Same rows, same evidence, last ~90 days only.
    cp = snapshot_dir() / "cams.parquet"
    if cp.exists():
        from .features import build_panel
        panel = build_panel(hourly, st)
        key = pd.DataFrame({"location_id": panel.ids[test["_s"].to_numpy()], "ts": panel.ts[test["_tt"].to_numpy()]})
        p["cams"] = key.merge(pd.read_parquet(cp), on=["location_id", "ts"], how="left")["cams"].to_numpy()
        sub = p[p["cams"].notna()]
        if len(sub):
            res["cams_subset"] = {c: float(np.mean(np.abs(sub[c] - sub["y"]))) for c in ("model", "nearest", "idw", "persist_hod", "cams")} | {"n": int(len(sub))}
    gate = res["gate"]
    cov = res["overall"]["coverage"]
    meta["estimator"] = "ensemble" if gate["passed"] else "idw"
    meta["gate"] = gate
    meta["test_coverage"] = cov
    meta["coverage_ok"] = bool(0.70 <= cov <= 0.90)
    M.save(models, meta)  # persist the estimator decision next to the models
    write_json(snapshot_dir() / "backtest.json", res)
    log(f"backtest overall MAE: {res['overall']}")
    log(f"gate: {gate}")
    log(f"estimator in use: {meta['estimator']}; interval coverage {cov:.3f} (70-90% expected: {meta['coverage_ok']})")
