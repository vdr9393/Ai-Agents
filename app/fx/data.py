"""Daily USD/INR rates (rupees per US dollar) from free public sources. No API keys.

Sources, tried in this order when FX_DATA=auto:
  frankfurter  api.frankfurter.app: European Central Bank reference rates (~16:00 CET), updated every
               business day. Freshest, so it is first.
  fred         FRED series DEXINUS: Federal Reserve H.10 noon New York buying rates. Very long history,
               but published weekly, so the newest ~1 week is usually missing.
  github       The same FRED data mirrored by github.com/datasets/exchange-rates (useful where the two
               sites above are blocked).
  synthetic    A made-up random walk, for offline demos and tests only.

Each source fixes the rate at a different time of day, so a backtest and live forecasts always use one
source end to end; they are never spliced together.
"""
from __future__ import annotations

import csv
import io
import math
import os
import random
from dataclasses import dataclass
from datetime import date, timedelta

import httpx

UA = {"User-Agent": "Mozilla/5.0 (fx-forecast-practice)"}
START = date(2000, 1, 1)


@dataclass(frozen=True)
class Rate:
    day: date
    inr_per_usd: float


class DataError(RuntimeError):
    pass


def _clean(rows: list[Rate]) -> list[Rate]:
    seen: dict[date, float] = {}
    for r in rows:
        if r.inr_per_usd > 0 and math.isfinite(r.inr_per_usd):
            seen[r.day] = r.inr_per_usd
    return [Rate(d, seen[d]) for d in sorted(seen)]


def frankfurter(client: httpx.Client, start: date = START) -> list[Rate]:
    out: list[Rate] = []
    cursor = start
    today = date.today()
    while cursor <= today:  # the time-series endpoint is happiest with spans of a few years
        end = min(today, cursor + timedelta(days=365 * 4))
        r = client.get(f"https://api.frankfurter.app/{cursor.isoformat()}..{end.isoformat()}",
                       params={"from": "USD", "to": "INR"}, headers=UA)
        r.raise_for_status()
        for day, v in (r.json().get("rates") or {}).items():
            if "INR" in v:
                out.append(Rate(date.fromisoformat(day), float(v["INR"])))
        cursor = end + timedelta(days=1)
    return _clean(out)


def _fred_csv(text: str) -> list[Rate]:
    out = []
    for row in csv.DictReader(io.StringIO(text)):
        day = row.get("observation_date") or row.get("DATE")
        val = row.get("DEXINUS")
        try:
            out.append(Rate(date.fromisoformat(day), float(val)))
        except (TypeError, ValueError):
            continue  # FRED writes "." or blanks for holidays
    return out


def fred(client: httpx.Client, start: date = START) -> list[Rate]:
    r = client.get("https://fred.stlouisfed.org/graph/fredgraph.csv",
                   params={"id": "DEXINUS", "cosd": start.isoformat()}, headers=UA)
    r.raise_for_status()
    return _clean([x for x in _fred_csv(r.text) if x.day >= start])


def github_mirror(client: httpx.Client, start: date = START) -> list[Rate]:
    r = client.get("https://raw.githubusercontent.com/datasets/exchange-rates/main/data/daily.csv", headers=UA)
    r.raise_for_status()
    out = []
    for row in csv.DictReader(io.StringIO(r.text)):
        if row.get("Country") != "India":
            continue
        try:
            d = date.fromisoformat(row["Date"])
            if d >= start:
                out.append(Rate(d, float(row["Exchange rate"])))
        except (KeyError, ValueError):
            continue
    return _clean(out)


def synthetic(days: int = 3000, end: date | None = None, seed: int = 7) -> list[Rate]:
    """A random walk with a slow upward drift, roughly USD/INR-like. NOT real data."""
    rng = random.Random(seed)
    end = end or date(2026, 12, 11)
    d, price, out = end, 93.0, []
    days_list = []
    while len(days_list) < days:
        if d.weekday() < 5:
            days_list.append(d)
        d -= timedelta(days=1)
    days_list.reverse()
    price = 93.0 * math.exp(-0.00012 * days)
    for d in days_list:
        price *= math.exp(0.00012 + rng.gauss(0, 0.003))
        out.append(Rate(d, round(price, 4)))
    return out


SOURCES = {"frankfurter": frankfurter, "fred": fred, "github": github_mirror}


def mode() -> str:
    return os.getenv("FX_DATA", "auto").lower()


def get_rates(source: str | None = None) -> tuple[list[Rate], str]:
    """Returns (rates oldest first, source name). Raises DataError if nothing usable was found."""
    m = (source or mode()).lower()
    if m == "synthetic":
        return synthetic(), "synthetic"
    names = list(SOURCES) if m == "auto" else [m]
    errors = []
    with httpx.Client(timeout=30, follow_redirects=True) as client:
        for name in names:
            if name not in SOURCES:
                raise DataError(f"unknown FX_DATA source {name!r}; use auto, {', '.join(SOURCES)} or synthetic")
            try:
                rates = SOURCES[name](client)
                if len(rates) < 500:
                    raise DataError(f"only {len(rates)} days")
                return rates, name
            except (httpx.HTTPError, DataError, ValueError, KeyError) as e:
                errors.append(f"{name}: {type(e).__name__} {e}"[:200])
    raise DataError("no USD/INR source reachable: " + " | ".join(errors))
