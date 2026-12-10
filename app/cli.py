"""Run a goal synchronously from the terminal:
  python -m app.cli office
  python -m app.cli run "title" "desc"
  python -m app.cli trade [cash] [SYMBOL ...]     paper-trading desk (virtual money), e.g. trade 20 SPY BTC-USD
"""
from __future__ import annotations

import sys

from sqlalchemy import select

from app.db import init_db, session_scope
from app.demo import OFFICE_GOAL_DESCRIPTION, OFFICE_GOAL_TITLE
from app.models import Agent, Event, Goal, GoalStatus
from app.orchestrator.loop import run_goal


def main(argv: list[str]) -> int:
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


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
