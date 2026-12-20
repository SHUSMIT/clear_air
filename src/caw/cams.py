"""Optional comparison line: CAMS model PM2.5 from Open-Meteo's air-quality API (about 92 days back). Not a product dependency."""
from __future__ import annotations

import pandas as pd

from .common import load_config, log, snapshot_dir
from .weather import _get

URL = "https://air-quality-api.open-meteo.com/v1/air-quality"


def run(cfg: dict | None = None):
    cfg = cfg or load_config()
    st = pd.read_parquet(snapshot_dir() / "stations.parquet")
    rows = []
    for i in range(0, len(st), 10):
        sub = st.iloc[i:i + 10]
        p = {"latitude": ",".join(f"{x:.4f}" for x in sub["lat"]), "longitude": ",".join(f"{x:.4f}" for x in sub["lon"]),
             "hourly": "pm2_5", "past_days": 92, "forecast_days": 1, "timezone": "Asia/Kolkata"}
        data = _get(URL, p, 0.5)
        for blk, lid in zip(data if isinstance(data, list) else [data], sub["location_id"]):
            h = blk["hourly"]
            rows.append(pd.DataFrame({"location_id": int(lid), "ts": pd.to_datetime(h["time"]), "cams": pd.to_numeric(pd.Series(h["pm2_5"]), errors="coerce")}))
    df = pd.concat(rows, ignore_index=True).dropna()
    df.to_parquet(snapshot_dir() / "cams.parquet", index=False)
    log(f"cams: {len(df):,} rows (last ~92 days only)")
