"""Fill the newest days (the archive is 2-3 days behind) from the API hourly endpoint."""
from __future__ import annotations

import pandas as pd

from .common import load_config, log, raw_dir, snapshot_dir
from .openaq import OpenAQClient, is_pm25_units, utc_of


def fetch_sensor_hours(client: OpenAQClient, sensor_id: int, t0: pd.Timestamp, t1: pd.Timestamp) -> list[dict]:
    params = {"datetime_from": t0.strftime("%Y-%m-%dT%H:%M:%SZ"), "datetime_to": t1.strftime("%Y-%m-%dT%H:%M:%SZ")}
    rows = []
    # OpenAQ documents /hours as the preferred endpoint; /measurements/hourly
    # is equivalent but legacy. Both return period.datetimeFrom and parameter.units.
    res = list(client.pages(f"/sensors/{sensor_id}/hours", params, limit=1000))
    for r in res:
        period = r.get("period") or {}
        ts = utc_of(period.get("datetimeFrom")) or utc_of(r.get("datetime"))
        units = (r.get("parameter") or {}).get("units")
        if ts is None or r.get("value") is None:
            continue
        rows.append({"ts_utc": ts, "units": units, "value": r["value"]})
    return rows


def run(cfg: dict | None = None):
    cfg = cfg or load_config()
    client = OpenAQClient(min_interval=cfg["openaq"]["rate_min_interval_s"])
    st = pd.read_parquet(snapshot_dir() / "stations.parquet")
    arch_p = raw_dir() / "archive_pm25.parquet"
    arch = pd.read_parquet(arch_p) if arch_p.exists() else pd.DataFrame(columns=["location_id", "ts_utc"])
    last = arch.groupby("location_id")["ts_utc"].max() if len(arch) else pd.Series(dtype="datetime64[ns, UTC]")
    now = pd.Timestamp.now(tz="UTC").floor("h")
    start = pd.Timestamp(cfg["window"]["start"], tz="UTC")
    out = []
    for i, r in st.iterrows():
        t0 = (last.get(r.location_id, start) - pd.Timedelta(days=1)).floor("h")
        rows = fetch_sensor_hours(client, int(r.sensor_id), t0, now)
        for x in rows:
            x["location_id"] = int(r.location_id)
        out += rows
        if (i + 1) % 10 == 0:
            log(f"api recent: {i + 1}/{len(st)} stations")
    df = pd.DataFrame(out, columns=["location_id", "ts_utc", "units", "value"])
    if len(df):
        df["ts_utc"] = pd.to_datetime(df["ts_utc"], utc=True, format="ISO8601")
        df = df[df["units"].map(is_pm25_units)]
    df.to_parquet(raw_dir() / "api_pm25.parquet", index=False)
    log(f"api recent: {len(df):,} rows")
