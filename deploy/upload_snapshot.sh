#!/usr/bin/env bash
# Usage: bash deploy/upload_snapshot.sh <bucket>
set -euo pipefail
B="$1"
aws s3 sync data/snapshot "s3://$B/snapshot" --exclude "*" \
  --include "stations.parquet" --include "hourly_pm25.parquet" --include "weather.parquet" --include "daily.parquet" \
  --include "grounds.csv" --include "model_*" --include "model_meta.json" --include "moments.json" \
  --include "backtest.json" --include "snapshot_meta.json" --include "weather_meta.json" --include "manifest.json" \
  --include "clean_log.json" --include "stations_report.json" --include "grounds_report.md"
