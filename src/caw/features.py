"""Training rows and the one shared code path that turns neighbour evidence into model features.

Core idea: treat every station in turn as a ground with no station. Inputs come only from OTHER stations (value, distance,
age of last reading, 3 h trend) plus the weather at the target; the station's own reading is used only as the target.
Training and recommend() both call neighbour_block() and assemble(), so there is no train/serve skew.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .common import load_config, log, snapshot_dir, work_dir
from .geo import distance_matrix
from .weather import WEATHER_COLS

WX_RAW = ["temp", "rh", "wind_speed", "wind_dir", "precip", "blh"]


# ----------------------------------------------------------------------------- panels

@dataclass
class Panel:
    ts: pd.DatetimeIndex
    ids: np.ndarray        # (S,) location ids
    lat: np.ndarray
    lon: np.ndarray
    names: list
    vals: np.ndarray       # (T, S) float32, NaN = no reading
    lastidx: np.ndarray    # (T, S) int32: index of the last valid reading usable at issue index t (<= t-1), else -1
    dist: np.ndarray       # (S, S) km

    @property
    def T(self):
        return len(self.ts)

    @property
    def S(self):
        return len(self.ids)


def build_panel(hourly: pd.DataFrame, stations: pd.DataFrame) -> Panel:
    wide = hourly.pivot(index="ts", columns="location_id", values="pm25")
    full = pd.date_range(wide.index.min(), wide.index.max(), freq="h")
    wide = wide.reindex(full)
    st = stations.set_index("location_id").reindex(wide.columns)
    keep = st["lat"].notna().values
    wide, st = wide.loc[:, keep], st[keep]
    vals = wide.to_numpy(dtype="float32", copy=True)
    T, S = vals.shape
    idx = np.where(~np.isnan(vals), np.arange(T, dtype=np.int32)[:, None], -1).astype(np.int32)
    cm = np.maximum.accumulate(idx, axis=0)
    last = np.full((T, S), -1, np.int32)
    last[1:] = cm[:-1]
    D = distance_matrix(st["lat"].values, st["lon"].values, st["lat"].values, st["lon"].values)
    return Panel(ts=wide.index, ids=wide.columns.to_numpy(dtype="int64"), lat=st["lat"].to_numpy(), lon=st["lon"].to_numpy(),
                 names=list(st["name"]), vals=vals, lastidx=last, dist=D)


class WeatherTable:
    """(point, hour, variable) lookup. Missing hours are NaN."""

    def __init__(self, df: pd.DataFrame):
        self.points = {p: i for i, p in enumerate(pd.unique(df["point_id"]))}
        self.t0 = df["ts"].min()
        self.Tw = int((df["ts"].max() - self.t0) / pd.Timedelta(hours=1)) + 1
        self.arr = np.full((len(self.points), self.Tw, len(WX_RAW)), np.nan, np.float32)
        p = df["point_id"].map(self.points).to_numpy()
        o = ((df["ts"] - self.t0) / pd.Timedelta(hours=1)).to_numpy().astype(int)
        for j, c in enumerate(WX_RAW):
            if c in df:
                self.arr[p, o, j] = df[c].to_numpy(dtype="float32")
        self.t1 = self.t0 + pd.Timedelta(hours=self.Tw - 1)

    def has(self, point_id: str) -> bool:
        return point_id in self.points

    def get(self, point_idx: np.ndarray, ts: pd.DatetimeIndex) -> np.ndarray:
        off = ((pd.DatetimeIndex(ts) - self.t0) / pd.Timedelta(hours=1)).to_numpy().astype(int)
        ok = (off >= 0) & (off < self.Tw) & (point_idx >= 0)
        out = np.full((len(off), len(WX_RAW)), np.nan, np.float32)
        out[ok] = self.arr[point_idx[ok], off[ok]]
        return out

    def idx(self, point_ids: list[str]) -> np.ndarray:
        return np.array([self.points.get(p, -1) for p in point_ids], dtype=int)


# ----------------------------------------------------------------------------- shared evidence code

def feature_names(k: int, use_blh: bool) -> list[str]:
    names = []
    for i in range(1, k + 1):
        names += [f"dist_{i}", f"age_{i}", f"val_{i}", f"trend_{i}"]
    names += ["idw_mean", "min_dist", "mean_age", "std_vals", "n_within3", "n_within10", "n_avail"]
    names += ["temp", "rh", "wind_speed", "wd_sin", "wd_cos", "precip"] + (["blh"] if use_blh else [])
    names += ["hod_sin", "hod_cos", "h"]
    return names


def neighbour_block(D, VAL, AGE, TREND, k: int, max_age: float, hide_n: np.ndarray | None = None) -> dict:
    """D, VAL, AGE, TREND are (R, S). D is km to each station (inf where excluded). Picks the k nearest AVAILABLE stations."""
    D = np.asarray(D, dtype="float64").copy()
    VAL, AGE, TREND = (np.asarray(x, dtype="float64") for x in (VAL, AGE, TREND))
    R, S = D.shape
    avail = np.isfinite(D) & np.isfinite(VAL) & np.isfinite(AGE) & (AGE <= max_age)
    Dm = np.where(avail, D, np.inf)
    if hide_n is not None and hide_n.any():
        full = np.argsort(Dm, axis=1, kind="stable")
        for j in (1, 2):
            rows = np.where(hide_n >= j)[0]
            if len(rows):
                Dm[rows, full[rows, j - 1]] = np.inf
        avail = np.isfinite(Dm)
    kk = min(k, S)
    order = np.argsort(Dm, axis=1, kind="stable")[:, :kk]
    take = lambda M: np.take_along_axis(M, order, axis=1)  # noqa: E731
    dk, vk, ak, tk = take(Dm), take(VAL), take(AGE), take(TREND)
    fin = np.isfinite(dk)
    dk = np.where(fin, dk, np.nan)
    vk, ak, tk = (np.where(fin, x, np.nan) for x in (vk, ak, tk))
    ik = np.where(fin, order, -1)
    pad = k - kk
    if pad:
        nanpad = np.full((R, pad), np.nan)
        dk, vk, ak, tk = (np.hstack([x, nanpad]) for x in (dk, vk, ak, tk))
        ik = np.hstack([ik, np.full((R, pad), -1)])
    w = np.where(np.isfinite(dk), 1.0 / np.maximum(dk, 0.1) ** 2, 0.0)
    den = w.sum(1)
    with np.errstate(invalid="ignore", divide="ignore"):
        idw = np.where(den > 0, np.nansum(w * np.nan_to_num(vk), axis=1) / den, np.nan)
        mean_age = _nanmean(ak)
        std = _nanstd(vk)
    return {"d": dk, "a": ak, "v": vk, "t": tk, "idx": ik, "idw": idw, "min_dist": dk[:, 0], "mean_age": mean_age, "std": std,
            "n3": (Dm < 3).sum(1).astype(float), "n10": (Dm < 10).sum(1).astype(float), "n_avail": avail.sum(1).astype(float)}


def _nanmean(x):
    cnt = np.isfinite(x).sum(1)
    s = np.nansum(np.where(np.isfinite(x), x, 0.0), axis=1)
    return np.where(cnt > 0, s / np.maximum(cnt, 1), np.nan)


def _nanstd(x):
    cnt = np.isfinite(x).sum(1)
    m = _nanmean(x)
    dev = np.where(np.isfinite(x), (x - m[:, None]) ** 2, 0.0).sum(1)
    return np.where(cnt > 0, np.sqrt(dev / np.maximum(cnt, 1)), np.nan)


def assemble(nb: dict, wx: np.ndarray, tgt_ts: pd.DatetimeIndex, h: np.ndarray, k: int, use_blh: bool) -> pd.DataFrame:
    cols = {}
    for i in range(k):
        cols[f"dist_{i + 1}"] = nb["d"][:, i]
        cols[f"age_{i + 1}"] = nb["a"][:, i]
        cols[f"val_{i + 1}"] = nb["v"][:, i]
        cols[f"trend_{i + 1}"] = nb["t"][:, i]
    cols.update({"idw_mean": nb["idw"], "min_dist": nb["min_dist"], "mean_age": nb["mean_age"], "std_vals": nb["std"],
                 "n_within3": nb["n3"], "n_within10": nb["n10"], "n_avail": nb["n_avail"]})
    wd = np.radians(wx[:, WX_RAW.index("wind_dir")].astype("float64"))
    cols.update({"temp": wx[:, 0], "rh": wx[:, 1], "wind_speed": wx[:, 2], "wd_sin": np.sin(wd), "wd_cos": np.cos(wd), "precip": wx[:, 4]})
    if use_blh:
        cols["blh"] = wx[:, WX_RAW.index("blh")]
    hr = np.asarray(pd.DatetimeIndex(tgt_ts).hour) + np.asarray(pd.DatetimeIndex(tgt_ts).minute) / 60.0
    cols.update({"hod_sin": np.sin(2 * np.pi * hr / 24), "hod_cos": np.cos(2 * np.pi * hr / 24), "h": np.asarray(h, dtype="float64")})
    return pd.DataFrame({c: np.asarray(v, dtype="float32") for c, v in cols.items()})


# ----------------------------------------------------------------------------- training rows

def sample_delays(rng: np.random.Generator, shape: tuple, bands: list) -> np.ndarray:
    p = np.array([b[2] for b in bands], dtype=float)
    p /= p.sum()
    band = rng.choice(len(bands), size=shape, p=p)
    lo = np.array([b[0] for b in bands])[band]
    hi = np.array([b[1] for b in bands])[band]
    return rng.integers(lo, hi + 1)


def split_stations(ids: np.ndarray, frac: float, seed: int) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    perm = rng.permutation(len(ids))
    n_hold = max(1, int(round(frac * len(ids))))
    return np.sort(perm[n_hold:]), np.sort(perm[:n_hold])


def sample_rows(panel: Panel, cfg: dict, rng: np.random.Generator, stations: np.ndarray, lo: int, hi: int, tt_max: int):
    f = cfg["features"]
    s_all, t_all, h_all = [], [], []
    for s in stations:
        cand = np.arange(max(lo, 1), hi)
        if len(cand) == 0:
            continue
        n_issue = max(1, int(np.ceil(len(cand) / f["issue_step_h"])))
        ti = rng.choice(cand, size=min(n_issue, len(cand)), replace=False)
        h = rng.integers(0, f["horizon_max"] + 1, size=(len(ti), f["horizons_per_issue"]))
        ti = np.repeat(ti, f["horizons_per_issue"])
        h = h.ravel()
        tt = ti + h
        ok = (tt < tt_max) & ~np.isnan(panel.vals[np.minimum(tt, panel.T - 1), s])
        s_all.append(np.full(ok.sum(), s)); t_all.append(ti[ok]); h_all.append(h[ok])
    if not s_all:
        return np.array([], int), np.array([], int), np.array([], int)
    return np.concatenate(s_all), np.concatenate(t_all), np.concatenate(h_all)


def make_features(panel: Panel, wt: WeatherTable, cfg: dict, s_idx, ti, h, rng: np.random.Generator, use_blh: bool,
                  chunk: int = 20000) -> pd.DataFrame:
    f = cfg["features"]
    k, max_age = f["k"], f["max_age_h"]
    S = panel.S
    st_pts = wt.idx([f"s:{i}" for i in panel.ids])
    out = []
    hp = np.array([x[0] for x in f["hide_nearest"]]); hq = np.array([x[1] for x in f["hide_nearest"]], float); hq /= hq.sum()
    cols = np.arange(S)[None, :]
    for a in range(0, len(s_idx), chunk):
        s, t, hh = s_idx[a:a + chunk], ti[a:a + chunk], h[a:a + chunk]
        R = len(s)
        delay = sample_delays(rng, (R, S), f["staleness_delay"])
        eff = t[:, None] - delay
        li = panel.lastidx[np.clip(eff, 0, panel.T - 1), cols]
        li = np.where(eff < 0, -1, li)
        okr = li >= 0
        lic = np.maximum(li, 0)
        VAL = np.where(okr, panel.vals[lic, cols], np.nan)
        AGE = np.where(okr, t[:, None] - li - 1, np.nan)
        l3 = lic - 3
        v3 = np.where(okr & (l3 >= 0), panel.vals[np.maximum(l3, 0), cols], np.nan)
        TREND = VAL - v3
        TREND[rng.random(R) < f["trend_mask_prob"]] = np.nan
        D = panel.dist[s].copy()
        D[np.arange(R), s] = np.inf
        hide = rng.choice(hp, size=R, p=hq)
        nb = neighbour_block(D, VAL, AGE, TREND, k, max_age, hide)
        tgt = panel.ts[t + hh]
        wx = wt.get(st_pts[s], tgt)
        X = assemble(nb, wx, tgt, hh, k, use_blh)
        X["y"] = panel.vals[t + hh, s]
        X["_s"] = s.astype("int32"); X["_ti"] = t.astype("int32"); X["_tt"] = (t + hh).astype("int32")
        X["hide_n"] = hide.astype("int8")
        X["issue_hod"] = panel.ts[t].hour.astype("int8"); X["tgt_hod"] = tgt.hour.astype("int8")
        out.append(X)
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame()


def load_snapshot_tables(cfg: dict | None = None):
    snap = snapshot_dir()
    st = pd.read_parquet(snap / "stations.parquet")
    hourly = pd.read_parquet(snap / "hourly_pm25.parquet")
    weather = pd.read_parquet(snap / "weather.parquet")
    return st, hourly, weather


def use_blh_flag(cfg: dict, weather: pd.DataFrame) -> bool:
    return bool(cfg["features"].get("use_blh")) and "blh" in weather and float(weather["blh"].notna().mean()) > 0.5


def build_sets(cfg: dict | None = None, hourly=None, st=None, weather=None) -> dict:
    cfg = cfg or load_config()
    if hourly is None:
        st, hourly, weather = load_snapshot_tables(cfg)
    panel = build_panel(hourly, st)
    wt = WeatherTable(weather)
    use_blh = use_blh_flag(cfg, weather)
    rng = np.random.default_rng(cfg["seed"])
    train_st, hold_st = split_stations(panel.ids, cfg["splits"]["holdout_station_fraction"], cfg["seed"])
    ix = lambda d: int(panel.ts.searchsorted(pd.Timestamp(d)))  # noqa: E731
    te, ve = ix(cfg["splits"]["train_end"]), ix(cfg["splits"]["val_end"])
    T = panel.T
    log(f"panel: {panel.S} stations, {T} hours; train stations={len(train_st)}, held-out={len(hold_st)}; blh={use_blh}")
    spec = {"train": (train_st, 1, te, te), "val": (train_st, te, ve, ve), "test": (hold_st, ve, T, T), "test_time": (train_st, ve, T, T)}
    sets = {}
    for name, (stn, lo, hi, ttm) in spec.items():
        s, t, h = sample_rows(panel, cfg, rng, stn, lo, hi, ttm)
        X = make_features(panel, wt, cfg, s, t, h, np.random.default_rng(cfg["seed"] + {"train": 1, "val": 2, "test": 3, "test_time": 4}[name]), use_blh)
        X = X[X["idw_mean"].notna()].reset_index(drop=True)
        sets[name] = X
        log(f"features[{name}]: {len(X):,} rows")
    meta = {"feature_names": feature_names(cfg["features"]["k"], use_blh), "use_blh": use_blh,
            "train_station_ids": [int(panel.ids[i]) for i in train_st], "holdout_station_ids": [int(panel.ids[i]) for i in hold_st],
            "window": [str(panel.ts[0]), str(panel.ts[-1])]}
    return {"sets": sets, "meta": meta, "panel": panel, "weather": wt}


def run(cfg: dict | None = None):
    cfg = cfg or load_config()
    built = build_sets(cfg)
    wd = work_dir()
    for name, X in built["sets"].items():
        X.to_parquet(wd / f"features_{name}.parquet", index=False)
    from .common import write_json
    write_json(wd / "features_meta.json", built["meta"])
    log(f"features written to {wd}")
