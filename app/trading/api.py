"""HTTP API for the paper-trading desk (virtual money only)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_session
from app.models import TradingRun
from app.trading import data, desk, strategies
from app.trading.engine import RiskRules

router = APIRouter(prefix="/trading", tags=["paper trading"])


class RunIn(BaseModel):
    starting_cash: float = Field(20.0, gt=0, le=1_000_000)
    symbols: list[str] = Field(default_factory=lambda: list(desk.DEFAULT_SYMBOLS), min_length=1, max_length=12)
    days: int = Field(20, ge=5, le=59)  # Yahoo serves 5-minute history for up to ~60 days
    mandate: str = "Day-trade for practice. Grow the account while keeping losses small; stay in cash if nothing works."
    autostart: bool = True


def _get(db: Session, run_id: int) -> TradingRun:
    run = db.get(TradingRun, run_id)
    if run is None:
        raise HTTPException(404, f"trading run {run_id} not found")
    return run


@router.get("/catalog")
def catalog() -> dict:
    lo, hi = RiskRules(stop_loss_pct=0, take_profit_pct=0.01, max_position_pct=0, daily_loss_limit_pct=0,
                       max_trades_per_day=0).clamped(), RiskRules(99, 99, 999, 99, True, 99).clamped()
    return {"strategies": {k: {"description": d, "params": p} for k, (d, p) in strategies.CATALOG.items()},
            "risk_limits": {"min": lo.__dict__, "max": hi.__dict__},
            "default_symbols": desk.DEFAULT_SYMBOLS, "market_data": data.mode(),
            "note": "Paper trading with virtual money. No broker connection. No strategy guarantees profit."}


@router.post("/runs", status_code=201)
def create_run(body: RunIn, db: Session = Depends(get_session)) -> dict:
    run = desk.create_run(db, body.starting_cash, body.symbols, body.days, body.mandate)
    db.commit()
    if body.autostart:
        desk.run_desk_in_background(run.id)
    return desk.run_out(run)


@router.get("/runs")
def list_runs(db: Session = Depends(get_session)) -> list[dict]:
    return [desk.run_out(r, full=False) for r in db.scalars(select(TradingRun).order_by(TradingRun.id.desc()))]


@router.get("/runs/{run_id}")
def get_run(run_id: int, db: Session = Depends(get_session)) -> dict:
    return desk.run_out(_get(db, run_id))


@router.post("/runs/{run_id}/live/start")
def start_live(run_id: int, db: Session = Depends(get_session)) -> dict:
    try:
        return desk.run_out(desk.start_live(db, _get(db, run_id)))
    except (ValueError, data.DataError) as e:
        raise HTTPException(409, str(e)) from e


@router.post("/runs/{run_id}/live/stop")
def stop_live(run_id: int, db: Session = Depends(get_session)) -> dict:
    return desk.run_out(desk.stop_live(db, _get(db, run_id)))
