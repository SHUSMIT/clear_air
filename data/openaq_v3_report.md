# OpenAQ v3 field and request report

Checked against the official OpenAQ API v3 documentation on 2026-12-20 and exercised using the project's configured key. v1/v2 are retired; this project calls v3 routes.

## Location discovery

`GET /v3/locations?bbox=...&parameters_id=2&limit=...&page=...` uses documented fields. Bounding boxes are ordered min-X, min-Y, max-X, max-Y in WGS84. The response is a `meta` object (`page`, `limit`, `found`) plus `results[]`.

| Response field | Use in this project |
|---|---|
| `id`, `name`, `coordinates.latitude`, `coordinates.longitude` | Stable station identity, display name, and distance to candidate grounds |
| `isMonitor` | Drop locations explicitly marked false when regulatory monitors only are requested; a missing value is not treated as false |
| `sensors[].id`, `sensors[].parameter.id/name/units` | Select the PM2.5 sensor (parameter ID 2) and confirm compatible concentration units |
| `datetimeFirst.utc/local`, `datetimeLast.utc/local` | Remove locations without enough history or whose latest station data is too old |
| `provider.name`, license and attribution metadata | Preserve upstream attribution/context in station data |

The location schema documents `datetimeFirst`/`datetimeLast`, `isMonitor`, and nested `sensors`. The repository's former `VERIFY` markers for those names have been removed after docs review and a successful live pull.

## Historical hourly observations

`GET /v3/sensors/{sensor_id}/hours` is the documented precomputed hourly route. Requests use `datetime_from`, `datetime_to`, `limit`, and `page`; responses include each row's `value`, `parameter.units`, `period.interval`, `period.datetimeFrom.utc/local`, `period.datetimeTo.utc/local`, coordinates, summary, and `flagInfo.hasFlags`. The OpenAQ docs describe these records as hourly means when the upstream sensor reports faster than hourly.

The initial history pull uses OpenAQ's public S3 archive (column `datetime`) and the API to fill the trailing archive gap. Timestamps are parsed as UTC and converted to Asia/Kolkata before hourly features are built. API `flagInfo` is not present in the archive rows used for the full history; the existing cleaner therefore applies its documented range, completeness, flat-line, and spatial-spike checks. Flagged-period metadata is available from the API's sensor/location `/flags` endpoints, but is not currently fetched for the entire archive.

## Live latest observations

`GET /v3/locations/{location_id}/latest` returns `results[]` containing `datetime.utc/local`, `value`, `coordinates`, `sensorsId`, and `locationsId`. The live collector matches the configured PM2.5 sensor ID, parses UTC time, and rejects missing, future, out-of-range, or stale records. OpenAQ warns that “latest” means the last value in the time series, not necessarily the most recently ingested value; the application's timestamp-age validation is therefore required.

## Rate limits and observed run

OpenAQ's current general free-key limits are **60 requests/minute and 2,000/hour**. It returns HTTP 429 when the limit is exceeded and documents the `x-ratelimit-used`, `x-ratelimit-reset`, `x-ratelimit-limit`, and `x-ratelimit-remaining` headers. The docs describe `x-ratelimit-reset` as a timestamp but show `60` seconds in the example; the client safely handles delta seconds, Unix timestamps, HTTP dates, and ISO timestamps, and honors `Retry-After`. Calls are spaced 1.85 seconds apart. A 30-minute schedule over 59 stations is about 118 latest calls/hour before retries, well below the published hourly limit.

Observed local live dry run on 2026-12-19: **59 station requests; 59 readings passed timestamp/value validation; 0 rejected; no database writes were made.** This verifies the API key, route, current response parsing, and local validation.

Observed AWS live check on 2026-12-20: **Step Functions succeeded; 59 readings were fetched, validated, and written to DynamoDB; the live recommendation API returned 33 ground/slot rows.** The 30-minute EventBridge schedule and the end-to-end AWS path are deployed and verified.

## Official documentation

- [Locations and fields](https://docs.openaq.org/resources/locations)
- [Location query parameters and schema](https://docs.openaq.org/api/operations/locations_get_v3_locations_get)
- [Hourly sensor data and response schema](https://docs.openaq.org/api/operations/sensor_hourly_measurements_get_v3_sensors__sensors_id__hours_get)
- [Latest route and fields](https://docs.openaq.org/resources/latest)
- [Free rate limits and response headers](https://docs.openaq.org/using-the-api/rate-limits)
- [Sensor/location flags](https://docs.openaq.org/api/operations/sensor_flags_get_v3_sensors__sensor_id__flags_get)
