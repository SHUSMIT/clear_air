# Clear Air Window. Run `make help`.
PY ?= python3
export PYTHONPATH := src

.PHONY: help install synthetic data grounds-check cams features train backtest moments snapshot serve test clean-work ingest-once ingest-check
help:
	@echo "install        pip install -r requirements.txt"
	@echo "synthetic      write SYNTHETIC test data into data/snapshot (no key, no network). Not real air quality."
	@echo "data           REAL data: stations, S3 archive, API recent, cleaning, weather (needs OPENAQ_API_KEY in .env)"
	@echo "grounds-check  geocode the candidate grounds and apply the near/far selection rule (needs stations.parquet)"
	@echo "cams           optional CAMS comparison data"
	@echo "snapshot       features, train, backtest, moments, manifest (from the parquet files in data/snapshot; no key)"
	@echo "serve          local API plus UI at http://127.0.0.1:8000"
	@echo "test           pytest"
	@echo "ingest-check   fetch and validate live OpenAQ readings without AWS writes"

install:
	$(PY) -m pip install -r requirements.txt
synthetic:
	$(PY) -m caw synthetic
data:
	$(PY) -m caw data
grounds-check:
	$(PY) -m caw grounds-check
cams:
	$(PY) -m caw cams
features:
	$(PY) -m caw features
train:
	$(PY) -m caw train
backtest:
	$(PY) -m caw backtest
moments:
	$(PY) -m caw moments
snapshot:
	$(PY) -m caw snapshot
serve:
	$(PY) -m caw serve
test:
	$(PY) -m pytest -q
ingest-once:
	$(PY) -m caw ingest-once
ingest-check:
	$(PY) -m caw ingest-once --dry-run
clean-work:
	rm -rf data/work data/cache
