"""Config, paths, .env loading and small shared helpers."""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

PLACEHOLDER_KEYS = {"", "PASTE_YOUR_KEY_HERE", "your_key_here"}


def find_root() -> Path:
    here = Path(__file__).resolve()
    cands = []
    if os.environ.get("CAW_ROOT"):
        cands.append(Path(os.environ["CAW_ROOT"]))
    cands += [here.parents[2], here.parents[1], Path.cwd()]
    for c in cands:
        if (c / "config.yaml").exists():
            return c
    raise FileNotFoundError("config.yaml not found; set CAW_ROOT")


ROOT = find_root()


def load_env(path: Path | None = None) -> None:
    """Tiny .env reader. Existing environment variables win."""
    p = path or ROOT / ".env"
    if not p.exists():
        return
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def openaq_key() -> str:
    load_env()
    key = os.environ.get("OPENAQ_API_KEY", "").strip()
    if key in PLACEHOLDER_KEYS:
        raise RuntimeError(
            "OPENAQ_API_KEY is not set. Get a free key at https://explore.openaq.org/register "
            "and paste it into .env (OPENAQ_API_KEY=...). Only `make data` needs it."
        )
    return key


def load_config(path: str | Path | None = None) -> dict:
    p = Path(path) if path else ROOT / "config.yaml"
    with open(p) as f:
        return yaml.safe_load(f)


def snapshot_dir() -> Path:
    return Path(os.environ.get("CAW_SNAPSHOT_DIR", ROOT / "data" / "snapshot"))


def raw_dir() -> Path:
    d = Path(os.environ.get("CAW_RAW_DIR", ROOT / "data" / "raw"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def cache_dir() -> Path:
    d = Path(os.environ.get("CAW_CACHE_DIR", ROOT / "data" / "cache"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def work_dir() -> Path:
    d = Path(os.environ.get("CAW_WORK_DIR", ROOT / "data" / "work"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def to_ist_naive(ts_utc: pd.Series) -> pd.Series:
    """UTC (aware or naive-as-UTC) -> Asia/Kolkata wall clock, tz-naive. All internal times use this."""
    s = pd.to_datetime(ts_utc, utc=True)
    return s.dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)


def parse_asof(value: str | datetime) -> pd.Timestamp:
    ts = pd.Timestamp(value)
    if ts.tzinfo is not None:
        ts = ts.tz_convert("Asia/Kolkata").tz_localize(None)
    return ts


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        json.dump(obj, f, indent=2, sort_keys=True, default=_json_default)


def read_json(path: Path):
    with open(path) as f:
        return json.load(f)


def _json_default(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return None if np.isnan(o) else float(o)
    if isinstance(o, (pd.Timestamp, datetime)):
        return o.isoformat()
    if isinstance(o, np.ndarray):
        return o.tolist()
    raise TypeError(f"not serialisable: {type(o)}")


def log(msg: str) -> None:
    print(f"[caw] {msg}", flush=True)
