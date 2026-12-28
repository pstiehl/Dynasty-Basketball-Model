"""Daily betting run.  ``python -m dynasty_bball.betting.run [--grade-only] [--date YYYY-MM-DD]``

1. Grade every pending game that has gone final (ESPN scoreboard), append to
   ledger.csv, keep the rest pending.
2. (unless --grade-only) Build today's slate automatically:
     lines / total / moneylines / records  <- ESPN scoreboard (DraftKings)
     back-to-backs                         <- yesterday's scoreboard
     injury cost per team                  <- official NBA report + Sleeper
   run Phil's model, write pending.csv, slates/<date>.csv (slate.py format),
   latest.json (what the Betting tab shows) and runs/<date>_<HHMM>.json.
   Games that have already tipped keep the pick from the earlier run.

State lives in $BETTING_STATE_DIR (default data/betting/state). In CI it is
a checkout of the ``betting-data`` branch so history survives between runs.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from . import angles, espn, injury_report, injuries, ledger, model, war

ET = ZoneInfo("America/New_York")
CT = ZoneInfo("America/Chicago")
SEED_PENDING = Path("data/betting/pending.csv")
SLATE_COLS = ["away", "home", "home_line", "total", "away_w", "away_l", "home_w", "home_l",
              "away_inj", "home_inj", "rest_home", "ml_home", "ml_away", "hold", "note"]


def state_dir() -> Path:
    d = Path(os.environ.get("BETTING_STATE_DIR", "data/betting/state"))
    d.mkdir(parents=True, exist_ok=True)
    if not (d / "pending.csv").exists() and not (d / "ledger.csv").exists() and SEED_PENDING.exists():
        shutil.copy(SEED_PENDING, d / "pending.csv")
    return d


def should_slate(schedule: str, now_utc: datetime | None = None) -> bool:
    """For a cron like '0 23 * * *', is that UTC hour 9am or 5pm Central today?"""
    if not schedule.strip():
        return True
    try:
        minute, hour = schedule.split()[:2]
        now_utc = now_utc or datetime.now(ZoneInfo("UTC"))
        t = now_utc.replace(hour=int(hour), minute=int(minute), second=0, microsecond=0)
        return t.astimezone(CT).hour in (9, 17)
    except Exception:
        return True


# ---------------------------------------------------------------------------

def grade_pending(sd: Path, today: date, client) -> list[dict]:
    pending = ledger.read_csv(sd / "pending.csv")
    dates = sorted({r["date"] for r in pending if r["date"] <= today.isoformat()})
    finals = {}
    for d in dates:
        for g in espn.scoreboard(date.fromisoformat(d), client):
            if g["completed"] and g["home_pts"] is not None:
                finals[(d, g["away"], g["home"])] = (g["away_pts"], g["home_pts"])
    graded, keep = ledger.grade(pending, finals)
    if graded:
        rows = ledger.read_csv(sd / "ledger.csv") + graded
        ledger.write_csv(sd / "ledger.csv", rows, ledger.LEDGER_COLS)
    ledger.write_csv(sd / "pending.csv", keep, ledger.PENDING_COLS)
    return graded


def _sleeper_rows(today: date) -> dict:
    from ..sources.sleeper_stats import SleeperStats, load_sidecar
    sc = load_sidecar()
    rows = sc.get("players") or {}
    # Reuse today's sidecar only if it has the fields the injury rules need.
    if sc.get("as_of") == today.isoformat() and rows and all("ppg" in r for r in list(rows.values())[:20]):
        return rows
    with SleeperStats() as s:
        return s.fetch_current(today)


def _stake_tier(play: str) -> str:
    st = ledger.stake(play)
    return {1.0: "1u", 0.5: "half", 0.25: "lean"}.get(st, "none")


def build_slate(today: date, client, now: datetime) -> dict:
    games = espn.scoreboard(today, client)
    played_yday = set()
    for g in espn.scoreboard(today - timedelta(days=1), client):
        played_yday |= {g["home"], g["away"]}
    report = injury_report.fetch(now, client)
    srows = _sleeper_rows(today)
    mvps = injuries.mvp_ids(srows)
    proxy = model.load_proxy()
    overrides = injuries.load_overrides(today.isoformat())
    try:   # WAR leap players (flag only). Never break the slate.
        leaps = war.current_leaps(client, today)
    except Exception as e:  # noqa: BLE001
        print(f"war leaps skipped: {e}")
        leaps = {}

    out = []
    for g in games:
        base = {
            "away": g["away"], "home": g["home"], "start": g["start"], "state": g["state"],
            "book": g["book"],
        }
        if g["home_line"] is None or g["home"] not in proxy or g["away"] not in proxy:
            out.append(dict(base, status="no line yet"))
            continue
        hc = injuries.team_cost(g["home"], srows, report, mvps)
        ac = injuries.team_cost(g["away"], srows, report, mvps)
        h_adj, h_note = overrides.get(g["home"], (0.0, ""))
        a_adj, a_note = overrides.get(g["away"], (0.0, ""))
        rest = (model.B2B if g["away"] in played_yday else 0.0) - (model.B2B if g["home"] in played_yday else 0.0)
        inp = {
            "away": g["away"], "home": g["home"], "home_line": float(g["home_line"]),
            "total": float(g["total"]) if g["total"] is not None else None,
            "away_w": g["away_w"], "away_l": g["away_l"], "home_w": g["home_w"], "home_l": g["home_l"],
            "away_inj": round(ac["cost"] + a_adj, 2), "home_inj": round(hc["cost"] + h_adj, 2),
            "rest_home": rest, "ml_home": g["ml_home"], "ml_away": g["ml_away"], "hold": "",
            "note": "; ".join(x for x in (a_note, h_note) if x),
        }
        # Backtested situational angles (see angles.py). Never break the slate.
        notes, flags = [], []
        try:
            fav_home = inp["home_line"] < 0
            for team, is_home in ((g["home"], True), (g["away"], False)):
                pl = injuries.team_players(srows, team)
                st = injuries.statuses(team, pl, report)
                w, l = (g["home_w"], g["home_l"]) if is_home else (g["away_w"], g["away_l"])
                d = angles.depleted(team, pl, st, (w or 0) + (l or 0))
                if d:
                    flags.append(d)
                lp = angles.war_leap(team, leaps)
                if lp:
                    flags.append(lp)
                hot = angles.hot_without_key(team, fav_home == is_home and inp["home_line"] != 0,
                                             pl, st, client, today)
                if hot:
                    inp["adj_home"] = round(inp.get("adj_home", 0.0) + (hot["adj"] if is_home else -hot["adj"]), 2)
                    notes.append(hot)
        except Exception as e:  # noqa: BLE001
            print(f"angles skipped for {g['away']}@{g['home']}: {e}")
        res = model.project(proxy, inp)
        # WAIT: does a questionable star decide the play?
        holds = []
        for side_key, tc, team in (("home_inj", hc, g["home"]), ("away_inj", ac, g["away"])):
            for u in tc["uncertain"]:
                plays = []
                for prob in (0.0, 1.0):
                    t2 = injuries.team_cost(team, srows, report, mvps, force={u["sleeper_id"]: prob})
                    adj = h_adj if side_key == "home_inj" else a_adj
                    alt = model.project(proxy, dict(inp, **{side_key: t2["cost"] + adj}))
                    plays.append((alt["side"], _stake_tier(alt["play"])))
                if plays[0] != plays[1]:
                    holds.append(f"{u['player']} {u['status'].lower()}")
        if holds:
            inp["hold"] = ", ".join(holds)
            res = model.project(proxy, inp)
        out.append(dict(base, **res, inputs=inp, injuries={"home": hc, "away": ac},
                        rest_home=rest, b2b=[t for t in (g["away"], g["home"]) if t in played_yday],
                        angles=notes, flags=flags))
    return {"games": out, "injury_report": {k: report.get(k) for k in ("url", "as_of", "not_submitted")}}


def pick_slate_day(today: date, games_on, lookahead: int = 4) -> date:
    """Slate date for an automatic run. On a day with no NBA games at all (Christmas Eve,
    All-Star break) publish the next day that has games, so the page is never empty.
    ``games_on(day)`` returns that day's scoreboard list."""
    if games_on(today):
        return today
    for i in range(1, lookahead + 1):
        d = today + timedelta(days=i)
        if games_on(d):
            return d
    return today


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--grade-only", action="store_true")
    ap.add_argument("--schedule", default="", help="github.event.schedule (cron) for slot gating")
    ap.add_argument("--date", help="slate date (ET), default today")
    a = ap.parse_args(argv)

    now = datetime.now(ET)
    today = date.fromisoformat(a.date) if a.date else now.date()
    sd = state_dir()
    client = httpx.Client(timeout=30, follow_redirects=True,
                          headers={"User-Agent": "Dynasty-Basketball-Model (github.com/pstiehl)"})
    graded = grade_pending(sd, today, client)
    print(f"graded {len(graded)} games")

    latest_path = sd / "latest.json"
    latest = json.loads(latest_path.read_text()) if latest_path.exists() else {}
    if not a.grade_only and should_slate(a.schedule):
        if not a.date:
            day = pick_slate_day(today, lambda d: espn.scoreboard(d, client))
            if day != today:
                print(f"no games on {today}; slating next game day {day}")
                today = day
        slate = build_slate(today, client, now)
        prev = {(g["away"], g["home"]): g for g in latest.get("games", []) if latest.get("date") == today.isoformat()}
        pending = ledger.read_csv(sd / "pending.csv")
        keep = {(r["away"], r["home"]): r for r in pending if r["date"] == today.isoformat()}
        games, slate_rows = [], []
        for g in slate["games"]:
            k = (g["away"], g["home"])
            if g.get("state") != "pre" and k in prev:      # already tipped: freeze earlier pick
                games.append(dict(prev[k], state=g.get("state"), locked=True))
                continue
            games.append(g)
            if g.get("state") != "pre":
                continue   # started/finished and no earlier pick: show it, never bet it after the fact
            if "inputs" in g:
                keep[k] = {
                    "date": today.isoformat(), "away": g["away"], "home": g["home"],
                    "home_line": g["home_line"], "model_home": g["model_home"],
                    "ml_side": g["ml_side"] if g["ml_side"] is not None else "",
                    "kind": "real", "play": g["play"],
                }
                slate_rows.append(g["inputs"])
        other = [r for r in pending if r["date"] != today.isoformat()]
        ledger.write_csv(sd / "pending.csv", other + list(keep.values()), ledger.PENDING_COLS)
        ledger.write_csv(sd / "slates" / f"{today.isoformat()}.csv", slate_rows, SLATE_COLS)
        latest = {
            "date": today.isoformat(), "run_at": now.isoformat(),
            "run_at_ct": now.astimezone(CT).strftime("%b %d, %I:%M %p CT"),
            "run_kind": os.environ.get("RUN_KIND") or "manual",
            "injury_report": slate["injury_report"], "games": games,
        }
        (sd / "runs").mkdir(exist_ok=True)
        (sd / "runs" / f"{today.isoformat()}_{now.strftime('%H%M')}.json").write_text(
            json.dumps(latest, default=str), encoding="utf-8")
        print(f"slate {today}: {sum(1 for g in games if 'play' in g)} games modeled")
    rows = ledger.read_csv(sd / "ledger.csv")
    latest["record"] = ledger.record(rows, ledger.load_baseline())
    latest["recent"] = rows[-40:][::-1]
    latest["pending_count"] = len(ledger.read_csv(sd / "pending.csv"))
    latest_path.write_text(json.dumps(latest, default=str), encoding="utf-8")

    try:
        from ..report import write_betting_page
        out = os.environ.get("DYNASTY_SITE_DIR", "dynasty_site")
        if Path(out).exists():
            write_betting_page(out, latest)
    except Exception as e:  # site build is best-effort here
        print(f"betting page not written: {e}")


if __name__ == "__main__":
    main()
