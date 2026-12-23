"""Automatic per-team injury cost, following docs/BETTING-HANDOFF.md §2.

Sources, in order of trust:
  1. Official NBA injury report (latest PDF) — if the team has filed.
  2. Sleeper injury status — used when the official report doesn't list the
     player or the team hasn't filed yet. "Never treat couldn't-find-it as
     playing": if Sleeper says Out/IR and the official report is silent, the
     player is charged as out.

Player value comes from this season's Sleeper stats (ppg, mpg, DHK FP/G):

  * Star = the team's top scorer (ppg) among players with >= 5 games.
      cost = 2.0 + 0.1 * (ppg - 20), clamped to 2.0..3.0
      MVP-level (top-5 in the league in DHK FP/G) = 4.0
  * Everyone else = the larger of a minutes value and a scoring value:
      minutes: starters (>= 26 mpg) 0.5 .. 1.2 (26 -> 36 mpg),
               bench (15-26 mpg) 0.2 .. 0.5, < 15 mpg 0
      scoring: 0.085 * ppg (a 20-ppg second star ~1.7), rotation players only
  * Multi-starter penalty: +1.2 when the star is out together with another
    starter, or when two players worth >= 1.5 are out
  Calibrated on the handoff's hand-set examples (PHI without LeBron + Embiid
  = 4.5; TOR without Barnes, Leonard, TJD = 4.6).
  * Long-term absence (no games in the last 14 days): charge 40%, because the
    absence is already partly in the team's record (HANDOFF "don't double count").
  * Play probability: Out 1.0, Doubtful 0.85, Questionable 0.5, GTD/DTD 0.4,
    Probable 0.1, Available 0.

Every number above is a constant here so it can be tuned in one place.
``data/betting/overrides.csv`` (date,team,adj,note) adds a manual adjustment.
"""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Optional

from .injury_report import name_key, report_name_key

OUT_PROB = {
    "Out": 1.0, "IR": 1.0, "Sus": 1.0, "Doubtful": 0.85, "Questionable": 0.5,
    "GTD": 0.4, "DTD": 0.4, "Probable": 0.1, "Available": 0.0,
}
STAR_BASE, STAR_PER_PPG, STAR_MIN, STAR_MAX, MVP_COST, MVP_TOP_N = 2.0, 0.1, 2.0, 3.0, 4.0, 5
STARTER_MPG, BENCH_MPG = 26.0, 15.0
SECOND_STAR_PER_PPG = 0.085
MULTI_STARTER_PENALTY = 1.2
LONG_TERM_SHARE = 0.4
HOLD_MIN_COST = 1.5          # an uncertain player this valuable can decide a play
OVERRIDES = Path("data/betting/overrides.csv")


def _lerp(x, x0, x1, y0, y1):
    t = max(0.0, min(1.0, (x - x0) / (x1 - x0)))
    return y0 + t * (y1 - y0)


def team_players(sleeper_rows: dict, team: str) -> list[dict]:
    return [
        dict(r, sleeper_id=pid) for pid, r in sleeper_rows.items()
        if r.get("team") == team and (r.get("gp") or 0) >= 1
    ]


def player_costs(players: list[dict], mvp_ids: set[str]) -> dict[str, dict]:
    """Full (if definitely out) cost per player on one team."""
    elig = [p for p in players if (p.get("gp") or 0) >= 5]
    star = max(elig, key=lambda p: p.get("ppg") or 0, default=None)
    out = {}
    for p in players:
        mpg = p.get("mpg") or 0
        if star is not None and p["sleeper_id"] == star["sleeper_id"]:
            c = MVP_COST if p["sleeper_id"] in mvp_ids else max(
                STAR_MIN, min(STAR_MAX, STAR_BASE + STAR_PER_PPG * ((p.get("ppg") or 0) - 20)))
            role = "star"
        elif mpg >= STARTER_MPG:
            c, role = _lerp(mpg, STARTER_MPG, 36, 0.5, 1.2), "starter"
        elif mpg >= BENCH_MPG:
            c, role = _lerp(mpg, BENCH_MPG, STARTER_MPG, 0.2, 0.5), "bench"
        else:
            c, role = 0.0, "deep"
        if role in ("starter", "bench"):
            c = max(c, SECOND_STAR_PER_PPG * (p.get("ppg") or 0))
        long_term = (p.get("gp") or 0) > 0 and (p.get("recent_gp") or 0) == 0
        if long_term:
            c *= LONG_TERM_SHARE
        out[p["sleeper_id"]] = {"cost": round(c, 2), "role": role, "long_term": long_term}
    return out


def mvp_ids(sleeper_rows: dict, n: int = MVP_TOP_N) -> set[str]:
    ranked = sorted(
        ((r.get("points_dhk") or {}).get("season_fpg") or 0, pid)
        for pid, r in sleeper_rows.items() if (r.get("gp") or 0) >= 10
    )
    return {pid for _, pid in ranked[-n:]}


def statuses(team: str, players: list[dict], report: dict) -> dict[str, tuple[str, str, str]]:
    """sleeper_id -> (status, source, detail) for anyone not fully available."""
    filed = team not in (report.get("not_submitted") or []) and bool(report.get("rows"))
    by_key = {report_name_key(r["player"]): r for r in report.get("rows") or [] if r["team"] == team}
    out = {}
    for p in players:
        k = name_key(p.get("first") or "", p.get("last") or "")
        off = by_key.get(k)
        slp = (p.get("injury") or {})
        s_status = slp.get("status")
        if off and off["status"] != "Available":
            out[p["sleeper_id"]] = (off["status"], "NBA", off.get("reason") or "")
        elif off and off["status"] == "Available":
            continue
        elif s_status and (not filed or OUT_PROB.get(s_status, 0) >= 1.0):
            detail = " · ".join(x for x in (slp.get("body_part"), slp.get("notes")) if x)
            out[p["sleeper_id"]] = (s_status, "Sleeper", detail)
    return out


def team_cost(team: str, sleeper_rows: dict, report: dict, mvps: set[str],
              force: Optional[dict[str, float]] = None) -> dict:
    """Expected injury cost for a team. ``force`` pins out-probabilities by sleeper_id."""
    players = team_players(sleeper_rows, team)
    costs = player_costs(players, mvps)
    st = statuses(team, players, report)
    names = {p["sleeper_id"]: p.get("name") for p in players}
    total, lines, uncertain = 0.0, [], []
    star_out = starters_out = 0.0
    big_out: list[float] = []
    for pid, (status, src, detail) in st.items():
        prob = OUT_PROB.get(status, 0.5)
        if force and pid in force:
            prob = force[pid]
        info = costs.get(pid, {"cost": 0.0, "role": "deep", "long_term": False})
        c = info["cost"] * prob
        total += c
        if info["role"] == "star":
            star_out = max(star_out, prob)
        elif info["role"] == "starter" and not info["long_term"]:
            starters_out = max(starters_out, prob)
        if info["cost"] >= HOLD_MIN_COST and not info["long_term"]:
            big_out.append(prob)
        if info["cost"] > 0:
            lines.append({
                "player": names.get(pid), "status": status, "source": src, "detail": detail,
                "role": info["role"], "long_term": info["long_term"],
                "full_cost": info["cost"], "cost": round(c, 2),
            })
        if 0 < OUT_PROB.get(status, 0.5) < 1 and status != "Probable" and info["cost"] >= HOLD_MIN_COST:
            uncertain.append({"sleeper_id": pid, "player": names.get(pid), "status": status})
    big_out.sort(reverse=True)
    pen_prob = 0.0
    if star_out >= 0.5 and starters_out >= 0.5:
        pen_prob = min(star_out, starters_out)
    if len(big_out) >= 2 and big_out[1] >= 0.5:
        pen_prob = max(pen_prob, big_out[1])
    if pen_prob:
        pen = round(MULTI_STARTER_PENALTY * pen_prob, 2)
        total += pen
        lines.append({"player": "Multi-starter penalty", "status": "", "source": "rule",
                      "detail": "", "role": "", "long_term": False,
                      "full_cost": MULTI_STARTER_PENALTY, "cost": pen})
    lines.sort(key=lambda x: -x["cost"])
    return {
        "team": team, "cost": round(total, 2), "players": lines, "uncertain": uncertain,
        "official_filed": team not in (report.get("not_submitted") or []) and bool(report.get("rows")),
    }


def load_overrides(day: str, path: Path = OVERRIDES) -> dict[str, tuple[float, str]]:
    if not path.exists():
        return {}
    out = {}
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r.get("date") == day and r.get("team"):
                out[r["team"]] = (float(r.get("adj") or 0), r.get("note") or "")
    return out
