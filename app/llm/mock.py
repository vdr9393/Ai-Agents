"""Offline stand-in for Claude (LLM_PROVIDER=mock). Deterministic, used for tests and demos.

It plays the office job: PM spec, CTO architecture, 3 tasks. QA fails the very first review
and the CTO requests changes on the first review of task 2, so both reject paths run.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from app.agents.schemas import (Architecture, CEODecision, CodeReview, CriterionCheck,
                                EngineerOutput, FilePlan, FileWrite, Plan, PlannedTask, QAReport,
                                Spec)
from app.config import RoleConfig
from app.trading.schemas import (DeskDecision, Param, Risk, RiskReview, StrategyProposal,
                                 StrategyProposals, StrategyVerdict)
from app.llm.base import LLMResult, T

ASSETS = Path(__file__).parent / "mock_assets"
TASK_FILES = {1: ["index.html", "style.css"], 2: ["office.js"], 3: ["events.json"]}


class MockLLM:
    def __init__(self) -> None:
        self.qa_calls = 0
        self.cto_reviews: dict[int, int] = {}

    def structured(self, *, role: str, cfg: RoleConfig, system: str, prompt: str,
                   schema: type[T], max_tokens: int) -> LLMResult[T]:
        time.sleep(float(os.getenv("MOCK_STEP_DELAY", "0")))  # slow it down to watch the office
        out = getattr(self, f"_{schema.__name__}")(prompt)
        return LLMResult(out, input_tokens=len(system + prompt) // 4,
                         output_tokens=len(out.model_dump_json()) // 4, model=f"mock:{cfg.model}")

    def _Plan(self, prompt: str) -> Plan:
        return Plan(summary="Static animated office: layout, animated agents, event-driven sim.", tasks=[
            PlannedTask(title="Office floor plan and page shell",
                        description="index.html + style.css with canvas, feed panel, responsive layout.",
                        acceptance_criteria=["index.html loads style.css and office.js", "No external CDNs"]),
            PlannedTask(title="Animated agents and rendering",
                        description="office.js draws desks for CEO, CTO, PM, Engineer, QA, meeting room, deploy door, animated characters.",
                        acceptance_criteria=["Idle animations: typing, bobbing, blinking", "Deploy door opens only on deploy_approved"]),
            PlannedTask(title="Event-driven simulation with sample events",
                        description="events.json in task-board event shape drives hand-off walks and speech bubbles.",
                        acceptance_criteria=["events.json entries have actor, kind, message"]),
        ])

    def _EngineerOutput(self, prompt: str) -> EngineerOutput:
        n = int(re.search(r"Task #(\d+)", prompt).group(1))
        files = [FileWrite(path=f, content=(ASSETS / f).read_text()) for f in TASK_FILES.get(n, [])]
        return EngineerOutput(notes=f"Wrote {', '.join(f.path for f in files)}", files=files)

    def _QAReport(self, prompt: str) -> QAReport:
        self.qa_calls += 1
        fail = self.qa_calls == 1
        return QAReport(
            verdict="fail" if fail else "pass",
            checks=[CriterionCheck(criterion="acceptance criteria", passed=not fail,
                                   comment="Meeting room label missing" if fail else "OK")],
            bugs=["Meeting room has no visible label"] if fail else [],
            test_plan=["Open index.html at 1280x720", "Watch a full event cycle"],
            summary="Found 1 bug" if fail else "All criteria pass",
        )

    def _CEODecision(self, prompt: str) -> CEODecision:
        ok = '"verdict": "pass"' in prompt
        return CEODecision(decision="approve" if ok else "reject",
                           feedback="Meets the criteria." if ok else "Fix the QA findings, then resubmit.")

    def _Spec(self, prompt: str) -> Spec:
        return Spec(
            summary="A self-contained animated office that visualises our agents at work.",
            user_stories=["As a founder I can watch agents hand off work in a live office view"],
            requirements=["Desks for CEO, CTO, PM, Engineer, QA", "Event-driven hand-off animations",
                          "Deploy door opens only after human approval"],
            out_of_scope=["Live backend connection (later, via /goals/{id}/events)"],
            acceptance_criteria=["Opens from index.html with no build step", "No external CDNs"],
        )

    def _Architecture(self, prompt: str) -> Architecture:
        return Architecture(
            overview="Static page: canvas renderer plus a separate simulation fed by events.json.",
            files=[FilePlan(path="index.html", purpose="page shell"), FilePlan(path="style.css", purpose="layout"),
                   FilePlan(path="office.js", purpose="rendering + simulation"),
                   FilePlan(path="events.json", purpose="sample task-board events")],
            conventions=["No dependencies", "Simulation only consumes {actor, kind, message}"],
            risks=["Canvas roundRect needs a modern browser"],
        )

    def _CodeReview(self, prompt: str) -> CodeReview:
        n = int(re.search(r"Task #(\d+)", prompt).group(1))
        self.cto_reviews[n] = self.cto_reviews.get(n, 0) + 1
        changes = n == 2 and self.cto_reviews[n] == 1
        return CodeReview(
            verdict="request_changes" if changes else "approve",
            blocking_issues=["Simulation is tangled with rendering; keep event handling separate"] if changes else [],
            suggestions=[], summary="Needs a cleaner sim/render split" if changes else "Looks good",
        )

    # ---------- paper-trading desk ----------
    def _StrategyProposals(self, prompt: str) -> StrategyProposals:
        syms = re.search(r"Watchlist: (.+)", prompt).group(1).split(", ")
        stocks = [x for x in syms if not x.endswith("-USD")] or syms
        crypto = [x for x in syms if x.endswith("-USD")] or syms
        pick = lambda xs, i: xs[i % len(xs)]  # noqa: E731
        revising = "Risk officer feedback" in prompt

        def strat(name, sym, kind, params, sl=1.0, tp=2.0, n=6, why=""):
            return StrategyProposal(name=name, symbol=sym, kind=kind,
                                    params=[Param(name=k, value=v) for k, v in params.items()],
                                    risk=Risk(stop_loss_pct=sl, take_profit_pct=tp, max_position_pct=100,
                                              daily_loss_limit_pct=3, flat_at_day_end=True, max_trades_per_day=n),
                                    rationale=why)
        if revising:
            return StrategyProposals(market_view="Revised: fewer trades, wider stops, stocks only (crypto fees hurt).", strategies=[
                strat("Slow trend", pick(stocks, 0), "sma_cross", {"fast": 20, "slow": 60}, 1.5, 3, 2, "Fewer, longer trades"),
                strat("Patient dip buy", pick(stocks, 1), "rsi_reversion", {"period": 14, "lower": 25, "upper": 60}, 2, 3, 3, "Only deep dips"),
                strat("Strong momentum", pick(stocks, 2), "momentum", {"lookback": 24, "threshold_pct": 0.6}, 1.5, 3, 2, "Only strong moves"),
            ])
        return StrategyProposals(market_view="Mixed tape: some trend days, some chop. Test a spread of styles.", strategies=[
            strat("Trend rider", pick(stocks, 0), "sma_cross", {"fast": 10, "slow": 30}, 1, 2, 4, "Ride intraday trends"),
            strat("Dip buyer", pick(stocks, 1), "rsi_reversion", {"period": 14, "lower": 30, "upper": 55}, 1.5, 2, 4, "Buy oversold dips"),
            strat("Range breakout", pick(stocks, 2), "breakout", {"lookback": 24}, 1, 2.5, 3, "Trade breakouts of the morning range"),
            strat("Crypto daily hold", pick(crypto, 0), "buy_and_hold", {}, 3, 0, 1, "Baseline: hold crypto each day"),
        ])

    @staticmethod
    def _results(prompt: str) -> list[dict]:
        body = prompt.split("RESULTS_JSON:\n", 1)[1]
        return json.JSONDecoder().raw_decode(body)[0]

    def _RiskReview(self, prompt: str) -> RiskReview:
        verdicts = []
        for r in self._results(prompt):
            t, tr = r["test"], r["train"]
            concerns = list(r["gate_failures"])
            if t["pnl"] <= 0:
                concerns.append(f"lost ${-t['pnl']:.2f} on the test days")
            if tr["return_pct"] - t["return_pct"] > 8:
                concerns.append("much better in training than in test: likely curve-fitted")
            verdicts.append(StrategyVerdict(strategy_id=r["strategy_id"], approved=not concerns, concerns=concerns))
        ok = sum(v.approved for v in verdicts)
        return RiskReview(verdicts=verdicts, summary=f"{ok} of {len(verdicts)} strategies made money on unseen days within risk limits.",
                          warnings_for_owner=["These are backtests on recent data; future results will differ.",
                                              "Fees matter a lot on a $20 account, especially for crypto."])

    def _DeskDecision(self, prompt: str) -> DeskDecision:
        approved = set(json.loads(re.search(r"Approved strategy ids: (\[.*?\])", prompt).group(1)))
        cash = float(re.search(r"Starting cash: \$(\d+(?:\.\d+)?)", prompt).group(1))
        best = max((r for r in self._results(prompt) if r["strategy_id"] in approved),
                   key=lambda r: r["test"]["pnl"], default=None)
        if best is None:
            return DeskDecision(action="stay_in_cash", strategy_id=0, rationale="Nothing approved.",
                                message_to_owner="Staying in cash.")
        t = best["test"]
        return DeskDecision(
            action="paper_trade", strategy_id=best["strategy_id"],
            rationale=f"Best risk-approved test result; drawdown {t['max_drawdown_pct']:.1f}%.",
            message_to_owner=(f"We'll paper trade '{best['name']}' on {best['symbol']}. On the test days it turned "
                              f"${cash:g} into ${t['equity']:.2f} ({t['pnl']:+.2f}) over {t['trades']} trades, "
                              f"win rate {t['win_rate_pct']:.0f}%. That is a backtest, not a promise: it can lose."))
