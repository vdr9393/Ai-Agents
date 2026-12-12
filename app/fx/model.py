"""USD/INR forecaster: features, a ridge-regression model, walk-forward backtest, paper trading.

Everything is computed only from rates up to and including the day the forecast is made, and the
backtest retrains on an expanding window so it never sees the future.

The bar to clear is the naive forecast "the rate on the next fixing equals today's rate". Exchange rates
are close to a random walk, so that baseline is very hard to beat; the backtest reports the result
honestly whichever way it goes.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field

import numpy as np

from app.fx.data import Rate

FEATURES = ["ret_1d", "ret_2d", "ret_3d", "ret_5d", "ret_10d", "ret_20d", "vol_20d", "gap_ma20", "gap_ma60"]
WARMUP = 60  # days of history a feature row needs
NO_CALL_BPS = 1.0  # forecasts smaller than this are "no call" (and no paper trade)


def features(prices: np.ndarray) -> np.ndarray:
    """Row t uses prices[0..t] only. Rows before WARMUP are NaN."""
    lp = np.log(prices)
    n = len(lp)
    X = np.full((n, len(FEATURES)), np.nan)
    r1 = np.diff(lp, prepend=np.nan)
    for t in range(WARMUP, n):
        X[t] = [lp[t] - lp[t - 1], lp[t] - lp[t - 2], lp[t] - lp[t - 3], lp[t] - lp[t - 5],
                lp[t] - lp[t - 10], lp[t] - lp[t - 20], np.std(r1[t - 19:t + 1]),
                lp[t] - np.log(prices[t - 19:t + 1].mean()), lp[t] - np.log(prices[t - 59:t + 1].mean())]
    return X


def targets(prices: np.ndarray, horizon: int) -> np.ndarray:
    """y[t] = log(price[t+h] / price[t]); NaN where the future isn't known yet."""
    lp = np.log(prices)
    y = np.full(len(lp), np.nan)
    y[:-horizon] = lp[horizon:] - lp[:-horizon]
    return y


@dataclass
class Ridge:
    alpha: float = 10.0
    mu: np.ndarray | None = None
    sd: np.ndarray | None = None
    w: np.ndarray | None = None
    b: float = 0.0

    def fit(self, X: np.ndarray, y: np.ndarray) -> Ridge:
        self.mu, self.sd = X.mean(0), X.std(0) + 1e-12
        Z = (X - self.mu) / self.sd
        self.b = float(y.mean())
        self.w = np.linalg.solve(Z.T @ Z + self.alpha * np.eye(Z.shape[1]), Z.T @ (y - self.b))
        return self

    def predict(self, X: np.ndarray) -> np.ndarray:
        return ((X - self.mu) / self.sd) @ self.w + self.b


# ---------- paper trading ----------
@dataclass
class PaperRules:
    starting_usd: float = 1000.0  # virtual money
    threshold_bps: float = 1.0  # trade only when the forecast move is at least this big
    cost_bps: float = 3.0  # spread + slippage charged every time the position changes (per unit turned over)
    allow_short_usd: bool = True  # "short USD" = hold rupees, betting the rupee strengthens


def paper_trade(pred: np.ndarray, actual: np.ndarray, rules: PaperRules) -> dict:
    """One decision per forecast step: long USD (+1), long INR (-1) or flat (0).

    P&L = position x actual log move, minus costs on turnover. Interest-rate carry (rupee deposits pay
    more than dollar deposits) is ignored, which flatters long-USD positions.
    """
    pos_prev, eq, peak, maxdd = 0, rules.starting_usd, rules.starting_usd, 0.0
    equity, wins, trades, steps_in, gross = [], 0, 0, 0, 0.0
    for p, a in zip(pred, actual):
        pos = 0
        if abs(p) * 1e4 >= rules.threshold_bps:
            pos = 1 if p > 0 else (-1 if rules.allow_short_usd else 0)
        cost = abs(pos - pos_prev) * rules.cost_bps / 1e4
        trades += pos != pos_prev
        ret = pos * a - cost
        gross += pos * a
        if pos:
            steps_in += 1
            wins += pos * a > 0
        eq *= math.exp(ret)
        peak = max(peak, eq)
        maxdd = max(maxdd, 1 - eq / peak)
        equity.append(eq)
        pos_prev = pos
    return {"final_usd": round(eq, 2), "return_pct": round((eq / rules.starting_usd - 1) * 100, 2),
            "return_before_costs_pct": round((math.exp(gross) - 1) * 100, 2),
            "max_drawdown_pct": round(maxdd * 100, 2), "position_changes": int(trades),
            "days_in_market": steps_in, "win_rate_pct": round(100 * wins / steps_in, 1) if steps_in else None,
            "equity": [round(e, 2) for e in equity]}


# ---------- stats ----------
def _norm_sf(z: float) -> float:
    return 0.5 * math.erfc(z / math.sqrt(2))


def hit_rate(pred: np.ndarray, actual: np.ndarray) -> dict:
    m = (actual != 0) & (pred != 0)
    n = int(m.sum())
    hits = int((np.sign(pred[m]) == np.sign(actual[m])).sum())
    rate = hits / n if n else float("nan")
    z = (hits - n / 2) / math.sqrt(n / 4) if n else 0.0
    return {"hit_rate_pct": round(100 * rate, 2), "days": n,
            "p_value_vs_coin_flip": round(_norm_sf(z), 4)}  # one-sided: better than 50%?


def diebold_mariano(e_model: np.ndarray, e_base: np.ndarray, horizon: int) -> float:
    """One-sided p-value that the model's squared error is lower than the baseline's (HAC, lag h-1)."""
    d = e_base ** 2 - e_model ** 2
    n = len(d)
    dc = d - d.mean()
    var = (dc @ dc) / n
    for k in range(1, horizon):
        var += 2 * (1 - k / horizon) * (dc[k:] @ dc[:-k]) / n
    if var <= 0:
        return float("nan")
    return round(_norm_sf(d.mean() / math.sqrt(var / n)), 4)


# ---------- backtest ----------
@dataclass
class BacktestConfig:
    horizon: int = 1  # trading days ahead: 1 = next day, 5 = next week
    test_days: int = 1250  # ~5 years of business days out of sample
    min_train_days: int = 750
    retrain_every: int = 21  # roughly monthly
    alpha: float = 10.0
    paper: PaperRules = field(default_factory=PaperRules)


def _fit_until(X, y, i0, horizon, min_train, alpha) -> Ridge | None:
    # A training row t is usable at forecast time i0 only if its target day t+h <= i0.
    rows = np.arange(WARMUP, max(WARMUP, i0 - horizon + 1))
    rows = rows[~np.isnan(y[rows])]
    if len(rows) < min_train:
        return None
    return Ridge(alpha).fit(X[rows], y[rows])


def backtest(rates: list[Rate], cfg: BacktestConfig | None = None) -> dict:
    cfg = cfg or BacktestConfig()
    h = cfg.horizon
    prices = np.array([r.inr_per_usd for r in rates])
    days = [r.day for r in rates]
    X, y = features(prices), targets(prices, h)
    last = len(prices) - h - 1  # last day whose outcome is known
    first = max(WARMUP + cfg.min_train_days + h, last - cfg.test_days + 1)
    if first > last:
        raise ValueError(f"not enough history: {len(prices)} days")
    test = np.arange(first, last + 1)
    pred = np.empty(len(test))
    drift = np.empty(len(test))
    model = None
    for j, i in enumerate(test):
        if model is None or j % cfg.retrain_every == 0:
            model = _fit_until(X, y, i, h, cfg.min_train_days, cfg.alpha)
            known = y[WARMUP:max(WARMUP, i - h + 1)]
            mean_move = float(np.nanmean(known))
        pred[j] = model.predict(X[i:i + 1])[0]
        drift[j] = mean_move
    actual = y[test]
    naive = np.zeros_like(actual)

    def price_errors(p):
        e = prices[test] * (np.exp(p) - np.exp(actual))  # in rupees
        return {"mae_inr": round(float(np.abs(e).mean()), 4), "rmse_inr": round(float(np.sqrt((e ** 2).mean())), 4)}

    models = {"naive (tomorrow = today)": naive, "drift (average past move)": drift, "ridge model": pred}
    errs = {k: price_errors(v) for k, v in models.items()}
    base_rmse = errs["naive (tomorrow = today)"]["rmse_inr"]
    for k in errs:
        errs[k]["rmse_vs_naive_pct"] = round(100 * (errs[k]["rmse_inr"] / base_rmse - 1), 2)

    # Paper trading steps are non-overlapping when the horizon is longer than a day.
    step = np.arange(0, len(test), h)
    paper = {
        "ridge model": paper_trade(pred[step], actual[step], cfg.paper),
        "always long USD (buy and hold)": paper_trade(np.ones(len(step)), actual[step],
                                                      PaperRules(**{**asdict(cfg.paper), "threshold_bps": 0})),
        "momentum (repeat last move)": paper_trade(X[test, {1: 0, 2: 1, 3: 2, 5: 3}.get(h, 0)][step],
                                                   actual[step], cfg.paper),
    }
    model_hit = hit_rate(pred[step], actual[step])  # non-overlapping, so the p-value is fair
    up_share = float((actual[step] > 0).sum() / max(1, (actual[step] != 0).sum()))
    dm = diebold_mariano(pred - actual, naive - actual, h)
    rmse_gain = -errs["ridge model"]["rmse_vs_naive_pct"]
    beats = rmse_gain > 0 and dm < 0.05
    verdict = (
        f"Over {len(test)} out-of-sample days the model's price error was {abs(rmse_gain):.2f}% "
        f"{'lower' if rmse_gain > 0 else 'higher'} than the naive 'tomorrow = today' forecast "
        f"(p = {dm} that it's genuinely better). "
        f"It called the direction right {model_hit['hit_rate_pct']}% of the time, against "
        f"{100 * max(up_share, 1 - up_share):.1f}% for simply always guessing the more common direction. "
        + ("That is a small, statistically supported edge." if beats else
           "That is not a real edge: treat its calls as no better than the naive forecast.")
    )
    return {
        "horizon_days": h, "data_from": str(days[0]), "data_to": str(days[-1]),
        "test_from": str(days[test[0]]), "test_to": str(days[test[-1] + h]), "test_days": int(len(test)),
        "price_error": errs,
        "direction": {"ridge model": model_hit,
                      "always guess 'USD up'": {"hit_rate_pct": round(100 * up_share, 2)},
                      "coin flip": {"hit_rate_pct": 50.0}},
        "diebold_mariano_p": dm, "beats_naive": bool(beats), "verdict": verdict,
        "paper_trading": {k: {kk: vv for kk, vv in v.items() if kk != "equity"} for k, v in paper.items()},
        "paper_rules": asdict(cfg.paper),
        "equity_curves": {"dates": [str(days[test[i] + h]) for i in step],
                          **{k: v["equity"] for k, v in paper.items()}},
    }


def forecast(rates: list[Rate], horizon: int = 1, alpha: float = 10.0, backtest_result: dict | None = None) -> dict:
    """Train on all history and forecast `horizon` fixings after the latest one."""
    prices = np.array([r.inr_per_usd for r in rates])
    X, y = features(prices), targets(prices, horizon)
    rows = np.arange(WARMUP, len(prices) - horizon)
    model = Ridge(alpha).fit(X[rows], y[rows])
    resid = y[rows] - model.predict(X[rows])
    move = float(model.predict(X[-1:])[0])
    last = prices[-1]
    band = 1.96 * float(resid[-500:].std())  # recent volatility sets the range
    out = {
        "as_of": str(rates[-1].day), "horizon_days": horizon, "last_rate": round(float(last), 4),
        "forecast_rate": round(float(last * math.exp(move)), 4),
        "expected_move_bps": round(move * 1e4, 2),
        "call": ("no call (forecast move under 1 bp)" if abs(move) * 1e4 < NO_CALL_BPS else
                 "USD up (rupee weaker)" if move > 0 else "USD down (rupee stronger)"),
        "range_95pct": [round(float(last * math.exp(move - band)), 4), round(float(last * math.exp(move + band)), 4)],
        "naive_forecast_rate": round(float(last), 4),
        "weights": dict(zip(FEATURES, [round(float(w), 6) for w in model.w])),
    }
    if backtest_result:
        out["track_record"] = backtest_result["verdict"]
    return out
