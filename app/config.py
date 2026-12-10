"""Runtime settings, read from environment variables (or a .env file)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

try:  # optional convenience for local dev
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass


def _int(name: str, default: int) -> int:
    return int(os.getenv(name, default))


@dataclass(frozen=True)
class RoleConfig:
    model: str
    effort: str
    token_budget: int  # total tokens (input + output) this agent may spend per goal


@dataclass(frozen=True)
class Settings:
    database_url: str = os.getenv(
        "DATABASE_URL", "postgresql+psycopg://postgres:postgres@localhost:5432/ai_company"
    )
    # "claude" calls the Anthropic API; "mock" uses a deterministic offline fake (demos/tests).
    llm_provider: str = os.getenv("LLM_PROVIDER", "claude")
    workspace_root: Path = Path(os.getenv("WORKSPACE_ROOT", "workspaces")).resolve()
    max_task_attempts: int = _int("MAX_TASK_ATTEMPTS", 3)
    max_tasks_per_goal: int = _int("MAX_TASKS_PER_GOAL", 8)
    roles: dict[str, RoleConfig] = field(
        default_factory=lambda: {
            "ceo": RoleConfig(
                os.getenv("CEO_MODEL", "claude-opus-5-5"),
                os.getenv("CEO_EFFORT", "high"),
                _int("CEO_TOKEN_BUDGET", 200_000),
            ),
            "engineer": RoleConfig(
                os.getenv("ENGINEER_MODEL", "claude-opus-5-5"),
                os.getenv("ENGINEER_EFFORT", "high"),
                _int("ENGINEER_TOKEN_BUDGET", 600_000),
            ),
            "qa": RoleConfig(
                os.getenv("QA_MODEL", "claude-opus-5-5"),
                os.getenv("QA_EFFORT", "medium"),
                _int("QA_TOKEN_BUDGET", 300_000),
            ),
            # Ready for the next pass (not wired into the loop yet):
            "cto": RoleConfig(os.getenv("CTO_MODEL", "claude-opus-5-5"), "high", _int("CTO_TOKEN_BUDGET", 300_000)),
            "pm": RoleConfig(os.getenv("PM_MODEL", "claude-opus-5-5"), "medium", _int("PM_TOKEN_BUDGET", 150_000)),
        }
    )


settings = Settings()
