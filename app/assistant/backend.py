"""One model call for the assistant. Returns plain dicts so turns can be stored in Postgres and
sent back unchanged (thinking blocks must be replayed exactly)."""
from __future__ import annotations

from dataclasses import dataclass, field

import anthropic

from app.config import RoleConfig
from app.llm.base import LLMError

FALLBACK_BETA = "server-side-fallback-2026-07-01"


@dataclass
class Step:
    content: list[dict]
    stop_reason: str
    input_tokens: int = 0
    output_tokens: int = 0
    container_id: str | None = None
    extra: dict = field(default_factory=dict)


class ClaudeAssistantBackend:
    def __init__(self) -> None:
        self.client = anthropic.Anthropic()

    def step(self, *, cfg: RoleConfig, system: str, messages: list[dict], tools: list[dict],
             container_id: str | None) -> Step:
        kwargs = dict(
            model=cfg.model, max_tokens=16_000, system=system, messages=messages, tools=tools,
            output_config={"effort": cfg.effort}, betas=[FALLBACK_BETA], fallbacks="default",
        )
        if container_id:
            kwargs["container"] = container_id
        try:
            msg = self.client.beta.messages.create(**kwargs)
        except anthropic.RateLimitError as e:
            raise LLMError(f"assistant: rate limited after retries ({e.message})") from e
        except anthropic.APIStatusError as e:
            raise LLMError(f"assistant: API error {e.status_code}: {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise LLMError("assistant: network error talking to Claude") from e
        u = msg.usage
        return Step(
            content=[b.to_dict() for b in msg.content],
            stop_reason=msg.stop_reason or "end_turn",
            input_tokens=(u.input_tokens or 0) + (u.cache_read_input_tokens or 0) + (u.cache_creation_input_tokens or 0),
            output_tokens=u.output_tokens or 0,
            container_id=msg.container.id if getattr(msg, "container", None) else None,
            extra={"refusal_category": msg.stop_details.category if msg.stop_details else None},
        )


class MockAssistantBackend:
    """Offline fake: 'build ...' starts a company goal, 'remember ...' saves a note,
    'todo ...' adds a to-do; anything else gets an echo."""

    def step(self, *, cfg, system, messages, tools, container_id) -> Step:
        last = messages[-1]
        if last["role"] == "user" and isinstance(last["content"], list) and last["content"] \
                and last["content"][0].get("type") == "tool_result":
            return Step([{"type": "text", "text": f"Done: {last['content'][0]['content']}"}], "end_turn", 50, 20)
        text = last["content"] if isinstance(last["content"], str) else last["content"][0]["text"]
        text = text.split("] ", 1)[1] if text.startswith("[") else text  # drop timestamp
        low = text.lower()
        call = None
        if low.startswith("build "):
            call = ("start_company_goal", {"title": text[6:80], "description": text})
        elif low.startswith("remember "):
            call = ("remember", {"fact": text[9:]})
        elif low.startswith("todo "):
            call = ("add_todo", {"text": text[5:], "due": None})
        if call:
            return Step([{"type": "text", "text": "On it."},
                         {"type": "tool_use", "id": f"toolu_mock_{len(messages)}", "name": call[0], "input": call[1]}],
                        "tool_use", 60, 30)
        return Step([{"type": "text", "text": f"You said: {text}"}], "end_turn", 40, 10)
