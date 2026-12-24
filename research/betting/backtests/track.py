"""Phil's energy theory with real NBA player-tracking box scores (miles run, speed,
touches, passes, contested shots) for every regular-season game 2013-14 .. 2026-27 to date.

Source: sportsdataverse/hoopR-nba-stats-raw (CC-BY-4.0), nba_stats/json/boxscoreplayertrackv3,
a public GitHub copy of NBA.com's per-game tracking box scores. Dates from scheduleleaguev2
(2026-27 has no schedule file yet: matched to ESPN games by team pair in order).

All features are PRE-GAME (season-to-date and last-10, earlier games only), ranked against
the league on that date. Combos with pbpstats half-court / transition where that exists.
"""
import glob, json, math, os, re
from collections import defaultdict
from datetime import date as _d, timedelta as _td

D = os.environ.get("NBA_HIST", os.path.expanduser("~/.openclaw/work/nba-hist"))
RAW = f"{D}/trackraw/nba_stats/json"
MAP = {"GSW": "GS", "NOP": "NO", "NYK": "NY", "SAS": "SA", "UTA": "UTAH", "WAS": "WSH"}
fix = lambda t: MAP.get(t, t)

# ---- dates
gdate = {}
for f in glob.glob(f"{RAW}/scheduleleaguev2/*.json"):
    for gd in json.load(open(f))["leagueSchedule"]["gameDates"]:
        for g in gd["games"]:
            if g["gameId"].startswith("002"):
                gdate[g["gameId"]] = g["gameDateEst"][:10]


def mins(s):
    m, _, sec = (s or "0:0").partition(":")
    return int(m or 0) + int(sec or 0) / 60


# ---- parse tracking
games = []
for f in sorted(glob.glob(f"{RAW}/boxscoreplayertrackv3/20*/002*.json")):
    season_end = int(f.split("/")[-2])
    if season_end < 2014:
        continue
    b = json.load(open(f))["boxScorePlayerTrack"]
    side = {}
    for k in ("homeTeam", "awayTeam"):
        t = b[k]; s = t.get("statistics") or {}
        sec = spd = 0.0
        for p in t["players"]:
            ps = p.get("statistics") or {}
            m = mins(ps.get("minutes"))
            if m > 0 and ps.get("speed"):
                sec += m; spd += m * ps["speed"]
        tm = mins(s.get("minutes")) or 240
        fga = (s.get("contestedFieldGoalsAttempted") or 0) + (s.get("uncontestedFieldGoalsAttempted") or 0)
        side[k] = dict(team=fix(t["teamTricode"]), tmin=tm, dist=s.get("distance") or 0,
                       speed=spd / sec if sec else None, touches=s.get("touches") or 0,
                       passes=s.get("passes") or 0, cfga=s.get("contestedFieldGoalsAttempted") or 0, fga=fga,
                       rimd=s.get("defendedAtRimFieldGoalsAttempted") or 0,
                       reb_ch=s.get("reboundChancesTotal") or 0)
    if not side["homeTeam"]["dist"]:
        continue
    games.append(dict(gid=b["gameId"], season_end=season_end, home=side["homeTeam"], away=side["awayTeam"],
                      date=gdate.get(b["gameId"])))

# 2026-27: no schedule file -> match by (home, away) pair in order against ESPN games
E = json.load(open(f"{D}/games.json"))
espn_pairs = defaultdict(list)
for g in E:
    if g["date"] >= "2026-10":
        espn_pairs[(g["home"], g["away"])].append(g["date"][:10])
trk_pairs = defaultdict(list)
for g in games:
    if g["date"] is None:
        trk_pairs[(g["home"]["team"], g["away"]["team"])].append(g)
unmatched = 0
for k, gl in trk_pairs.items():
    gl.sort(key=lambda x: x["gid"]); ds = sorted(espn_pairs.get(k, []))
    for i, g in enumerate(gl):
        if i < len(ds):
            # ESPN dates are UTC; evening games roll to next day. Store the UTC date (idx handles both).
            g["date"] = ds[i]
        else:
            unmatched += 1
games = [g for g in games if g["date"]]
print("tracking games parsed:", len(games), " unmatched 2026-27:", unmatched)

# ---- team-game rows
tg = defaultdict(list)
for g in games:
    s = g["season_end"]
    for me, op in ((g["home"], g["away"]), (g["away"], g["home"])):
        k48 = 240 / me["tmin"]
        tg[(s, me["team"])].append(dict(
            date=g["date"], gid=g["gid"], opp=op["team"],
            miles=me["dist"] * k48, speed=me["speed"], passes=me["passes"] * k48, touches=me["touches"] * k48,
            pass_per_touch=me["passes"] / me["touches"] if me["touches"] else None,
            d_contest=op["cfga"] / op["fga"] if op["fga"] else None,   # share of opp shots we contested
            o_open=1 - me["cfga"] / me["fga"] if me["fga"] else None,  # share of our shots uncontested
            miles_diff=(me["dist"] - op["dist"]) * k48,               # outran the opponent?
            reb_ch=me["reb_ch"] * k48))

NAMES = ["miles", "speed", "passes", "touches", "pass_per_touch", "d_contest", "o_open", "miles_diff", "reb_ch"]


def avg(gl, k):
    v = [x[k] for x in gl if x[k] is not None]
    return sum(v) / len(v) if v else None


opp_of, feat = {}, {}
for (s, t), gl in tg.items():
    gl.sort(key=lambda x: x["date"])
    for i, g in enumerate(gl):
        opp_of[(g["date"], t)] = g["opp"]
        if i < 10:
            continue
        prior, last = gl[:i], gl[i - 10:i]
        v = {}
        for k in NAMES:
            v[k] = avg(prior, k); v[k + "_l10"] = avg(last, k)
        for k in ("miles", "speed", "d_contest", "miles_diff"):
            v[k + "_trend"] = v[k + "_l10"] - v[k] if v[k] is not None and v[k + "_l10"] is not None else None
        v["_season"] = s
        feat[(g["date"], t)] = v

# ---- pbp style (half-court / transition), through 2024-25 where it exists
P = json.load(open(f"{D}/pbp_team_games.json"))
pg = defaultdict(list)
for p in P:
    pg[(p["season"], fix(p["team"]))].append(p)
style = {}
for (s, t), gl in pg.items():
    gl.sort(key=lambda x: x["date"])
    for i, g in enumerate(gl):
        if i < 10:
            continue
        pr = gl[:i]
        hc = sum(x.get("hc_poss", 0) for x in pr); po = sum(x.get("poss", 0) for x in pr)
        style[(g["date"], t)] = dict(hc_off=sum(x.get("hc_pts", 0) for x in pr) / hc if hc else None,
                                     tr_freq=sum(x.get("tr_poss", 0) for x in pr) / po if po else None)
for (d, t), v in feat.items():   # pbp dates are local; tracking dates local (schedule) except 2026-27
    st = style.get((d, t))
    v["hc_off"] = st["hc_off"] if st else None; v["tr_freq"] = st["tr_freq"] if st else None

# ---- percentiles vs league that date
names = [k for k in next(iter(feat.values())) if not k.startswith("_")]
by_date = defaultdict(list)
for (d, t), v in feat.items():
    by_date[d].append((t, v))
window = defaultdict(dict); pct = {}
for d in sorted(by_date):
    for t, v in by_date[d]:
        window[v["_season"]][t] = v
    pool = window[by_date[d][0][1]["_season"]]
    if len(pool) < 20:
        continue
    for t, v in by_date[d]:
        pv = {}
        for k in names:
            if v[k] is None:
                pv[k] = None; continue
            vals = [o[k] for o in pool.values() if o[k] is not None]
            pv[k] = sum(1 for x in vals if x < v[k]) / max(1, len(vals) - 1)
        pct[(d, t)] = pv

# ---- join to lines
R = json.load(open(f"{D}/rows.json"))
idx = {}
for r in R:
    idx[(r["date"], r["team"], r["opp"])] = r
    for dd in (-1, 1):
        o = (_d.fromisoformat(r["date"]) + _td(days=dd)).isoformat()
        idx.setdefault((o, r["team"], r["opp"]), r)


def pval(w, l):
    n = w + l
    return 1 if not n else 0.5 * math.erfc(((w - n / 2) / math.sqrt(n / 4)) / math.sqrt(2))


rows = []
for (d, t), pv in pct.items():
    opp = opp_of.get((d, t)); r = idx.get((d, t, opp)); op = pct.get((d, opp))
    if r and op and r["cover"] is not None and r["line"] is not None:
        rows.append(dict(r, p=pv, o=op))
ss = sorted({r["season"] for r in rows})
print("team-games with tracking features + line:", len(rows), ss[0], "->", ss[-1])

res = []


def show(label, rr, fade=False, seasons=False, keep=True):
    w = l = 0; by = defaultdict(lambda: [0, 0]); seen = set()
    for r in rr:
        if r["gid"] in seen:
            continue
        seen.add(r["gid"])
        c = -r["cover"] if fade else r["cover"]
        if c > 0:
            w += 1; by[r["season"]][0] += 1
        elif c < 0:
            l += 1; by[r["season"]][1] += 1
    n = w + l
    s = f"{label:58s} {w:5d}-{l:<5d} {100 * w / n if n else 0:5.1f}%  n={n:5d}  p={pval(w, l):.3f}"
    if seasons:
        s += "\n      " + " ".join(f"{k[2:]}:{v[0]}-{v[1]}" for k, v in sorted(by.items()))
    print(s)
    if keep:
        res.append(dict(name=label, w=w, l=l, pct=round(100 * w / n, 1) if n else None, n=n))


def ok(p, k, lo=None, hi=None):
    v = p.get(k)
    return v is not None and (lo is None or v >= lo) and (hi is None or v <= hi)


T = 0.8
print("\n== Single tracking traits: team top 20%, opponent not -> back the team")
for k in names:
    if k in ("hc_off", "tr_freq"):
        continue
    show(f"  {k}", [r for r in rows if ok(r["p"], k, T) and not ok(r["o"], k, T)])
print("\n== Fade the lowest-energy team (bottom 20% miles/speed), opp not")
for k in ("miles", "miles_l10", "speed", "speed_l10", "d_contest_l10"):
    show(f"  fade low {k}", [r for r in rows if ok(r["p"], k, hi=0.2) and not ok(r["o"], k, hi=0.2)], fade=True)

hi_e = lambda p, sfx="": ok(p, "miles" + sfx, 2 / 3) and ok(p, "speed" + sfx, 2 / 3)
print("\n== High energy (top third miles AND speed), opp not")
for sfx in ("", "_l10"):
    E_ = [r for r in rows if hi_e(r["p"], sfx) and not hi_e(r["o"], sfx)]
    show(f"high energy{sfx or ' (season)'}", E_, seasons=True)
    show(f"    as favorite", [r for r in E_ if r["line"] < 0], keep=False)
    show(f"    as underdog", [r for r in E_ if r["line"] > 0], keep=False)
    show(f"    2013-19", [r for r in E_ if r["season"] < "2020-21"], keep=False)
    show(f"    2020-27", [r for r in E_ if r["season"] >= "2020-21"], keep=False)

print("\n== Energy rising lately (Nuggets idea): last-10 miles & contests well above own season")
show("miles trend top 20%", [r for r in rows if ok(r["p"], "miles_trend", T)])
show("D contest trend top 20%", [r for r in rows if ok(r["p"], "d_contest_trend", T)])
show("miles AND contest trend top third", [r for r in rows if ok(r["p"], "miles_trend", 2/3) and ok(r["p"], "d_contest_trend", 2/3)], seasons=True)

print("\n== Phil's full picture: high energy + good half-court O + runs in transition (pbp, to 2024-25)")
full = lambda p: hi_e(p) and ok(p, "hc_off", 2 / 3) and ok(p, "tr_freq", 2 / 3)
show("energy + half-court + transition, opp not", [r for r in rows if full(r["p"]) and not full(r["o"])], seasons=True)
full2 = lambda p: ok(p, "miles", 0.5) and ok(p, "hc_off", 0.5) and ok(p, "tr_freq", 0.5) and ok(p, "d_contest", 0.5)
show("above-median miles+HC+transition+contests, opp not", [r for r in rows if full2(r["p"]) and not full2(r["o"])], seasons=True)

json.dump(res, open(f"{D}/track_res.json", "w"), indent=1)

# ---- this season snapshot
cur = max(v["_season"] for v in feat.values())
latest = {}
for (d, t), v in sorted(feat.items()):
    if v["_season"] == cur:
        latest[t] = (d, v)
print(f"\n== {cur - 1}-{str(cur)[2:]} to date: rank of 30 (1 = most)")
for k in ("miles", "miles_l10", "speed", "speed_l10", "d_contest", "d_contest_l10", "passes"):
    order = sorted(latest, key=lambda t: -(latest[t][1][k] or 0))
    print(f"  {k:15s}", " ".join(f"{t}#{order.index(t) + 1}" for t in ("DAL", "DEN", "BKN", "OKC", "BOS")),
          "| top3:", ",".join(order[:3]), "| as of", max(x[0] for x in latest.values()))
json.dump({t: dict(date=d, **{k: v[k] for k in names}) for t, (d, v) in latest.items()},
          open(f"{D}/track_current.json", "w"), indent=1)
