#!/usr/bin/env bash
# Cross-platform entry point for the maintained deploy workflow.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
if ! command -v pwsh >/dev/null 2>&1; then
  echo "PowerShell 7 (pwsh), AWS CLI, and Docker are required. See README.md." >&2
  exit 2
fi
exec pwsh -NoProfile -File deploy/deploy.ps1 "$@"
