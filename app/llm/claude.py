"""Claude via the official Anthropic SDK.

Each agent turn is one structured-output request: the orchestrator (our code) owns the loop,
so we use the Messages API directly rather than a hosted agent runtime.
"""
from __future__ import annotations

import anthropic

from app.config import RoleConfig
from app.llm.base import LLMError, LLMResult, T

# On a safety-classifier decline the API re-runs the request on a fallback model it picks.
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ClaudeLLM:
    def __init__(self) -> None:
        # Credentials: ANTHROPIC_API_KEY, or a profile from `ant auth login`.
        self.client = anthropic.Anthropic()

    def structured(self, *, role: str, cfg: RoleConfig, system: str, prompt: str,
                   schema: type[T], max_tokens: int) -> LLMResult[T]:
        try:
            # Streaming so large max_tokens (engineer writing files) never hits HTTP timeouts.
            with self.client.beta.messages.stream(
                model=cfg.model,
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": "user", "content": prompt}],
                output_format=schema,
                output_config={"effort": cfg.effort},
                betas=[FALLBACK_BETA],
                fallbacks="default",
            ) as stream:
                msg = stream.get_final_message()
        except anthropic.RateLimitError as e:
            raise LLMError(f"{role}: rate limited after retries ({e.message})") from e
        except anthropic.APIStatusError as e:
            raise LLMError(f"{role}: API error {e.status_code}: {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise LLMError(f"{role}: network error talking to Claude") from e

        usage_in = (msg.usage.input_tokens or 0) + (msg.usage.cache_read_input_tokens or 0) + (
            msg.usage.cache_creation_input_tokens or 0
        )
        usage_out = msg.usage.output_tokens or 0

        if msg.stop_reason == "refusal":
            cat = msg.stop_details.category if msg.stop_details else None
            raise LLMError(f"{role}: model declined the request (category={cat})")
        if msg.stop_reason == "max_tokens":
            raise LLMError(f"{role}: hit max_tokens={max_tokens}; output truncated")

        text = next((b.text for b in msg.content if b.type == "text"), None)
        if text is None:
            raise LLMError(f"{role}: no text block in response")
        return LLMResult(schema.model_validate_json(text), usage_in, usage_out, msg.model)
