# Clear Air Window

A tool for comparing air quality across practice locations when nearby monitoring data is sparse or delayed.

It answers one question: **of my candidate grounds and today's practice slots, which (ground, slot) should I pick, and how much should I trust that answer?**

The hard part from the brief is a ground with a station next door beside a ground that only has a distant reading from hours ago. The tool treats that as the core problem. Every ground row shows the nearest reading, its distance and how long ago it reported. A "hide the nearest station" switch removes the station next door and shows the estimate and its interval change in front of you. A backtest page reports how wrong the estimate is, by distance and by age of the evidence.

## Status of the data in this folder

`data/snapshot` holds real OpenAQ/Open-Meteo data for Delhi NCR: 59 CPCB monitors, hourly PM2.5 from 2025-10-01 through 2026-12-19, and 11 active, source-verified campus or sports-complex candidates. The UI does not show the synthetic-data banner. Predictions are still estimates at candidate grounds, not measurements at cricket pitches.

The current OpenAQ v3 endpoints, response fields, free-key rate limits, latest-value caveat, and this machine's live dry-run result are documented in [the OpenAQ field report](data/openaq_v3_report.md).

The active ground list now uses institutions that document a cricket ground, pitch, or practice nets. Evidence links and pin precision are recorded in [the ground verification report](data/ground_verification.md). Some positions are campus-area or venue-listing pins rather than GPS coordinates captured at the pitch; verify these visually before treating distances below a kilometre as exact. The active set includes five grounds within 2 km of a monitor and two more than 8 km away.

## Quick start (no key, no network)

### Windows PowerShell

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:PYTHONPATH = "src"
python -m pytest -q
python -m caw serve
```

### macOS / Linux

```
python3 -m venv .venv && source .venv/bin/activate
make install
make test            # unit tests, no network
make serve           # http://127.0.0.1:8000
```

## Real data (needs the free OpenAQ key)

1. Get a key at https://explore.openaq.org/register and paste it into `.env` as `OPENAQ_API_KEY=...`.
2. `make data` pulls stations, the public S3 archive (no AWS account needed), the newest days from the API, cleans, and fetches Open-Meteo weather. OpenAQ's free-key limits are 60 requests/minute and 2,000/hour; the client waits 1.85 seconds between calls and honors `Retry-After`/`x-ratelimit-reset` on 429 responses. API responses are cached in `data/cache`, so the pull can be re-run. The OpenAQ API requires the key; Open-Meteo does not.
3. `make grounds-check` geocodes candidate grounds and looks for cricket pitches in OpenStreetMap. Add `--apply` through `python3 -m caw grounds-check --apply` to write the suggested active set into `grounds.csv`. Check each point on a map before trusting it.
4. `make snapshot` builds training rows, trains the models, runs the backtest, picks the replay moments and writes a manifest. Review the held-out test metrics and coverage before presenting the estimates. `make ingest-check` exercises live OpenAQ latest-reading fetch and validation without writing to AWS.

## What it does

- **Station discovery** from OpenAQ for the Delhi NCR box, PM2.5 only, regulatory monitors only.
- **History** from the OpenAQ S3 archive from 2025-10-01 (two smog seasons), with the last days from the API because archive files lag by about 72 hours.
- **Cleaning** (every rule logs how many rows it removed to `clean_log.json`): drop non-positive values, values above 1000, wrong units and nulls; resample 15-minute sources to hourly means needing 3 of 4 readings; set runs of 6 or more identical values to missing; set one-hour spikes above 400 that also sit 400 above the median of the 5 nearest stations to missing. Gaps stay gaps and are never forward-filled, because a gap is information about staleness.
- **Training rows.** Every station is treated in turn as a ground with no station. Inputs come only from the other stations: for the 6 nearest available ones, the distance, the age of the last reading, its value and its 3 hour trend; plus summary features (inverse-distance mean, minimum distance, mean age, spread, station counts within 3 and 10 km); plus weather at the target and the hour of day. The station's own readings are only ever the target.
- **Simulated staleness.** On top of real gaps, each neighbour gets an extra reporting delay drawn from 0-1 h (60%), 1-3 h (25%), 3-12 h (10%), 12-48 h (5%), seeded. The nearest one or two stations are also removed from the evidence at random (0: 70%, 1: 20%, 2: 10%) so the model sees distant evidence often enough to learn how much to discount it.
- **Model.** LightGBM, XGBoost, and CatBoost quantile models (10%, 50%, 90%) use the same log-residual target relative to inverse-distance weighting and regularized CPU settings. Chronological validation is split into early stopping, ensemble weight tuning, and interval calibration segments. The held-out test period is used only for the reported comparison. Here the fitted weights are CatBoost 1.0, XGBoost 0.0, LightGBM 0.0 because CatBoost won on the weight-tuning slice; the dashboard still compares all three families. The app uses the selected model only if it beats the nearest-station baseline beyond 5 km; otherwise it falls back to IDW. The snapshot records weights and held-out metrics in `model_meta.json` and `backtest.json`.
- **Strict splits.** Time: training issue times before 2026-11-20, validation to 2026-12-03, test after. Space: 20% of stations are never targets in training. Metrics are reported only on held-out stations in the test period.
- **Recommendation** (`recommend()` is one pure function: same inputs, identical JSON). For each ground and slot (morning 06:30 and afternoon 15:30, 120 minutes by default, clipped to daylight) it returns a median, an 80% range, a CPCB category, a decision and a confidence label. The dashboard ranks one latest slot per ground and shows that ground's most severe other slot inline when its verdict differs, avoiding duplicate ground cards without hiding the worse outlook.
  - The displayed playability verdict follows the median PM2.5 concentration band: GO at or below 90, CAUTION from 91 to 120, and NO-GO above 120 µg/m³. Visibility below 500 m can downgrade the verdict by one level. The P10–P90 range remains visible beside it. These are practical demo categories mapped to Indian CPCB concentration bands, not an official hourly sports-safety standard.
  - Nearest-station distance, report age, and the P10–P90 interval are shown as evidence; confidence badges are not shown in the UI.
- **Replay clock.** Every run takes an `asof` time and uses only readings known by then, so a recorded session is identical on every machine and "last reported 4 h ago" can be shown on purpose. The UI labels the mode: `REPLAY (snapshot, ...)` or `LIVE - feed checked N min ago`; individual station evidence shows the source-reported measurement age.

## Honest limits

- PM2.5 only. Stations are regulatory monitors, not the pitch itself. Thresholds are a team rule.
- The training snapshot is a fixed window (dates are in `snapshot_meta.json`). Staleness during training is simulated, using the distribution above, on top of real gaps.
- In replay mode the weather for the practice hours is reanalysis, which stands in for a forecast. It is slightly more accurate than a real forecast would be. Live mode uses the Open-Meteo forecast. The backtest therefore flatters the weather terms a little.
- Replay treats a reading for hour H as known from H+1. Real feeds can lag by 1 to 3 hours. The simulated delays cover this in training, but the replay clock does not add them.
- The hidden-station test and held-out test score are monitor-to-monitor experiments. They show how the estimator behaves with sparse/stale station evidence; they do not validate concentration at an actual cricket pitch, which has no reference instrument in this snapshot.
- The product gate: the trained estimator is used only if it beats the nearest station on mean absolute error where the nearest reading is more than 5 km away. If it does not, the plain inverse-distance estimator is used and the confidence labels still work. Detailed family scores and weights remain in the saved backtest for project review; the dashboard's "Past checks" tab shows plain-language comparisons without model-family or cloud-service names.
- Interval coverage is checked against a 70 to 90% band for an 80% interval. The number actually achieved is on the "Past checks" tab.
- The tested explicit age-decayed neighbour aggregate did not improve validation MAE, so it was not added; see [feature experiment notes](data/feature_experiment.md).
- OpenAQ v3 discovery, hourly archive, and latest routes were checked against the current API docs and exercised with the supplied key. The hourly archive returned the training data; a live AWS ingest fetched 59 stations and wrote them to DynamoDB. The client paces requests under the documented free-key limits and handles rate-limit responses.
- Open-Meteo historical weather returned boundary layer height for this snapshot; the AWS live recommendation route also successfully fetched forecast weather.
- The 11 active Delhi NCR points have institution or DDA-published evidence for a cricket ground, pitch, or practice nets. This is not a claim that the grounds are currently open or in playing condition. Coordinates whose source is a campus pin still need a visual pitch-level check; JNU and Bennett are inactive because suitable pitch evidence was not found. Hindu College replaces the North Campus Rugby Stadium as the North Campus cricket candidate.

## Data sources and licences

- OpenAQ v3 (CPCB monitors via OpenAQ): https://openaq.org, accessed on the date of your `make data` run. Station discovery uses `/v3/locations` and the embedded PM2.5 sensor; recent hourly readings use the documented `/v3/sensors/{id}/hours` route; live latest readings use `/v3/locations/{id}/latest`. Licence varies by data provider; credit "OpenAQ" and the providers listed in `stations.parquet`.
- Open-Meteo weather and air-quality APIs: CC BY 4.0, free for non-commercial use. "Weather data by Open-Meteo.com".
- CPCB National AQI PM2.5 bands: 0-30 Good, 31-60 Satisfactory, 61-90 Moderate, 91-120 Poor, 121-250 Very poor, above 250 Severe.
- Map tiles and geocoding: OpenStreetMap contributors.

## Tests

`make test` covers: CPCB boundaries (30/31, 60/61, 90/91, 120/121, 250/251), the decision and confidence rules, sunrise accuracy, flat-line and spike rules, cleaning counts and gaps staying gaps, no leakage (a station's own readings never appear in its features, planted with a marker value), the replay clock (no future readings), identical JSON for identical inputs, the hide-nearest behaviour, the Lambda handler routes and the local API.

## AWS deployment and final verification

The app is deployed in `ap-southeast-2` (Sydney) in the management account because organization policy blocks `ap-south-1`. Delhi NCR is the only modeled service area.

- **Hosted dashboard:** https://main.d2puof328pvcsp.amplifyapp.com
- **Dashboard/API Function URL:** https://sagw3eoinn4vst4l32uuxsbzbq0qjdyz.lambda-url.ap-southeast-2.on.aws/
- **GitHub repository:** https://github.com/SHUSMIT/clear_air

### AWS pieces

| Piece | AWS service |
|---|---|
| Static, manually deployed dashboard | Amplify Hosting |
| Recommendation API and fallback dashboard | Lambda container image in ECR, exposed through a Function URL |
| Trained snapshot, data and model artifacts | Private S3 bucket |
| Most recently fetched OpenAQ station values | DynamoDB on-demand table |
| Scheduled live ingest | EventBridge rule -> Step Functions -> ingest Lambda -> DynamoDB |
| OpenAQ credential | SSM Parameter Store SecureString |
| Logs | CloudWatch Logs |

The scheduled rule is configured for `rate(5 minutes)` and is **enabled** for the demo. Lambda has no continuously running container or server; it runs only when the API is requested or an ingest is triggered. OpenAQ station timestamps may lag the fetch time; the dashboard shows both.

To resume scheduled ingestion from Windows PowerShell:

```powershell
$aws = "$env:LOCALAPPDATA\Programs\Amazon\AWSCLIV2\aws.exe"
& $aws events enable-rule --name clear-air-window-IngestStateMachineEvery5Min-8YqQjDm21IBO --region ap-southeast-2 --profile caw-management-deploy
```

Check the rule state with `aws events list-rules --region ap-southeast-2 --profile caw-management-deploy`. The profile needs a valid AWS CLI login session. The full deployment script is `deploy/deploy.ps1`; it rebuilds the Lambda image, uploads the snapshot, deploys the stack, and republishes Amplify.

### Sources and freshness

- **Training and live station values:** OpenAQ v3, using CPCB/DPCC and other regulatory monitors in Delhi NCR. The archive supplies historical hourly PM2.5; live `/locations/{id}/latest` requests supply the last value in each station series. OpenAQ notes that the latest value can lag and does not guarantee complete coverage: https://docs.openaq.org/resources/latest.
- **Weather:** Open-Meteo historical/reanalysis data for training and forecast data in live recommendations. Attribution and terms are documented above.
- **Official Delhi AQI cross-check:** https://aqi.delhi.gov.in/live. The page advertises hourly CPCB/DPCC readings, but at our 20 Dec 2026 check its embedded station timestamps were 08:00 IST on 13 Dec, nearly seven days old. It reports station AQI and prominent pollutant, not the raw PM2.5 concentration used by this estimator, so it is not integrated as a replacement source.
- **Map and facility finder:** OpenStreetMap tiles and a Delhi NCR extract in `web/facilities.json`, retrieved 20 Dec 2026. It includes OSM objects tagged as cricket facilities or playgrounds in the configured bbox. OSM coverage and tags are community maintained; access may be unknown or private. The 11 evidence-based shortlist locations are shown separately. OSM does not establish public access, booking, or playing condition. © OpenStreetMap contributors, ODbL.
- **Ground view:** A full-screen, on-demand Three.js WebGL scene builds an original 3D cricket oval. Orbit controls rotate and zoom; Open-Meteo forecast fields change sky, haze, cloud cover, rain, and lighting by time of day. The selected ground's air verdict and PM2.5 interval appear above the scene. A selected recommendation adds its estimated PM2.5 as haze context; this remains an estimate, not a measurement at the ground. WebGL animation pauses when the view closes.
- **Facility finder:** named OpenStreetMap facilities retain their mapped names. Generic mapped records use reverse-geocoded locality labels; the 436 labels were resolved with OpenStreetMap Nominatim. These locality labels identify the map area, not an official venue name. Google Maps directions open to each point's mapped coordinates.

A successful AWS check fetched all 59 OpenAQ station rows in about 1 minute 52 seconds; the live recommendation API returned 33 rows. At 01:27 IST on 20 Dec 2026, station measurement age was 88 minutes at best, median 118 minutes, and 0 of 59 were within 10 minutes. The five-minute schedule is a fetch cadence, not a sensor cadence. The UI labels the time the feed was checked separately from each station's reported time. Do not claim a 1-10 minute instrument-data delay.

### Verification completed

- Local suite: `python -m pytest -q` passed after the current verdict and calibration changes.
- AWS Step Functions ingest: succeeded; DynamoDB contained 59 station rows.
- AWS recommendation API: real-data live mode returned 33 ground/slot rows; the API health and held-out backtest checks passed (4,832 held-out rows).
- Amplify browser check: live mode opened by default, 33 ranked rows loaded, all five backtest charts loaded, OpenStreetMap tiles loaded, hide-nearest control worked, and no JavaScript errors occurred.
- The EventBridge schedule was enabled again on 20 Dec 2026; a manual ingest succeeded and the recommendation API returned 33 live rows.

AWS credentials are not in the repository. The OpenAQ key is stored in SSM SecureString and is not exposed in the browser or README. No paid Google Air Quality API was added.

### Three-minute demo script


## Reproduce

```
make data && make grounds-check && make snapshot && make test && make serve
```
Seed 42 is set in `config.yaml`; the same snapshot gives the same models and the same JSON.

## AI tools used

Claude (Anthropic) and OpenAI Codex were used to assist with implementation, testing, documentation, and review. Disclose any additional AI tools used by the team.
