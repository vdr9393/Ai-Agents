"""Recent rupee/dollar news from the GDELT 2.0 DOC API (free, no key).

GDELT only serves about the last three months, so news can't be backtested over years the way prices
can. For now headlines and average news tone are shown next to each forecast and saved in the paper
log; once a few months of logged tone exist, it can be tested as a model feature honestly.
"""
from __future__ import annotations

import httpx

QUERY = '(rupee OR "Reserve Bank of India" OR "USD/INR" OR "dollar rupee") sourcelang:english'
API = "https://api.gdeltproject.org/api/v2/doc/doc"


def recent_news(max_items: int = 8, client: httpx.Client | None = None) -> dict:
    """{'headlines': [...], 'avg_tone': float|None, 'error': str|None}. Never raises."""
    own = client is None
    client = client or httpx.Client(timeout=20)
    out: dict = {"source": "GDELT", "headlines": [], "avg_tone": None, "error": None}
    try:
        r = client.get(API, params={"query": QUERY, "mode": "artlist", "format": "json",
                                    "maxrecords": max_items, "timespan": "2d", "sort": "datedesc"})
        r.raise_for_status()
        out["headlines"] = [{"title": a.get("title"), "url": a.get("url"), "domain": a.get("domain"),
                             "seen": a.get("seendate")} for a in (r.json().get("articles") or [])]
        r = client.get(API, params={"query": QUERY, "mode": "timelinetone", "format": "json", "timespan": "2d"})
        r.raise_for_status()
        pts = [p["value"] for s in (r.json().get("timeline") or []) for p in s.get("data", [])]
        out["avg_tone"] = round(sum(pts) / len(pts), 3) if pts else None
    except (httpx.HTTPError, ValueError, KeyError) as e:
        out["error"] = f"{type(e).__name__}: {e}"[:200]
    finally:
        if own:
            client.close()
    return out
