"""CPU quantile models, validation-weighted ensemble, and interval calibration.

All families predict the same log-residual against the inverse-distance baseline.
Ensemble weights are selected on the first half of validation; interval width is
calibrated on the second half. The held-out stations and final test period remain
untouched until backtest.py evaluates the saved models.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from .common import load_config, log, snapshot_dir, work_dir, write_json, read_json

ALPHAS = {"q10": 0.1, "q50": 0.5, "q90": 0.9}
FAMILIES = ("lgbm", "xgboost", "catboost")
EXTENSIONS = {"lgbm": "txt", "xgboost": "json", "catboost": "cbm"}


def residual_target(df: pd.DataFrame) -> np.ndarray:
    return (np.log1p(df["y"].to_numpy("float64")) - np.log1p(df["idw_mean"].to_numpy("float64"))).astype("float32")


def _train_lgbm(train, val, feats, ytr, yva, cfg):
    import lightgbm as lgb
    m = cfg["model"]
    models = {}
    for name, alpha in ALPHAS.items():
        params = {"objective": "quantile", "alpha": alpha, "learning_rate": m["learning_rate"],
                  "num_leaves": m["num_leaves"], "min_child_samples": m["min_child_samples"],
                  "feature_fraction": m["feature_fraction"], "bagging_fraction": m["bagging_fraction"],
                  "bagging_freq": m["bagging_freq"], "lambda_l1": m["lgbm_lambda_l1"],
                  "lambda_l2": m["lgbm_lambda_l2"], "min_split_gain": m["lgbm_min_split_gain"],
                  "seed": cfg["seed"], "num_threads": m["num_threads"], "verbose": -1,
                  "deterministic": True, "force_row_wise": True}
        dtr = lgb.Dataset(train[feats], ytr)
        dva = lgb.Dataset(val[feats], yva, reference=dtr)
        models[name] = lgb.train(params, dtr, num_boost_round=m["n_estimators"], valid_sets=[dva],
                                 callbacks=[lgb.early_stopping(m["early_stopping_rounds"], verbose=False)])
        log(f"LightGBM {name}: best iteration {models[name].best_iteration}")
    return models


def _train_xgboost(train, val, feats, ytr, yva, cfg):
    import xgboost as xgb
    m = cfg["model"]
    models = {}
    for name, alpha in ALPHAS.items():
        model = xgb.XGBRegressor(
            objective="reg:quantileerror", quantile_alpha=alpha, tree_method="hist",
            n_estimators=m["n_estimators"], learning_rate=m["learning_rate"],
            max_depth=m["xgb_max_depth"], min_child_weight=m["xgb_min_child_weight"],
            subsample=m["bagging_fraction"], colsample_bytree=m["feature_fraction"],
            reg_alpha=m["xgb_reg_alpha"], reg_lambda=m["xgb_reg_lambda"], gamma=m["xgb_gamma"],
            n_jobs=m["num_threads"] or -1, random_state=cfg["seed"], verbosity=0,
            early_stopping_rounds=m["early_stopping_rounds"],
        )
        model.fit(train[feats], ytr, eval_set=[(val[feats], yva)], verbose=False)
        models[name] = model
        log(f"XGBoost {name}: best iteration {model.best_iteration}")
    return models


def _train_catboost(train, val, feats, ytr, yva, cfg):
    import catboost
    m = cfg["model"]
    models = {}
    for name, alpha in ALPHAS.items():
        loss = f"Quantile:alpha={alpha}"
        model = catboost.CatBoostRegressor(
            loss_function=loss, eval_metric=loss, iterations=m["n_estimators"],
            learning_rate=m["learning_rate"], depth=m["cat_depth"],
            l2_leaf_reg=m["cat_l2_leaf_reg"], random_strength=m["cat_random_strength"],
            subsample=m["bagging_fraction"], bootstrap_type="Bernoulli",
            thread_count=m["num_threads"] or -1, random_seed=cfg["seed"],
            verbose=False, allow_writing_files=False,
        )
        model.fit(train[feats], ytr, eval_set=(val[feats], yva),
                  early_stopping_rounds=m["early_stopping_rounds"], verbose=False)
        models[name] = model
        log(f"CatBoost {name}: best iteration {model.get_best_iteration()}")
    return models


def train_models(train: pd.DataFrame, val: pd.DataFrame, feats: list[str], cfg: dict) -> dict:
    """Fit three regularized CPU quantile families on identical rows and splits."""
    ytr, yva = residual_target(train), residual_target(val)
    return {
        "lgbm": _train_lgbm(train, val, feats, ytr, yva, cfg),
        "xgboost": _train_xgboost(train, val, feats, ytr, yva, cfg),
        "catboost": _train_catboost(train, val, feats, ytr, yva, cfg),
    }


def predict_families_log(models: dict, X: pd.DataFrame, feats: list[str]) -> dict:
    """Predict sorted log-residual quantiles for each available model family."""
    out = {}
    for family, family_models in models.items():
        if family not in FAMILIES:
            continue
        preds = {}
        for name in ALPHAS:
            estimator = family_models[name]
            if family == "lgbm":
                import lightgbm as lgb  # noqa: F401
                value = estimator.predict(X[feats], num_iteration=estimator.best_iteration or None)
            else:
                value = estimator.predict(X[feats])
            preds[name] = np.asarray(value, dtype="float64")
        ordered = np.sort(np.vstack([preds[n] for n in ALPHAS]), axis=0)
        out[family] = {"q10": ordered[0], "q50": ordered[1], "q90": ordered[2]}
    return out


def predict_log(models: dict, X: pd.DataFrame, feats: list[str], weights: dict | None = None) -> dict:
    """Predict weighted ensemble quantiles; legacy single-LightGBM models still load."""
    if "q10" in models and all(k in models for k in ALPHAS):
        pred = {n: np.asarray(models[n].predict(X[feats], num_iteration=models[n].best_iteration or None), dtype="float64")
                for n in ALPHAS}
        ordered = np.sort(np.vstack([pred[n] for n in ALPHAS]), axis=0)
        return {"q10": ordered[0], "q50": ordered[1], "q90": ordered[2]}
    fam = predict_families_log(models, X, feats)
    if not fam:
        raise ValueError("no trained model family is available")
    weights = weights or {name: 1 / len(fam) for name in fam}
    active = {name: float(weights.get(name, 0.0)) for name in fam}
    total = sum(active.values())
    active = {name: value / total for name, value in active.items()}
    blend = {q: sum(active[name] * family[q] for name, family in fam.items()) for q in ALPHAS}
    ordered = np.sort(np.vstack([blend[n] for n in ALPHAS]), axis=0)
    return {"q10": ordered[0], "q50": ordered[1], "q90": ordered[2]}


def fit_ensemble_weights(models: dict, val: pd.DataFrame, feats: list[str], step: float = 0.05) -> tuple[dict, dict]:
    """Select a nonnegative simplex blend by MAE on the weight-tuning validation partition."""
    preds = predict_families_log(models, val, feats)
    names = [name for name in FAMILIES if name in preds]
    if not names:
        raise ValueError("no model families available for ensemble weighting")
    base = np.log1p(val["idw_mean"].to_numpy("float64"))
    y = val["y"].to_numpy("float64")
    grid_n = int(round(1.0 / step))
    candidates = []
    if len(names) == 1:
        candidates = [{names[0]: 1.0}]
    elif len(names) == 2:
        candidates = [{names[0]: i / grid_n, names[1]: 1 - i / grid_n} for i in range(grid_n + 1)]
    else:
        for i in range(grid_n + 1):
            for j in range(grid_n - i + 1):
                k = grid_n - i - j
                candidates.append({names[0]: i / grid_n, names[1]: j / grid_n, names[2]: k / grid_n})
    best_weights, best_mae = None, float("inf")
    for candidate in candidates:
        residual = sum(candidate[name] * preds[name]["q50"] for name in names)
        point = np.expm1(base + residual).clip(min=0)
        mae = float(np.mean(np.abs(point - y)))
        if mae < best_mae:
            best_weights, best_mae = candidate, mae
    return best_weights, {"mae": best_mae, "step": step, "rows": int(len(val)), "weights": best_weights}


def apply_calibration(q: dict, base_log: np.ndarray, factor: float) -> dict:
    """Return PM2.5 quantiles. factor scales the residual interval around the median."""
    med = q["q50"]
    lo = med - factor * (med - q["q10"])
    hi = med + factor * (q["q90"] - med)
    f = lambda r: np.expm1(np.asarray(base_log, "float64") + np.asarray(r, "float64")).clip(min=0)  # noqa: E731
    return {"q10": f(lo), "q50": f(med), "q90": f(hi)}


def fit_calibration(q: dict, val: pd.DataFrame, target: float, grid=None) -> tuple[float, dict]:
    """Choose interval factor on the later validation partition, not the final test."""
    base = np.log1p(val["idw_mean"].to_numpy("float64"))
    y = val["y"].to_numpy("float64")
    grid = grid if grid is not None else np.arange(0.5, 3.001, 0.025)
    best, best_gap, cov = 1.0, 9.0, {}
    for f in grid:
        c = apply_calibration(q, base, f)
        cv = float(np.mean((y >= c["q10"]) & (y <= c["q90"])))
        cov[round(float(f), 2)] = cv
        if abs(cv - target) < best_gap:
            best, best_gap = float(f), abs(cv - target)
    return best, {"coverage_at_1": cov.get(1.0, float("nan")), "coverage_at_factor": cov[round(best, 2)]}


def interval_table_from_idw(val: pd.DataFrame, edges=(0, 2, 5, 10, 1e9)) -> list[dict]:
    """Fallback estimator uncertainty: log-ratio quantiles by nearest-station distance."""
    r = np.log1p(val["y"].to_numpy("float64")) - np.log1p(val["idw_mean"].to_numpy("float64"))
    d = val["min_dist"].to_numpy("float64")
    rows = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        mask = (d >= lo) & (d < hi)
        if mask.sum() < 30:
            mask = np.ones_like(mask)
        rows.append({"lo": lo, "hi": hi, "q10": float(np.quantile(r[mask], 0.1)),
                     "q50": float(np.quantile(r[mask], 0.5)), "q90": float(np.quantile(r[mask], 0.9)),
                     "n": int(mask.sum())})
    return rows


def save(models: dict, meta: dict) -> None:
    d = snapshot_dir()
    for family, family_models in models.items():
        ext = EXTENSIONS[family]
        for name, estimator in family_models.items():
            path = d / f"model_{family}_{name}.{ext}"
            if family == "lgbm":
                estimator.save_model(str(path), num_iteration=estimator.best_iteration or None)
            else:
                estimator.save_model(str(path))
    write_json(d / "model_meta.json", meta)


def load(d=None):
    d = d or snapshot_dir()
    meta = read_json(d / "model_meta.json")
    models = {}
    active = [f for f in FAMILIES if float(meta.get("ensemble_weights", {}).get(f, 0.0)) > 0]
    families = active if __import__("os").environ.get("CAW_INFERENCE_ONLY") == "1" else list(FAMILIES)
    for family in families:
        ext = EXTENSIONS[family]
        paths = {name: d / f"model_{family}_{name}.{ext}" for name in ALPHAS}
        if not all(path.exists() for path in paths.values()):
            # Read snapshots created before the multi-family benchmark.
            if family == "lgbm":
                old = {name: d / f"model_{name}.txt" for name in ALPHAS}
                if all(path.exists() for path in old.values()):
                    models[family] = {name: lgb.Booster(model_file=str(path)) for name, path in old.items()}
            continue
        if family == "lgbm":
            import lightgbm as lgb
            models[family] = {name: lgb.Booster(model_file=str(path)) for name, path in paths.items()}
        elif family == "xgboost":
            import xgboost as xgb
            family_models = {}
            for name, path in paths.items():
                estimator = xgb.XGBRegressor()
                estimator.load_model(str(path)); family_models[name] = estimator
            models[family] = family_models
        else:
            import catboost
            family_models = {}
            for name, path in paths.items():
                estimator = catboost.CatBoostRegressor()
                estimator.load_model(str(path), format="cbm"); family_models[name] = estimator
            models[family] = family_models
    return models, meta


def run(cfg: dict | None = None):
    cfg = cfg or load_config()
    wd = work_dir()
    if not (wd / "features_train.parquet").exists():
        from . import features
        features.run(cfg)
    fm = read_json(wd / "features_meta.json")
    feats = fm["feature_names"]
    train, val = pd.read_parquet(wd / "features_train.parquet"), pd.read_parquet(wd / "features_val.parquet")
    # Keep validation roles separate in time: early third for early stopping,
    # middle third for blend weights, final third for interval calibration.
    q1, q2 = val["_ti"].quantile([1 / 3, 2 / 3]).to_numpy() if len(val) else (0.0, 0.0)
    stop = val[val["_ti"] <= q1].reset_index(drop=True)
    tune = val[(val["_ti"] > q1) & (val["_ti"] <= q2)].reset_index(drop=True)
    calibrate = val[val["_ti"] > q2].reset_index(drop=True)
    if min(len(stop), len(tune), len(calibrate)) < 10:
        stop = tune = calibrate = val
    models = train_models(train, stop, feats, cfg)
    weights, weight_meta = fit_ensemble_weights(models, tune, feats, cfg["model"]["ensemble_weight_step"])
    q = predict_log(models, calibrate, feats, weights)
    factor, cov = fit_calibration(q, calibrate, cfg["model"]["target_coverage"])
    log(f"ensemble weights {weights}; tuning MAE {weight_meta['mae']:.2f}")
    log(f"calibration factor {factor:.2f}; later-validation coverage {cov}")
    meta = {"feature_names": feats, "use_blh": fm["use_blh"], "k": cfg["features"]["k"],
            "calibration_factor": factor, "validation_coverage": cov,
            "ensemble_weights": weights, "weight_tuning": weight_meta,
            "target_transform": "log1p_residual_vs_idw", "estimator": "ensemble",
            "idw_interval_table": interval_table_from_idw(calibrate),
            "train_station_ids": fm["train_station_ids"], "holdout_station_ids": fm["holdout_station_ids"],
            "window": fm["window"], "seed": cfg["seed"], "splits": cfg["splits"],
            "staleness_delay": cfg["features"]["staleness_delay"], "hide_nearest": cfg["features"]["hide_nearest"],
            "n_train_rows": int(len(train)), "n_val_rows": int(len(val)),
            "n_early_stop_rows": int(len(stop)), "n_weight_rows": int(len(tune)),
            "n_calibration_rows": int(len(calibrate))}
    save(models, meta)
    log("all three model families saved")
