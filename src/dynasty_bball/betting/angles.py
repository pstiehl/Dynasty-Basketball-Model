"""Backtested situational angles (research: research/betting/backtests/).

HOT WITHOUT A KEY GUY  — scored (+1.2 to the team)
    The team is the FAVORITE tonight, its last 3 or 4 games beat its season
    average margin by 6+ points per game, and a key player (top-2 scorer on
    the team or 15+ ppg, 24+ mpg) is out tonight AND missed each of the
    previous 3-15 team games — i.e. the team has been winning big without him
    and the market still prices him.
    Backtest 2013-14 .. Dec 2026 (ESPN closing lines, 16,128 games):
    291-230, 55.9% ATS (n=521); 2013-22 53.2%, 2022-now 59.7%.
    Average cover margin +1.22 -> HOT_ADJ = 1.2 points. Underdogs in the same
    spot are 50.0% (not used).

DEPLETED (4+ regulars out) — flag only, NOT scored
    Fade teams missing 4+ regulars (handoff definition: 20+ mpg, played half
    the games, appeared in the last 10): 774-698, 52.6% over 13 seasons —
    below the 54% rule. 2020-21 onward 55.6% (n=547), 2013-20 50.8%.
    Shown on the page so it can be tracked; adds 0 points.

WAR LEAP (Phil, Dec 2026) — flag only, NOT scored
    A player's WAR over his last 5 games is 0.5+ above his own baseline
    (season-to-date blended with 10 games of last season; 20+ mpg; played the
    team's last game). WAR = Basketball-Reference's BPM 2.0 -> VORP x 2.7,
    computed per game (betting/war.py). Backtest 2014-15 .. Dec 2026:
    any age 51.0% (n=5,877), age <= 23 50.0% (n=2,656), leap AND won 4+ of
    last 5 49.6% (n=2,873); Dec-Feb no better. Leaps keep only ~18% of the
    jump over the next 5 games; leap teams' margins match their season average.
    Shown so the player names are visible; adds 0 points.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, timedelta
from typing import Optional

from .espn import norm
from .injuries import OUT_PROB

HOT_ADJ = 1.2
HOT_MARGIN = 6.0
KEY_PPG, KEY_MPG = 15.0, 24.0
STREAK_MIN, STREAK_MAX = 3, 15
DEPLETED_N = 4
WAR_LEAP_NOTE = "WAR leap (watch only: 51.0% ATS over 12 seasons, not scored)"
SCHED = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/{t}/schedule"
SUMMARY = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary"
TO_ESPN = {"WAS": "wsh", "NOP": "no", "NYK": "ny", "GSW": "gs", "SAS": "sa", "UTA": "utah"}


def pname(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z ]", "", s)
    return " ".join(w for w in s.split() if w not in ("jr", "sr", "ii", "iii", "iv"))


def team_games(team: str, client, before: date) -> list[dict]:
    """Completed regular-season games before ``before`` (ET), oldest first."""
    r = client.get(SCHED.format(t=TO_ESPN.get(team, team.lower())))
    r.raise_for_status()
    out = []
    for e in r.json().get("events", []):
        c = e["competitions"][0]
        if (e.get("seasonType") or {}).get("type") != 2:
            continue
        st = (c.get("status") or {}).get("type") or {}
        if not st.get("completed"):
            continue
        d = (datetime.fromisoformat(e["date"].replace("Z", "+00:00")) - timedelta(hours=5)).date()
        if d >= before:
            continue
        me = next((x for x in c["competitors"] if norm(x["team"]["abbreviation"]) == team), None)
        op = next((x for x in c["competitors"] if x is not me), None)
        if not me or not op:
            continue
        sc = lambda x: float((x.get("score") or {}).get("value") or 0)  # noqa: E731
        out.append(dict(id=e["id"], date=d, margin=sc(me) - sc(op)))
    return sorted(out, key=lambda g: g["date"])


def played(event_id: str, team: str, client) -> set[str]:
    r = client.get(SUMMARY, params={"event": event_id})
    r.raise_for_status()
    names = set()
    for tb in r.json().get("boxscore", {}).get("players", []):
        if norm(tb["team"]["abbreviation"]) != team:
            continue
        st = tb["statistics"][0]
        labels = st.get("labels", [])
        im = labels.index("MIN") if "MIN" in labels else 0
        for a in st.get("athletes", []):
            x = a.get("stats") or []
            try:
                m = float(x[im]) if x and x[im] not in ("", "--") else 0.0
            except (ValueError, IndexError):
                m = 0.0
            if m > 0 and not a.get("didNotPlay"):
                names.add(pname(a["athlete"]["displayName"]))
    return names


def _out_prob(status: Optional[str]) -> float:
    return OUT_PROB.get(status or "", 0.0)


def hot_without_key(team: str, favorite: bool, players: list[dict], statuses: dict, client,
                    today: date) -> Optional[dict]:
    """players: injuries.team_players rows; statuses: injuries.statuses() for the team."""
    if not favorite:
        return None
    elig = [p for p in players if (p.get("gp") or 0) >= 5]
    top2 = {p["sleeper_id"] for p in sorted(elig, key=lambda p: -(p.get("ppg") or 0))[:2]}
    keys = [p for p in elig if (p.get("mpg") or 0) >= KEY_MPG
            and ((p.get("ppg") or 0) >= KEY_PPG or p["sleeper_id"] in top2)
            and _out_prob((statuses.get(p["sleeper_id"]) or (None,))[0]) >= 0.85]
    if not keys:
        return None
    games = team_games(team, client, today)
    if len(games) < 10:
        return None
    season = sum(g["margin"] for g in games) / len(games)
    l3 = sum(g["margin"] for g in games[-3:]) / 3
    l4 = sum(g["margin"] for g in games[-4:]) / 4
    if not (l3 - season >= HOT_MARGIN or l4 - season >= HOT_MARGIN):
        return None
    want = {pname(p.get("name") or ""): p for p in keys}
    streak = {k: 0 for k in want}
    done: set[str] = set()
    for g in reversed(games[-(STREAK_MAX + 1):]):
        pl = played(g["id"], team, client)
        for k in want:
            if k in done:
                continue
            if k in pl:
                done.add(k)
            else:
                streak[k] += 1
        if len(done) == len(want):
            break
    hits = [k for k in want if STREAK_MIN <= streak[k] <= STREAK_MAX and k in done]
    if not hits:
        return None
    k = max(hits, key=lambda k: want[k].get("ppg") or 0)
    return dict(name="Hot without a key guy", adj=HOT_ADJ, team=team,
                player=want[k].get("name"), streak=streak[k],
                l3=round(l3, 1), l4=round(l4, 1), season=round(season, 1),
                note=(f"{team} +{HOT_ADJ:g}: {want[k].get('name')} out {streak[k]} straight, "
                      f"last 3 {l3:+.1f} / last 4 {l4:+.1f} vs season {season:+.1f}"))


def depleted(team: str, players: list[dict], statuses: dict, team_gp: int) -> Optional[dict]:
    # Sleeper's recent window is ~14 days, so a player out longer drops from
    # it; the season gp >= half the team's games filter already removes the
    # season-long absences the handoff "appeared in the last 10" rule targets.
    regs = [p for p in players if (p.get("mpg") or 0) >= 20 and (p.get("gp") or 0) >= 0.5 * max(team_gp, 1)]
    out = [p for p in regs if _out_prob((statuses.get(p["sleeper_id"]) or (None,))[0]) >= 0.85]
    if len(out) < DEPLETED_N:
        return None
    return dict(name="Depleted", team=team, n=len(out), players=[p.get("name") for p in out],
                note=f"{team} missing {len(out)} regulars (watch list: fade is 52.6% over 13 seasons, not scored)")


def war_leap(team: str, leaps: dict) -> Optional[dict]:
    """leaps: war.current_leaps() output. Flag only (0 points)."""
    rows = (leaps or {}).get(team) or []
    if not rows:
        return None
    players = []
    for r in rows[:3]:
        age = " (%.0f)" % r["age"] if r.get("age") else ""
        players.append("%s%s %+.2f WAR last 5" % (r["name"], age, r["jump"]))
    return dict(name="WAR leap", team=team, n=len(rows), players=players,
                note=f"{team} {WAR_LEAP_NOTE}")
