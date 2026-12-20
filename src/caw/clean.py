"""Quality control. Every rule logs how many rows it removed. Gaps stay as gaps: a gap is information about staleness."""
from __future__ import annotations

import math
import warnings

import numpy as np
import pandas as pd

from .common import load_config, log, raw_dir, snapshot_dir, to_ist_naive, write_json
from .geo import distance_matrix
from .openaq import is_pm25_units


def flatline_mask(x: np.ndarray, run: int) -> np.ndarray:
    """True where a value sits inside a run of >= `run` identical consecutive valid values."""
    valid = ~np.isnan(x)
    same = np.zeros(len(x), bool)
    same[1:] = valid[1:] & valid[:-1] & (x[1:] == x[:-1])
    rid = np.cumsum(~same)
    counts = np.bincount(rid)[rid]
    return valid & (counts >= run)


def spike_mask(X: np.ndarray, near_idx: list[np.ndarray], jump: float) -> np.ndarray:
    """X is (T, S). A spike jumps > `jump` vs both temporal neighbours AND sits > `jump` above the median of the
    nearest stations at the same hour (when those exist)."""
    T, S = X.shape
    prev = np.full_like(X, np.nan)
    nxt = np.full_like(X, np.nan)
    prev[1:] = X[:-1]
    nxt[:-1] = X[1:]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        jp, jn = np.abs(X - prev), np.abs(X - nxt)
        t_ok = ((jp > jump) | np.isnan(jp)) & ((jn > jump) | np.isnan(jn)) & ~(np.isnan(jp) & np.isnan(jn))
        isolated = np.isnan(jp) & np.isnan(jn)
        med = np.full_like(X, np.nan)
        for j in range(S):
            if len(near_idx[j]):
                med[:, j] = np.nanmedian(X[:, near_idx[j]], axis=1)
        above = (X - med) > jump
        net_ok = np.isnan(med) | above
        # an isolated reading has no temporal evidence, so it needs the network to say it is far above its neighbours
        return np.where(isolated, above, t_ok & net_ok) & ~np.isnan(X)



def to_hourly(df: pd.DataFrame, frac: float, counters: dict) -> pd.DataFrame:
    """Per (station, source): resample to hourly mean. Sub-hourly sources need >= `frac` of the expected readings."""
    parts = []
    for (loc, _src), g in df.groupby(["location_id", "source"], sort=False):
        g = g.drop_duplicates("ts").sort_values("ts")
        dts = g["ts"].diff().dropna().dt.total_seconds() / 60
        interval = float(dts.median()) if len(dts) else 60.0
        hour = g["ts"].dt.floor("h")
        if interval <= 30:
            need = math.ceil(frac * max(1, round(60 / interval)))
            agg = g.groupby(hour)["value"].agg(["mean", "count"])
            low = agg["count"] < need
            counters["sub_hourly_incomplete_hours"] += int(low.sum())
            s = agg.loc[~low, "mean"]
        else:
            s = g.groupby(hour)["value"].mean()
        parts.append(s.rename("pm25").rename_axis("ts").reset_index().assign(location_id=loc, source=_src))
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=["ts", "pm25", "location_id", "source"])


def clean(raw: pd.DataFrame, stations: pd.DataFrame, cfg: dict) -> tuple[pd.DataFrame, dict]:
    c = cfg["cleaning"]
    counters = {"input_rows": int(len(raw)), "wrong_units": 0, "null_value": 0, "non_positive": 0, "above_max": 0,
                "sub_hourly_incomplete_hours": 0, "duplicate_hours_across_sources": 0, "flat_line": 0, "spike": 0}
    df = raw.copy()
    if "source" not in df:
        df["source"] = "x"
    df["value"] = pd.to_numeric(df["value"], errors="coerce")
    n = len(df); df = df[df["units"].map(is_pm25_units)]; counters["wrong_units"] = n - len(df)
    n = len(df); df = df.dropna(subset=["value"]); counters["null_value"] = n - len(df)
    n = len(df); df = df[df["value"] > c["min_pm25"]]; counters["non_positive"] = n - len(df)
    n = len(df); df = df[df["value"] <= c["max_value"]]; counters["above_max"] = n - len(df)
    df["ts"] = to_ist_naive(df["ts_utc"])

    hourly = to_hourly(df, c["min_quarter_fraction"], counters)
    # prefer the earlier-listed source (archive before API) when both cover the same hour
    order = {s: i for i, s in enumerate(pd.unique(df["source"]))}
    hourly["_o"] = hourly["source"].map(order)
    hourly = hourly.sort_values(["location_id", "ts", "_o"])
    n = len(hourly); hourly = hourly.drop_duplicates(["location_id", "ts"]); counters["duplicate_hours_across_sources"] = n - len(hourly)

    wide = hourly.pivot(index="ts", columns="location_id", values="pm25")
    full = pd.date_range(wide.index.min(), wide.index.max(), freq="h")
    wide = wide.reindex(full)
    X = wide.to_numpy(dtype="float64", copy=True)

    for j in range(X.shape[1]):
        m = flatline_mask(X[:, j], c["flat_run_hours"])
        counters["flat_line"] += int(m.sum())
        X[m, j] = np.nan

    st = stations.set_index("location_id").reindex(wide.columns)
    near = []
    if st["lat"].notna().all():
        D = distance_matrix(st["lat"].values, st["lon"].values, st["lat"].values, st["lon"].values)
        np.fill_diagonal(D, np.inf)
        k = c["spike_neighbour_count"]
        near = [np.argsort(D[j])[:k] for j in range(D.shape[0])]
    else:
        near = [np.array([], int) for _ in range(X.shape[1])]
    sp = spike_mask(X, near, c["spike_jump"])
    counters["spike"] = int(sp.sum())
    X[sp] = np.nan

    out = pd.DataFrame(X, index=wide.index, columns=wide.columns)
    out.index.name = "ts"
    long = out.stack().rename("pm25").reset_index()
    long = long.dropna(subset=["pm25"])   # pandas 3 keeps NaN rows when stacking
    long["location_id"] = long["location_id"].astype("int64")
    long["pm25"] = long["pm25"].astype("float32")
    counters["output_rows"] = int(len(long))
    return long[["location_id", "ts", "pm25"]], counters


def run(cfg: dict | None = None):
    cfg = cfg or load_config()
    st = pd.read_parquet(snapshot_dir() / "stations.parquet")
    parts = []
    for name in ("archive", "api"):
        p = raw_dir() / f"{name}_pm25.parquet"
        if p.exists():
            d = pd.read_parquet(p)
            d["source"] = name
            parts.append(d)
    if not parts:
        raise SystemExit("no raw data: run the archive and api pulls first")
    raw = pd.concat(parts, ignore_index=True)
    long, counters = clean(raw, st, cfg)
    end = cfg["window"]["end"]
    if end:
        long = long[long["ts"] < pd.Timestamp(end) + pd.Timedelta(days=1)]
    long = long[long["ts"] >= pd.Timestamp(cfg["window"]["start"])]
    long.to_parquet(snapshot_dir() / "hourly_pm25.parquet", index=False, compression="zstd")
    write_json(snapshot_dir() / "clean_log.json", counters)
    log(f"clean: {counters}")
