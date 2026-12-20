"""Bulk history from the public OpenAQ S3 archive. No key and no AWS account needed (unsigned requests).

Layout: records/csv.gz/locationid={id}/year={YYYY}/month={MM}/location-{id}-{YYYYMMDD}.csv.gz
Columns: location_id, sensors_id, location, datetime, lat, lon, parameter, units, value
Files for a location are refreshed about every 72 hours, so the newest days come from the API instead.
"""
from __future__ import annotations

import io
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import boto3
import pandas as pd
from botocore import UNSIGNED
from botocore.config import Config

from .common import load_config, log, raw_dir, snapshot_dir
from .openaq import is_pm25_units

BUCKET = "openaq-data-archive"


def _s3():
    return boto3.client("s3", region_name="us-east-1", config=Config(signature_version=UNSIGNED,
                         max_pool_connections=32, retries={"max_attempts": 8}))


def _months(start: pd.Timestamp, end: pd.Timestamp):
    cur = pd.Timestamp(start.year, start.month, 1)
    while cur <= end:
        yield cur.year, cur.month
        cur += pd.offsets.MonthBegin(1)


def _list(s3, prefix: str) -> list[dict]:
    out, token = [], None
    while True:
        kw = {"Bucket": BUCKET, "Prefix": prefix}
        if token:
            kw["ContinuationToken"] = token
        r = s3.list_objects_v2(**kw)
        out += r.get("Contents", [])
        if not r.get("IsTruncated"):
            return out
        token = r["NextContinuationToken"]


def _fetch(args):
    s3, key, dest, refresh = args
    if dest.exists() and not refresh:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    s3.download_file(BUCKET, key, str(dest))
    return dest


def pull(stations: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp, workers: int = 32) -> list[Path]:
    s3 = _s3()
    jobs = []
    recent_cut = pd.Timestamp.now().normalize() - pd.Timedelta(days=10)
    # Listing every month separately costs (stations × months) requests. The
    # archive is partitioned by year and month, and a station-year has fewer
    # than 1,000 daily objects, so list once per station-year and filter dates
    # locally. Keep the listings concurrent; downloads are separately bounded.
    prefixes = [(int(loc), year, f"records/csv.gz/locationid={int(loc)}/year={year}/")
                for loc in stations["location_id"].astype(int)
                for year in range(start.year, end.year + 1)]
    with ThreadPoolExecutor(max_workers=workers) as ex:
        listed = list(ex.map(lambda x: (x[0], x[1], _list(s3, x[2])), prefixes))
    lo, hi = pd.Timestamp(start).normalize(), pd.Timestamp(end).normalize()
    for loc, _year, objects in listed:
        for obj in objects:
            name = Path(obj["Key"]).name
            try:
                day = pd.Timestamp(name.rsplit("-", 1)[1].split(".")[0])
            except Exception:
                continue
            if day < lo or day > hi:
                continue
            dest = raw_dir() / "archive" / str(loc) / name
            jobs.append((s3, obj["Key"], dest, day >= recent_cut))
    log(f"archive: {len(jobs)} daily files to fetch (cached files are skipped)")
    with ThreadPoolExecutor(workers) as ex:
        return list(ex.map(_fetch, jobs))


def read_files(paths: list[Path]) -> pd.DataFrame:
    def read_one(p: Path):
        try:
            df = pd.read_csv(p, compression="gzip")
        except Exception as e:
            log(f"skip unreadable {p.name}: {e!r}")
            return None
        df = df[df["parameter"].astype(str).str.lower().isin(["pm25", "pm2.5"])]
        if df.empty:
            return None
        return df[["location_id", "datetime", "units", "value"]]

    # These archive partitions are many tiny gzip files. Parallel reads avoid
    # spending most of the pull time on per-file open/decompress overhead.
    with ThreadPoolExecutor(max_workers=16) as ex:
        frames = [frame for frame in ex.map(read_one, paths) if frame is not None]
    if not frames:
        return pd.DataFrame(columns=["location_id", "ts_utc", "units", "value"])
    out = pd.concat(frames, ignore_index=True)
    out["ts_utc"] = pd.to_datetime(out["datetime"], utc=True, format="ISO8601")
    out = out[out["units"].map(is_pm25_units)]
    return out[["location_id", "ts_utc", "units", "value"]].drop_duplicates(["location_id", "ts_utc"])


def run(cfg: dict | None = None):
    cfg = cfg or load_config()
    st = pd.read_parquet(snapshot_dir() / "stations.parquet")
    start = pd.Timestamp(cfg["window"]["start"])
    end = pd.Timestamp(cfg["window"]["end"]) if cfg["window"]["end"] else pd.Timestamp.now().normalize()
    paths = pull(st, start, end)
    df = read_files(paths)
    out = raw_dir() / "archive_pm25.parquet"
    df.to_parquet(out, index=False)
    log(f"archive: {len(df):,} PM2.5 rows from {df['location_id'].nunique()} stations -> {out}")
