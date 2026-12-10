"""Your personal assistant: a chat agent that answers directly, researches on the web, keeps
notes and to-dos, and hands software work to the AI company."""
from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.assistant.backend import ClaudeAssistantBackend, MockAssistantBackend
from app.assistant.tools import CUSTOM_TOOLS, SERVER_TOOLS, ToolError, run_tool
from app.config import settings
from app.llm.base import LLMError
from app.models import ChatMessage, Conversation, Note

SYSTEM = """You are the user's personal assistant. Help with whatever they ask: answer questions,
think problems through, write and edit text, research on the web (search, then fetch pages to
read them), and keep their notes and to-do list.

You also run their AI company. When they want software built or changed, hand it to the company
with start_company_goal, then tell them the goal id and that you can report progress. Use
company_status to answer questions about the company's work.

Rules:
- Do what they ask without unnecessary questions; if a request is ambiguous, pick the most likely
  meaning, do it, and say which meaning you chose.
- Deploys need their own approval outside this chat. You can list pending deploys but never
  approve one; tell them how to approve.
- When you learn a lasting preference or fact about them, save it with remember.
- If something is outside what your tools can do (for example sending email), say so plainly and
  offer the closest thing you can do.
- Be concise and lead with the answer."""


def get_backend():
    return MockAssistantBackend() if settings.llm_provider == "mock" else ClaudeAssistantBackend()


def _system(db: Session) -> str:
    notes = list(db.scalars(select(Note).order_by(Note.id)))
    mem = "\n".join(f"- [{n.id}] {n.text}" for n in notes) or "(nothing yet)"
    return f"{SYSTEM}\n\nWhat you remember about the user (note ids in brackets):\n{mem}"


class AssistantBusy(RuntimeError):
    pass


def new_conversation(db: Session, title: str = "Chat") -> Conversation:
    c = Conversation(title=title, token_budget=settings.assistant.token_budget,
                     input_tokens_used=0, output_tokens_used=0)
    db.add(c)
    db.flush()
    return c


def _add(db: Session, conv: Conversation, role: str, content: list[dict]) -> None:
    conv.messages.append(ChatMessage(role=role, content=content))
    db.flush()


def chat(db: Session, conv: Conversation, text: str, start_goal: Callable[[int], None],
         backend=None) -> dict:
    """Run one user message to completion. Returns the reply text and what tools were used."""
    backend = backend or get_backend()
    if conv.tokens_used >= conv.token_budget:
        raise AssistantBusy(f"conversation token budget used up ({conv.tokens_used}/{conv.token_budget})")

    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    _add(db, conv, "user", [{"type": "text", "text": f"[{stamp}] {text}"}])
    db.commit()

    used: list[dict] = []
    reply_parts: list[str] = []
    for _ in range(settings.assistant_max_steps):
        history = [{"role": m.role, "content": m.content} for m in conv.messages]
        step = backend.step(cfg=settings.assistant, system=_system(db), messages=history,
                            tools=[*CUSTOM_TOOLS, *SERVER_TOOLS], container_id=conv.container_id)
        conv.input_tokens_used += step.input_tokens
        conv.output_tokens_used += step.output_tokens
        if step.container_id:
            conv.container_id = step.container_id
        _add(db, conv, "assistant", step.content)  # stored unchanged, append-only
        db.commit()
        reply_parts += [b["text"] for b in step.content if b.get("type") == "text" and b.get("text")]
        used += [{"tool": b["name"], "input": b.get("input")} for b in step.content
                 if b.get("type") in ("tool_use", "server_tool_use")]

        if step.stop_reason == "refusal":
            reply_parts.append("(The model declined this request.)")
            break
        if step.stop_reason == "pause_turn":  # server tools paused; resend as-is to continue
            continue
        if step.stop_reason != "tool_use":
            break

        results = []
        for b in step.content:
            if b.get("type") != "tool_use":
                continue
            try:
                out, err = run_tool(db, b["name"], b.get("input") or {}, start_goal), False
            except ToolError as e:
                out, err = json.dumps({"error": str(e)}), True
            results.append({"type": "tool_result", "tool_use_id": b["id"], "content": out, "is_error": err})
        _add(db, conv, "user", results)  # all results in one message
        db.commit()
        if conv.tokens_used >= conv.token_budget:
            reply_parts.append("(Stopped: this conversation's token budget is used up.)")
            break
    else:
        reply_parts.append(f"(Stopped after {settings.assistant_max_steps} steps.)")

    return {"conversation_id": conv.id, "reply": "\n\n".join(reply_parts), "tools_used": used,
            "tokens_used": conv.tokens_used, "token_budget": conv.token_budget}


__all__ = ["chat", "new_conversation", "AssistantBusy", "LLMError"]
