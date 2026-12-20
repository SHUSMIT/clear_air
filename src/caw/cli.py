"""python -m caw <command>. The Makefile is a thin wrapper around these."""
from __future__ import annotations

import argparse

from .common import load_config


def main(argv=None):
    ap = argparse.ArgumentParser(prog="caw", description="Clear Air Window")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, hlp in [("stations", "discover PM2.5 stations (needs OPENAQ_API_KEY)"), ("archive", "pull the public S3 archive"),
                      ("recent", "pull the newest days from the API (needs key)"), ("clean", "quality control -> hourly_pm25.parquet"),
                      ("weather", "Open-Meteo history + recent"), ("data", "stations, archive, recent, clean, weather"),
                      ("features", "build training rows"), ("train", "train quantile models"), ("backtest", "leave-one-station-out backtest"),
                      ("moments", "pick replay moments"), ("snapshot", "features, train, backtest, moments, manifest"),
                      ("cams", "optional CAMS comparison data"), ("ingest-once", "fetch the latest readings and optionally write to DynamoDB")]:
        cmd = sub.add_parser(name, help=hlp)
        if name == "ingest-once":
            cmd.add_argument("--dry-run", action="store_true", help="fetch and validate without writing to DynamoDB")
    g = sub.add_parser("grounds-check", help="geocode grounds, apply the selection rule")
    g.add_argument("--offline", action="store_true"); g.add_argument("--apply", action="store_true")
    s = sub.add_parser("synthetic", help="write SYNTHETIC test data into data/snapshot (not real air quality)")
    s.add_argument("--stations", type=int, default=30)
    sv = sub.add_parser("serve", help="local API + UI")
    sv.add_argument("--host", default="127.0.0.1"); sv.add_argument("--port", type=int, default=8000)
    a = ap.parse_args(argv)
    cfg = load_config()

    if a.cmd == "stations":
        from . import stations; stations.run(cfg)
    elif a.cmd == "archive":
        from . import pull_archive; pull_archive.run(cfg)
    elif a.cmd == "recent":
        from . import pull_api_recent; pull_api_recent.run(cfg)
    elif a.cmd == "clean":
        from . import clean; clean.run(cfg)
    elif a.cmd == "weather":
        from . import weather; weather.run(cfg)
    elif a.cmd == "data":
        from . import clean, pull_api_recent, pull_archive, stations, weather
        stations.run(cfg); pull_archive.run(cfg); pull_api_recent.run(cfg); clean.run(cfg); weather.run(cfg)
    elif a.cmd == "features":
        from . import features; features.run(cfg)
    elif a.cmd == "train":
        from . import model; model.run(cfg)
    elif a.cmd == "backtest":
        from . import backtest; backtest.run(cfg)
    elif a.cmd == "moments":
        from . import moments; moments.run(cfg)
    elif a.cmd == "snapshot":
        from . import snapshot; snapshot.run(cfg)
    elif a.cmd == "cams":
        from . import cams; cams.run(cfg)
    elif a.cmd == "grounds-check":
        from . import grounds; grounds.run(cfg, online=not a.offline, apply=a.apply)
    elif a.cmd == "synthetic":
        from . import synthetic; synthetic.run(cfg, a.stations)
    elif a.cmd == "ingest-once":
        from . import live
        from .openaq import OpenAQClient
        import pandas as pd
        from .common import snapshot_dir
        st = pd.read_parquet(snapshot_dir() / "stations.parquet")
        client = OpenAQClient(live.get_openaq_key())
        if a.dry_run:
            ok, bad = live.fetch_and_validate(client, st, cfg)
            print(f"fetched and validated {len(ok) + len(bad)} station readings: valid {len(ok)}, dropped {len(bad)}")
            print("dry run; no DynamoDB writes")
        else:
            items = live.fetch_latest(client, st)
            ok, bad = live.validate(items, cfg)
            print(f"fetched {len(items)}, valid {len(ok)}, dropped {len(bad)}")
            print(f"wrote {live.write(ok)} items")
    elif a.cmd == "serve":
        import uvicorn
        uvicorn.run("caw.api_local:app", host=a.host, port=a.port, log_level="info")


if __name__ == "__main__":
    main()
