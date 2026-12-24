"""ESPN box-score proxies for Phil's style theory, 2013-14 .. now (covers this season too).
  transition  = fast-break points per game
  structure   = assists / FG made (ball movement, plays run)
  activity    = steals + blocks + opponent turnovers per game (defensive engagement)
Pre-game season-to-date and last-10, ranked within league by date."""
import json, os, glob, math
from collections import defaultdict
from datetime import date, timedelta

D = os.environ.get("NBA_HIST", "nba-hist")
R = json.load(open(f"{D}/rows.json"))
rows_by = {(r["gid"], r["team"]): r for r in R}


def stat(t, name):
    for s in t["statistics"]:
        if s.get("name") == name:
            v = s.get("displayValue", "0")
            try:
                return float(v.split("-")[0]) if "-" in v else float(v)
            except ValueError:
                return 0.0
    return 0.0


cache = f"{D}/espn_box.json"
if os.path.exists(cache):
    box = json.load(open(cache))
else:
    box = {}
    for p in glob.glob(f"{D}/cache/sum/*.json"):
        gid = os.path.basename(p)[:-5]
        try:
            js = json.load(open(p))
            ts = js["boxscore"]["teams"]
        except Exception:
            continue
        if len(ts) != 2:
            continue
        b = {}
        for t in ts:
            ab = t["team"]["abbreviation"]
            b[ab] = dict(fb=stat(t, "fastBreakPoints"), ast=stat(t, "assists"),
                         fgm=stat(t, "fieldGoalsMade-fieldGoalsAttempted"), stl=stat(t, "steals"),
                         blk=stat(t, "blocks"), to=stat(t, "totalTurnovers") or stat(t, "turnovers"),
                         pip=stat(t, "pointsInPaint"))
        box[gid] = b
    json.dump(box, open(cache, "w"))

tg = defaultdict(list)
for r in R:
    b = box.get(r["gid"], {})
    me, op = b.get(r["team"]), b.get(r["opp"])
    if not me or not op:
        continue
    tg[(r["season"], r["team"])].append(dict(r=r, fb=me["fb"], ast=me["ast"], fgm=me["fgm"],
                                             act=me["stl"] + me["blk"] + op["to"], dfb=op["fb"]))
FE = {
    "transition": lambda g: sum(x["fb"] for x in g) / len(g),
    "structure": lambda g: sum(x["ast"] for x in g) / max(1, sum(x["fgm"] for x in g)),
    "activity": lambda g: sum(x["act"] for x in g) / len(g),
}
feat = {}
for (s, t), gl in tg.items():
    gl.sort(key=lambda x: x["r"]["date"])
    for i in range(10, len(gl)):
        v = {}
        for k, f in FE.items():
            v[k] = f(gl[:i]); v[k + "_l10"] = f(gl[i - 10:i])
        v["activity_trend"] = v["activity_l10"] - v["activity"]
        feat[(gl[i]["r"]["gid"], t)] = (gl[i]["r"], v)

# rank vs each team's latest value that season
latest = defaultdict(dict)
pct = {}
for gid_t, (r, v) in sorted(feat.items(), key=lambda kv: kv[1][0]["date"]):
    latest[r["season"]][r["team"]] = v
    pool = latest[r["season"]]
    if len(pool) < 20:
        continue
    pct[gid_t] = {k: sum(o[k] < v[k] for o in pool.values()) / (len(pool) - 1) for k in v}


def pval(w, l):
    n = w + l
    return 0.5 * math.erfc(((w - n / 2) / math.sqrt(n / 4)) / math.sqrt(2)) if n else 1


def show(label, sel, seasons=False):
    w = l = 0; seen = set(); by = defaultdict(lambda: [0, 0])
    for r in sel:
        if r["gid"] in seen or r["cover"] is None:
            continue
        seen.add(r["gid"])
        if r["cover"] > 0: w += 1; by[r["season"]][0] += 1
        elif r["cover"] < 0: l += 1; by[r["season"]][1] += 1
    n = w + l
    s = f"{label:60s} {w:5d}-{l:<5d} {100 * w / n if n else 0:5.1f}%  n={n:5d}  p={pval(w, l):.3f}"
    if seasons:
        s += "\n      " + " ".join(f"{k[2:]}:{v[0]}-{v[1]}" for k, v in sorted(by.items()))
    print(s)
    return dict(name=label, w=w, l=l, pct=round(100 * w / n, 1) if n else None, n=n)


rows = []
for (gid, t), pv in pct.items():
    r = rows_by[(gid, t)]
    op = pct.get((gid, r["opp"]))
    if op and r["line"] is not None:
        rows.append((r, pv, op))
print("team-games:", len(rows), sorted({r['season'] for r, _, _ in rows})[0], "->", sorted({r['season'] for r, _, _ in rows})[-1])
out = []
for k in ("transition", "transition_l10", "structure", "structure_l10", "activity", "activity_l10", "activity_trend"):
    out.append(show(f"top 20% {k}, opp not", [r for r, p, o in rows if p[k] >= .8 and o[k] < .8]))
cp = lambda p, s="": p["transition" + s] >= 2/3 and p["structure" + s] >= 2/3 and p["activity" + s] >= 2/3
out.append(show("ALL THREE top third (season), opp not", [r for r, p, o in rows if cp(p) and not cp(o)], seasons=True))
out.append(show("ALL THREE top third (last 10), opp not", [r for r, p, o in rows if cp(p, "_l10") and not cp(o, "_l10")], seasons=True))
sel = [r for r, p, o in rows if cp(p, "_l10") and not cp(o, "_l10")]
show("  last-10 complete, 2013-19", [r for r in sel if r["season"] < "2020-21"])
show("  last-10 complete, 2020-now", [r for r in sel if r["season"] >= "2020-21"])
json.dump(out, open(f"{D}/espn_style_res.json", "w"))

print("\nThis season ranks (latest, percentile; 1.0 = best):")
for s in ("2026-27",):
    pool = latest.get(s, {})
    for t in ("DAL", "DEN", "BKN", "OKC", "BOS"):
        v = pool.get(t)
        if v:
            print(f"  {t}: " + "  ".join(f"{k} {sum(o[k] < v[k] for o in pool.values()) / (len(pool) - 1):.2f}" for k in ("transition_l10", "structure_l10", "activity_l10", "activity_trend")))
