"""HTTP API for the USD/INR forecaster (practice only, virtual money)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from app.fx import data, paper, service

router = APIRouter(prefix="/fx", tags=["USD/INR forecast"])


def _wrap(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except data.DataError as e:
        raise HTTPException(503, str(e)) from e
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


@router.get("/backtest")
def backtest(horizon: int = Query(1, ge=1, le=20), cost_bps: float = Query(3.0, ge=0, le=100),
             threshold_bps: float = Query(1.0, ge=0, le=500), curves: bool = False) -> dict:
    res = _wrap(service.run_backtest, horizon, cost_bps=cost_bps, threshold_bps=threshold_bps)
    if not curves:
        res.pop("equity_curves", None)
    return res


@router.get("/forecast")
def forecast(horizon: int = Query(1, ge=1, le=20), news: bool = True) -> dict:
    """Latest forecast, without logging it."""
    return _wrap(service.daily_call, horizon, with_news=news, log=False)


@router.post("/forecast")
def forecast_and_log(horizon: int = Query(1, ge=1, le=20), news: bool = True) -> dict:
    """Make today's forecast and write it to the paper log so it gets scored later."""
    return _wrap(service.daily_call, horizon, with_news=news, log=True)


@router.get("/paper")
def paper_log() -> dict:
    entries = paper.load()
    return {"summary": paper.summary(entries), "entries": entries[-200:]}
