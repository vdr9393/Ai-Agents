"""Market data: free public price bars for stocks/ETFs (Yahoo chart API) and crypto (Coinbase),
plus a deterministic synthetic market for offline runs and tests.

MARKET_DATA=live       real bars only (errors if a source is unreachable)
MARKET_DATA=synthetic  generated bars only (offline demo, tests)
MARKET_DATA=auto       real bars, falling back to synthetic per symbol (the run records which)

Everything here is read-only price data. There is no brokerage connection anywhere in this code.
"""
from __future__ import annotations

import hashlib
import math
import os
import random
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import httpx

BAR_SECONDS = 300  # 5-minute bars
NY = ZoneInfo("America/New_York")
UA = {"User-Agent": "Mozilla/5.0 (paper-trading-simulator)"}


@dataclass
class Bar:
    ts: int  # bar open time, unix seconds
    open: float
    high: float
    low: float
    close: float
    volume: float
    session: str  # trading day this bar belongs to (YYYY-MM-DD): NY date for stocks, UTC for crypto

    def to_dict(self) -> dict:
        return asdict(self)


class DataError(RuntimeError):
    pass


def is_crypto(symbol: str) -> bool:
    return symbol.upper().endswith(("-USD", "-USDT", "-USDC"))


def _session(ts: int, crypto: bool) -> str:
    tz = timezone.utc if crypto else NY
    return datetime.fromtimestamp(ts, tz).strftime("%Y-%m-%d")


# ---------- live sources ----------
def yahoo_bars(symbol: str, days: int, client: httpx.Client) -> list[Bar]:
    """Regular-hours 5-minute bars. Yahoo serves 5m history for up to 60 days, delayed a few minutes."""
    r = client.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}",
                   params={"interval": "5m", "range": f"{min(days, 59)}d"}, headers=UA)
    r.raise_for_status()
    res = (r.json().get("chart") or {}).get("result")
    if not res:
        raise DataError(f"Yahoo returned no data for {symbol}")
    res = res[0]
    q = res["indicators"]["quote"][0]
    bars = []
    for i, ts in enumerate(res.get("timestamp") or []):
        o, h, lo, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        if None in (o, h, lo, c):
            continue
        bars.append(Bar(ts, o, h, lo, c, q["volume"][i] or 0, _session(ts, False)))
    return bars


def coinbase_bars(symbol: str, days: int, client: httpx.Client) -> list[Bar]:
    """5-minute candles from Coinbase Exchange (public, no key). 300 candles per request."""
    end = int(time.time()) // BAR_SECONDS * BAR_SECONDS
    start = end - days * 86400
    out: dict[int, Bar] = {}
    cursor = start
    while cursor < end:
        chunk_end = min(end, cursor + 300 * BAR_SECONDS)
        r = client.get(f"https://api.exchange.coinbase.com/products/{symbol.upper()}/candles",
                       params={"granularity": BAR_SECONDS,
                               "start": datetime.fromtimestamp(cursor, timezone.utc).isoformat(),
                               "end": datetime.fromtimestamp(chunk_end, timezone.utc).isoformat()},
                       headers=UA)
        r.raise_for_status()
        for ts, lo, h, o, c, v in r.json():  # [time, low, high, open, close, volume]
            out[int(ts)] = Bar(int(ts), o, h, lo, c, v, _session(int(ts), True))
        cursor = chunk_end
    return [out[k] for k in sorted(out)]


# ---------- synthetic market ----------
def _seed(*parts: object) -> int:
    return int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:12], 16)


def _session_starts(symbol: str, days: int, end_ts: int) -> list[tuple[int, int]]:
    """(first bar ts, bar count) for each of the last `days` trading sessions."""
    crypto = is_crypto(symbol)
    out = []
    day = datetime.fromtimestamp(end_ts, NY if not crypto else timezone.utc).date()
    while len(out) < days:
        if crypto:
            start = int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp())
            out.append((start, 288))
        elif day.weekday() < 5:
            start = int(datetime(day.year, day.month, day.day, 9, 30, tzinfo=NY).timestamp())
            out.append((start, 78))  # 9:30-16:00
        day = day.fromordinal(day.toordinal() - 1)
    return list(reversed(out))


def synthetic_bars(symbol: str, days: int, end_ts: int | None = None) -> list[Bar]:
    """A made-up but plausible market: random walk with alternating trending and choppy regimes.

    Deterministic for a given symbol and end day, so runs and tests are repeatable. It is NOT
    real data and says nothing about how real markets will behave.
    """
    crypto = is_crypto(symbol)
    end_ts = end_ts or int(time.time())
    rng = random.Random(_seed(symbol, datetime.fromtimestamp(end_ts, timezone.utc).date()))
    price = {"BTC-USD": 60000.0, "ETH-USD": 3000.0}.get(symbol.upper(), 20 + rng.random() * 480)
    vol = (0.0022 if crypto else 0.0011) * (0.7 + rng.random() * 0.6)  # per-bar volatility
    bars: list[Bar] = []
    drift, regime_left, revert = 0.0, 0, False
    anchor = price
    for start, n in _session_starts(symbol, days, end_ts):
        if not crypto:  # overnight gap
            price *= math.exp(rng.gauss(0, vol * 4))
        for k in range(n):
            if regime_left <= 0:
                regime_left = rng.randint(30, 200)
                revert = rng.random() < 0.45
                drift = 0.0 if revert else rng.choice([-1, 1]) * vol * rng.uniform(0.05, 0.25)
                anchor = price
            regime_left -= 1
            pull = -0.04 * math.log(price / anchor) if revert else 0.0
            ret = drift + pull + rng.gauss(0, vol)
            o = price
            c = price * math.exp(ret)
            wick = abs(rng.gauss(0, vol * 0.6))
            h, lo = max(o, c) * (1 + wick), min(o, c) * (1 - abs(rng.gauss(0, vol * 0.6)))
            ts = start + k * BAR_SECONDS
            if ts + BAR_SECONDS > end_ts:  # no bars from the future
                break
            bars.append(Bar(ts, round(o, 6), round(h, 6), round(lo, 6), round(c, 6),
                            round(rng.uniform(1e3, 1e5), 2), _session(ts, crypto)))
            price = c
    return bars


def synthetic_next(symbol: str, last: Bar) -> Bar:
    """One more synthetic bar after `last` (live paper trading in offline mode)."""
    crypto = is_crypto(symbol)
    rng = random.Random(_seed(symbol, last.ts))
    vol = 0.0022 if crypto else 0.0011
    ts = last.ts + BAR_SECONDS
    o = last.close
    c = o * math.exp(rng.gauss(0, vol))
    h, lo = max(o, c) * (1 + abs(rng.gauss(0, vol * 0.6))), min(o, c) * (1 - abs(rng.gauss(0, vol * 0.6)))
    return Bar(ts, o, h, lo, c, rng.uniform(1e3, 1e5), _session(ts, crypto))


# ---------- entry point ----------
def mode() -> str:
    return os.getenv("MARKET_DATA", "auto").lower()


def get_bars(symbol: str, days: int) -> tuple[list[Bar], str]:
    """Returns (bars, source). source is 'yahoo', 'coinbase' or 'synthetic'."""
    m = mode()
    if m == "synthetic":
        return synthetic_bars(symbol, days), "synthetic"
    try:
        with httpx.Client(timeout=20) as client:
            if is_crypto(symbol):
                bars, src = coinbase_bars(symbol, days, client), "coinbase"
            else:
                bars, src = yahoo_bars(symbol, days, client), "yahoo"
        if len(bars) < 200:
            raise DataError(f"only {len(bars)} bars for {symbol}")
        return bars, src
    except (httpx.HTTPError, DataError, KeyError, ValueError) as e:
        if m == "live":
            raise DataError(f"{symbol}: {e}") from e
        return synthetic_bars(symbol, days), f"synthetic (live data failed: {type(e).__name__})"


def latest_bars(symbol: str, source: str, after_ts: int, last: Bar | None) -> list[Bar]:
    """Completed bars newer than after_ts, for live paper trading."""
    if source.startswith("synthetic"):
        if last is None:
            return []
        # One new bar per poll, so an offline demo visibly ticks forward.
        return [synthetic_next(symbol, last)]
    with httpx.Client(timeout=20) as client:
        bars = coinbase_bars(symbol, 1, client) if is_crypto(symbol) else yahoo_bars(symbol, 1, client)
    now = int(time.time())
    return [b for b in bars if b.ts > after_ts and b.ts + BAR_SECONDS <= now]
