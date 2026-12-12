"""Glue for the CLI and API: fetch rates, backtest, forecast, log and score."""
from __future__ import annotations

import time

from app.fx import data, model, news, paper

_cache: dict = {}
TTL = 3600


def rates(source: str | None = None) -> tuple[list[data.Rate], str]:
    key = source or data.mode()
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < TTL:
        return hit[1], hit[2]
    r, src = data.get_rates(source)
    _cache[key] = (time.time(), r, src)
    return r, src


def run_backtest(horizon: int = 1, source: str | None = None, **paper_kw) -> dict:
    r, src = rates(source)
    res = model.backtest(r, model.BacktestConfig(horizon=horizon, paper=model.PaperRules(**paper_kw)))
    return {"source": src, **res}


def daily_call(horizon: int = 1, source: str | None = None, with_news: bool = True, log: bool = True) -> dict:
    r, src = rates(source)
    bt = model.backtest(r, model.BacktestConfig(horizon=horizon))
    fc = model.forecast(r, horizon, backtest_result=bt)
    nw = news.recent_news() if with_news else None
    entries = paper.score(r, src)
    entry = paper.record(fc, src, nw) if log else None
    return {"source": src, "forecast": fc, "news": nw, "logged": entry is not None,
            "paper_log": paper.summary(paper.load() if log else entries),
            "disclaimer": "Practice forecast with virtual money. Not financial advice; exchange rates are close to "
                          "a random walk and this model has not shown a reliable edge over 'tomorrow = today'."}
