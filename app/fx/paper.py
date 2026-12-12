"""Live paper log: every forecast is saved, then scored once the real rate is published.

This is the honest scoreboard: forecasts are written down before the outcome is known, so nothing can
be tuned after the fact. Stored as JSON under WORKSPACE_ROOT/fx/. Virtual money only.
"""
from __future__ import annotations

import json
import math
import threading
from pathlib import Path

from app.config import settings
from app.fx.data import Rate
from app.fx.model import NO_CALL_BPS

_lock = threading.Lock()
COST_BPS = 3.0  # each logged call is treated as a fresh round trip


def log_path() -> Path:
    p = settings.workspace_root / "fx" / "paper_log.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def load() -> list[dict]:
    p = log_path()
    return json.loads(p.read_text()) if p.exists() else []


def _save(entries: list[dict]) -> None:
    p = log_path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(entries, indent=1))
    tmp.replace(p)


def record(fc: dict, source: str, news: dict | None = None) -> dict:
    """Save a forecast unless one already exists for the same base day, source and horizon."""
    with _lock:
        entries = load()
        for e in entries:
            if (e["as_of"], e["source"], e["horizon_days"]) == (fc["as_of"], source, fc["horizon_days"]):
                return e
        e = {k: fc[k] for k in ("as_of", "horizon_days", "last_rate", "forecast_rate", "expected_move_bps",
                                "call", "range_95pct")}
        e.update(source=source, status="open", news_tone=(news or {}).get("avg_tone"),
                 headlines=[h["title"] for h in (news or {}).get("headlines", [])][:5])
        entries.append(e)
        _save(entries)
        return e


def score(rates: list[Rate], source: str) -> list[dict]:
    """Fill in outcomes for open forecasts whose target fixing has now been published."""
    idx = {str(r.day): i for i, r in enumerate(rates)}
    with _lock:
        entries = load()
        for e in entries:
            if e["status"] != "open" or e["source"] != source or e["as_of"] not in idx:
                continue
            j = idx[e["as_of"]] + e["horizon_days"]
            if j >= len(rates):
                continue
            actual = rates[j].inr_per_usd
            move = math.log(actual / e["last_rate"])
            bps = e["expected_move_bps"]
            pos = 0 if abs(bps) < NO_CALL_BPS else (1 if bps > 0 else -1)
            e.update(status="scored", target_day=str(rates[j].day), actual_rate=actual,
                     error_inr=round(e["forecast_rate"] - actual, 4),
                     naive_error_inr=round(e["last_rate"] - actual, 4),
                     direction_correct=(move > 0) == (pos > 0) if move != 0 and pos else None,
                     paper_pnl_bps=round((pos * move) * 1e4 - (COST_BPS if pos else 0), 2))
        _save(entries)
        return entries


def summary(entries: list[dict]) -> dict:
    done = [e for e in entries if e["status"] == "scored"]
    called = [e for e in done if e["direction_correct"] is not None]
    return {
        "forecasts": len(entries), "scored": len(done), "open": len(entries) - len(done),
        "hit_rate_pct": round(100 * sum(e["direction_correct"] for e in called) / len(called), 1) if called else None,
        "model_mae_inr": round(sum(abs(e["error_inr"]) for e in done) / len(done), 4) if done else None,
        "naive_mae_inr": round(sum(abs(e["naive_error_inr"]) for e in done) / len(done), 4) if done else None,
        "paper_pnl_bps": round(sum(e["paper_pnl_bps"] for e in done), 1) if done else 0.0,
        "note": "Needs dozens of scored days before the hit rate means anything.",
    }
