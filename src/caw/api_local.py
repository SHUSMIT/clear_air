"""Local FastAPI wrapper: same JSON as the Lambda handler, plus the static UI at /."""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .common import ROOT
from .service import Service

app = FastAPI(title="Clear Air Window")
_svc: Service | None = None


def svc() -> Service:
    global _svc
    if _svc is None:
        _svc = Service()
    return _svc


@app.get("/api/meta")
def meta():
    return svc().meta()


@app.get("/api/recommend")
def recommend(request: Request):
    try:
        return JSONResponse(svc().recommend(dict(request.query_params)))
    except (ValueError, KeyError) as e:
        raise HTTPException(400, str(e))


@app.get("/api/backtest")
def backtest():
    try:
        return JSONResponse(svc().backtest())
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))


@app.get("/api/health")
def health():
    return {"ok": True}


_web = ROOT / "web"
if _web.exists():
    app.mount("/", StaticFiles(directory=str(_web), html=True), name="web")
