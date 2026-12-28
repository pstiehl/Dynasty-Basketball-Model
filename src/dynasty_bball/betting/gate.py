"""Decide whether a scheduled workflow run should do anything (stdlib only).

Schedule (Phil, Dec 28):
  * 6 AM CT   grade last night's games                         (cron '0 11 * * *')
  * 9 AM CT   morning slate with the latest injury report       (crons '0 14', '0 15', backups ':37')
  * ~1 hour before the day's FIRST tip: pre-tip slate            (crons '7,37 15-23', '7,37 0-3')

The pre-tip crons fire every 30 minutes; each one checks ESPN's scoreboard for
the first tip of the day and runs only inside the window, once per slate.

Usage in the workflow gate job:
  python -m dynasty_bball.betting.gate   ->  prints run=..., mode=..., kind=...
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

CT = ZoneInfo("America/Chicago")
ET = ZoneInfo("America/New_York")
PRETIP_CRONS = ("7,37 15-23 * * *", "7,37 0-3 * * *")
# Minutes before the first tip in which the pre-tip run fires. Cron slots are
# 30 minutes apart, so at least one lands inside; GitHub delays only push it
# closer to the tip, never past it (the lower bound).
WINDOW = (15, 80)
SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates={}"
LATEST = "https://raw.githubusercontent.com/pstiehl/Dynasty-Basketball-Model/betting-data/latest.json"


def first_tip(events: list[dict]) -> datetime | None:
    tips = []
    for e in events:
        try:
            tips.append(datetime.fromisoformat(e["date"].replace("Z", "+00:00")))
        except (KeyError, ValueError):
            continue
    return min(tips) if tips else None


def decide(event: str, schedule: str, now_utc: datetime,
           tip_utc: datetime | None = None, slate_date: str = "",
           last_run: dict | None = None) -> tuple[bool, str, str]:
    """Return (run, mode, kind). mode: slate|grade. kind: manual|grade|morning|pretip."""
    sch = (schedule or "").strip()
    if event != "schedule":
        return True, "slate", "manual"
    if sch == "0 11 * * *":
        return True, "grade", "grade"
    if sch in PRETIP_CRONS:
        if tip_utc is None:
            return False, "slate", "pretip"
        mins = (tip_utc - now_utc).total_seconds() / 60
        if not (WINDOW[0] < mins <= WINDOW[1]):
            return False, "slate", "pretip"
        lr = last_run or {}
        if lr.get("run_kind") == "pretip" and lr.get("date") == slate_date:
            return False, "slate", "pretip"   # already did it for this slate
        return True, "slate", "pretip"
    # morning slots (and their backups): keep only the one that is 9 AM in Chicago
    try:
        m, h = sch.split()[:2]
        t = now_utc.replace(hour=int(h), minute=int(m))
        ok = t.astimezone(CT).hour == 9
    except ValueError:
        ok = False
    return ok, "slate", "morning"


def _get(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": "Dynasty-Basketball-Model (github.com/pstiehl)"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def main() -> None:
    event, sch = os.environ.get("EVENT", ""), os.environ.get("SCHEDULE", "")
    now = datetime.now(timezone.utc)
    tip = slate = None
    last = None
    if event == "schedule" and sch.strip() in PRETIP_CRONS:
        # the slate day is the ET calendar day; after midnight UTC it is still "tonight"
        day = now.astimezone(ET).date()
        slate = day.isoformat()
        try:
            tip = first_tip(_get(SCOREBOARD.format(day.strftime("%Y%m%d"))).get("events", []))
        except Exception as e:  # no scoreboard -> no pre-tip run
            print(f"scoreboard failed: {e}", file=sys.stderr)
        try:
            last = _get(LATEST)
        except Exception:
            last = None
    run, mode, kind = decide(event, sch, now, tip, slate or "", last)
    print(f"run={'true' if run else 'false'}")
    print(f"mode={mode}")
    print(f"kind={kind}")
    if tip:
        print(f"first tip {tip.astimezone(CT):%I:%M %p CT}, now {now.astimezone(CT):%I:%M %p CT}", file=sys.stderr)


if __name__ == "__main__":
    main()
