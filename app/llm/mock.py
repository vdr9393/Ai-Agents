"""Offline stand-in for Claude (LLM_PROVIDER=mock). Deterministic, used for tests and demos.

It plays the office job: 3 tasks, and QA fails the very first review so the reject loop runs.
"""
from __future__ import annotations

import re
from pathlib import Path

from app.agents.schemas import (CEODecision, CriterionCheck, EngineerOutput, FileWrite, Plan,
                                PlannedTask, QAReport)
from app.config import RoleConfig
from app.llm.base import LLMResult, T

ASSETS = Path(__file__).parent / "mock_assets"
TASK_FILES = {1: ["index.html", "style.css"], 2: ["office.js"], 3: ["events.json"]}


class MockLLM:
    def __init__(self) -> None:
        self.qa_calls = 0

    def structured(self, *, role: str, cfg: RoleConfig, system: str, prompt: str,
                   schema: type[T], max_tokens: int) -> LLMResult[T]:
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
