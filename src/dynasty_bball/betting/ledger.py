"""Grading + the one cumulative record (HANDOFF §1 rule 4, §4).

State files (in the betting state dir, see run.py):
  pending.csv  ungraded games: date,away,home,home_line,model_home,ml_side,kind,play
  ledger.csv   graded games from Dec 23, 2026 on (same columns as research ledger)

Grading rules match research/betting/ledger_build.py:
  ATS on every game's model side; push = 0. Units: W +0.909, L -1.
  ML straight-up on the model side; actual price when saved, else estimated
  from the spread (SD 13, ~4.5% vig).
  Play units: 1u = 1, half = 0.5, lean = 0.25, WAIT = not bet.
"""
from __future__ import annotations

import csv
import json
import re
from math import erf, sqrt
from pathlib import Path
from typing import Iterable

PENDING_COLS = ["date", "away", "home", "home_line", "model_home", "ml_side", "kind", "play"]
LEDGER_COLS = PENDING_COLS + [
    "away_pts", "home_pts", "edge", "bucket", "side", "side_line", "ats", "su", "ml", "ml_u",
    "stake", "play_u",
]
BUCKETS = ["0-1", "1-2", "2-3", "3-4", "4+"]
Phi = lambda x: 0.5 * (1 + erf(x / sqrt(2)))  # noqa: E731


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_csv(path: Path, rows: Iterable[dict], cols: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def bucket(abs_edge: float) -> str:
    for lo, b in zip([1, 2, 3, 4], BUCKETS):
        if abs_edge < lo:
            return b
    return "4+"


def est_ml(side_line: float) -> int:
    p = Phi(-side_line / 13.0)
    p2 = min(0.97, p + 0.0225)
    return round(-100 * p2 / (1 - p2)) if p2 >= 0.5 else round(100 * (1 - p2) / p2)


def stake(play: str) -> float:
    p = (play or "").lower()
    if p.startswith("wait"):
        return 0.0
    if "half" in p:
        return 0.5
    if re.search(r"\b1u\b", p):
        return 1.0
    if p.startswith("lean"):
        return 0.25
    return 0.0


def grade_row(r: dict, away_pts: int, home_pts: int) -> dict:
    line = float(r["home_line"])
    m = float(r["model_home"])
    edge = round(m + line, 1)
    side_home = edge > 0
    mar = home_pts - away_pts
    cov = mar + line
    ats = "P" if cov == 0 else ("W" if (cov > 0) == side_home else "L")
    su = "W" if (mar > 0) == side_home else "L"
    side_line = line if side_home else -line
    try:
        ml = int(float(r.get("ml_side"))) if r.get("ml_side") not in (None, "") else est_ml(side_line)
    except ValueError:
        ml = est_ml(side_line)
    ml_u = -1.0 if su == "L" else (ml / 100 if ml > 0 else 100 / abs(ml))
    st = stake(r.get("play", ""))
    ats_u = 0.909 if ats == "W" else (-1.0 if ats == "L" else 0.0)
    return dict(
        r, away_pts=away_pts, home_pts=home_pts, edge=edge, bucket=bucket(abs(edge)),
        side=r["home"] if side_home else r["away"], side_line=side_line, ats=ats, su=su,
        ml=ml, ml_u=round(ml_u, 3), stake=st, play_u=round(st * ats_u, 3),
    )


def grade(pending: list[dict], finals: dict[tuple[str, str, str], tuple[int, int]]):
    """finals keyed by (date, away, home) -> (away_pts, home_pts).

    Returns (graded_rows, still_pending)."""
    graded, keep = [], []
    for r in pending:
        f = finals.get((r["date"], r["away"], r["home"]))
        if f is None:
            keep.append(r)
        else:
            graded.append(grade_row(r, *f))
    return graded, keep


def record(ledger: list[dict], baseline: dict) -> dict:
    w, l, p = baseline.get("ats_all", [0, 0, 0])
    bk = {b: list(baseline.get("ats_bucket", {}).get(b, [0, 0])) for b in BUCKETS}
    ml = dict(baseline.get("ml", {"w": 0, "l": 0, "units": 0.0}))
    pw, pl, pp = baseline.get("plays", [0, 0, 0])
    lw, ll = baseline.get("leans", [0, 0])
    units = 0.0
    for r in ledger:
        a = r["ats"]
        if a == "W":
            w += 1
            bk[r["bucket"]][0] += 1
        elif a == "L":
            l += 1
            bk[r["bucket"]][1] += 1
        else:
            p += 1
        if r["su"] == "W":
            ml["w"] += 1
        else:
            ml["l"] += 1
        ml["units"] = round(ml["units"] + float(r["ml_u"]), 2)
        st = float(r.get("stake") or 0)
        if st >= 0.5:
            pw += a == "W"
            pl += a == "L"
            pp += a == "P"
        elif st > 0:
            lw += a == "W"
            ll += a == "L"
        units += float(r.get("play_u") or 0)

    def pct(a, b):
        return round(100 * a / (a + b), 1) if (a + b) else None

    under2 = [bk["0-1"][0] + bk["1-2"][0], bk["0-1"][1] + bk["1-2"][1]]
    two_plus = [sum(bk[b][0] for b in BUCKETS[2:]), sum(bk[b][1] for b in BUCKETS[2:])]
    return {
        "baseline_through": baseline.get("through"),
        "graded_since": len(ledger),
        "ats": {"w": w, "l": l, "p": p, "pct": pct(w, l)},
        "buckets": [{"bucket": b, "w": v[0], "l": v[1], "pct": pct(*v)} for b, v in bk.items()]
                   + [{"bucket": "under 2", "w": under2[0], "l": under2[1], "pct": pct(*under2)},
                      {"bucket": "2+", "w": two_plus[0], "l": two_plus[1], "pct": pct(*two_plus)}],
        "ml": ml,
        "plays": {"w": pw, "l": pl, "p": pp, "pct": pct(pw, pl)},
        "leans": {"w": lw, "l": ll, "pct": pct(lw, ll)},
        "units_since_baseline": round(units, 2),
    }


def load_baseline(path: Path = Path("data/betting/record_baseline.json")) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
