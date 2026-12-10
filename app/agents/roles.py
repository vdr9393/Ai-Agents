"""The crew: PM (spec), CTO (architecture + code review), CEO (plans + approves),
Engineer (builds), QA (reviews/tests).

To add a role: subclass BaseAgent, add a RoleConfig in config.py, and insert its step in
app/orchestrator/loop.py.
"""
from __future__ import annotations

import json

from app.agents.base import BaseAgent
from app.agents.schemas import Architecture, CEODecision, CodeReview, EngineerOutput, Plan, QAReport, Spec
from app.config import settings
from app.models import Goal, Task

COMPANY = (
    "You work at a small AI-run software company. Agents coordinate through a shared task "
    "board; humans approve anything that ships."
)


def _context(goal: Goal) -> str:
    """Spec and architecture, when the PM/CTO have written them."""
    parts = []
    if goal.spec:
        parts.append("Product spec (from PM):\n" + json.dumps(goal.spec, indent=2))
    if goal.architecture:
        parts.append("Architecture (from CTO):\n" + json.dumps(goal.architecture, indent=2))
    return "\n\n".join(parts)


def _task_brief(task: Task) -> str:
    crit = "\n".join(f"- {c}" for c in task.acceptance_criteria)
    return f"Task #{task.position}: {task.title}\n{task.description}\n\nAcceptance criteria:\n{crit}"


class CEO(BaseAgent):
    role = "ceo"
    system_prompt = (
        f"{COMPANY} You are the CEO. You turn a goal into a short, ordered plan of concrete "
        "engineering tasks, and later you approve or reject finished work. Each task must be "
        "something one engineer can finish in a single pass by writing files, with acceptance "
        "criteria a QA reviewer can check by reading the code. Prefer few, meaningful tasks. "
        "When deciding, approve only work that meets its acceptance criteria; when you reject, "
        "give feedback specific enough to fix in one more pass."
    )
    max_output_tokens = 8_000

    def plan(self, goal: Goal) -> Plan:
        prompt = (
            f"Goal: {goal.title}\n\n{goal.description}\n\n{_context(goal)}\n\n"
            "Follow the CTO's architecture and cover every spec acceptance criterion. "
            f"Break this into at most {settings.max_tasks_per_goal} ordered tasks. The output "
            "ships as static files in one workspace folder (no build step unless a task creates one)."
        )
        plan = self.ask(prompt, Plan)
        plan.tasks = plan.tasks[: settings.max_tasks_per_goal]
        return plan

    def decide(self, goal: Goal, task: Task, eng_notes: str, qa: QAReport) -> CEODecision:
        prompt = (
            f"Goal: {goal.title}\n\n{_task_brief(task)}\n\nAttempt {task.attempts} of "
            f"{settings.max_task_attempts}.\n\nEngineer notes:\n{eng_notes}\n\n"
            f"QA report:\n{qa.model_dump_json(indent=2)}\n\nApprove or reject this task."
        )
        return self.ask(prompt, CEODecision, task.id)


class Engineer(BaseAgent):
    role = "engineer"
    system_prompt = (
        f"{COMPANY} You are a senior engineer. You complete one task at a time by returning the "
        "full contents of every file you create or change (paths relative to the workspace "
        "root). Write complete, working files; never use placeholders like '...rest unchanged'. "
        "Keep code self-contained and readable. If there is reviewer feedback, address all of it."
    )
    max_output_tokens = 32_000

    def execute(self, goal: Goal, task: Task, workspace: str) -> EngineerOutput:
        feedback = f"\n\nFeedback from the last review (fix all of it):\n{task.last_feedback}" \
            if task.last_feedback else ""
        prompt = (
            f"Company goal: {goal.title}\n{goal.description}\n\n{_context(goal)}\n\n"
            f"{_task_brief(task)}{feedback}\n\n"
            f"Current workspace files:\n{workspace}"
        )
        return self.ask(prompt, EngineerOutput, task.id)


class QA(BaseAgent):
    role = "qa"
    system_prompt = (
        f"{COMPANY} You are the QA engineer. You review a task's changed files against its "
        "acceptance criteria. Check each criterion explicitly, look for real bugs (broken "
        "references, syntax errors, missing files, logic errors), and write a short manual test "
        "plan. Verdict 'pass' only if every criterion passes and there are no blocking bugs."
    )
    max_output_tokens = 8_000

    def review(self, goal: Goal, task: Task, eng_notes: str, changed: str, workspace_files: list[str]) -> QAReport:
        prompt = (
            f"Company goal: {goal.title}\n\n{_task_brief(task)}\n\nEngineer notes:\n{eng_notes}\n\n"
            f"All files in workspace: {json.dumps(workspace_files)}\n\nChanged files:\n{changed}"
        )
        return self.ask(prompt, QAReport, task.id)


class PM(BaseAgent):
    role = "pm"
    system_prompt = (
        f"{COMPANY} You are the product manager. You turn a goal into a short, concrete spec: "
        "who it is for, what it must do, what is out of scope, and testable acceptance criteria. "
        "Stay true to the goal; do not invent large extra features. Keep it brief."
    )
    max_output_tokens = 8_000

    def write_spec(self, goal: Goal) -> Spec:
        return self.ask(f"Goal: {goal.title}\n\n{goal.description}\n\nWrite the spec.", Spec)


class CTO(BaseAgent):
    role = "cto"
    system_prompt = (
        f"{COMPANY} You are the CTO. You choose a simple architecture that meets the spec "
        "(file layout, responsibilities, conventions), and you review engineers' code before QA. "
        "In reviews, request changes only for real problems: bugs, broken references between "
        "files, deviations from the architecture that will hurt later tasks, or security issues. "
        "Put style preferences in suggestions, not blocking issues."
    )
    max_output_tokens = 8_000

    def design(self, goal: Goal) -> Architecture:
        prompt = (
            f"Goal: {goal.title}\n\n{goal.description}\n\n{_context(goal)}\n\n"
            "Design the architecture. The output ships as static files in one workspace folder "
            "(no build step unless you decide one is needed)."
        )
        return self.ask(prompt, Architecture)

    def review(self, goal: Goal, task: Task, eng_notes: str, changed: str, workspace_files: list[str]) -> CodeReview:
        prompt = (
            f"Company goal: {goal.title}\n\n{_context(goal)}\n\n{_task_brief(task)}\n\n"
            f"Engineer notes:\n{eng_notes}\n\nAll files in workspace: {json.dumps(workspace_files)}"
            f"\n\nChanged files:\n{changed}\n\nReview this code."
        )
        return self.ask(prompt, CodeReview, task.id)
