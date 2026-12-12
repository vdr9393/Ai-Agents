import os
from datetime import date, timedelta

import numpy as np
from fastapi.testclient import TestClient

from app.fx import data, model, paper
from app.fx.data import Rate
from app.main import app


def _rates(n=2200):
    return data.synthetic(n)


def test_features_never_look_ahead():
    p = np.array([r.inr_per_usd for r in _rates(400)])
    full = model.features(p)
    cut = model.features(p[:300])
    assert np.allclose(full[:300], cut, equal_nan=True)  # changing the future doesn't change the past
    y = model.targets(p, 1)
    assert np.isnan(y[-1]) and np.isclose(y[10], np.log(p[11] / p[10]))


def test_backtest_on_a_random_walk_finds_no_edge():
    res = model.backtest(_rates(), model.BacktestConfig(test_days=800))
    assert res["test_days"] == 800
    assert not res["beats_naive"]  # pure noise: an honest backtest must not claim an edge
    assert "not a real edge" in res["verdict"]
    assert set(res["paper_trading"]) == {"ridge model", "always long USD (buy and hold)", "momentum (repeat last move)"}
    assert len(res["equity_curves"]["dates"]) == len(res["equity_curves"]["ridge model"])


def test_weekly_horizon_backtest_runs():
    res = model.backtest(_rates(), model.BacktestConfig(horizon=5, test_days=500))
    assert res["horizon_days"] == 5
    assert res["paper_trading"]["ridge model"]["days_in_market"] <= 100  # one decision per week


def test_paper_trade_charges_costs_and_respects_threshold():
    actual = np.full(10, 0.001)
    flat = model.paper_trade(np.full(10, 1e-6), actual, model.PaperRules(threshold_bps=1))
    assert flat["return_pct"] == 0 and flat["position_changes"] == 0
    flip = model.paper_trade(np.array([1, -1] * 5) * 0.001, actual, model.PaperRules(cost_bps=10))
    assert flip["return_pct"] < flip["return_before_costs_pct"]


def test_forecast_shape():
    fc = model.forecast(_rates(), 1)
    lo, hi = fc["range_95pct"]
    assert lo < fc["forecast_rate"] < hi and fc["naive_forecast_rate"] == fc["last_rate"]


def test_paper_log_records_once_and_scores(tmp_path, monkeypatch):
    monkeypatch.setattr(paper, "log_path", lambda: tmp_path / "log.json")
    rates = [Rate(date(2026, 1, 1) + timedelta(days=i), 90 + i * 0.1) for i in range(5)]
    fc = {"as_of": "2026-01-03", "horizon_days": 1, "last_rate": 90.2, "forecast_rate": 90.25,
          "expected_move_bps": 5.5, "call": "USD up", "range_95pct": [89, 91]}
    paper.record(fc, "test")
    paper.record(fc, "test")  # same day: not duplicated
    entries = paper.score(rates, "test")
    assert len(entries) == 1 and entries[0]["status"] == "scored"
    assert entries[0]["actual_rate"] == 90.3 and entries[0]["direction_correct"] is True
    assert paper.summary(entries)["hit_rate_pct"] == 100.0


def test_github_and_fred_parsers():
    fred = "observation_date,DEXINUS\n2026-12-01,92.9\n2026-12-02,.\n2026-12-03,93.1\n"
    assert [r.inr_per_usd for r in data._fred_csv(fred)] == [92.9, 93.1]


def test_api_with_synthetic_data(monkeypatch, tmp_path):
    monkeypatch.setenv("FX_DATA", "synthetic")
    monkeypatch.setattr(paper, "log_path", lambda: tmp_path / "log.json")
    monkeypatch.setattr("app.fx.news.recent_news", lambda: {"headlines": [], "avg_tone": None, "error": "offline"})
    with TestClient(app) as c:
        r = c.get("/fx/backtest", params={"horizon": 1})
        assert r.status_code == 200 and "verdict" in r.json() and "equity_curves" not in r.json()
        r = c.post("/fx/forecast")
        assert r.status_code == 200 and r.json()["logged"]
        assert c.get("/fx/paper").json()["summary"]["forecasts"] == 1
