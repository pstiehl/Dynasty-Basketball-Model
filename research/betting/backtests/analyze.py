import json, os, math
from collections import defaultdict

R = json.load(open(os.path.join(os.environ.get("NBA_HIST", "nba-hist"), "rows.json")))
R = [r for r in R if r["line"] is not None and r["cover"] is not None]
SEASONS = sorted({r["season"] for r in R})


def pval(w, l, p0=0.5):
    n = w + l
    if n == 0:
        return 1.0
    z = (w - n * p0) / math.sqrt(n * p0 * (1 - p0))
    return 0.5 * math.erfc(z / math.sqrt(2))


def ats(sel, fade=False):
    """sel: list of rows (team side we bet). If both sides of a game qualify, drop it."""
    games = defaultdict(list)
    for r in sel:
        games[r["gid"]].append(r)
    w = l = p = 0
    by = defaultdict(lambda: [0, 0])
    for gid, rs in games.items():
        if len(rs) > 1:
            continue
        r = rs[0]
        c = -r["cover"] if fade else r["cover"]
        if c > 0:
            w += 1; by[r["season"]][0] += 1
        elif c < 0:
            l += 1; by[r["season"]][1] += 1
        else:
            p += 1
    return w, l, by


def show(label, sel, fade=False, seasons=False):
    w, l, by = ats(sel, fade)
    n = w + l
    pct = 100 * w / n if n else 0
    units = w * 0.909 - l
    s = f"{label:78s} {w:4d}-{l:<4d} {pct:5.1f}%  n={n:4d}  units {units:+6.1f}  p(>50%)={pval(w, l):.2f}"
    if seasons:
        s += "  | " + "  ".join(f"{k[2:]}:{v[0]}-{v[1]}" for k, v in sorted(by.items()))
    print(s)
    return w, l


def hot(r, N, kind):
    x = r["rec"][str(N)]
    if x["n"] < N:
        return False
    if kind == "covers":
        return x["covers"] >= N - 1 if N <= 5 else x["covers"] >= N - 2
    if kind == "allcover":
        return x["covers"] == N
    if kind == "avgcover":
        return x["avg_cover"] is not None and x["avg_cover"] >= 5
    if kind == "wins":
        return x["wins"] >= N - 1
    if kind == "margin_vs_season":
        return x["avg_margin"] - r["season_avg_margin"] >= 6


def missing(r, N, cap=15, who="key"):
    """A regular out tonight who has ALSO missed every game of the hot window (streak >= N)
    but not so long that the market and ratings have fully adjusted (streak <= cap)."""
    for o in r["out"]:
        if not (N <= o["streak"] <= cap):
            continue
        if who == "key" and (o["top2"] or o["ppg"] >= 15):
            return True
        if who == "any":
            return True
        if who == "top2" and o["top2"]:
            return True
    return False


def n_missing(r, N, cap=15):
    return sum(1 for o in r["out"] if N <= o["streak"] <= cap and (o["top2"] or o["ppg"] >= 15))


print(f"Team-games with a closing line: {len(R)}  seasons {SEASONS}\n")
print("== Baselines")
show("All home teams", [r for r in R if r["home"]], seasons=True)
show("Teams missing a key regular (any streak)", [r for r in R if any(o["top2"] or o["ppg"] >= 15 for o in r["out"])], seasons=True)

print("\n== Hot teams alone (bet ON)")
for N in (3, 4, 5):
    for k in ("covers", "allcover", "avgcover", "wins", "margin_vs_season"):
        show(f"L{N} hot by {k}", [r for r in R if hot(r, N, k)])

print("\n== Missing key regular(s) who sat out the whole recent window (bet ON), no hot filter")
for N in (3, 5):
    for cap in (8, 15, 30):
        show(f"key regular out {N}-{cap} straight games", [r for r in R if missing(r, N, cap)])

print("\n== THE TEST: hot over last N games WITHOUT key regular(s), market still 'needs' them (bet ON)")
for N in (3, 4, 5):
    for k in ("covers", "allcover", "avgcover", "wins", "margin_vs_season"):
        for cap in (8, 15):
            show(f"L{N} hot ({k}), key guy out {N}-{cap} games", [r for r in R if hot(r, N, k) and missing(r, N, cap)])
print()
for N in (3, 5):
    show(f"L{N} covers>=N-1, 2+ key guys out", [r for r in R if hot(r, N, "covers") and n_missing(r, N, 15) >= 2], seasons=True)
    show(f"L{N} covers>=N-1, top-2 scorer out", [r for r in R if hot(r, N, "covers") and missing(r, N, 15, "top2")], seasons=True)

print("\n== Main cells by season")
show("L5 covers>=4, key guy out 5-15", [r for r in R if hot(r, 5, "covers") and missing(r, 5, 15)], seasons=True)
show("L3 covers=3, key guy out 3-15", [r for r in R if hot(r, 3, "allcover") and missing(r, 3, 15)], seasons=True)
show("L5 avg cover>=+5, key guy out 5-15", [r for r in R if hot(r, 5, "avgcover") and missing(r, 5, 15)], seasons=True)

print("\n== Mavs-like spot: hot w/o key guys, tonight on a back-to-back")
for N in (3, 5):
    show(f"L{N} covers>=N-1, key out, team on B2B", [r for r in R if hot(r, N, "covers") and missing(r, N, 15) and r["b2b"]])
    show(f"L{N} covers>=N-1, key out, team on B2B, opp rested", [r for r in R if hot(r, N, "covers") and missing(r, N, 15) and r["b2b"] and not r["opp_b2b"]])
    show(f"L{N} covers>=N-1, key out, rested", [r for r in R if hot(r, N, "covers") and missing(r, N, 15) and not r["b2b"]])

print("\n== Regression check: the game AFTER, fade side")
for N in (3, 5):
    show(f"FADE L{N} covers>=N-1, key guy out", [r for r in R if hot(r, N, "covers") and missing(r, N, 15)], fade=True)
