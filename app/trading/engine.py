"""Paper-trading engine: a virtual cash account that trades one symbol bar by bar.

The same `PaperAccount.on_bar` drives backtests (historical bars) and live paper trading
(new bars as they arrive), so what the team tested is exactly what runs live.

Hard risk rules are enforced here, whatever an agent proposes:
- long only, no margin, no leverage, no shorting (you can never lose more than you put in)
- every position has a stop-loss (0.2%-5% below entry)
- position size capped at a % of equity
- daily loss limit: hit it and the account goes flat and stops trading for the rest of the day
- flat at the end of each trading day (it is day trading) unless explicitly turned off
- fees and slippage are charged on every fill
A stop-loss limits a loss, it does not prevent one: price can gap through the stop.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone

from app.trading import strategies
from app.trading.data import BAR_SECONDS, NY, Bar, is_crypto

MIN_ORDER_USD = 1.0
MAX_TRADES_KEPT = 300
MAX_EQUITY_POINTS = 400


@dataclass
class RiskRules:
    stop_loss_pct: float = 1.0
    take_profit_pct: float = 2.0  # 0 = no take-profit
    max_position_pct: float = 100.0
    daily_loss_limit_pct: float = 3.0
    flat_at_day_end: bool = True
    max_trades_per_day: int = 6  # stops over-trading (fees) and revenge re-entries after a stop

    def clamped(self) -> RiskRules:
        return RiskRules(
            stop_loss_pct=min(5.0, max(0.2, self.stop_loss_pct)),
            take_profit_pct=0.0 if self.take_profit_pct <= 0 else min(20.0, max(0.2, self.take_profit_pct)),
            max_position_pct=min(100.0, max(5.0, self.max_position_pct)),
            daily_loss_limit_pct=min(5.0, max(0.5, self.daily_loss_limit_pct)),
            flat_at_day_end=self.flat_at_day_end,
            max_trades_per_day=int(min(20, max(1, self.max_trades_per_day))),
        )


@dataclass
class Costs:
    fee_bps: float
    slippage_bps: float

    @staticmethod
    def for_symbol(symbol: str) -> Costs:
        # Commission-free stock brokers; crypto exchanges charge roughly 0.1-0.6% per side.
        return Costs(fee_bps=25.0, slippage_bps=5.0) if is_crypto(symbol) else Costs(0.0, 3.0)


def last_bar_of_session(bar: Bar, crypto: bool) -> bool:
    end = bar.ts + BAR_SECONDS
    if crypto:
        return end % 86400 == 0
    t = datetime.fromtimestamp(end, NY)
    return (t.hour, t.minute) >= (16, 0)


@dataclass
class PaperAccount:
    symbol: str
    kind: str
    params: dict
    risk: dict
    starting_cash: float
    cash: float = 0.0
    qty: float = 0.0
    entry_price: float = 0.0
    entry_ts: int = 0
    entry_cost: float = 0.0  # cash spent including fees
    stop: float = 0.0
    target: float = 0.0
    session: str = ""
    day_start_equity: float = 0.0
    halted: bool = False
    entries_today: int = 0
    pending: str | None = None  # "buy" | "sell", filled at next bar open
    last_close: float = 0.0
    last_ts: int = 0
    peak: float = 0.0
    max_drawdown_pct: float = 0.0
    fees_paid: float = 0.0
    bars_seen: int = 0
    bars_in_market: int = 0
    hist: list = field(default_factory=list)
    trades: list = field(default_factory=list)
    equity: list = field(default_factory=list)  # [ts, equity]
    closed: dict = field(default_factory=lambda: {"n": 0, "wins": 0, "gross_win": 0.0, "gross_loss": 0.0})

    @classmethod
    def new(cls, symbol: str, kind: str, params: dict, risk: RiskRules, cash: float) -> PaperAccount:
        p = strategies.clamp_params(kind, params)
        return cls(symbol=symbol, kind=kind, params=p, risk=asdict(risk.clamped()), starting_cash=cash,
                   cash=cash, day_start_equity=cash, peak=cash)

    @classmethod
    def from_state(cls, state: dict) -> PaperAccount:
        return cls(**state)

    def state(self) -> dict:
        return asdict(self)

    # ---------- helpers ----------
    @property
    def rules(self) -> RiskRules:
        return RiskRules(**self.risk)

    @property
    def costs(self) -> Costs:
        return Costs.for_symbol(self.symbol)

    def _max_entries(self) -> int:
        return 1 if self.kind == "buy_and_hold" else self.rules.max_trades_per_day

    def equity_at(self, price: float) -> float:
        return self.cash + self.qty * price

    def _buy(self, price: float, ts: int, why: str) -> None:
        c = self.costs
        fill = price * (1 + c.slippage_bps / 1e4)
        budget = self.equity_at(price) * self.rules.max_position_pct / 100
        budget = min(budget, self.cash)
        if budget < MIN_ORDER_USD:
            return
        fee = budget * c.fee_bps / 1e4
        self.qty = (budget - fee) / fill
        self.cash -= budget
        self.fees_paid += fee
        self.entry_price, self.entry_ts, self.entry_cost = fill, ts, budget
        self.entries_today += 1
        self.stop = fill * (1 - self.rules.stop_loss_pct / 100)
        self.target = fill * (1 + self.rules.take_profit_pct / 100) if self.rules.take_profit_pct else 0.0
        self._record({"side": "buy", "ts": ts, "price": round(fill, 6), "qty": round(self.qty, 8),
                      "value": round(budget, 4), "why": why})

    def _sell(self, price: float, ts: int, why: str, slip: bool = True) -> None:
        if self.qty <= 0:
            return
        c = self.costs
        fill = price * (1 - c.slippage_bps / 1e4) if slip else price
        gross = self.qty * fill
        fee = gross * c.fee_bps / 1e4
        proceeds = gross - fee
        pnl = proceeds - self.entry_cost
        self.cash += proceeds
        self.fees_paid += fee
        self.closed["n"] += 1
        if pnl > 0:
            self.closed["wins"] += 1
            self.closed["gross_win"] += pnl
        else:
            self.closed["gross_loss"] += -pnl
        self._record({"side": "sell", "ts": ts, "price": round(fill, 6), "qty": round(self.qty, 8),
                      "value": round(proceeds, 4), "pnl": round(pnl, 4),
                      "pnl_pct": round(pnl / self.entry_cost * 100, 3) if self.entry_cost else 0.0,
                      "held_bars": max(1, (ts - self.entry_ts) // BAR_SECONDS), "why": why})
        self.qty = self.entry_price = self.entry_cost = self.stop = self.target = 0.0
        self.entry_ts = 0

    def _record(self, trade: dict) -> None:
        trade["symbol"] = self.symbol
        self.trades.append(trade)
        if hasattr(self, "_fresh"):
            self._fresh.append(trade)
        if len(self.trades) > MAX_TRADES_KEPT:
            del self.trades[0]

    # ---------- the bar loop ----------
    def on_bar(self, bar: Bar) -> list[dict]:
        """Process one completed bar. Returns the trades it caused."""
        self._fresh: list[dict] = []
        crypto = is_crypto(self.symbol)
        rules = self.rules

        if bar.session != self.session:
            if self.qty > 0 and rules.flat_at_day_end:  # missed the close (e.g. half day): exit at open
                self._sell(bar.open, bar.ts, "new day: close leftover position")
            self.session, self.halted, self.entries_today = bar.session, False, 0
            self.day_start_equity = self.equity_at(bar.open)

        is_last = last_bar_of_session(bar, crypto)

        if self.pending == "buy" and self.qty == 0 and not self.halted:
            self._buy(bar.open, bar.ts, "signal")
        elif self.pending == "sell" and self.qty > 0:
            self._sell(bar.open, bar.ts, "signal")
        self.pending = None

        if self.qty > 0:
            if bar.low <= self.stop:
                self._sell(min(bar.open, self.stop), bar.ts, "stop-loss", slip=False)
            elif self.target and bar.high >= self.target:
                self._sell(max(bar.open, self.target), bar.ts, "take-profit", slip=False)

        eq = self.equity_at(bar.close)
        if not self.halted and eq <= self.day_start_equity * (1 - rules.daily_loss_limit_pct / 100):
            self._sell(bar.close, bar.ts, "daily loss limit hit: done for today")
            self.halted = True

        self.hist.append(bar.to_dict())
        keep = strategies.lookback_needed(self.kind, self.params) + 2
        if len(self.hist) > keep:
            del self.hist[: len(self.hist) - keep]
        hist = [Bar(**b) for b in self.hist]
        want = strategies.signal(self.kind, self.params, hist, self.qty > 0)

        if is_last and rules.flat_at_day_end:
            self._sell(bar.close, bar.ts, "end of day: go flat")
        elif want and self.qty == 0 and not self.halted and self.entries_today < self._max_entries():
            self.pending = "buy"
        elif not want and self.qty > 0:
            self.pending = "sell"

        eq = self.equity_at(bar.close)
        self.peak = max(self.peak, eq)
        if self.peak > 0:
            self.max_drawdown_pct = max(self.max_drawdown_pct, (self.peak - eq) / self.peak * 100)
        self.bars_seen += 1
        self.bars_in_market += 1 if self.qty > 0 else 0
        self.last_close, self.last_ts = bar.close, bar.ts
        self.equity.append([bar.ts, round(eq, 4)])
        if len(self.equity) > MAX_EQUITY_POINTS * 2:
            self.equity = self.equity[::2]
        return self._fresh

    # ---------- reporting ----------
    def metrics(self) -> dict:
        eq = self.equity_at(self.last_close) if self.last_close else self.cash
        c = self.closed
        return {
            "starting_cash": round(self.starting_cash, 2),
            "equity": round(eq, 4),
            "pnl": round(eq - self.starting_cash, 4),
            "return_pct": round((eq / self.starting_cash - 1) * 100, 3),
            "max_drawdown_pct": round(self.max_drawdown_pct, 3),
            "trades": c["n"],
            "win_rate_pct": round(c["wins"] / c["n"] * 100, 1) if c["n"] else 0.0,
            "profit_factor": round(c["gross_win"] / c["gross_loss"], 3) if c["gross_loss"] else (
                None if c["gross_win"] == 0 else 99.0),
            "fees_paid": round(self.fees_paid, 4),
            "exposure_pct": round(self.bars_in_market / self.bars_seen * 100, 1) if self.bars_seen else 0.0,
            "open_position": {"qty": self.qty, "entry": self.entry_price, "stop": self.stop,
                              "target": self.target} if self.qty > 0 else None,
            "bars": self.bars_seen,
        }


def backtest(symbol: str, kind: str, params: dict, risk: RiskRules, bars: list[Bar],
             cash: float, warmup: list[Bar] | None = None) -> PaperAccount:
    """Run a strategy over historical bars. `warmup` bars feed indicators without trading."""
    acct = PaperAccount.new(symbol, kind, params, risk, cash)
    for b in warmup or []:
        acct.hist.append(b.to_dict())
    keep = strategies.lookback_needed(acct.kind, acct.params) + 2
    acct.hist = acct.hist[-keep:]
    for b in bars:
        acct.on_bar(b)
    if acct.qty > 0 and bars:  # end of test: mark out at the last close
        acct._sell(bars[-1].close, bars[-1].ts, "end of test")
    return acct


def split_by_session(bars: list[Bar], test_fraction: float = 0.3) -> tuple[list[Bar], list[Bar]]:
    """Train on the older days, test on the most recent ones the team never looked at."""
    sessions = sorted({b.session for b in bars})
    n_test = max(1, round(len(sessions) * test_fraction))
    cut = set(sessions[-n_test:])
    return [b for b in bars if b.session not in cut], [b for b in bars if b.session in cut]


def describe_market(bars: list[Bar]) -> dict:
    """Plain stats the quant sees for the training period only."""
    if not bars:
        return {}
    closes = [b.close for b in bars]
    rets = [b / a - 1 for a, b in zip(closes, closes[1:])]
    vol = (sum(r * r for r in rets) / max(1, len(rets))) ** 0.5
    by_day: dict[str, list[float]] = {}
    for b in bars:
        by_day.setdefault(b.session, []).append(b.close)
    day_moves = [(v[-1] / v[0] - 1) * 100 for v in by_day.values()]
    return {
        "days": len(by_day), "bars": len(bars), "first": closes[0], "last": closes[-1],
        "change_pct": round((closes[-1] / closes[0] - 1) * 100, 2),
        "bar_volatility_pct": round(vol * 100, 4),
        "avg_abs_daily_move_pct": round(sum(abs(m) for m in day_moves) / len(day_moves), 3),
        "up_days": sum(1 for m in day_moves if m > 0), "down_days": sum(1 for m in day_moves if m <= 0),
        "from": datetime.fromtimestamp(bars[0].ts, timezone.utc).isoformat(),
        "to": (datetime.fromtimestamp(bars[-1].ts, timezone.utc) + timedelta(minutes=5)).isoformat(),
    }
