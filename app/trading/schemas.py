"""Structured outputs for the trading desk agents."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

StrategyKind = Literal["sma_cross", "rsi_reversion", "breakout", "momentum", "buy_and_hold"]


class Param(BaseModel):
    name: str
    value: float


class Risk(BaseModel):
    stop_loss_pct: float
    take_profit_pct: float
    max_position_pct: float
    daily_loss_limit_pct: float
    flat_at_day_end: bool
    max_trades_per_day: int


class StrategyProposal(BaseModel):
    name: str
    symbol: str
    kind: StrategyKind
    params: list[Param]
    risk: Risk
    rationale: str


class StrategyProposals(BaseModel):
    """Quant (engineer) output."""

    market_view: str
    strategies: list[StrategyProposal]


class StrategyVerdict(BaseModel):
    strategy_id: int
    approved: bool
    concerns: list[str]


class RiskReview(BaseModel):
    """Risk officer (QA) output."""

    verdicts: list[StrategyVerdict]
    summary: str
    warnings_for_owner: list[str]


class DeskDecision(BaseModel):
    """CEO output: paper trade one approved strategy, or stay in cash."""

    action: Literal["paper_trade", "stay_in_cash"]
    strategy_id: int  # 0 when staying in cash
    rationale: str
    message_to_owner: str
