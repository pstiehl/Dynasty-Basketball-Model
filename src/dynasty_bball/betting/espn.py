"""ESPN public scoreboard: games, lines (DraftKings), moneylines, records, finals.

No key. ``site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates=YYYYMMDD``.
ESPN's ``odds[0].spread`` is the HOME spread (negative = home favored), the
same convention as slate.py's ``home_line``.
"""
from __future__ import annotations

from datetime import date
from typing import Optional

import httpx

URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard"

# ESPN abbreviation -> the abbreviations used in proxy_ratings.csv / the ledger.
ABBR = {"WSH": "WAS", "NO": "NOP", "NY": "NYK", "GS": "GSW", "SA": "SAS", "UTAH": "UTA"}


def norm(abbr: str) -> str:
    return ABBR.get(abbr, abbr)


def _odds_int(v) -> Optional[int]:
    if v in (None, "", "EVEN", "even"):
        return 100 if v in ("EVEN", "even") else None
    try:
        return int(str(v).replace("+", ""))
    except ValueError:
        return None


def _record(c: dict) -> tuple[int, int]:
    for r in c.get("records") or []:
        if r.get("type") in (None, "total") or r.get("name") == "overall":
            try:
                w, l = r["summary"].split("-")[:2]
                return int(w), int(l)
            except Exception:
                continue
    return 0, 0


def parse(payload: dict) -> list[dict]:
    out = []
    for ev in payload.get("events") or []:
        comp = (ev.get("competitions") or [{}])[0]
        teams = {c.get("homeAway"): c for c in comp.get("competitors") or []}
        if "home" not in teams or "away" not in teams:
            continue
        h, a = teams["home"], teams["away"]
        odds = (comp.get("odds") or [{}])[0] or {}
        ml = odds.get("moneyline") or {}

        def _ml(side):
            s = ml.get(side) or {}
            return _odds_int((s.get("close") or {}).get("odds") or (s.get("open") or {}).get("odds"))

        st = (ev.get("status") or {}).get("type") or {}
        hw, hl = _record(h)
        aw, al = _record(a)
        out.append({
            "id": ev.get("id"),
            "start": ev.get("date"),
            "state": st.get("state"),            # pre | in | post
            "completed": bool(st.get("completed")),
            "home": norm(h["team"]["abbreviation"]),
            "away": norm(a["team"]["abbreviation"]),
            "home_name": h["team"].get("displayName"),
            "away_name": a["team"].get("displayName"),
            "home_w": hw, "home_l": hl, "away_w": aw, "away_l": al,
            "home_pts": int(h["score"]) if st.get("completed") and h.get("score") not in (None, "") else None,
            "away_pts": int(a["score"]) if st.get("completed") and a.get("score") not in (None, "") else None,
            "home_line": odds.get("spread"),
            "total": odds.get("overUnder"),
            "ml_home": _ml("home"),
            "ml_away": _ml("away"),
            "book": (odds.get("provider") or {}).get("name"),
        })
    return out


def scoreboard(day: date, client: Optional[httpx.Client] = None) -> list[dict]:
    c = client or httpx.Client(timeout=30, follow_redirects=True)
    r = c.get(URL, params={"dates": day.strftime("%Y%m%d")})
    r.raise_for_status()
    return parse(r.json())
