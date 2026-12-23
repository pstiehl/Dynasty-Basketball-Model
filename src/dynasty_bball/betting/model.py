"""Phil's NBA spread model — a line-for-line port of ``slate.py``.

The original lives unchanged at ``research/betting/slate_original.py``.
Constants and formulas are identical (see docs/BETTING-HANDOFF.md §2):

    rating(team) = 0.5 * proxy + 0.5 * 0.7 * ((W% * 82 - 41) / 2.7)
    model_home   = rating(home) - rating(away) + HCA
                   - home_inj + away_inj + rest_home
    |model_home| >= 9  ->  shrink 0.45 toward 0
    edge = model_home + home_line   (>0 bet home, <0 bet away)
    win prob = Phi(m / 12.5)

Only the I/O changed: this module works on dicts instead of a CSV so the
daily job can feed it automatically. ``slate_original.py`` still runs on
the ``slates/YYYY-MM-DD.csv`` files the job writes, for cross-checking.
"""
from __future__ import annotations

import csv
from math import erf, sqrt
from pathlib import Path

HCA, B2B, SHRINK, SHRINK_AT, SD = 1.63, 1.6, 0.45, 9.0, 12.5
PROXY_PATH = Path("data/betting/proxy_ratings.csv")


def Phi(x: float) -> float:
    return 0.5 * (1 + erf(x / sqrt(2)))


def load_proxy(path: Path = PROXY_PATH) -> dict[str, float]:
    with open(path, newline="", encoding="utf-8") as f:
        r = csv.reader(f)
        next(r)
        return {row[0]: float(row[1]) for row in r if row and row[0]}


def rating(proxy: dict[str, float], team: str, w: int, l: int) -> float:
    rec = (w / (w + l) * 82 - 41) / 2.7 if (w + l) else 0.0
    return 0.5 * proxy[team] + 0.5 * 0.7 * rec


def play_label(edge: float, side: str, hold: str) -> str:
    if hold:
        return f"WAIT: {side} ({hold})"
    if edge >= 4:
        return f"{side} half"
    if edge >= 2:
        return f"{side} 1u"
    return f"lean {side}"


def fmt_line(x: float) -> str:
    return f"{x:+g}"


def model_home(proxy, g: dict) -> float:
    m = (
        rating(proxy, g["home"], g["home_w"], g["home_l"])
        - rating(proxy, g["away"], g["away_w"], g["away_l"])
        + HCA - g["home_inj"] + g["away_inj"] + g["rest_home"]
    )
    if abs(m) >= SHRINK_AT:
        m -= (1 if m > 0 else -1) * SHRINK
    return m


def project(proxy, g: dict) -> dict:
    """Run one game. ``g`` has the slate.py input columns."""
    m = model_home(proxy, g)
    line = g["home_line"]
    e = m + line
    home_side = e > 0
    side = f"{g['home']} {fmt_line(line)}" if home_side else f"{g['away']} {fmt_line(-line)}"
    p_side = Phi(m / SD) if home_side else 1 - Phi(m / SD)
    total = g.get("total")
    proj = (
        f"{g['away']} {(total - m) / 2:.0f}-{g['home']} {(total + m) / 2:.0f}"
        if total else "—"
    )
    ml = g.get("ml_home") if home_side else g.get("ml_away")
    return {
        "game": f"{g['away']} @ {g['home']}",
        "away": g["away"], "home": g["home"],
        "model_home": round(m, 1),
        "model": f"{g['home'] if m > 0 else g['away']} -{abs(m):.1f}",
        "proj": proj,
        "line": f"{g['home']} {fmt_line(line)}",
        "home_line": line,
        "total": total,
        "edge": round(abs(e), 1),
        "side": g["home"] if home_side else g["away"],
        "side_line": line if home_side else -line,
        "win_prob": round(p_side, 2),
        "play": play_label(abs(e), side, g.get("hold") or ""),
        "ml_side": ml,
    }
