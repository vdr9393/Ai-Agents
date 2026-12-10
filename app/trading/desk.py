"""The paper-trading desk: the company's agents run a $20 virtual day-trading account.

    market data ─▶ Quant (engineer) proposes strategies from the TRAINING days only
                ─▶ backtest each on training days, then on the most recent TEST days it never saw
                ─▶ Risk officer (QA) approves/rejects each (hard limits also enforced in code)
                       └─ none approved? one revision round for the quant
                ─▶ CEO picks one approved strategy to paper trade, or stays in cash
                ─▶ optional live paper trading: the chosen strategy trades new bars as they arrive

The "test days" result is the honest answer to "would this have made money?": it is what the
strategy would have done with $20 on recent days the team did not use to choose it.
Virtual money only; there is no broker connection.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.base import BaseAgent, BudgetExceeded, get_or_create_agent, log
from app.db import session_scope
from app.llm.base import LLM, LLMError, get_llm
from app.models import Goal, GoalStatus, TradingRun
from app.trading import data, strategies
from app.trading.engine import PaperAccount, RiskRules, backtest, describe_market, split_by_session
from app.trading.schemas import DeskDecision, RiskReview, StrategyProposals

logger = logging.getLogger(__name__)

DEFAULT_SYMBOLS = ["SPY", "QQQ", "AAPL", "NVDA", "BTC-USD", "ETH-USD"]
MAX_STRATEGIES = 4
MAX_ROUNDS = 2
# Code-enforced risk gates on the test period, on top of the risk officer's judgment.
GATE_MAX_DRAWDOWN_PCT = 8.0
GATE_MIN_TRADES = 3

DESK = (
    "You work on the paper-trading desk of a small AI-run company. The owner is PRACTISING day "
    "trading with a virtual $20 account: no real money, no broker. Be honest: no strategy "
    "guarantees profit or avoids all losses, fees and slippage eat small accounts, and staying in "
    "cash is a valid, often correct, outcome. Long only, no leverage, fractional shares allowed."
)


def _catalog_text() -> str:
    lines = []
    for kind, (desc, params) in strategies.CATALOG.items():
        ps = ", ".join(f"{n} (default {d:g}, range {lo:g}-{hi:g})" for n, (d, lo, hi) in params.items())
        lines.append(f"- {kind}: {desc}" + (f" Params: {ps}." if ps else ""))
    return "\n".join(lines)


class Quant(BaseAgent):
    role = "engineer"
    system_prompt = (
        f"{DESK} You are the quant. From training-period market stats you propose a few simple, "
        "robust intraday strategies from the strategy catalog, each on one symbol from the "
        "watchlist, with risk settings. Prefer fewer trades (fees), sensible stops, and ideas "
        "that are not curve-fitted. Include at most one buy_and_hold baseline."
    )
    max_output_tokens = 6_000

    def propose(self, run: TradingRun, feedback: str | None) -> StrategyProposals:
        fb = f"\n\nRisk officer feedback on your last proposals (address it):\n{feedback}" if feedback else ""
        prompt = (
            f"Mandate from the owner: {run.mandate}\nStarting cash: ${run.starting_cash:.2f}\n"
            f"Watchlist: {', '.join(run.symbols)}\n\nStrategy catalog:\n{_catalog_text()}\n\n"
            "Hard risk limits enforced by the engine (values outside are clamped): stop_loss_pct "
            "0.2-5, take_profit_pct 0 (off) or 0.2-20, max_position_pct 5-100, daily_loss_limit_pct "
            "0.5-5, max_trades_per_day 1-20. Costs per side: stocks ~0.03% slippage, crypto ~0.25% "
            "fee + 0.05% slippage.\n\n"
            f"Training-period stats per symbol (5-minute bars):\n{json.dumps(run.market, indent=2)}\n\n"
            f"Propose up to {MAX_STRATEGIES} strategies.{fb}"
        )
        return self.ask(prompt, StrategyProposals)


class RiskOfficer(BaseAgent):
    role = "qa"
    system_prompt = (
        f"{DESK} You are the risk officer. You review backtests. Approve a strategy only if its "
        "TEST-period result (days it was not chosen on) is acceptable: positive or near-flat after "
        "fees, drawdown small, enough trades to mean something, and not wildly better in training "
        "than in test (a sign of curve-fitting). Compare with the buy-and-hold baseline. Rejecting "
        "everything is fine. Give the owner plain-language warnings."
    )
    max_output_tokens = 6_000

    def review(self, run: TradingRun, results: list[dict]) -> RiskReview:
        prompt = (
            f"Starting cash: ${run.starting_cash:.2f}. Periods: {json.dumps(run.periods)}\n"
            f"Code gates already applied (gate_failures): test max drawdown <= {GATE_MAX_DRAWDOWN_PCT}%, "
            f"at least {GATE_MIN_TRADES} test trades.\n\n"
            "RESULTS_JSON:\n" + json.dumps(results, indent=2) + "\n\nReview every strategy_id."
        )
        return self.ask(prompt, RiskReview)


class DeskCEO(BaseAgent):
    role = "ceo"
    system_prompt = (
        f"{DESK} You are the CEO. You pick at most one risk-approved strategy to paper trade, or "
        "decide to stay in cash. Pick on test-period results and risk, not training results. Write "
        "the owner a short, honest message: what you chose, what it did on the test days in "
        "dollars, and that past results do not predict future ones."
    )
    max_output_tokens = 4_000

    def decide(self, run: TradingRun, results: list[dict], review: RiskReview) -> DeskDecision:
        approved = [v.strategy_id for v in review.verdicts if v.approved]
        prompt = (
            f"Starting cash: ${run.starting_cash:.2f}. Approved strategy ids: {approved}\n\n"
            "RESULTS_JSON:\n" + json.dumps(results, indent=2) + "\n\nRisk review:\n"
            + review.model_dump_json(indent=2) + "\n\nDecide."
        )
        return self.ask(prompt, DeskDecision)


# ---------- the run ----------
def create_run(db: Session, starting_cash: float, symbols: list[str], days: int, mandate: str) -> TradingRun:
    goal = Goal(title=f"Paper trading desk: ${starting_cash:g} practice",
                description=f"Paper-trade a virtual ${starting_cash:g} account. {mandate}",
                status=GoalStatus.planning)
    db.add(goal)
    db.flush()
    for role in ("ceo", "engineer", "qa"):
        get_or_create_agent(db, goal.id, role)
    run = TradingRun(goal_id=goal.id, status="queued", starting_cash=starting_cash,
                     symbols=[s.upper() for s in symbols], days=days, mandate=mandate,
                     data_sources={}, periods={}, market={}, rounds=[])
    db.add(run)
    db.flush()
    return run


def _set(db: Session, run: TradingRun, status: str) -> None:
    run.status = status
    db.commit()


def run_desk(run_id: int, llm: LLM | None = None) -> str:
    llm = llm or get_llm()
    with session_scope() as db:
        run = db.get(TradingRun, run_id)
        goal = db.get(Goal, run.goal_id)
        try:
            _run(db, run, goal, llm)
        except (BudgetExceeded, LLMError, data.DataError) as e:
            db.rollback()
            run, goal = db.get(TradingRun, run_id), db.get(Goal, run.goal_id)
            run.status, run.error = "failed", str(e)
            goal.status, goal.error = GoalStatus.failed, str(e)
            log(db, goal.id, "system", "goal_failed", str(e))
            db.commit()
        return run.status


def run_desk_in_background(run_id: int) -> None:
    def target() -> None:
        try:
            run_desk(run_id)
        except Exception:
            logger.exception("trading run %s crashed", run_id)

    threading.Thread(target=target, name=f"desk-{run_id}", daemon=True).start()


def _run(db: Session, run: TradingRun, goal: Goal, llm: LLM) -> None:
    quant, risk, ceo = Quant(db, llm, goal.id), RiskOfficer(db, llm, goal.id), DeskCEO(db, llm, goal.id)
    goal.status = GoalStatus.in_progress
    log(db, goal.id, "ceo", "planning", f"Desk opens with ${run.starting_cash:g} of virtual cash: "
        f"{', '.join(run.symbols)}")
    _set(db, run, "fetching_data")

    train: dict[str, list] = {}
    test: dict[str, list] = {}
    sources, market = {}, {}
    for sym in run.symbols:
        bars, src = data.get_bars(sym, run.days)
        tr, te = split_by_session(bars)
        if not tr or not te:
            raise data.DataError(f"not enough history for {sym}")
        train[sym], test[sym], sources[sym] = tr, te, src
        market[sym] = describe_market(tr)
    any_sym = run.symbols[0]
    run.data_sources, run.market = sources, market
    run.periods = {"train_days": len({b.session for b in train[any_sym]}),
                   "test_days": len({b.session for b in test[any_sym]}),
                   "train": [train[any_sym][0].session, train[any_sym][-1].session],
                   "test": [test[any_sym][0].session, test[any_sym][-1].session]}
    synth = [s for s, src in sources.items() if src.startswith("synthetic")]
    log(db, goal.id, "system", "market_data",
        f"Loaded 5-minute bars for {len(sources)} symbols"
        + (f" (SYNTHETIC data for {', '.join(synth)}: not real prices)" if synth else ""), sources=sources)
    db.commit()

    feedback = None
    rounds: list[dict] = []
    review: RiskReview | None = None
    results: list[dict] = []
    for rnd in range(1, MAX_ROUNDS + 1):
        _set(db, run, "proposing")
        props = quant.propose(run, feedback)
        props.strategies = [s for s in props.strategies if s.symbol.upper() in run.symbols][:MAX_STRATEGIES]
        log(db, goal.id, "engineer", "strategies_proposed",
            f"Quant proposed {len(props.strategies)} strategies: {props.market_view}")
        db.commit()

        _set(db, run, "backtesting")
        results = [_evaluate(i, s, train, test, run.starting_cash)
                   for i, s in enumerate(props.strategies, start=1)]
        for r in results:
            log(db, goal.id, "engineer", "backtest_done",
                f"#{r['strategy_id']} {r['name']} ({r['symbol']}): test {r['test']['return_pct']:+.2f}% "
                f"(${r['test']['pnl']:+.2f}), {r['test']['trades']} trades")
        db.commit()

        _set(db, run, "risk_review")
        review = risk.review(run, [_brief(r) for r in results])
        ids = {r["strategy_id"]: r for r in results}
        for v in review.verdicts:  # code gates override any approval
            r = ids.get(v.strategy_id)
            if r is None:
                v.approved = False
            elif r["gate_failures"]:
                v.approved = False
                v.concerns = [*v.concerns, *(g for g in r["gate_failures"] if g not in v.concerns)]
        approved = [v.strategy_id for v in review.verdicts if v.approved]
        rounds.append({"round": rnd, "market_view": props.market_view,
                       "proposals": [s.model_dump() for s in props.strategies],
                       "results": results, "review": review.model_dump()})
        run.rounds = list(rounds)
        log(db, goal.id, "qa", "qa_pass" if approved else "qa_fail",
            f"Risk review: {len(approved)}/{len(results)} approved. {review.summary}")
        db.commit()
        if approved:
            break
        feedback = review.summary + "\n" + "\n".join(
            f"- #{v.strategy_id}: {'; '.join(v.concerns)}" for v in review.verdicts)

    _set(db, run, "deciding")
    approved = {v.strategy_id for v in review.verdicts if v.approved}
    decision = ceo.decide(run, [_brief(r) for r in results], review) if approved else DeskDecision(
        action="stay_in_cash", strategy_id=0,
        rationale="The risk officer approved no strategy, so the desk did not ask the CEO to pick one.",
        message_to_owner="No strategy passed risk review on the test days, so the desk stays in cash "
                         f"and your ${run.starting_cash:g} stays at ${run.starting_cash:g}. Losing nothing "
                         "beats forcing a trade.")
    if decision.action == "paper_trade" and decision.strategy_id not in approved:
        decision = DeskDecision(action="stay_in_cash", strategy_id=0,
                                rationale=f"CEO picked #{decision.strategy_id}, which was not risk-approved; "
                                          "overridden to stay in cash.",
                                message_to_owner=decision.message_to_owner)
    chosen = next((r for r in results if r["strategy_id"] == decision.strategy_id), None)
    run.decision = {**decision.model_dump(), "chosen": chosen, "round": len(rounds)}
    run.status = "ready" if chosen else "stayed_in_cash"
    goal.status = GoalStatus.completed
    goal.plan_summary = decision.message_to_owner
    log(db, goal.id, "ceo", "desk_decision", decision.message_to_owner, action=decision.action,
        strategy_id=decision.strategy_id)
    db.commit()


def _evaluate(i: int, s, train: dict, test: dict, cash: float) -> dict:
    sym = s.symbol.upper()
    params = {p.name: p.value for p in s.params}
    risk = RiskRules(**s.risk.model_dump()).clamped()
    tr = backtest(sym, s.kind, params, risk, train[sym], cash)
    te = backtest(sym, s.kind, params, risk, test[sym], cash, warmup=train[sym])
    base = backtest(sym, "buy_and_hold", {}, risk, test[sym], cash, warmup=train[sym])
    m = te.metrics()
    gates = []
    if m["max_drawdown_pct"] > GATE_MAX_DRAWDOWN_PCT:
        gates.append(f"test drawdown {m['max_drawdown_pct']:.1f}% > {GATE_MAX_DRAWDOWN_PCT}% limit")
    if m["trades"] < GATE_MIN_TRADES:
        gates.append(f"only {m['trades']} test trades (< {GATE_MIN_TRADES}): too few to judge")
    return {"strategy_id": i, "name": s.name, "symbol": sym, "kind": s.kind, "params": te.params,
            "risk": te.risk, "rationale": s.rationale, "train": tr.metrics(), "test": m,
            "baseline_test": base.metrics(), "gate_failures": gates,
            "test_equity": te.equity, "test_trades": te.trades[-60:]}


def _brief(r: dict) -> dict:
    """Result without the bulky curves, for prompts."""
    return {k: v for k, v in r.items() if k not in ("test_equity", "test_trades")}


# ---------- live paper trading ----------
_live: dict[int, threading.Event] = {}
_live_lock = threading.Lock()


def poll_seconds(source: str) -> float:
    default = "3" if source.startswith("synthetic") else "60"
    return float(os.getenv("LIVE_POLL_SECONDS", default))


def start_live(db: Session, run: TradingRun) -> TradingRun:
    chosen = (run.decision or {}).get("chosen")
    if not chosen:
        raise ValueError("the desk did not pick a strategy (it stayed in cash); nothing to trade live")
    if run.live_state is None:
        sym = chosen["symbol"]
        src = run.data_sources.get(sym, "synthetic")
        if src.startswith("synthetic"):
            bars = data.synthetic_bars(sym, 2)
        else:
            bars, src = data.get_bars(sym, 2)
        acct = PaperAccount.new(sym, chosen["kind"], chosen["params"], RiskRules(**chosen["risk"]),
                                run.starting_cash)
        keep = strategies.lookback_needed(acct.kind, acct.params) + 2
        acct.hist = [b.to_dict() for b in bars[-keep:]]
        acct.last_ts, acct.last_close = bars[-1].ts, bars[-1].close
        acct.session = bars[-1].session
        run.live_state = {"account": acct.state(), "source": src, "started_at": int(time.time())}
        log(db, run.goal_id, "ceo", "live_started",
            f"Live paper trading started: {chosen['name']} on {sym} with ${run.starting_cash:g} virtual")
    run.live, run.live_error = True, None
    db.commit()
    _spawn(run.id)
    return run


def stop_live(db: Session, run: TradingRun) -> TradingRun:
    run.live = False
    db.commit()
    with _live_lock:
        ev = _live.pop(run.id, None)
    if ev:
        ev.set()
    log(db, run.goal_id, "human", "live_stopped", "Live paper trading stopped")
    db.commit()
    return run


def resume_live_runs() -> None:
    """On server start, continue live paper accounts that were running."""
    with session_scope() as db:
        for run in db.scalars(select(TradingRun).where(TradingRun.live.is_(True))):
            _spawn(run.id)


def _spawn(run_id: int) -> None:
    with _live_lock:
        if run_id in _live:
            return
        stop = _live[run_id] = threading.Event()
    threading.Thread(target=_live_loop, args=(run_id, stop), name=f"live-{run_id}", daemon=True).start()


def live_tick(run_id: int) -> int:
    """Pull new bars and feed them to the paper account. Returns the number of bars processed."""
    with session_scope() as db:
        run = db.get(TradingRun, run_id)
        if run is None or not run.live or not run.live_state:
            return -1
        st = dict(run.live_state)
        acct = PaperAccount.from_state(st["account"])
        last = data.Bar(**acct.hist[-1]) if acct.hist else None
        try:
            bars = data.latest_bars(acct.symbol, st["source"], acct.last_ts, last)
            run.live_error = None
        except Exception as e:  # network hiccup: keep the account, try again next poll
            run.live_error = f"{type(e).__name__}: {e}"
            return 0
        for b in bars:
            for t in acct.on_bar(b):
                pnl = f" P&L ${t['pnl']:+.2f}" if "pnl" in t else ""
                log(db, run.goal_id, "engineer", f"paper_{t['side']}",
                    f"Paper {t['side']} {t['qty']:.6f} {acct.symbol} @ {t['price']:.4f} ({t['why']}){pnl}",
                    trade=t)
        st["account"] = acct.state()
        run.live_state = st
        return len(bars)


def _live_loop(run_id: int, stop: threading.Event) -> None:
    try:
        while not stop.is_set():
            if live_tick(run_id) < 0:
                break
            with session_scope() as db:
                run = db.get(TradingRun, run_id)
                src = (run.live_state or {}).get("source", "synthetic") if run else "synthetic"
            stop.wait(poll_seconds(src))
    except Exception:
        logger.exception("live paper loop %s crashed", run_id)
    finally:
        with _live_lock:
            if _live.get(run_id) is stop:
                _live.pop(run_id, None)


def run_out(run: TradingRun, full: bool = True) -> dict:
    live = None
    if run.live_state:
        acct = PaperAccount.from_state(run.live_state["account"])
        live = {"running": run.live, "source": run.live_state.get("source"), "metrics": acct.metrics(),
                "symbol": acct.symbol, "error": run.live_error}
        if full:
            live |= {"equity": acct.equity[-400:], "trades": acct.trades[-60:]}
    out = {"id": run.id, "goal_id": run.goal_id, "status": run.status, "starting_cash": run.starting_cash,
           "symbols": run.symbols, "days": run.days, "mandate": run.mandate,
           "data_sources": run.data_sources, "periods": run.periods, "decision": run.decision,
           "error": run.error, "live": live, "created_at": run.created_at}
    if full:
        out |= {"market": run.market, "rounds": run.rounds}
    elif run.decision:
        out["decision"] = {k: v for k, v in run.decision.items() if k != "chosen"} | {
            "chosen": _brief(run.decision["chosen"]) if run.decision.get("chosen") else None}
    return out
