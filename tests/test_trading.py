import os

os.environ["MARKET_DATA"] = "synthetic"

from fastapi.testclient import TestClient  # noqa: E402

from app.db import session_scope  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Event, Goal, GoalStatus, TradingRun  # noqa: E402
from app.trading import desk  # noqa: E402
from app.trading.data import BAR_SECONDS, Bar, synthetic_bars  # noqa: E402
from app.trading.engine import PaperAccount, RiskRules, backtest  # noqa: E402

END = 1765400000  # fixed "now" so synthetic data is repeatable


def _bars(prices, session="2026-01-05", start=1767623400):  # 09:30 NY
    return [Bar(start + i * BAR_SECONDS, p, p * 1.001, p * 0.999, p, 1000, session) for i, p in enumerate(prices)]


def test_synthetic_data_is_deterministic_and_in_the_past():
    a, b = synthetic_bars("SPY", 10, END), synthetic_bars("SPY", 10, END)
    assert a == b and len({x.session for x in a}) == 10
    assert all(x.ts + BAR_SECONDS <= END for x in a)
    assert len({x.session for x in synthetic_bars("BTC-USD", 3, END)}) == 3


def test_stop_loss_caps_the_loss_and_account_never_goes_negative():
    prices = [100.0] * 5 + [100.0 + i for i in range(1, 6)] + [80.0] * 10  # rally, then a crash
    acct = backtest("SPY", "buy_and_hold", {}, RiskRules(stop_loss_pct=1, take_profit_pct=0), _bars(prices), 20)
    sells = [t for t in acct.trades if t["side"] == "sell"]
    assert sells and sells[0]["why"] == "stop-loss"
    assert acct.cash > 0 and acct.qty == 0
    # gap through the stop fills at the gap price: a stop limits losses, it can't prevent them
    assert acct.metrics()["equity"] < 20


def test_risk_limits_are_clamped():
    r = RiskRules(stop_loss_pct=50, take_profit_pct=500, max_position_pct=400, daily_loss_limit_pct=90,
                  max_trades_per_day=999).clamped()
    assert (r.stop_loss_pct, r.take_profit_pct, r.max_position_pct, r.daily_loss_limit_pct, r.max_trades_per_day) \
        == (5.0, 20.0, 100.0, 5.0, 20)


def test_flat_at_day_end_and_state_roundtrip():
    bars = _bars([100 + i * 0.01 for i in range(78)])  # one full session, gently rising
    acct = PaperAccount.new("SPY", "buy_and_hold", {}, RiskRules(take_profit_pct=0), 20)
    for b in bars[:40]:
        acct.on_bar(b)
    acct = PaperAccount.from_state(acct.state())  # live trading persists state between polls
    for b in bars[40:]:
        acct.on_bar(b)
    assert acct.qty == 0 and acct.trades[-1]["why"] == "end of day: go flat"
    assert acct.metrics()["pnl"] > 0


def test_desk_run_end_to_end():
    with session_scope() as db:
        run_id = desk.create_run(db, 20, ["SPY", "QQQ", "AAPL", "BTC-USD"], 20, "practice").id
    status = desk.run_desk(run_id)
    with session_scope() as db:
        run = db.get(TradingRun, run_id)
        assert status in ("ready", "stayed_in_cash") and run.error is None
        assert db.get(Goal, run.goal_id).status == GoalStatus.completed
        assert run.rounds and all("test" in r for r in run.rounds[-1]["results"])
        verdicts = run.rounds[-1]["review"]["verdicts"]
        results = {r["strategy_id"]: r for r in run.rounds[-1]["results"]}
        for v in verdicts:  # code gates always win over an approval
            if results[v["strategy_id"]]["gate_failures"]:
                assert not v["approved"]
        if run.decision["chosen"]:
            assert run.decision["strategy_id"] in {v["strategy_id"] for v in verdicts if v["approved"]}
        kinds = {e.kind for e in db.query(Event).filter(Event.goal_id == run.goal_id)}
        assert {"market_data", "backtest_done", "desk_decision"} <= kinds


def test_api_and_live_paper_trading(monkeypatch):
    with TestClient(app) as c:
        r = c.post("/trading/runs", json={"symbols": ["SPY", "QQQ", "AAPL", "ETH-USD"], "autostart": False})
        assert r.status_code == 201
        run_id = r.json()["id"]
        desk.run_desk(run_id)
        run = c.get(f"/trading/runs/{run_id}").json()
        assert c.get("/trading/runs").json()[0]["id"] == run_id
        assert c.get("/trading/catalog").json()["risk_limits"]["max"]["stop_loss_pct"] == 5.0
        if not run["decision"]["chosen"]:
            assert c.post(f"/trading/runs/{run_id}/live/start").status_code == 409
            return
        monkeypatch.setattr(desk, "poll_seconds", lambda src: 3600)  # keep the background thread idle; drive ticks by hand
        assert c.post(f"/trading/runs/{run_id}/live/start").status_code == 200
        for _ in range(30):
            desk.live_tick(run_id)
        live = c.get(f"/trading/runs/{run_id}").json()["live"]
        assert live["running"] and live["metrics"]["bars"] >= 30 and live["metrics"]["equity"] > 0
        assert c.post(f"/trading/runs/{run_id}/live/stop").json()["live"]["running"] is False


def test_live_data_parsers_handle_documented_response_shapes():
    import httpx

    from app.trading.data import coinbase_bars, yahoo_bars

    def handler(req: httpx.Request) -> httpx.Response:
        if "yahoo" in req.url.host:
            return httpx.Response(200, json={"chart": {"result": [{
                "meta": {"exchangeTimezoneName": "America/New_York"},
                "timestamp": [1765377000, 1765377300, 1765377600],
                "indicators": {"quote": [{"open": [1.0, None, 3.0], "high": [1.1, 2.2, 3.3],
                                          "low": [0.9, 1.9, 2.9], "close": [1.05, 2.1, 3.1],
                                          "volume": [10, 20, None]}]}}]}})
        return httpx.Response(200, json=[[1765377300, 9.0, 11.0, 10.0, 10.5, 3.2],
                                         [1765377000, 8.0, 10.0, 9.0, 9.5, 1.0]])

    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        y = yahoo_bars("SPY", 5, c)
        assert [b.close for b in y] == [1.05, 3.1] and y[0].session == "2025-12-10"
        cb = coinbase_bars("BTC-USD", 1, c)
        assert [b.ts for b in cb] == [1765377000, 1765377300] and cb[1].open == 10.0 and cb[1].low == 9.0
