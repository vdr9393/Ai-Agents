"""Run a goal synchronously from the terminal:
  python -m app.cli office
  python -m app.cli run "title" "desc"
  python -m app.cli trade [cash] [SYMBOL ...]     paper-trading desk (virtual money), e.g. trade 20 SPY BTC-USD
  python -m app.cli fx backtest [horizon_days]     USD/INR model vs "tomorrow = today", 5 years out of sample
  python -m app.cli fx predict [horizon_days]      next USD/INR forecast, logged to the paper scoreboard
"""
from __future__ import annotations

import sys

from sqlalchemy import select

from app.db import init_db, session_scope
from app.demo import OFFICE_GOAL_DESCRIPTION, OFFICE_GOAL_TITLE
from app.models import Agent, Event, Goal, GoalStatus
from app.orchestrator.loop import run_goal


def main(argv: list[str]) -> int:
    if argv[:1] == ["fx"]:
        return fx(argv[1:])  # needs no database
    init_db()
    if argv[:1] == ["trade"]:
        return trade(argv[1:])
    if argv[:1] == ["office"]:
        title, desc = OFFICE_GOAL_TITLE, OFFICE_GOAL_DESCRIPTION
    elif argv[:1] == ["run"] and len(argv) == 3:
        title, desc = argv[1], argv[2]
    else:
        print(__doc__)
        return 2
    with session_scope() as db:
        g = Goal(title=title, description=desc, status=GoalStatus.planning)
        db.add(g)
        db.flush()
        goal_id = g.id
    status = run_goal(goal_id)
    with session_scope() as db:
        for e in db.scalars(select(Event).where(Event.goal_id == goal_id).order_by(Event.id)):
            if e.kind != "llm_call":
                print(f"[{e.actor:>8}] {e.kind:<18} {e.message.splitlines()[0][:110]}")
        print()
        for a in db.scalars(select(Agent).where(Agent.goal_id == goal_id)):
            print(f"{a.role:<9} {a.model:<18} {a.tokens_used:>8}/{a.token_budget} tokens in {a.calls} calls")
    print(f"\nGoal {goal_id}: {status.value}. Files in workspaces/goal-{goal_id}/")
    return 0


def trade(args: list[str]) -> int:
    from app.models import TradingRun
    from app.trading import desk

    cash = float(args[0]) if args and args[0].replace(".", "", 1).isdigit() else 20.0
    symbols = [a for a in args if not a.replace(".", "", 1).isdigit()] or desk.DEFAULT_SYMBOLS
    with session_scope() as db:
        run = desk.create_run(db, cash, symbols, 20, "Day-trade for practice. Keep losses small; "
                              "stay in cash if nothing works.")
        run_id, goal_id = run.id, run.goal_id
    desk.run_desk(run_id)
    with session_scope() as db:
        for e in db.scalars(select(Event).where(Event.goal_id == goal_id).order_by(Event.id)):
            if e.kind != "llm_call":
                print(f"[{e.actor:>8}] {e.kind:<14} {e.message.splitlines()[0][:150]}")
        run = db.get(TradingRun, run_id)
        print(f"\nData: {run.data_sources}\nPeriods: {run.periods}\n")
        print(f"{'#':>2} {'strategy':<20} {'symbol':<8} {'train':>8} {'test':>8} {'test $':>8} {'trades':>6} "
              f"{'win%':>5} {'maxDD%':>6} {'hold $':>7}  verdict")
        for rnd in run.rounds:
            ok = {v["strategy_id"]: v for v in rnd["review"]["verdicts"]}
            print(f"-- round {rnd['round']}")
            for r in rnd["results"]:
                t, v = r["test"], ok.get(r["strategy_id"], {})
                print(f"{r['strategy_id']:>2} {r['name'][:20]:<20} {r['symbol']:<8} {r['train']['return_pct']:>7.2f}% "
                      f"{t['return_pct']:>7.2f}% {t['pnl']:>+8.2f} {t['trades']:>6} {t['win_rate_pct']:>5.0f} "
                      f"{t['max_drawdown_pct']:>6.2f} {r['baseline_test']['pnl']:>+7.2f}  "
                      f"{'APPROVED' if v.get('approved') else 'rejected: ' + '; '.join(v.get('concerns', []))[:60]}")
        print(f"\nStatus: {run.status} (error: {run.error})" if run.error else f"\nStatus: {run.status}")
        if run.decision:
            print(f"CEO: {run.decision['message_to_owner']}")
    return 0


def fx(args: list[str]) -> int:
    from app.fx import service

    if not args or args[0] not in ("backtest", "predict"):
        print(__doc__)
        return 2
    horizon = int(args[1]) if len(args) > 1 else 1
    if args[0] == "backtest":
        r = service.run_backtest(horizon)
        print(f"USD/INR, {r['source']} data {r['data_from']} to {r['data_to']}; "
              f"horizon {horizon} day(s); out-of-sample {r['test_from']} to {r['test_to']} ({r['test_days']} days)\n")
        print(f"{'forecast':<28} {'MAE Rs':>8} {'RMSE Rs':>8} {'vs naive':>9}")
        for k, v in r["price_error"].items():
            print(f"{k:<28} {v['mae_inr']:>8.4f} {v['rmse_inr']:>8.4f} {v['rmse_vs_naive_pct']:>+8.2f}%")
        d = r["direction"]
        up = d["always guess 'USD up'"]["hit_rate_pct"]
        print(f"\nDirection: model {d['ridge model']['hit_rate_pct']}% "
              f"(p vs coin flip {d['ridge model']['p_value_vs_coin_flip']}), "
              f"always 'USD up' {up}%")
        print(f"\nPaper trading, ${r['paper_rules']['starting_usd']:.0f} virtual, "
              f"{r['paper_rules']['cost_bps']} bps cost per position change:")
        for k, v in r["paper_trading"].items():
            print(f"  {k:<32} {v['return_pct']:>+7.2f}% (before costs {v['return_before_costs_pct']:+.2f}%), "
                  f"max drawdown {v['max_drawdown_pct']}%")
        print(f"\nVerdict: {r['verdict']}")
        return 0
    r = service.daily_call(horizon)
    f = r["forecast"]
    print(f"USD/INR ({r['source']}) last fixing {f['as_of']}: {f['last_rate']}")
    print(f"Forecast {horizon} fixing(s) ahead: {f['forecast_rate']} ({f['expected_move_bps']:+.1f} bps) -> {f['call']}")
    print(f"95% range: {f['range_95pct'][0]} to {f['range_95pct'][1]}   naive: {f['naive_forecast_rate']}")
    print(f"Track record: {f['track_record']}")
    n = r["news"] or {}
    if n.get("error"):
        print(f"News unavailable: {n['error']}")
    elif n:
        print(f"News tone (GDELT, last 2 days): {n['avg_tone']}")
        for h in n["headlines"][:5]:
            print(f"  - {h['title']}")
    print(f"Paper scoreboard: {r['paper_log']}")
    print(r["disclaimer"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
