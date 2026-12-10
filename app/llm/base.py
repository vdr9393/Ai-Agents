from __future__ import annotations

from dataclasses import dataclass
from typing import Generic, Protocol, TypeVar

from pydantic import BaseModel

from app.config import RoleConfig

T = TypeVar("T", bound=BaseModel)


@dataclass
class LLMResult(Generic[T]):
    output: T
    input_tokens: int
    output_tokens: int
    model: str


class LLMError(RuntimeError):
    pass


class LLM(Protocol):
    def structured(
        self,
        *,
        role: str,
        cfg: RoleConfig,
        system: str,
        prompt: str,
        schema: type[T],
        max_tokens: int,
    ) -> LLMResult[T]: ...


def get_llm() -> LLM:
    from app.config import settings

    if settings.llm_provider == "mock":
        from app.llm.mock import MockLLM

        return MockLLM()
    from app.llm.claude import ClaudeLLM

    return ClaudeLLM()
