"""Tools the personal assistant can use. Custom tools act on our own database; web search and
web fetch run on Anthropic's side. Deploy approval is deliberately NOT a tool: it stays a human
action on the API so a misread chat message can never ship anything."""
from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Agent, DeployRequest, DeployStatus, Goal, GoalStatus, Note, Todo


def _obj(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


CUSTOM_TOOLS = [
    {
        "name": "start_company_goal",
        "description": "Hand a piece of software work to the AI company (PM, CTO, CEO, Engineer, QA). "
        "Use when the user asks to build, change or ship something. Write a clear title and a "
        "description with everything the team needs. Returns the new goal id.",
        "input_schema": _obj({"title": {"type": "string"}, "description": {"type": "string"}},
                             ["title", "description"]),
    },
    {
        "name": "company_status",
        "description": "Status of the AI company's work. With goal_id: that goal's tasks, agents' "
        "token use and errors. With goal_id null: a list of all goals.",
        "input_schema": _obj({"goal_id": {"type": ["integer", "null"]}}, ["goal_id"]),
    },
    {
        "name": "list_pending_deploys",
        "description": "Deploy requests waiting for the user's approval. You cannot approve them; "
        "tell the user how to approve (POST /deploys/{id}/approve) and where to preview.",
        "input_schema": _obj({}, []),
    },
    {
        "name": "remember",
        "description": "Save a lasting fact or preference about the user (shown to you in every future chat).",
        "input_schema": _obj({"fact": {"type": "string"}}, ["fact"]),
    },
    {
        "name": "forget",
        "description": "Delete a remembered fact by its id.",
        "input_schema": _obj({"note_id": {"type": "integer"}}, ["note_id"]),
    },
    {
        "name": "add_todo",
        "description": "Add an item to the user's to-do list. due is free text such as 'Friday 5pm', or null.",
        "input_schema": _obj({"text": {"type": "string"}, "due": {"type": ["string", "null"]}}, ["text", "due"]),
    },
    {
        "name": "list_todos",
        "description": "List the user's to-do items.",
        "input_schema": _obj({"include_done": {"type": "boolean"}}, ["include_done"]),
    },
    {
        "name": "complete_todo",
        "description": "Mark a to-do item done by its id.",
        "input_schema": _obj({"todo_id": {"type": "integer"}}, ["todo_id"]),
    },
]
for _t in CUSTOM_TOOLS:
    _t["strict"] = True

SERVER_TOOLS = [
    {"type": "web_search_20260318", "name": "web_search", "max_uses": 5},
    {"type": "web_fetch_20260318", "name": "web_fetch", "max_uses": 5},
]


class ToolError(Exception):
    pass


def run_tool(db: Session, name: str, args: dict, start_goal) -> str:
    """Execute a custom tool; returns JSON text. start_goal(goal_id) kicks off the company loop."""
    if name == "start_company_goal":
        from app.agents.base import get_or_create_agent
        from app.config import settings

        g = Goal(title=args["title"][:300], description=args["description"], status=GoalStatus.planning)
        db.add(g)
        db.flush()
        for role in ("ceo", "engineer", "qa", *sorted(settings.optional_roles)):
            get_or_create_agent(db, g.id, role)
        db.commit()
        start_goal(g.id)
        return json.dumps({"goal_id": g.id, "status": "started", "preview_url": f"/preview/goal-{g.id}/"})

    if name == "company_status":
        gid = args.get("goal_id")
        if gid is None:
            goals = db.scalars(select(Goal).order_by(Goal.id.desc()).limit(20))
            return json.dumps([{"id": g.id, "title": g.title, "status": g.status.value} for g in goals])
        g = db.get(Goal, gid)
        if g is None:
            raise ToolError(f"no goal {gid}")
        agents = db.scalars(select(Agent).where(Agent.goal_id == gid))
        return json.dumps({
            "id": g.id, "title": g.title, "status": g.status.value, "error": g.error,
            "tasks": [{"n": t.position, "title": t.title, "status": t.status.value, "attempts": t.attempts}
                      for t in g.tasks],
            "agents": [{"role": a.role, "tokens_used": a.tokens_used, "budget": a.token_budget} for a in agents],
        })

    if name == "list_pending_deploys":
        reqs = db.scalars(select(DeployRequest).where(DeployRequest.status == DeployStatus.pending))
        return json.dumps([{"deploy_id": r.id, "goal_id": r.goal_id, "summary": r.summary[:500],
                            "preview_url": f"/preview/goal-{r.goal_id}/"} for r in reqs])

    if name == "remember":
        n = Note(text=args["fact"])
        db.add(n)
        db.flush()
        return json.dumps({"note_id": n.id, "saved": True})

    if name == "forget":
        n = db.get(Note, args["note_id"])
        if n is None:
            raise ToolError(f"no note {args['note_id']}")
        db.delete(n)
        return json.dumps({"deleted": True})

    if name == "add_todo":
        t = Todo(text=args["text"], due=args.get("due"), done=False)
        db.add(t)
        db.flush()
        return json.dumps({"todo_id": t.id})

    if name == "list_todos":
        q = select(Todo).order_by(Todo.id)
        if not args.get("include_done"):
            q = q.where(Todo.done.is_(False))
        return json.dumps([{"id": t.id, "text": t.text, "due": t.due, "done": t.done} for t in db.scalars(q)])

    if name == "complete_todo":
        t = db.get(Todo, args["todo_id"])
        if t is None:
            raise ToolError(f"no todo {args['todo_id']}")
        t.done = True
        return json.dumps({"done": True})

    raise ToolError(f"unknown tool {name}")
