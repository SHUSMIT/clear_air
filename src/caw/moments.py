"""Pick the replay moments that show the hard part, from the TEST period only (never from training days)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .common import load_config, log, snapshot_dir, write_json
from .recommend import evidence_from_panel, recommend
from .service import load_context


def score(ctx, asof: pd.Timestamp) -> dict:
    cfg = ctx.cfg
    readings = evidence_from_panel(ctx.panel, asof, cfg["features"]["max_age_h"])
    out = recommend(asof, ctx.grounds, ctx.stations, readings, ctx.wt, ctx.models, ctx.meta, cfg, daily=ctx.daily, mode={})
    rows = out["rows"]
    if not rows:
        return {}
    conf = [r["confidence"] for r in rows]
    ages = [r["nearest_station"]["age_h"] for r in rows if r["nearest_station"]]
    dists = [r["nearest_station"]["distance_km"] for r in rows if r["nearest_station"]]
    return {"asof": asof, "mean_median": float(np.mean([r["pm25"]["median"] for r in rows])), "n_high": conf.count("HIGH"),
            "n_low": conf.count("LOW"), "max_age": max(ages) if ages else 0.0, "max_dist": max(dists) if dists else 0.0,
            "n_go": sum(r["decision"] == "GO" for r in rows)}


def pick(ctx) -> list[dict]:
    cfg = ctx.cfg
    ve = pd.Timestamp(cfg["splits"]["val_end"])
    last = ctx.panel.ts[-1] - pd.Timedelta(hours=40)
    days = pd.date_range(ve.normalize(), last.normalize(), freq="D")
    issue_times = [d + pd.Timedelta(hours=h) for d in days for h in (6, 15)]
    issue_times = [t for t in issue_times if ve <= t <= last]
    cands = [s for s in (score(ctx, t) for t in issue_times) if s]
    if not cands:
        raise RuntimeError("no replay candidates in the test period")
    df = pd.DataFrame(cands)
    chosen, used = [], set()

    def add(i, id_, label, why):
        if i in used:
            return
        used.add(i)
        chosen.append({"id": id_, "label": label, "asof": str(df.loc[i, "asof"].isoformat()), "why": why})

    i = df["mean_median"].idxmax(); add(i, "smog", "Smoggiest morning", f"network-wide median PM2.5 about {df.loc[i, 'mean_median']:.0f} ug/m3")
    mixed = df[(df["n_high"] > 0) & (df["n_low"] > 0)]
    gap = df.assign(g=df["max_age"] * 10 + df["n_low"]).sort_values("g", ascending=False)
    i = gap.index[0]; add(i, "gap", "A station next door went quiet", f"a ground's nearest reading was {df.loc[i, 'max_age']:.0f} h old")
    i = df["mean_median"].idxmin(); add(i, "clear", "Clearest day", f"network-wide median PM2.5 about {df.loc[i, 'mean_median']:.0f} ug/m3")
    if len(mixed):
        j = (mixed["n_high"] * mixed["n_low"]).idxmax()
        add(j, "mixed", "Near and far grounds side by side", f"{df.loc[j, 'n_high']} HIGH and {df.loc[j, 'n_low']} LOW confidence rows")
    return chosen


def check_acceptance(ctx, moments: list[dict]) -> dict:
    hi = lo = 0
    for m in moments:
        s = score(ctx, pd.Timestamp(m["asof"]))
        hi += s.get("n_high", 0); lo += s.get("n_low", 0)
    return {"high_rows": hi, "low_rows": lo, "ok": bool(hi > 0 and lo > 0)}


def run(cfg: dict | None = None):
    cfg = cfg or load_config()
    ctx = load_context(cfg=cfg)
    m = pick(ctx)
    write_json(snapshot_dir() / "moments.json", m)
    chk = check_acceptance(ctx, m)
    log(f"moments: {[x['id'] + ' ' + x['asof'] for x in m]}; acceptance (HIGH and LOW both present): {chk}")
    return m, chk
