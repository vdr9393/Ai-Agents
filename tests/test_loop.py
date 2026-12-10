from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from app import workspace
from app.config import settings
from app.db import session_scope
from app.llm.mock import MockLLM
from app.main import app
from app.models import Agent, DeployRequest, Event, Goal, GoalStatus, TaskStatus
from app.orchestrator.loop import run_goal


def _new_goal() -> int:
    with session_scope() as db:
        g = Goal(title="office", description="build it")
        db.add(g)
        db.flush()
        return g.id


def test_full_loop_with_reject_then_deploy_gate():
    gid = _new_goal()
    assert run_goal(gid, MockLLM()) == GoalStatus.awaiting_deploy_approval
    with session_scope() as db:
        g = db.get(Goal, gid)
        assert [t.status for t in g.tasks] == [TaskStatus.done] * 3
        assert g.tasks[0].attempts == 2  # QA failed it once, CEO rejected, engineer fixed
        assert g.tasks[1].attempts == 2  # CTO requested changes once
        assert g.spec["acceptance_criteria"] and g.architecture["files"]
        kinds = [e.kind for e in db.scalars(select(Event).where(Event.goal_id == gid).order_by(Event.id)) if e.kind != "llm_call"]
        assert kinds[:4] == ["spec_started", "spec_written", "design_started", "architecture_written"]
        assert "task_rejected" in kinds and kinds.count("task_approved") == 3
        assert kinds.count("changes_requested") == 1 and kinds.count("code_approved") == 4
        # CTO's rejection skipped QA and CEO for that attempt
        assert kinds.count("qa_pass") + kinds.count("qa_fail") == 4
        assert db.scalar(select(DeployRequest).where(DeployRequest.goal_id == gid)).status.value == "pending"
        roles = {a.role: a for a in db.scalars(select(Agent).where(Agent.goal_id == gid))}
        assert set(roles) == {"ceo", "engineer", "qa", "pm", "cto"}
        assert all(a.tokens_used > 0 and a.calls > 0 for a in roles.values())
    assert set(workspace.list_files(gid)) == {"index.html", "style.css", "office.js", "events.json"}


def test_budget_exhaustion_fails_goal():
    gid = _new_goal()
    with session_scope() as db:
        from app.agents.base import get_or_create_agent
        get_or_create_agent(db, gid, "qa").token_budget = 100
    assert run_goal(gid, MockLLM()) == GoalStatus.failed
    with session_scope() as db:
        assert "qa token budget exhausted" in db.get(Goal, gid).error


def test_workspace_rejects_path_escape():
    gid = _new_goal()
    import pytest
    with pytest.raises(workspace.UnsafePath):
        workspace.write_file(gid, "../../etc/passwd", "x")


def test_api_human_deploy_gate(monkeypatch):
    monkeypatch.setenv("APPROVAL_TOKEN", "s3cret")
    with TestClient(app) as c:
        gid = c.post("/demo/office", params={"autostart": False}).json()["id"]
        assert c.get(f"/goals/{gid}/agents").json()[0]["token_budget"] == settings.roles["ceo"].token_budget
        run_goal(gid, MockLLM())
        assert c.get(f"/goals/{gid}").json()["status"] == "awaiting_deploy_approval"
        assert len(c.get("/tasks", params={"goal_id": gid, "status": "done"}).json()) == 3
        dep = c.get("/deploys", params={"status": "pending"}).json()[0]
        assert c.post(f"/deploys/{dep['id']}/approve", json={"reviewer": "x"}).status_code == 401
        r = c.post(f"/deploys/{dep['id']}/approve", json={"reviewer": "vamshi"},
                   headers={"X-Approval-Token": "s3cret"})
        assert r.status_code == 200 and Path(r.json()["artifact_path"]).exists()
        assert c.get(f"/goals/{gid}").json()["status"] == "deployed"
        assert c.get(f"/preview/goal-{gid}/index.html").status_code == 200
        assert c.post(f"/deploys/{dep['id']}/approve", json={"reviewer": "v"},
                      headers={"X-Approval-Token": "s3cret"}).status_code == 409


def test_pm_and_cto_can_be_switched_off(monkeypatch):
    from dataclasses import replace

    from app.orchestrator import loop

    monkeypatch.setattr(loop, "settings", replace(settings, optional_roles=frozenset()))
    gid = _new_goal()
    assert run_goal(gid, MockLLM()) == GoalStatus.awaiting_deploy_approval
    with session_scope() as db:
        g = db.get(Goal, gid)
        assert g.spec is None and g.architecture is None
        assert g.tasks[1].attempts == 1
        assert {a.role for a in db.scalars(select(Agent).where(Agent.goal_id == gid))} == {"ceo", "engineer", "qa"}
