# Clear Air Window

Clear Air Window estimates air quality at outdoor locations when monitoring stations are sparse or report at different times. It compares nearby PM2.5 readings, their age and distance, weather, and historical patterns to rank practice locations and time slots.

The current live service covers Delhi NCR. The demo is framed around choosing a ground and practice time, while the same approach can support campuses, parks, school grounds, and outdoor events in other areas when suitable monitor data is available. It has not been validated outside Delhi NCR.

## Dashboard

[Open the live dashboard](https://main.d2puof328pvcsp.amplifyapp.com)

![Clear Air Window live dashboard with the Delhi NCR map and ranked locations](docs/images/dashboard-map.png)

## Past checks

The held-out comparison includes 4,832 readings across 12 stations. Mean absolute error is 42.9 µg/m³ for the estimate, 59.9 for the nearest monitor, and 54.5 for inverse-distance weighting. The 80% interval covered 77.3% of readings. These are monitor-to-monitor checks, not measurements at practice grounds.

![Past checks summary with held-out error charts and interval coverage](docs/images/past-checks.png)

## 3D ground view

![Rendered 3D ground view with the selected location's air verdict](docs/images/ground-view-3d.png)

## What it includes

- Live PM2.5 readings from 59 CPCB monitors in Delhi NCR, via OpenAQ.
- Hourly ground estimates and an 80% range, using historical PM2.5 and Open-Meteo weather.
- One latest-slot ranking card per ground, with a ground's worst slot shown inline when relevant.
- A map with zoom, full-screen view, and directions to mapped locations.
- A rotatable 3D ground view that reflects forecast weather and the selected verdict.
- Held-out station checks for estimate error and interval coverage.

## AWS deployment

- **Dashboard:** [AWS Amplify](https://main.d2puof328pvcsp.amplifyapp.com)
- **API:** [AWS Lambda Function URL](https://sagw3eoinn4vst4l32uuxsbzbq0qjdyz.lambda-url.ap-southeast-2.on.aws/)
- **Region:** Asia Pacific (Sydney), `ap-southeast-2`
- **Services:** Amplify Hosting, Lambda, ECR, S3, DynamoDB, EventBridge, Step Functions, Systems Manager Parameter Store, and CloudWatch Logs.
- **Live ingest:** an enabled EventBridge schedule starts the ingest workflow every five minutes. Monitor timestamps can be older than the fetch time.

## Run locally

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:PYTHONPATH = "src"
python -m pytest -q
python -m caw serve
```

The local server opens at `http://127.0.0.1:8000`. The checked-in snapshot is real Delhi NCR data; live OpenAQ ingestion requires an OpenAQ API key in `.env`.

## Data and attribution

- Air-quality monitoring data: [OpenAQ](https://openaq.org), including CPCB and DPCC providers.
- Weather: [Open-Meteo](https://open-meteo.com/), CC BY 4.0.
- Map and reverse-geocoded locality labels: © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), ODbL.
- PM2.5 reference bands: CPCB National AQI. The dashboard's hourly verdicts use these as practical reference bands, not as an official sports-safety standard.

## AI tools used

ChatGPT assisted with coding, tests, documentation, and review.
