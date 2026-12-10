"""Chat with your assistant in the terminal: python -m app.assistant"""
from __future__ import annotations

from app.assistant.agent import AssistantBusy, LLMError, chat, new_conversation
from app.db import init_db, session_scope
from app.models import Conversation
from app.orchestrator.loop import run_goal_in_background


def main() -> None:
    init_db()
    with session_scope() as db:
        conv_id = new_conversation(db, "Terminal chat").id
    print("Your assistant is ready. Ctrl-D to quit.\n")
    while True:
        try:
            text = input("you> ").strip()
        except EOFError:
            print()
            return
        if not text:
            continue
        with session_scope() as db:
            try:
                out = chat(db, db.get(Conversation, conv_id), text, run_goal_in_background)
            except (AssistantBusy, LLMError) as e:
                print(f"! {e}\n")
                continue
        for t in out["tools_used"]:
            print(f"  · used {t['tool']}")
        print(f"assistant> {out['reply']}\n")


if __name__ == "__main__":
    main()
