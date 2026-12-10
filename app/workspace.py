"""Per-goal file workspace the engineer writes into. Paths are confined to the workspace."""
from __future__ import annotations

from pathlib import Path

from app.config import settings

MAX_CONTEXT_CHARS = 60_000


class UnsafePath(ValueError):
    pass


def goal_dir(goal_id: int) -> Path:
    d = settings.workspace_root / f"goal-{goal_id}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def resolve(goal_id: int, rel: str) -> Path:
    root = goal_dir(goal_id).resolve()
    p = (root / rel).resolve()
    if p == root or root not in p.parents:
        raise UnsafePath(f"refusing path outside workspace: {rel!r}")
    return p


def write_file(goal_id: int, rel: str, content: str) -> Path:
    p = resolve(goal_id, rel)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return p


def list_files(goal_id: int) -> list[str]:
    root = goal_dir(goal_id)
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


def snapshot(goal_id: int, only: list[str] | None = None) -> str:
    """Workspace contents as text for prompts, truncated to keep context bounded."""
    root = goal_dir(goal_id)
    parts, used = [], 0
    for rel in only if only is not None else list_files(goal_id):
        p = root / rel
        if not p.is_file():
            continue
        body = p.read_text(encoding="utf-8", errors="replace")
        chunk = f"--- {rel} ---\n{body}\n"
        if used + len(chunk) > MAX_CONTEXT_CHARS:
            parts.append(f"--- {rel} --- (omitted: context limit)\n")
            continue
        parts.append(chunk)
        used += len(chunk)
    return "".join(parts) or "(workspace is empty)"
