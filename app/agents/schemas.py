"""Structured outputs each role must return. Kept to plain types so they work as JSON schemas."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class PlannedTask(BaseModel):
    title: str
    description: str
    acceptance_criteria: list[str]


class Plan(BaseModel):
    summary: str
    tasks: list[PlannedTask]


class FileWrite(BaseModel):
    path: str  # relative to the goal workspace
    content: str


class EngineerOutput(BaseModel):
    notes: str
    files: list[FileWrite]


class CriterionCheck(BaseModel):
    criterion: str
    passed: bool
    comment: str


class QAReport(BaseModel):
    verdict: Literal["pass", "fail"]
    checks: list[CriterionCheck]
    bugs: list[str]
    test_plan: list[str]
    summary: str


class CEODecision(BaseModel):
    decision: Literal["approve", "reject"]
    feedback: str


class Spec(BaseModel):
    """PM output: what to build and how we will know it is done."""

    summary: str
    user_stories: list[str]
    requirements: list[str]
    out_of_scope: list[str]
    acceptance_criteria: list[str]


class FilePlan(BaseModel):
    path: str
    purpose: str


class Architecture(BaseModel):
    """CTO output: how to build it, shared by every engineer task."""

    overview: str
    files: list[FilePlan]
    conventions: list[str]
    risks: list[str]


class CodeReview(BaseModel):
    """CTO output per task attempt, before QA sees it."""

    verdict: Literal["approve", "request_changes"]
    blocking_issues: list[str]
    suggestions: list[str]
    summary: str
