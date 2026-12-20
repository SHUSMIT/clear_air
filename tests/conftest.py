import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


@pytest.fixture(scope="session")
def small_snapshot(tmp_path_factory):
    """A small synthetic snapshot built once per test session in a temp dir (fast config)."""
    d = tmp_path_factory.mktemp("snap")
    os.environ["CAW_SNAPSHOT_DIR"] = str(d)
    os.environ["CAW_WORK_DIR"] = str(d / "work")
    import shutil
    shutil.copy(ROOT / "data" / "snapshot" / "grounds.csv", d / "grounds.csv")
    from caw import synthetic
    from caw.common import load_config
    cfg = load_config()
    cfg["model"]["n_estimators"] = 40
    cfg["features"]["issue_step_h"] = 12
    cfg["splits"]["train_end"] = "2026-10-20"
    cfg["splits"]["val_end"] = "2026-11-10"
    synthetic.make(cfg, n_stations=14, start="2026-06-01", end="2026-12-10 23:00", out_dir=d)
    from caw import backtest, features, model, moments, snapshot
    features.run(cfg); model.run(cfg); backtest.run(cfg)
    moments.run(cfg)
    return d, cfg
