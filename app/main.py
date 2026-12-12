from __future__ import annotations

import os
from pathlib import Path
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import workspace
from app.agents.base import get_or_create_agent
from app.config import settings
from app.db import get_session, init_db
from app.demo import OFFICE_GOAL_DESCRIPTION, OFFICE_GOAL_TITLE
from app.models import ChatMessage, Conversation, Note, Todo, Agent, DeployRequest, DeployStatus, Event, Goal, GoalStatus, Task, TaskStatus
from app.orchestrator import loop
from app.fx.api import router as fx_router
from app.trading import desk as trading_desk
from app.trading.api import router as trading_router


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    settings.workspace_root.mkdir(parents=True, exist_ok=True)
    trading_desk.resume_live_runs()
    yield


app = FastAPI(title="AI Company", version="0.1.0", lifespan=lifespan)
app.include_router(trading_router)
app.include_router(fx_router)
settings.workspace_root.mkdir(parents=True, exist_ok=True)
# Preview what the company built, e.g. /preview/goal-1/index.html
app.mount("/preview", StaticFiles(directory=settings.workspace_root, html=True), name="preview")
# React dashboard (built with `npm run build` in dashboard/), served at /dashboard/
_dashboard = Path(__file__).resolve().parent.parent / "dashboard" / "dist"
if _dashboard.is_dir():
    app.mount("/dashboard", StaticFiles(directory=_dashboard, html=True), name="dashboard")


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/dashboard/" if _dashboard.is_dir() else "/docs")


# ---------- schemas ----------
class GoalIn(BaseModel):
    title: str
    description: str
    autostart: bool = True


class DecisionIn(BaseModel):
    reviewer: str
    note: str | None = None


class BudgetIn(BaseModel):
    token_budget: int


def goal_out(g: Goal) -> dict:
    return {"id": g.id, "title": g.title, "description": g.description, "status": g.status,
            "spec": g.spec, "architecture": g.architecture, "plan_summary": g.plan_summary, "error": g.error, "created_at": g.created_at,
            "trading_run_id": g.trading_run.id if g.trading_run else None,
            "tasks": [task_out(t) for t in g.tasks]}


def task_out(t: Task) -> dict:
    return {"id": t.id, "goal_id": t.goal_id, "position": t.position, "title": t.title,
            "description": t.description, "acceptance_criteria": t.acceptance_criteria,
            "assignee_role": t.assignee_role, "status": t.status, "attempts": t.attempts,
            "last_feedback": t.last_feedback, "files_changed": t.files_changed}


def agent_out(a: Agent) -> dict:
    return {"id": a.id, "goal_id": a.goal_id, "role": a.role, "model": a.model,
            "token_budget": a.token_budget, "tokens_used": a.tokens_used,
            "tokens_remaining": a.tokens_remaining, "input_tokens_used": a.input_tokens_used,
            "output_tokens_used": a.output_tokens_used, "calls": a.calls}


def require_approver(x_approval_token: str | None = Header(default=None)) -> None:
    """Human deploy gate. Set APPROVAL_TOKEN to require it; unset = open (local dev only)."""
    expected = os.getenv("APPROVAL_TOKEN")
    if expected and x_approval_token != expected:
        raise HTTPException(401, "missing or wrong X-Approval-Token")


def _get(db: Session, model, id_: int):
    obj = db.get(model, id_)
    if obj is None:
        raise HTTPException(404, f"{model.__name__} {id_} not found")
    return obj


def _start(goal_id: int) -> None:
    try:
        loop.run_goal_in_background(goal_id)
    except loop.GoalBusy as e:
        raise HTTPException(409, str(e)) from e


# ---------- routes ----------
@app.get("/health")
def health() -> dict:
    return {"ok": True, "llm_provider": settings.llm_provider}


@app.post("/goals", status_code=201)
def create_goal(body: GoalIn, db: Session = Depends(get_session)) -> dict:
    g = Goal(title=body.title, description=body.description, status=GoalStatus.planning)
    db.add(g)
    db.flush()
    for role in ("ceo", "engineer", "qa", *sorted(settings.optional_roles)):
        get_or_create_agent(db, g.id, role)
    db.commit()
    if body.autostart:
        _start(g.id)
    return goal_out(g)


@app.post("/demo/office", status_code=201)
def create_office_goal(autostart: bool = True, db: Session = Depends(get_session)) -> dict:
    return create_goal(GoalIn(title=OFFICE_GOAL_TITLE, description=OFFICE_GOAL_DESCRIPTION,
                              autostart=autostart), db)


@app.get("/goals")
def list_goals(db: Session = Depends(get_session)) -> list[dict]:
    return [goal_out(g) for g in db.scalars(select(Goal).order_by(Goal.id.desc()))]


@app.get("/goals/{goal_id}")
def get_goal(goal_id: int, db: Session = Depends(get_session)) -> dict:
    return goal_out(_get(db, Goal, goal_id))


@app.post("/goals/{goal_id}/run")
def run_goal(goal_id: int, db: Session = Depends(get_session)) -> dict:
    """Start or resume a goal (e.g. after raising a budget). Failed tasks get fresh attempts."""
    g = _get(db, Goal, goal_id)
    if g.trading_run:
        raise HTTPException(409, "this is a trading desk run; start a new one at POST /trading/runs")
    if g.status in (GoalStatus.awaiting_deploy_approval, GoalStatus.deployed):
        raise HTTPException(409, f"goal is {g.status.value}")
    for t in g.tasks:
        if t.status != TaskStatus.done:
            t.status, t.attempts = TaskStatus.todo, 0
    db.commit()
    _start(goal_id)
    return {"started": goal_id}


@app.get("/tasks")
def task_board(goal_id: int | None = None, status: TaskStatus | None = None,
               db: Session = Depends(get_session)) -> list[dict]:
    q = select(Task).order_by(Task.goal_id, Task.position)
    if goal_id is not None:
        q = q.where(Task.goal_id == goal_id)
    if status is not None:
        q = q.where(Task.status == status)
    return [task_out(t) for t in db.scalars(q)]


@app.get("/goals/{goal_id}/events")
def events(goal_id: int, after_id: int = 0, db: Session = Depends(get_session)) -> list[dict]:
    q = select(Event).where(Event.goal_id == goal_id, Event.id > after_id).order_by(Event.id)
    return [{"id": e.id, "task_id": e.task_id, "actor": e.actor, "kind": e.kind,
             "message": e.message, "data": e.data, "created_at": e.created_at} for e in db.scalars(q)]


@app.get("/goals/{goal_id}/agents")
def agents(goal_id: int, db: Session = Depends(get_session)) -> list[dict]:
    return [agent_out(a) for a in db.scalars(select(Agent).where(Agent.goal_id == goal_id).order_by(Agent.id))]


@app.patch("/agents/{agent_id}", dependencies=[Depends(require_approver)])
def set_budget(agent_id: int, body: BudgetIn, db: Session = Depends(get_session)) -> dict:
    a = _get(db, Agent, agent_id)
    a.token_budget = body.token_budget
    return agent_out(a)


@app.get("/goals/{goal_id}/files")
def files(goal_id: int, db: Session = Depends(get_session)) -> list[str]:
    _get(db, Goal, goal_id)
    return workspace.list_files(goal_id)


@app.get("/deploys")
def list_deploys(status: DeployStatus | None = None, db: Session = Depends(get_session)) -> list[dict]:
    q = select(DeployRequest).order_by(DeployRequest.id.desc())
    if status is not None:
        q = q.where(DeployRequest.status == status)
    return [_deploy_out(d) for d in db.scalars(q)]


def _deploy_out(d: DeployRequest) -> dict:
    return {"id": d.id, "goal_id": d.goal_id, "status": d.status, "summary": d.summary,
            "reviewer": d.reviewer, "reviewer_note": d.reviewer_note,
            "artifact_path": d.artifact_path, "preview_url": f"/preview/goal-{d.goal_id}/",
            "created_at": d.created_at, "decided_at": d.decided_at}


@app.post("/deploys/{deploy_id}/approve", dependencies=[Depends(require_approver)])
def approve_deploy(deploy_id: int, body: DecisionIn, db: Session = Depends(get_session)) -> dict:
    return _decide(db, deploy_id, True, body)


@app.post("/deploys/{deploy_id}/reject", dependencies=[Depends(require_approver)])
def reject_deploy(deploy_id: int, body: DecisionIn, db: Session = Depends(get_session)) -> dict:
    return _decide(db, deploy_id, False, body)


def _decide(db: Session, deploy_id: int, approve: bool, body: DecisionIn) -> dict:
    try:
        return _deploy_out(loop.decide_deploy(db, _get(db, DeployRequest, deploy_id), approve,
                                              body.reviewer, body.note))
    except ValueError as e:
        raise HTTPException(409, str(e)) from e


# ---------- personal assistant ----------
class ChatIn(BaseModel):
    text: str


@app.post("/assistant/conversations", status_code=201, dependencies=[Depends(require_approver)])
def new_chat(db: Session = Depends(get_session)) -> dict:
    from app.assistant.agent import new_conversation

    c = new_conversation(db)
    return {"id": c.id, "token_budget": c.token_budget}


@app.post("/assistant/conversations/{conv_id}/messages", dependencies=[Depends(require_approver)])
def send_chat(conv_id: int, body: ChatIn, db: Session = Depends(get_session)) -> dict:
    """Talk to your assistant. Synchronous: returns when the assistant has finished its turn."""
    from app.assistant.agent import AssistantBusy, LLMError, chat

    try:
        return chat(db, _get(db, Conversation, conv_id), body.text, _start)
    except AssistantBusy as e:
        raise HTTPException(429, str(e)) from e
    except LLMError as e:
        raise HTTPException(502, str(e)) from e


@app.get("/assistant/conversations/{conv_id}/messages", dependencies=[Depends(require_approver)])
def chat_history(conv_id: int, db: Session = Depends(get_session)) -> list[dict]:
    _get(db, Conversation, conv_id)
    q = select(ChatMessage).where(ChatMessage.conversation_id == conv_id).order_by(ChatMessage.id)
    return [{"id": m.id, "role": m.role, "content": m.content, "created_at": m.created_at} for m in db.scalars(q)]


@app.get("/assistant/todos", dependencies=[Depends(require_approver)])
def todos(db: Session = Depends(get_session)) -> list[dict]:
    return [{"id": t.id, "text": t.text, "due": t.due, "done": t.done} for t in db.scalars(select(Todo).order_by(Todo.id))]


@app.get("/assistant/notes", dependencies=[Depends(require_approver)])
def notes(db: Session = Depends(get_session)) -> list[dict]:
    return [{"id": n.id, "text": n.text} for n in db.scalars(select(Note).order_by(Note.id))]
