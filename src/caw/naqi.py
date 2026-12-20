"""CPCB National AQI PM2.5 bands and the team decision rule."""
from __future__ import annotations

# (upper bound inclusive, name, colour). CPCB bands in ug/m3: 0-30, 31-60, 61-90, 91-120, 121-250, >250.
BANDS = [
    (30, "Good", "#00a651"),
    (60, "Satisfactory", "#8cc63f"),
    (90, "Moderate", "#f2c200"),
    (120, "Poor", "#f08a00"),
    (250, "Very poor", "#d7261e"),
    (float("inf"), "Severe", "#7e0023"),
]

DECISION_RANK = {"GO": 0, "CAUTION": 1, "NO-GO": 2}


def _r(x: float) -> int:
    """Round half up to a whole ug/m3, the resolution CPCB bands are written in."""
    return int(x + 0.5) if x >= 0 else 0


def category(pm25: float) -> str:
    v = _r(pm25)
    for hi, name, _ in BANDS:
        if v <= hi:
            return name
    return "Severe"


def colour(pm25: float) -> str:
    v = _r(pm25)
    for hi, _, col in BANDS:
        if v <= hi:
            return col
    return BANDS[-1][2]


def decision(median: float, p90: float, policy: dict, visibility_m: float | None = None) -> str:
    """Use Indian PM2.5 concentration bands for the point verdict; retain interval separately."""
    m = _r(median)
    if m > policy["caution_median"]:
        d = "NO-GO"
    elif m <= policy["go_median"]:
        d = "GO"
    else:
        d = "CAUTION"
    if visibility_m is not None and visibility_m == visibility_m and visibility_m < policy["visibility_downgrade_m"]:
        d = {"GO": "CAUTION", "CAUTION": "NO-GO", "NO-GO": "NO-GO"}[d]
    return d


def confidence(dist_km: float | None, age_h: float | None, width: float | None, cfg: dict, median: float | None = None) -> str:
    """HIGH: nearest reading close and fresh. LOW: far, old or a wide interval (LOW wins ties). Else MEDIUM.
    The width limit is absolute (60 ug/m3) unless low_width_rel is set, then max(60, rel * median)."""
    if dist_km is None or age_h is None or width is None:
        return "LOW"
    limit = cfg["low_width"]
    if median is not None and cfg.get("low_width_rel"):
        limit = max(limit, cfg["low_width_rel"] * median)
    if dist_km > cfg["low_dist_km"] or age_h > cfg["low_age_h"] or width > limit:
        return "LOW"
    if dist_km < cfg["high_dist_km"] and age_h < cfg["high_age_h"]:
        return "HIGH"
    return "MEDIUM"


def ago_text(age_h: float | None) -> str:
    if age_h is None or age_h != age_h:
        return "no recent reading"
    if age_h < 1 / 60:
        return "under 1 h ago"
    if age_h < 1:
        return f"{int(round(age_h * 60))} min ago"
    if age_h < 48:
        h = int(age_h)
        m = int(round((age_h - h) * 60))
        return f"{h} h ago" if m < 5 else f"{h} h {m} min ago"
    d = int(age_h // 24)
    h = int(round(age_h - 24 * d))
    return f"{d} d {h} h ago"
