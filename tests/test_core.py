import numpy as np
import pandas as pd
import pytest

from caw import naqi
from caw.clean import clean, flatline_mask, spike_mask
from caw.common import load_config
from caw.sun import sunrise_sunset

CFG = load_config()


@pytest.mark.parametrize("v,cat", [(0, "Good"), (30, "Good"), (31, "Satisfactory"), (60, "Satisfactory"), (61, "Moderate"),
                                   (90, "Moderate"), (91, "Poor"), (120, "Poor"), (121, "Very poor"), (250, "Very poor"), (251, "Severe")])
def test_naqi_boundaries(v, cat):
    assert naqi.category(v) == cat


def test_decision_rule():
    p = CFG["policy"]
    assert naqi.decision(90, 250, p) == "GO"
    assert naqi.decision(91, 100, p) == "CAUTION"
    assert naqi.decision(120, 250, p) == "CAUTION"
    assert naqi.decision(121, 100, p) == "NO-GO"
    assert naqi.decision(50, 80, p, visibility_m=300) == "CAUTION"


def test_confidence_rule():
    c = CFG["confidence"]
    assert naqi.confidence(1.0, 0.5, 30, c) == "HIGH"
    assert naqi.confidence(1.0, 0.5, 80, c) == "LOW"
    assert naqi.confidence(12, 0.5, 20, c) == "LOW"
    assert naqi.confidence(1, 7, 20, c) == "LOW"
    assert naqi.confidence(5, 3, 40, c) == "MEDIUM"


def test_sunrise_delhi_solstice():
    sr, ss = sunrise_sunset(pd.Timestamp("2026-12-21").date(), 28.6, 77.2)
    assert abs((sr - pd.Timestamp("2026-12-21 07:10")).total_seconds()) < 12 * 60
    assert abs((ss - pd.Timestamp("2026-12-21 17:29")).total_seconds()) < 12 * 60


def test_flatline_and_spike():
    x = np.array([5, 5, 5, 5, 5, 5, 5, 9, 8, np.nan, 7.0])
    m = flatline_mask(x, 6)
    assert m[:7].all() and not m[7:].any()
    X = np.full((6, 3), 100.0)
    X[3, 0] = 950
    sp = spike_mask(X, [np.array([1, 2]), np.array([0, 2]), np.array([0, 1])], 400)
    assert sp[3, 0] and sp.sum() == 1


def test_cleaning_rules_and_gaps_stay_gaps():
    ts = pd.date_range("2026-01-01", periods=48, freq="h", tz="UTC")
    rows = []
    for loc in (1, 2):
        for i, t in enumerate(ts):
            if loc == 1 and 10 <= i < 14:
                continue                                  # a gap
            rows.append((loc, t, "\u00b5g/m\u00b3", 80.0 + i + loc))
    raw = pd.DataFrame(rows, columns=["location_id", "ts_utc", "units", "value"])
    raw.loc[0, "value"] = -5
    raw.loc[1, "units"] = "ppm"
    raw.loc[2, "value"] = 5000
    st = pd.DataFrame({"location_id": [1, 2], "lat": [28.6, 28.61], "lon": [77.2, 77.21]})
    out, log = clean(raw, st, CFG)
    assert log["non_positive"] == 1 and log["wrong_units"] == 1 and log["above_max"] == 1
    got = out[out.location_id == 1].set_index("ts")["pm25"]
    assert got.index.to_series().diff().dt.total_seconds().max() > 3600   # gap preserved, never forward-filled


def test_no_leakage_own_readings_never_in_features(small_snapshot):
    from caw import features
    d, cfg = small_snapshot
    st, hourly, weather = features.load_snapshot_tables(cfg)
    panel = features.build_panel(hourly, st)
    wt = features.WeatherTable(weather)
    rng = np.random.default_rng(1)
    s = np.array([3] * 40)
    ti = rng.integers(200, panel.T - 60, 40)
    h = rng.integers(0, 36, 40)
    # make station 3's own series hugely distinctive, then check no feature ever carries it
    marker = panel.vals.copy()
    panel.vals[:, 3] = 123456.0
    X = features.make_features(panel, wt, cfg, s, ti, h, rng, True)
    panel.vals[:] = marker
    val_cols = [c for c in X.columns if c.startswith("val_")] + ["idw_mean"]
    assert not (X[val_cols] > 100000).any().any()
    # and the neighbours' distances never include zero (self excluded)
    assert (X["dist_1"].dropna() > 0).all()


def test_lastidx_age_semantics(small_snapshot):
    from caw import features
    d, cfg = small_snapshot
    st, hourly, _ = features.load_snapshot_tables(cfg)
    panel = features.build_panel(hourly, st)
    j = 0
    t = 500
    li = panel.lastidx[t, j]
    assert li <= t - 1                                    # a reading for hour H is only known from H+1
    assert (panel.ts[li] == panel.ts[panel.lastidx[t, j]])


def test_recommend_deterministic_and_wellformed(small_snapshot):
    from caw.service import Service
    d, cfg = small_snapshot
    svc = Service(str(d), cfg)
    asof = pd.Timestamp(cfg["splits"]["val_end"]) + pd.Timedelta(days=3, hours=6)
    a = svc.recommend({"asof": str(asof)})
    b = svc.recommend({"asof": str(asof)})
    import json
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
    assert a["rows"] and a["rows"][0]["rank"] == 1
    r = a["rows"][0]
    assert r["pm25"]["p10"] <= r["pm25"]["median"] <= r["pm25"]["p90"]
    ranks = [naqi.DECISION_RANK[x["decision"]] for x in a["rows"]]
    assert ranks == sorted(ranks)


def test_weighted_ensemble_is_used_by_recommendations(small_snapshot, monkeypatch):
    import numpy as np
    import caw.recommend as recommendation
    from caw.service import Service
    d, cfg = small_snapshot
    svc = Service(str(d), cfg)
    svc.ctx.meta["estimator"] = "ensemble"
    calls = []

    def fake_predict(models, X, feats, weights=None):
        calls.append(weights)
        z = np.zeros(len(X))
        return {"q10": z, "q50": z, "q90": z}

    monkeypatch.setattr(recommendation, "predict_log", fake_predict)
    asof = pd.Timestamp(cfg["splits"]["val_end"]) + pd.Timedelta(days=3, hours=6)
    svc.recommend({"asof": str(asof)})
    assert calls and calls[0] == svc.ctx.meta["ensemble_weights"]


def test_hide_nearest_changes_the_evidence(small_snapshot):
    from caw.service import Service
    d, cfg = small_snapshot
    svc = Service(str(d), cfg)
    asof = pd.Timestamp(cfg["splits"]["val_end"]) + pd.Timedelta(days=3, hours=6)
    base = svc.recommend({"asof": str(asof)})
    hid = svc.recommend({"asof": str(asof), "hide_nearest": "g01"})
    b = next(r for r in base["rows"] if r["ground_id"] == "g01")
    h = next(r for r in hid["rows"] if r["ground_id"] == "g01")
    assert h["nearest_station"]["location_id"] != b["nearest_station"]["location_id"]
    assert h["nearest_station"]["distance_km"] > b["nearest_station"]["distance_km"]
    assert "without_hide" in h and hid["hidden"]["g01"]["location_id"] == b["nearest_station"]["location_id"]


def test_no_future_readings_in_replay(small_snapshot):
    from caw.recommend import evidence_from_panel
    from caw.service import load_context
    d, cfg = small_snapshot
    ctx = load_context(d, cfg)
    asof = pd.Timestamp(cfg["splits"]["val_end"]) + pd.Timedelta(days=2, hours=6)
    ev = evidence_from_panel(ctx.panel, asof, 72)
    got = pd.to_datetime(ev["reported_through"].dropna())
    assert (got <= asof).all()


def test_interval_coverage_and_gate_recorded(small_snapshot):
    import json
    d, cfg = small_snapshot
    bt = json.load(open(d / "backtest.json"))
    assert "gate" in bt and "passed" in bt["gate"]
    assert 0.0 < bt["overall"]["coverage"] <= 1.0


def test_lambda_handler_routes(small_snapshot, monkeypatch):
    import json, sys
    d, cfg = small_snapshot
    monkeypatch.setenv("CAW_SNAPSHOT_DIR", str(d))
    sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "src"))
    import handler
    handler._svc = None
    r = handler.recommend_handler({"rawPath": "/api/meta"}, None)
    assert r["statusCode"] == 200 and json.loads(r["body"])["name"] == "Clear Air Window"
    page = handler.recommend_handler({"rawPath": "/"}, None)
    assert page["statusCode"] == 200 and "Clear Air Window" in page["body"]
    css = handler.recommend_handler({"rawPath": "/style.css"}, None)
    assert css["statusCode"] == 200 and css["headers"]["content-type"].startswith("text/css")
    r = handler.recommend_handler({"rawPath": "/api/recommend", "queryStringParameters": {"moment": "smog"}}, None)
    assert r["statusCode"] == 200 and json.loads(r["body"])["rows"]
    assert handler.recommend_handler({"rawPath": "/api/recommend", "queryStringParameters": {"asof": "1999-01-01"}}, None)["statusCode"] == 400
    assert handler.recommend_handler({"rawPath": "/nope"}, None)["statusCode"] == 404


def test_api_local(small_snapshot, monkeypatch):
    from fastapi.testclient import TestClient
    d, cfg = small_snapshot
    from caw import api_local
    api_local._svc = None
    c = TestClient(api_local.app)
    assert c.get("/api/meta").status_code == 200
    assert c.get("/api/recommend", params={"moment": "smog", "minutes": 90}).status_code == 200
    assert c.get("/api/backtest").status_code == 200
    assert c.get("/api/recommend", params={"asof": "2001-01-01"}).status_code == 400
