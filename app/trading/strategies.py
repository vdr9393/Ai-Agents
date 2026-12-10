"""Long-only intraday strategies. Each one looks only at bars up to and including the current
one and answers: should we be holding this symbol after this bar closes?

Orders from a signal fill at the NEXT bar's open (no look-ahead).
"""
from __future__ import annotations

from collections.abc import Callable, Sequence

from app.trading.data import Bar

# kind -> (description, {param: (default, min, max)})
CATALOG: dict[str, tuple[str, dict[str, tuple[float, float, float]]]] = {
    "sma_cross": ("Hold while the fast moving average is above the slow one (trend following).",
                  {"fast": (10, 2, 50), "slow": (30, 5, 200)}),
    "rsi_reversion": ("Buy when RSI drops below `lower` (oversold), sell when it rises above `upper`.",
                      {"period": (14, 2, 50), "lower": (30, 5, 45), "upper": (55, 50, 95)}),
    "breakout": ("Buy when price closes above the highest high of the last `lookback` bars; "
                 "sell when it closes below the lowest low of the last `lookback/2` bars.",
                 {"lookback": (20, 5, 150)}),
    "momentum": ("Hold while the % change over the last `lookback` bars is above `threshold_pct`.",
                 {"lookback": (12, 2, 100), "threshold_pct": (0.3, 0.0, 5.0)}),
    "buy_and_hold": ("Baseline: buy at the open of each day and hold (flat at day end if required).", {}),
}


def clamp_params(kind: str, params: dict[str, float]) -> dict[str, float]:
    if kind not in CATALOG:
        raise ValueError(f"unknown strategy kind {kind!r}")
    out = {}
    for name, (default, lo, hi) in CATALOG[kind][1].items():
        v = float(params.get(name, default))
        out[name] = min(hi, max(lo, v))
    if kind == "sma_cross" and out["fast"] >= out["slow"]:
        out["slow"] = min(200, out["fast"] * 2)
    return out


def lookback_needed(kind: str, p: dict[str, float]) -> int:
    return int(max([p.get("slow", 0), p.get("period", 0) + 1, p.get("lookback", 0) + 1, 2]))


def _sma(xs: Sequence[float], n: int) -> float:
    return sum(xs[-n:]) / n


def _rsi(closes: Sequence[float], n: int) -> float:
    gains = losses = 0.0
    for a, b in zip(closes[-n - 1:-1], closes[-n:]):
        d = b - a
        gains += max(d, 0)
        losses += max(-d, 0)
    if losses == 0:
        return 100.0
    rs = gains / losses
    return 100 - 100 / (1 + rs)


def signal(kind: str, p: dict[str, float], hist: Sequence[Bar], holding: bool) -> bool:
    """True = want to be long after this bar."""
    if kind == "buy_and_hold":
        return True
    if len(hist) < lookback_needed(kind, p):
        return holding
    closes = [b.close for b in hist]
    if kind == "sma_cross":
        return _sma(closes, int(p["fast"])) > _sma(closes, int(p["slow"]))
    if kind == "rsi_reversion":
        r = _rsi(closes, int(p["period"]))
        if not holding:
            return r < p["lower"]
        return r < p["upper"]
    if kind == "breakout":
        n = int(p["lookback"])
        prior = hist[-n - 1:-1]
        if not holding:
            return hist[-1].close > max(b.high for b in prior)
        exit_n = max(2, n // 2)
        return hist[-1].close >= min(b.low for b in hist[-exit_n - 1:-1])
    if kind == "momentum":
        n = int(p["lookback"])
        change = (closes[-1] / closes[-n - 1] - 1) * 100
        return change > p["threshold_pct"]
    raise ValueError(kind)


SignalFn = Callable[[Sequence[Bar], bool], bool]
