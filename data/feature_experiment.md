# Feature experiment (validation only)

Date: 2026-12-19. The current feature set already gives the estimator each selected station's distance, reading age, PM2.5 value, and 3-hour change, plus the inverse-distance aggregate and weather. I tested adding an explicit aggregate that weights each station by `1 / distance² * exp(-age / 6 hours)`.

On the existing validation split, the saved CatBoost median gave MAE **45.461 µg/m³**. Refitting the same CatBoost quantile setup with the additional age-decayed aggregate gave **45.520 µg/m³** (best iteration 78). It did not improve the validation score, so the feature was not adopted. The final held-out-station/time test remains untouched by this comparison; see `data/snapshot/backtest.json` for the project test metrics.

This single experiment is not a broad hyperparameter search. The regularized tree settings, early stopping, validation-only family weighting, and held-out station/time evaluation remain as configured in `config.yaml`.
