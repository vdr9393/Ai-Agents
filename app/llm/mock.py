"""Offline stand-in for Claude (LLM_PROVIDER=mock). Deterministic, used for tests and demos.

It plays the office job: PM spec, CTO architecture, 3 tasks. QA fails the very first review
and the CTO requests changes on the first review of task 2, so both reject paths run.
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

from app.agents.schemas import (Architecture, CEODecision, CodeReview, CriterionCheck,
                                EngineerOutput, FilePlan, FileWrite, Plan, PlannedTask, QAReport,
                                Spec)
from app.config import RoleConfig
from app.llm.base import LLMResult, T

ASSETS = Path(__file__).parent / "mock_assets"
TASK_FILES = {1: ["index.html", "style.css"], 2: ["office.js"], 3: ["events.json"]}


class MockLLM:
    def __init__(self) -> None:
        self.qa_calls = 0
        self.cto_reviews: dict[int, int] = {}

    def structured(self, *, role: str, cfg: RoleConfig, system: str, prompt: str,
                   schema: type[T], max_tokens: int) -> LLMResult[T]:
        time.sleep(float(os.getenv("MOCK_STEP_DELAY", "0")))  # slow it down to watch the office
        out = getattr(self, f"_{schema.__name__}")(prompt)
        return LLMResult(out, input_tokens=len(system + prompt) // 4,
                         output_tokens=len(out.model_dump_json()) // 4, model=f"mock:{cfg.model}")

    def _Plan(self, prompt: str) -> Plan:
        return Plan(summary="Static animated office: layout, animated agents, event-driven sim.", tasks=[
            PlannedTask(title="Office floor plan and page shell",
                        description="index.html + style.css with canvas, feed panel, responsive layout.",
                        acceptance_criteria=["index.html loads style.css and office.js", "No external CDNs"]),
            PlannedTask(title="Animated agents and rendering",
                        description="office.js draws desks for CEO, CTO, PM, Engineer, QA, meeting room, deploy door, animated characters.",
                        acceptance_criteria=["Idle animations: typing, bobbing, blinking", "Deploy door opens only on deploy_approved"]),
            PlannedTask(title="Event-driven simulation with sample events",
                        description="events.json in task-board event shape drives hand-off walks and speech bubbles.",
                        acceptance_criteria=["events.json entries have actor, kind, message"]),
        ])

    def _EngineerOutput(self, prompt: str) -> EngineerOutput:
        n = int(re.search(r"Task #(\d+)", prompt).group(1))
        files = [FileWrite(path=f, content=(ASSETS / f).read_text()) for f in TASK_FILES.get(n, [])]
        return EngineerOutput(notes=f"Wrote {', '.join(f.path for f in files)}", files=files)

    def _QAReport(self, prompt: str) -> QAReport:
        self.qa_calls += 1
        fail = self.qa_calls == 1
        return QAReport(
            verdict="fail" if fail else "pass",
            checks=[CriterionCheck(criterion="acceptance criteria", passed=not fail,
                                   comment="Meeting room label missing" if fail else "OK")],
            bugs=["Meeting room has no visible label"] if fail else [],
            test_plan=["Open index.html at 1280x720", "Watch a full event cycle"],
            summary="Found 1 bug" if fail else "All criteria pass",
        )

    def _CEODecision(self, prompt: str) -> CEODecision:
        ok = '"verdict": "pass"' in prompt
        return CEODecision(decision="approve" if ok else "reject",
                           feedback="Meets the criteria." if ok else "Fix the QA findings, then resubmit.")

    def _Spec(self, prompt: str) -> Spec:
        return Spec(
            summary="A self-contained animated office that visualises our agents at work.",
            user_stories=["As a founder I can watch agents hand off work in a live office view"],
            requirements=["Desks for CEO, CTO, PM, Engineer, QA", "Event-driven hand-off animations",
                          "Deploy door opens only after human approval"],
            out_of_scope=["Live backend connection (later, via /goals/{id}/events)"],
            acceptance_criteria=["Opens from index.html with no build step", "No external CDNs"],
        )

    def _Architecture(self, prompt: str) -> Architecture:
        return Architecture(
            overview="Static page: canvas renderer plus a separate simulation fed by events.json.",
            files=[FilePlan(path="index.html", purpose="page shell"), FilePlan(path="style.css", purpose="layout"),
                   FilePlan(path="office.js", purpose="rendering + simulation"),
                   FilePlan(path="events.json", purpose="sample task-board events")],
            conventions=["No dependencies", "Simulation only consumes {actor, kind, message}"],
            risks=["Canvas roundRect needs a modern browser"],
        )

    def _CodeReview(self, prompt: str) -> CodeReview:
        n = int(re.search(r"Task #(\d+)", prompt).group(1))
        self.cto_reviews[n] = self.cto_reviews.get(n, 0) + 1
        changes = n == 2 and self.cto_reviews[n] == 1
        return CodeReview(
            verdict="request_changes" if changes else "approve",
            blocking_issues=["Simulation is tangled with rendering; keep event handling separate"] if changes else [],
            suggestions=[], summary="Needs a cleaner sim/render split" if changes else "Looks good",
        )
