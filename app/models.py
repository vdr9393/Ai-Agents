"""The shared task board: goals, tasks, agents (with budgets), events, deploy requests."""
from __future__ import annotations

import enum
from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime, Enum, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def now() -> datetime:
    return datetime.now(timezone.utc)


class GoalStatus(str, enum.Enum):
    specifying = "specifying"  # PM writing the spec
    designing = "designing"  # CTO writing the architecture
    planning = "planning"
    in_progress = "in_progress"
    awaiting_deploy_approval = "awaiting_deploy_approval"
    deployed = "deployed"
    deploy_rejected = "deploy_rejected"
    completed = "completed"  # finished work that has nothing to deploy (e.g. a trading desk run)
    failed = "failed"


class TaskStatus(str, enum.Enum):
    todo = "todo"
    in_progress = "in_progress"  # engineer working
    in_code_review = "in_code_review"  # CTO reviewing
    in_review = "in_review"  # QA reviewing
    awaiting_ceo = "awaiting_ceo"  # CEO deciding
    done = "done"
    failed = "failed"


class DeployStatus(str, enum.Enum):
    pending = "pending"
    approved = "approved"
    rejected = "rejected"


class Goal(Base):
    __tablename__ = "goals"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text)
    status: Mapped[GoalStatus] = mapped_column(Enum(GoalStatus), default=GoalStatus.planning)
    spec: Mapped[dict | None] = mapped_column(JSON)  # written by PM
    architecture: Mapped[dict | None] = mapped_column(JSON)  # written by CTO
    plan_summary: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

    tasks: Mapped[list[Task]] = relationship(back_populates="goal", order_by="Task.position")
    trading_run: Mapped[TradingRun | None] = relationship(uselist=False, viewonly=True)


class Task(Base):
    __tablename__ = "tasks"
    id: Mapped[int] = mapped_column(primary_key=True)
    goal_id: Mapped[int] = mapped_column(ForeignKey("goals.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text)
    acceptance_criteria: Mapped[list] = mapped_column(JSON, default=list)
    assignee_role: Mapped[str] = mapped_column(String(40), default="engineer")
    status: Mapped[TaskStatus] = mapped_column(Enum(TaskStatus), default=TaskStatus.todo)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_feedback: Mapped[str | None] = mapped_column(Text)
    files_changed: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

    goal: Mapped[Goal] = relationship(back_populates="tasks")


class Agent(Base):
    """One agent instance per role per goal, carrying its token budget."""

    __tablename__ = "agents"
    __table_args__ = (UniqueConstraint("goal_id", "role"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    goal_id: Mapped[int] = mapped_column(ForeignKey("goals.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(40))
    model: Mapped[str] = mapped_column(String(80))
    token_budget: Mapped[int] = mapped_column(Integer)
    input_tokens_used: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens_used: Mapped[int] = mapped_column(Integer, default=0)
    calls: Mapped[int] = mapped_column(Integer, default=0)

    @property
    def tokens_used(self) -> int:
        return self.input_tokens_used + self.output_tokens_used

    @property
    def tokens_remaining(self) -> int:
        return max(0, self.token_budget - self.tokens_used)


class Event(Base):
    """Append-only activity log; the future dashboard (and the animated office) reads this."""

    __tablename__ = "events"
    id: Mapped[int] = mapped_column(primary_key=True)
    goal_id: Mapped[int] = mapped_column(ForeignKey("goals.id", ondelete="CASCADE"), index=True)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("tasks.id", ondelete="SET NULL"))
    actor: Mapped[str] = mapped_column(String(40))  # ceo | pm | cto | engineer | qa | human | system
    kind: Mapped[str] = mapped_column(String(60))
    message: Mapped[str] = mapped_column(Text)
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class DeployRequest(Base):
    __tablename__ = "deploy_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    goal_id: Mapped[int] = mapped_column(ForeignKey("goals.id", ondelete="CASCADE"), index=True)
    status: Mapped[DeployStatus] = mapped_column(Enum(DeployStatus), default=DeployStatus.pending)
    summary: Mapped[str] = mapped_column(Text)
    reviewer: Mapped[str | None] = mapped_column(String(120))
    reviewer_note: Mapped[str | None] = mapped_column(Text)
    artifact_path: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# ---------- personal assistant ----------
class Conversation(Base):
    __tablename__ = "assistant_conversations"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200), default="Chat")
    container_id: Mapped[str | None] = mapped_column(String(120))  # server-tool container, reused across turns
    token_budget: Mapped[int] = mapped_column(Integer)
    input_tokens_used: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens_used: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    messages: Mapped[list[ChatMessage]] = relationship(back_populates="conversation", order_by="ChatMessage.id")

    @property
    def tokens_used(self) -> int:
        return self.input_tokens_used + self.output_tokens_used


class ChatMessage(Base):
    """Append-only: assistant turns are stored exactly as the API returned them (thinking blocks included)."""

    __tablename__ = "assistant_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("assistant_conversations.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(20))  # user | assistant
    content: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    conversation: Mapped[Conversation] = relationship(back_populates="messages")


class Note(Base):
    """Things the assistant remembers about you, across conversations."""

    __tablename__ = "assistant_notes"
    id: Mapped[int] = mapped_column(primary_key=True)
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Todo(Base):
    __tablename__ = "assistant_todos"
    id: Mapped[int] = mapped_column(primary_key=True)
    text: Mapped[str] = mapped_column(Text)
    due: Mapped[str | None] = mapped_column(String(60))  # free text, as you said it ("Friday 5pm")
    done: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


# ---------- paper trading desk ----------
class TradingRun(Base):
    """One run of the paper-trading desk: data, proposals, backtests, risk review, CEO pick, live paper account.

    Virtual money only. Nothing here talks to a broker.
    """

    __tablename__ = "trading_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    goal_id: Mapped[int] = mapped_column(ForeignKey("goals.id", ondelete="CASCADE"), index=True, unique=True)
    status: Mapped[str] = mapped_column(String(40), default="queued")
    starting_cash: Mapped[float] = mapped_column(default=20.0)
    symbols: Mapped[list] = mapped_column(JSON, default=list)
    days: Mapped[int] = mapped_column(Integer, default=20)
    mandate: Mapped[str] = mapped_column(Text, default="")
    data_sources: Mapped[dict] = mapped_column(JSON, default=dict)  # symbol -> yahoo | coinbase | synthetic...
    periods: Mapped[dict] = mapped_column(JSON, default=dict)  # train/test date ranges
    market: Mapped[dict] = mapped_column(JSON, default=dict)  # training-period stats per symbol
    rounds: Mapped[list] = mapped_column(JSON, default=list)  # [{proposals, results, review}]
    decision: Mapped[dict | None] = mapped_column(JSON)
    live: Mapped[bool] = mapped_column(default=False)
    live_state: Mapped[dict | None] = mapped_column(JSON)  # PaperAccount state for live paper trading
    live_error: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
