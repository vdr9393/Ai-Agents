"""Run a goal synchronously from the terminal: python -m app.cli office | python -m app.cli run "title" "desc"."""
from __future__ import annotations

import sys

from sqlalchemy import select

from app.db import init_db, session_scope
from app.demo import OFFICE_GOAL_DESCRIPTION, OFFICE_GOAL_TITLE
from app.models import Agent, Event, Goal, GoalStatus
from app.orchestrator.loop import run_goal


def main(argv: list[str]) -> int:
    init_db()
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


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
