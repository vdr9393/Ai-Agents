from fastapi.testclient import TestClient
from sqlalchemy import select

from app.assistant.agent import chat, new_conversation
from app.assistant.backend import MockAssistantBackend, Step
from app.db import session_scope
from app.main import app
from app.models import ChatMessage, Goal, Note, Todo


def test_assistant_starts_company_goal_and_keeps_history():
    started = []
    with session_scope() as db:
        conv = new_conversation(db)
        out = chat(db, conv, "build a landing page for my bakery", started.append, MockAssistantBackend())
        assert out["tools_used"][0]["tool"] == "start_company_goal"
        assert started and db.get(Goal, started[0]).title.startswith("a landing page")
        roles = [m.role for m in db.scalars(select(ChatMessage).where(ChatMessage.conversation_id == conv.id))]
        assert roles == ["user", "assistant", "user", "assistant"]  # ask, tool_use, tool_result, answer
        assert out["tokens_used"] > 0


def test_assistant_notes_todos_and_plain_chat():
    with session_scope() as db:
        conv = new_conversation(db)
        b = MockAssistantBackend()
        chat(db, conv, "remember I prefer short answers", lambda _: None, b)
        chat(db, conv, "todo call the accountant", lambda _: None, b)
        out = chat(db, conv, "hello", lambda _: None, b)
        assert out["reply"] == "You said: hello" and out["tools_used"] == []
        assert db.scalar(select(Note)).text == "I prefer short answers"
        assert db.scalar(select(Todo)).text == "call the accountant"


def test_tool_errors_are_returned_not_raised():
    class Bad(MockAssistantBackend):
        def step(self, **kw):
            if kw["messages"][-1]["role"] == "user" and kw["messages"][-1]["content"][0].get("type") == "tool_result":
                assert kw["messages"][-1]["content"][0]["is_error"] is True
                return Step([{"type": "text", "text": "That to-do doesn't exist."}], "end_turn")
            return Step([{"type": "tool_use", "id": "t1", "name": "complete_todo", "input": {"todo_id": 999}}], "tool_use")

    with session_scope() as db:
        out = chat(db, new_conversation(db), "finish todo 999", lambda _: None, Bad())
        assert out["reply"] == "That to-do doesn't exist."


def test_budget_stops_conversation():
    with session_scope() as db:
        conv = new_conversation(db)
        conv.token_budget = 1
        conv.output_tokens_used = 5
        import pytest

        from app.assistant.agent import AssistantBusy
        with pytest.raises(AssistantBusy):
            chat(db, conv, "hi", lambda _: None, MockAssistantBackend())


def test_assistant_api(monkeypatch):
    monkeypatch.setenv("APPROVAL_TOKEN", "t")
    h = {"X-Approval-Token": "t"}
    with TestClient(app) as c:
        assert c.post("/assistant/conversations").status_code == 401
        cid = c.post("/assistant/conversations", headers=h).json()["id"]
        r = c.post(f"/assistant/conversations/{cid}/messages", json={"text": "todo buy milk"}, headers=h)
        assert r.status_code == 200 and "Done" in r.json()["reply"]
        assert c.get("/assistant/todos", headers=h).json()[0]["text"] == "buy milk"
        assert len(c.get(f"/assistant/conversations/{cid}/messages", headers=h).json()) == 4
