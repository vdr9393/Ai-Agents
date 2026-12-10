"""The company loop: CEO plans -> Engineer executes -> QA reviews -> CEO approves/rejects.

Every state change is committed right away so the task board (and later the dashboard /
animated office) shows live progress. Nothing ships without a human approving the deploy.
"""
from __future__ import annotations

import logging
import shutil
import threading
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app import workspace
from app.agents.base import BudgetExceeded, log
from app.agents.roles import CEO, QA, Engineer
from app.config import settings
from app.db import session_scope
from app.llm.base import LLM, LLMError, get_llm
from app.models import DeployRequest, DeployStatus, Goal, GoalStatus, Task, TaskStatus

logger = logging.getLogger(__name__)
_running: set[int] = set()
_lock = threading.Lock()


class GoalBusy(RuntimeError):
    pass


def run_goal(goal_id: int, llm: LLM | None = None) -> GoalStatus:
    with _lock:
        if goal_id in _running:
            raise GoalBusy(f"goal {goal_id} is already running")
        _running.add(goal_id)
    try:
        with session_scope() as db:
            return _run(db, db.get(Goal, goal_id), llm or get_llm())
    finally:
        with _lock:
            _running.discard(goal_id)


def run_goal_in_background(goal_id: int) -> None:
    def target() -> None:
        try:
            run_goal(goal_id)
        except Exception:  # already recorded on the goal where possible
            logger.exception("goal %s crashed", goal_id)

    threading.Thread(target=target, name=f"goal-{goal_id}", daemon=True).start()


def _run(db: Session, goal: Goal, llm: LLM) -> GoalStatus:
    ceo, eng, qa = CEO(db, llm, goal.id), Engineer(db, llm, goal.id), QA(db, llm, goal.id)
    db.commit()
    try:
        if not goal.tasks:
            _plan(db, goal, ceo)
        goal.status, goal.error = GoalStatus.in_progress, None
        db.commit()

        for task in goal.tasks:
            if task.status == TaskStatus.done:
                continue
            if not _work_task(db, goal, task, ceo, eng, qa):
                goal.status = GoalStatus.failed
                goal.error = f"Task #{task.position} '{task.title}' failed after {task.attempts} attempts"
                log(db, goal.id, "system", "goal_failed", goal.error)
                db.commit()
                return goal.status

        _request_deploy(db, goal)
    except (BudgetExceeded, LLMError, workspace.UnsafePath) as e:
        db.rollback()
        goal = db.get(Goal, goal.id)
        goal.status, goal.error = GoalStatus.failed, str(e)
        log(db, goal.id, "system", "goal_failed", str(e))
        db.commit()
    return goal.status


def _plan(db: Session, goal: Goal, ceo: CEO) -> None:
    goal.status = GoalStatus.planning
    log(db, goal.id, "ceo", "planning", f"CEO is planning: {goal.title}")
    db.commit()
    plan = ceo.plan(goal)
    goal.plan_summary = plan.summary
    for i, t in enumerate(plan.tasks, start=1):
        db.add(Task(goal_id=goal.id, position=i, title=t.title, description=t.description,
                    acceptance_criteria=t.acceptance_criteria, assignee_role="engineer",
                    status=TaskStatus.todo, attempts=0, files_changed=[]))
    log(db, goal.id, "ceo", "plan_created", f"CEO created {len(plan.tasks)} tasks", summary=plan.summary)
    db.commit()
    db.refresh(goal)


def _work_task(db: Session, goal: Goal, task: Task, ceo: CEO, eng: Engineer, qa: QA) -> bool:
    while task.attempts < settings.max_task_attempts:
        task.attempts += 1
        task.status = TaskStatus.in_progress
        log(db, goal.id, "engineer", "task_started",
            f"Engineer started #{task.position} '{task.title}' (attempt {task.attempts})", task.id)
        db.commit()

        out = eng.execute(goal, task, workspace.snapshot(goal.id))
        written = []
        for f in out.files:
            workspace.write_file(goal.id, f.path, f.content)
            written.append(f.path)
        task.files_changed = sorted(set(task.files_changed or []) | set(written))
        task.status = TaskStatus.in_review
        log(db, goal.id, "engineer", "task_submitted", f"Engineer submitted {len(written)} file(s)",
            task.id, files=written, notes=out.notes)
        db.commit()

        report = qa.review(goal, task, out.notes, workspace.snapshot(goal.id, written),
                           workspace.list_files(goal.id))
        task.status = TaskStatus.awaiting_ceo
        log(db, goal.id, "qa", f"qa_{report.verdict}", report.summary, task.id, report=report.model_dump())
        db.commit()

        decision = ceo.decide(goal, task, out.notes, report)
        if decision.decision == "approve":
            task.status, task.last_feedback = TaskStatus.done, None
            log(db, goal.id, "ceo", "task_approved", decision.feedback, task.id)
            db.commit()
            return True

        bugs = "\n".join(f"- {b}" for b in report.bugs)
        task.last_feedback = f"CEO: {decision.feedback}" + (f"\nQA bugs:\n{bugs}" if bugs else "")
        task.status = TaskStatus.todo
        log(db, goal.id, "ceo", "task_rejected", decision.feedback, task.id)
        db.commit()

    task.status = TaskStatus.failed
    db.commit()
    return False


def _request_deploy(db: Session, goal: Goal) -> None:
    files = workspace.list_files(goal.id)
    req = DeployRequest(goal_id=goal.id, status=DeployStatus.pending,
                        summary=f"{goal.plan_summary or goal.title}\n\nFiles: {', '.join(files)}")
    db.add(req)
    goal.status = GoalStatus.awaiting_deploy_approval
    db.flush()
    log(db, goal.id, "system", "deploy_requested",
        f"All tasks approved by CEO. Deploy request #{req.id} is waiting for human approval.",
        deploy_request_id=req.id)
    db.commit()


def decide_deploy(db: Session, req: DeployRequest, approve: bool, reviewer: str, note: str | None) -> DeployRequest:
    """Human gate. MVP 'deploy' = package the workspace into releases/; AWS target comes later."""
    if req.status != DeployStatus.pending:
        raise ValueError(f"deploy request {req.id} already {req.status.value}")
    goal = db.get(Goal, req.goal_id)
    req.reviewer, req.reviewer_note, req.decided_at = reviewer, note, datetime.now(timezone.utc)
    if approve:
        releases = settings.workspace_root.parent / "releases"
        releases.mkdir(parents=True, exist_ok=True)
        base = releases / f"goal-{goal.id}-deploy-{req.id}"
        req.artifact_path = shutil.make_archive(str(base), "zip", workspace.goal_dir(goal.id))
        req.status, goal.status = DeployStatus.approved, GoalStatus.deployed
        log(db, goal.id, "human", "deploy_approved", f"{reviewer} approved deploy #{req.id}",
            artifact=req.artifact_path)
    else:
        req.status, goal.status = DeployStatus.rejected, GoalStatus.deploy_rejected
        log(db, goal.id, "human", "deploy_rejected", f"{reviewer} rejected deploy #{req.id}: {note or ''}")
    db.flush()
    return req
