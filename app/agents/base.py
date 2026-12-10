from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.llm.base import LLM, T
from app.models import Agent, Event

MIN_TOKENS_TO_CALL = 4_000


class BudgetExceeded(RuntimeError):
    pass


def get_or_create_agent(db: Session, goal_id: int, role: str) -> Agent:
    agent = db.scalar(select(Agent).where(Agent.goal_id == goal_id, Agent.role == role))
    if agent is None:
        cfg = settings.roles[role]
        agent = Agent(goal_id=goal_id, role=role, model=cfg.model, token_budget=cfg.token_budget,
                      input_tokens_used=0, output_tokens_used=0, calls=0)
        db.add(agent)
        db.flush()
    return agent


def log(db: Session, goal_id: int, actor: str, kind: str, message: str,
        task_id: int | None = None, **data) -> None:
    db.add(Event(goal_id=goal_id, task_id=task_id, actor=actor, kind=kind, message=message, data=data))
    db.flush()


class BaseAgent:
    role: str = ""
    system_prompt: str = ""
    max_output_tokens: int = 16_000

    def __init__(self, db: Session, llm: LLM, goal_id: int) -> None:
        self.db, self.llm, self.goal_id = db, llm, goal_id
        self.record = get_or_create_agent(db, goal_id, self.role)
        self.cfg = settings.roles[self.role]

    def ask(self, prompt: str, schema: type[T], task_id: int | None = None) -> T:
        remaining = self.record.tokens_remaining
        if remaining < MIN_TOKENS_TO_CALL:
            log(self.db, self.goal_id, self.role, "budget_exceeded",
                f"{self.role} is out of token budget ({self.record.tokens_used}/{self.record.token_budget})",
                task_id)
            raise BudgetExceeded(f"{self.role} token budget exhausted")

        result = self.llm.structured(
            role=self.role, cfg=self.cfg, system=self.system_prompt, prompt=prompt, schema=schema,
            max_tokens=min(self.max_output_tokens, remaining),
        )
        self.record.input_tokens_used += result.input_tokens
        self.record.output_tokens_used += result.output_tokens
        self.record.calls += 1
        log(self.db, self.goal_id, self.role, "llm_call", f"{self.role} used "
            f"{result.input_tokens + result.output_tokens} tokens", task_id,
            model=result.model, input_tokens=result.input_tokens, output_tokens=result.output_tokens,
            remaining=self.record.tokens_remaining)
        return result.output
