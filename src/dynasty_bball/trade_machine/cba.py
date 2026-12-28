"""2026-27 NBA salary-cap thresholds and (simplified) trade salary matching.

Numbers: NBA.com, "NBA sets salary cap for 2026-27 season at $164.961
million" (2026-06-30) — https://www.nba.com/news/nba-salary-cap-2026-27-season
Deadline: NBA.com key dates / trade tracker — Thursday Feb 11, 2027, 3 p.m. ET.

Simplified matching (what the page enforces, per side of the trade):

* Team at/over the first apron (before or after the trade): incoming
  salary <= 100% of outgoing salary.
* Team over the second apron: additionally may not aggregate — at most
  one outgoing player salary.
* Team under the salary cap after the trade: may absorb salary into room.
* Everyone else: incoming <= 125% of outgoing + $250,000.

The real 2023 CBA uses brackets that are more generous for small outgoing
salaries (200% + $250K up to ~$7.5M, outgoing + ~$7.5M up to ~$29M, then
125% + $250K). Using the flat 125% rule only ever rejects trades that are
actually legal, never accepts illegal ones (for non-apron teams).
"""
from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

SEASON = "2026-27"
SALARY_CAP = 164_961_000
TAX_LINE = 200_428_000
FIRST_APRON = 209_015_000
SECOND_APRON = 221_686_000
MIN_TEAM_SALARY = 148_465_000
MATCH_PCT = 1.25
MATCH_CUSHION = 250_000
TRADE_DEADLINE = datetime(2027, 2, 11, 15, 0, tzinfo=ZoneInfo("America/New_York"))

CITATIONS = {
    "cap": {
        "label": "NBA.com — 2026-27 salary cap $164.961M, tax $200.428M, "
                 "1st apron $209.015M, 2nd apron $221.686M",
        "url": "https://www.nba.com/news/nba-salary-cap-2026-27-season",
    },
    "deadline": {
        "label": "NBA.com — 2026-27 trade deadline Thursday Feb. 11, 2027, 3 p.m. ET",
        "url": "https://www.nba.com/news/2026-27-nba-trade-tracker",
    },
    "deadline_alt": {
        "label": "Hoops Rumors — 2027 NBA trade deadline set for Feb. 11",
        "url": "https://www.hoopsrumors.com/2026/08/2027-nba-trade-deadline-set-for-february-11.html",
    },
}


def apron_tier(payroll: float) -> str:
    """'cap_room' | 'over_cap' | 'tax' | 'apron1' | 'apron2'."""
    if payroll >= SECOND_APRON:
        return "apron2"
    if payroll >= FIRST_APRON:
        return "apron1"
    if payroll >= TAX_LINE:
        return "tax"
    if payroll >= SALARY_CAP:
        return "over_cap"
    return "cap_room"


def max_incoming(outgoing: float, payroll: float) -> float:
    """Largest incoming salary this team may take back for ``outgoing``.

    ``payroll`` is the team's salary BEFORE the trade.
    """
    if outgoing < 0:
        raise ValueError("outgoing salary must be >= 0")
    if payroll >= FIRST_APRON:
        return float(outgoing)
    std = outgoing * MATCH_PCT + MATCH_CUSHION
    # Std rule, but never let the team finish at/over the first apron
    # taking back more than it sent (100% rule kicks in there).
    if payroll - outgoing + std >= FIRST_APRON:
        std = max(float(outgoing), FIRST_APRON - payroll + outgoing - 1)
    # Room team: may absorb up to its cap room on top of outgoing.
    room_limit = SALARY_CAP - payroll + outgoing
    return max(std, room_limit)


def side_ok(outgoing: float, incoming: float, payroll: float, n_outgoing: int = 1) -> tuple[bool, str]:
    """Does one team's side of a trade pass the simplified rule?"""
    if payroll >= SECOND_APRON and n_outgoing > 1:
        return False, "over 2nd apron: cannot aggregate salaries"
    lim = max_incoming(outgoing, payroll)
    if incoming <= lim + 0.5:
        return True, f"takes back ${incoming/1e6:.1f}M ≤ ${lim/1e6:.1f}M allowed"
    return False, f"takes back ${incoming/1e6:.1f}M > ${lim/1e6:.1f}M allowed"


def trade_ok(a_out: float, b_out: float, a_payroll: float, b_payroll: float,
             a_n: int = 1, b_n: int = 1) -> tuple[bool, list[str]]:
    """Both sides: team A sends a_out (and receives b_out), and vice versa."""
    ok_a, why_a = side_ok(a_out, b_out, a_payroll, a_n)
    ok_b, why_b = side_ok(b_out, a_out, b_payroll, b_n)
    return ok_a and ok_b, [why_a, why_b]


def days_to_deadline(today: date | datetime | None = None) -> int:
    if today is None:
        today = datetime.now(ZoneInfo("America/New_York"))
    if isinstance(today, datetime):
        today = today.date()
    return (TRADE_DEADLINE.date() - today).days
