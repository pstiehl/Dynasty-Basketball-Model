"""Phil's style theory: teams good in the half court, good/active in transition and
defensively engaged cover more? Uses pbpstats possession logs 2013-14 .. 2024-25.

All features are PRE-GAME (season-to-date and last-10, games before this one only),
ranked within the league on that date (percentile 0..1).
"""
import json, math, os
from collections import defaultdict

D = os.environ.get("NBA_HIST", "nba-hist")
MAP = {"GSW": "GS", "NOP": "NO", "NYK": "NY", "SAS": "SA", "UTA": "UTAH", "WAS": "WSH"}
P = json.load(open(f"{D}/pbp_team_games.json"))
R = json.load(open(f"{D}/rows.json"))
from datetime import date as _d, timedelta as _td
idx = {}
for r in R:   # rows.json dates are UTC; pbp dates are local -> index both days
    idx[(r["date"], r["team"], r["opp"])] = r
    prev = (_d.fromisoformat(r["date"]) - _td(days=1)).isoformat()
    idx.setdefault((prev, r["team"], r["opp"]), r)

# per team-game offense + defense (opponent's offense in same game)
by_game = defaultdict(dict)
for p in P:
    p["team"] = MAP.get(p["team"], p["team"]); p["opp"] = MAP.get(p["opp"], p["opp"])
    by_game[p["gid"]][p["team"]] = p
tg = defaultdict(list)
for gid, d in by_game.items():
    if len(d) != 2:
        continue
    a, b = d.values()
    for me, op in ((a, b), (b, a)):
        tg[(me["season"], me["team"])].append(dict(
            date=me["date"], gid=gid, opp=op["team"], poss=me.get("poss", 0.0), pts=me.get("pts", 0.0),
            tr=me.get("tr_poss", 0.0), trp=me.get("tr_pts", 0.0), hc=me.get("hc_poss", 0.0), hcp=me.get("hc_pts", 0.0),
            stl=me.get("steal_starts", 0.0),
            dhc=op.get("hc_poss", 0.0), dhcp=op.get("hc_pts", 0.0), dtr=op.get("tr_poss", 0.0), dpts=op.get("pts", 0.0), dposs=op.get("poss", 0.0),
            forced_to=op.get("to", 0.0)))

FEATS = {
    "hc_off":   lambda g: (sum(x["hcp"] for x in g), sum(x["hc"] for x in g)),        # half-court pts/poss
    "tr_freq":  lambda g: (sum(x["tr"] for x in g), sum(x["poss"] for x in g)),       # share of poss in transition
    "tr_eff":   lambda g: (sum(x["trp"] for x in g), sum(x["tr"] for x in g)),        # transition pts/poss
    "hc_def":   lambda g: (-sum(x["dhcp"] for x in g), sum(x["dhc"] for x in g)),     # opp half-court pts/poss (neg = good)
    "def_act":  lambda g: (sum(x["forced_to"] for x in g), sum(x["dposs"] for x in g)),  # forced TO per opp poss
    "pace":     lambda g: (sum(x["poss"] for x in g), len(g)),
}


def ratio(f, g):
    a, b = f(g)
    return a / b if b else None


opp_of = {(g["date"], t): g["opp"] for (s_, t), gl in tg.items() for g in gl}
feat = {}   # (date, team) -> {name_season: val, name_l10: val}
for (s, t), gl in tg.items():
    gl.sort(key=lambda x: x["date"])
    for i, g in enumerate(gl):
        if i < 10:
            continue
        prior, last = gl[:i], gl[i - 10:i]
        v = {}
        for k, f in FEATS.items():
            v[k] = ratio(f, prior); v[k + "_l10"] = ratio(f, last)
        v["hc_def_trend"] = v["hc_def_l10"] - v["hc_def"]
        v["def_act_trend"] = v["def_act_l10"] - v["def_act"]
        feat[(g["date"], t)] = v

# percentiles by date across teams with features that day (use season-to-date ranks per date)
by_date = defaultdict(list)
for (d, t), v in feat.items():
    by_date[d].append((t, v))
# rank against all teams' latest values in that season up to that date (approx: teams playing that date + prior 6 days)
dates = sorted(by_date)
pct = {}
names = list(next(iter(feat.values())).keys())
window = defaultdict(dict)   # season -> team -> latest v
for d in dates:
    s = d[:4] if d[5:7] >= "10" else str(int(d[:4]) - 1)
    for t, v in by_date[d]:
        window[s][t] = v
    pool = window[s]
    if len(pool) < 20:
        continue
    for t, v in by_date[d]:
        pct[(d, t)] = {k: sum(1 for o in pool.values() if o[k] is not None and v[k] is not None and o[k] < v[k]) / (len(pool) - 1)
                       for k in names}


def pval(w, l):
    n = w + l
    if not n:
        return 1
    return 0.5 * math.erfc(((w - n / 2) / math.sqrt(n / 4)) / math.sqrt(2))


def show(label, rows, fade=False, seasons=False, out=None):
    w = l = 0; by = defaultdict(lambda: [0, 0]); seen = set()
    for r in rows:
        if r["gid"] in seen:
            continue
        seen.add(r["gid"])
        c = -r["cover"] if fade else r["cover"]
        if c > 0:
            w += 1; by[r["season"]][0] += 1
        elif c < 0:
            l += 1; by[r["season"]][1] += 1
    n = w + l
    s = f"{label:64s} {w:5d}-{l:<5d} {100 * w / n if n else 0:5.1f}%  n={n:5d}  u {w * .909 - l:+7.1f}  p={pval(w, l):.3f}"
    if seasons:
        s += "\n      " + " ".join(f"{k[2:]}:{v[0]}-{v[1]}" for k, v in sorted(by.items()))
    print(s)
    if out is not None:
        out.append(dict(name=label, w=w, l=l, pct=round(100 * w / n, 1) if n else None, n=n))


rows = []
for (d, t), pv in pct.items():
    opp = opp_of.get((d, t))
    r = idx.get((d, t, opp))
    if not r or r["cover"] is None or r["line"] is None:
        continue
    op = pct.get((d, opp))
    if not op:
        continue
    rows.append(dict(r, p=pv, o=op))
print("team-games with features + line:", len(rows), " seasons", sorted({r['season'] for r in rows})[0], "->", sorted({r['season'] for r in rows})[-1])

res = []
T = 0.8
print("\n== Single traits (team top 20% of league, opponent not) — back the team")
for k in ("hc_off", "hc_off_l10", "tr_freq", "tr_freq_l10", "tr_eff", "tr_eff_l10", "hc_def", "hc_def_l10",
          "def_act", "def_act_l10", "pace", "pace_l10", "hc_def_trend", "def_act_trend"):
    show(f"  {k}", [r for r in rows if r["p"][k] >= T and r["o"][k] < T], out=res)
print("\n== Phil's complete team: top-third half-court O AND top-third transition (freq or eff) AND top-third D/activity")
def complete(p, sfx=""):
    return (p["hc_off" + sfx] >= 2/3 and (p["tr_freq" + sfx] >= 2/3 or p["tr_eff" + sfx] >= 2/3)
            and (p["hc_def" + sfx] >= 2/3 or p["def_act" + sfx] >= 2/3))
show("complete (season-to-date), opp not complete", [r for r in rows if complete(r["p"]) and not complete(r["o"])], seasons=True, out=res)
show("complete (last 10), opp not", [r for r in rows if complete(r["p"], "_l10") and not complete(r["o"], "_l10")], seasons=True, out=res)
show("complete on BOTH season and last 10, opp neither", [r for r in rows if complete(r["p"]) and complete(r["p"], "_l10") and not complete(r["o"]) and not complete(r["o"], "_l10")], out=res)
cs = [r for r in rows if complete(r["p"]) and not complete(r["o"])]
show("  complete, as favorite", [r for r in cs if r["line"] < 0]); show("  complete, as underdog", [r for r in cs if r["line"] > 0])
show("  complete, 2013-19", [r for r in cs if r["season"] < "2020-21"]); show("  complete, 2020-25", [r for r in cs if r["season"] >= "2020-21"])
print("\n== Opposite: fade the sloppy team (bottom third half-court O and bottom third D/activity)")
sl = lambda p: p["hc_off"] <= 1/3 and p["hc_def"] <= 1/3
show("fade sloppy team, opp not sloppy", [r for r in rows if sl(r["p"]) and not sl(r["o"])], fade=True, out=res)
print("\n== Energy now vs season (Nuggets idea): defense last 10 much better than season")
show("D trend top 20% (L10 opp HC ppp way down)", [r for r in rows if r["p"]["hc_def_trend"] >= 0.8], out=res)
show("D activity trend top 20% (forcing more TOs lately)", [r for r in rows if r["p"]["def_act_trend"] >= 0.8], out=res)
show("both D trends top 20%", [r for r in rows if r["p"]["hc_def_trend"] >= 0.8 and r["p"]["def_act_trend"] >= 0.8], seasons=True, out=res)
json.dump(res, open(f"{D}/style_res.json", "w"))
