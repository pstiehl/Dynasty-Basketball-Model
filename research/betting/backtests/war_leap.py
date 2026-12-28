"""WAR leap theory (Phil, Dec 28 2026).

"Players whose WAR over the last five games has taken a big leap up, the teams
performing well accordingly -- do those teams cover?  Young players take a jump
this time of year (Cooper Flagg, Mavericks)."

WAR source: no public per-game WAR history exists, so per-game WAR is built
from NBA Stats game logs with Basketball-Reference's own method (BPM 2.0 ->
VORP -> WAR = 2.7 x VORP); see src/dynasty_bball/betting/war.py.

Data (no NBA.com request; GitHub copy sportsdataverse/hoopR-nba-stats-raw,
CC-BY-4.0), sparse checkout at $NBA_HIST/trackraw:

    git sparse-checkout add '/nba_stats/json/playergamelogs/*/regular-season_base_totals.json' \
        '/nba_stats/json/teamgamelogs/*/regular-season_base_totals.json' \
        '/nba_stats/json/leaguedashplayerbiostats/20*/regular-season_totals.json' \
        '/nba_stats/json/playerindex/*'

Game logs cover 2014-15 -> today (no 2013-14 file). Spreads: $NBA_HIST/rows.json
(ESPN closing lines, build.py). Validation: Basketball-Reference season advanced
tables saved from the Wayback Machine to $NBA_HIST/bbref/NBA_<year>_advanced.html.

    python3 war_leap.py build      # -> $NBA_HIST/war_games.json (per player-game WAR)
    python3 war_leap.py validate   # season sums vs bbref VORP / BPM
    python3 war_leap.py backtest   # ATS tables -> $NBA_HIST/war_leap_res.json
    python3 war_leap.py flagg      # Mavs / Cooper Flagg case study + current leap list
"""
from __future__ import annotations

import html
import json
import math
import os
import re
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
from dynasty_bball.betting import war  # noqa: E402

HIST = Path(os.environ.get("NBA_HIST", "nba-hist"))
RAW = HIST / "trackraw" / "nba_stats" / "json"
SEASONS = list(range(2015, 2028))           # season-end years with game logs
TO_ESPN = {"GSW": "GS", "NOP": "NO", "NYK": "NY", "SAS": "SA", "UTA": "UTAH", "WAS": "WSH"}
YOUNG = 23
HOT_WINS = 4                                 # won 4+ of the last 5


def sname(y: int) -> str:
    return f"{y - 1}-{str(y)[2:]}"


def load(y: int):
    pl = war.rows_from_nba(json.loads((RAW / "playergamelogs" / str(y) / "regular-season_base_totals.json").read_text()))
    tm = war.rows_from_nba(json.loads((RAW / "teamgamelogs" / str(y) / "regular-season_base_totals.json").read_text()))
    for r in pl:
        r["game_date"] = str(r["game_date"])[:10]
    for r in tm:
        r["game_date"] = str(r["game_date"])[:10]
    return pl, tm


def listed_positions() -> dict:
    out = {}
    for y in SEASONS:
        f = RAW / "playerindex" / f"{y}.json"
        if f.exists():
            for r in war.rows_from_nba(json.loads(f.read_text())):
                if r.get("position"):
                    out[r["person_id"]] = r["position"]
    return out


def ages(y: int) -> dict:
    f = RAW / "leaguedashplayerbiostats" / str(y) / "regular-season_totals.json"
    if not f.exists():
        return {}
    return {r["player_id"]: r["age"] for r in war.rows_from_nba(json.loads(f.read_text()))}


def season_war(pl, tm, listed, prior_nr, weekly=True):
    """Per-game WAR with position/role estimated weekly from EARLIER games only."""
    if not weekly:
        return war.game_war(pl, tm, war.season_roles(pl, listed), prior_nr)
    dates = sorted({r["game_date"] for r in tm})
    start = date.fromisoformat(dates[0])
    out = []
    wk = 0
    while True:
        lo = (start + timedelta(days=7 * wk)).isoformat()
        hi = (start + timedelta(days=7 * (wk + 1))).isoformat()
        if lo > dates[-1]:
            break
        roles = war.season_roles([r for r in pl if r["game_date"] < lo], listed)
        # team quality must carry across weeks, so run the season up to `hi` and keep this week
        rows = war.game_war([r for r in pl if r["game_date"] < hi], [t for t in tm if t["game_date"] < hi],
                            roles, prior_nr)
        out += [r for r in rows if lo <= r["date"] < hi]
        wk += 1
    return out


def build():
    listed = listed_positions()
    allg = {}
    prior_nr = {}
    for y in SEASONS:
        pl, tm = load(y)
        g = season_war(pl, tm, listed, prior_nr)
        a = ages(y)
        for r in g:
            r["age"] = a.get(r["pid"])
        allg[sname(y)] = g
        prior_nr = war.season_net(tm)
        print(sname(y), len(g), "player-games")
    (HIST / "war_games.json").write_text(json.dumps(allg))


# ------------------------------------------------------------------ validation

def bbref_table(y: int) -> dict:
    t = (HIST / "bbref" / f"NBA_{y}_advanced.html").read_text(errors="ignore")
    t = t.split('id="advanced_post"')[0]          # regular season only (newer pages add playoffs)
    out = {}
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", t, flags=re.S):
        cells = dict(re.findall(r'data-stat="([a-z_0-9]+)"[^>]*>(.*?)</t[dh]>', tr, flags=re.S))
        name = cells.get("player") or cells.get("name_display")
        if not name or "vorp" not in cells:
            continue
        name = html.unescape(re.sub(r"<[^>]+>", "", name)).strip()
        team = re.sub(r"<[^>]+>", "", cells.get("team_id") or cells.get("team_name_abbr") or "")
        if name in out and team not in ("TOT", "2TM", "3TM", "4TM"):
            continue          # keep the season total row
        try:
            out[name] = dict(mp=float(cells["mp"]), bpm=float(cells["bpm"]), vorp=float(cells["vorp"]))
        except ValueError:
            continue
    return out


def _key(s: str) -> str:
    return war_name(s)


def war_name(s: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z ]", "", s)
    return " ".join(w for w in s.split() if w not in ("jr", "sr", "ii", "iii", "iv"))


def validate():
    G = json.loads((HIST / "war_games.json").read_text())
    res = {}
    for y in (2017, 2022, 2024, 2025):
        if not (HIST / "bbref" / f"NBA_{y}_advanced.html").exists():
            continue
        bb = {_key(k): v for k, v in bbref_table(y).items()}
        mine = defaultdict(lambda: dict(mp=0.0, bw=0.0, vorp=0.0, war=0.0, name=""))
        for r in G[sname(y)]:
            m = mine[r["pid"]]
            m["mp"] += r["min"]; m["bw"] += r["bpm"] * r["min"]; m["vorp"] += r["vorp"]; m["war"] += r["war"]
            m["name"] = r["name"]
        pairs = []
        for m in mine.values():
            b = bb.get(_key(m["name"]))
            if b and m["mp"] >= 500:
                pairs.append((m["name"], m["mp"], m["bw"] / m["mp"], m["vorp"], b["bpm"], b["vorp"], m["war"]))
        n = len(pairs)

        def corr(i, j):
            xs = [p[i] for p in pairs]; ys = [p[j] for p in pairs]
            mx, my = sum(xs) / n, sum(ys) / n
            sx = math.sqrt(sum((x - mx) ** 2 for x in xs)); sy = math.sqrt(sum((v - my) ** 2 for v in ys))
            return sum((x - mx) * (v - my) for x, v in zip(xs, ys)) / (sx * sy)
        mae_v = sum(abs(p[3] - p[5]) for p in pairs) / n
        mae_b = sum(abs(p[2] - p[4]) for p in pairs) / n
        top = sorted(pairs, key=lambda p: -p[5])[:8]
        res[sname(y)] = dict(n=n, r_vorp=round(corr(3, 5), 3), r_bpm=round(corr(2, 4), 3),
                             mae_vorp=round(mae_v, 2), mae_bpm=round(mae_b, 2),
                             top=[dict(name=p[0], mine_vorp=round(p[3], 1), bbref_vorp=p[5],
                                       mine_bpm=round(p[2], 1), bbref_bpm=p[4], mine_war=round(p[6], 1),
                                       bbref_war=round(2.7 * p[5], 1)) for p in top])
        print(sname(y), {k: v for k, v in res[sname(y)].items() if k != "top"})
        for t in res[sname(y)]["top"]:
            print("   ", t)
    (HIST / "war_validation.json").write_text(json.dumps(res, indent=1))
    return res


# ------------------------------------------------------------------ features

def young(s) -> bool:
    return s.get("age") is not None and s["age"] <= YOUNG


def team_game_features(G: dict, n=5, delta=war.LEAP_DELTA, min_mpg=war.LEAP_MIN_MPG):
    """{(season, espn_team, espn_opp, nba_date): features} -- all from games BEFORE this one."""
    feats = {}
    for si, sea in enumerate(sorted(G)):
        games = G[sea]
        prev = G.get(sorted(G)[si - 1]) if si > 0 else None
        prior_rate = {}
        if prev:
            acc = defaultdict(lambda: [0.0, 0])
            for r in prev:
                acc[r["pid"]][0] += r["war"]; acc[r["pid"]][1] += 1
            prior_rate = {p: w / k for p, (w, k) in acc.items() if k >= 20}
        by_p = defaultdict(list)
        for r in games:
            by_p[r["pid"]].append(r)
        state = {}                          # (pid, game_id) -> leap state after that game
        for pid, gs in by_p.items():
            gs.sort(key=lambda g: (g["date"], g["game_id"]))
            cum = 0.0
            for i, g in enumerate(gs):
                cum += g["war"]
                k = i + 1
                if k < n + war.LEAP_MIN_GAMES:
                    continue
                last = gs[k - n:k]
                mpg = sum(x["min"] for x in last) / n
                l5 = sum(x["war"] for x in last) / n
                nb = k - n
                s_rate = (cum - l5 * n) / nb
                pr = prior_rate.get(pid)
                base = s_rate if pr is None else (s_rate * nb + pr * war.PRIOR_K) / (nb + war.PRIOR_K)
                state[(pid, g["game_id"])] = dict(jump=(l5 - base) * n, mpg=mpg, age=g.get("age"),
                                                  name=g["name"], l5=l5 * n, base=base * n,
                                                  s_jump=(l5 - s_rate) * n,
                                                  p_jump=None if pr is None else (l5 - pr) * n)
        team_games = defaultdict(dict)
        for r in games:
            team_games[r["team"]].setdefault(r["game_id"], dict(date=r["date"], players=[]))["players"].append(r["pid"])
        opp_of = defaultdict(dict)
        for t, gg in team_games.items():
            for gid in gg:
                opp_of[gid][t] = 1
        for t, gg in team_games.items():
            order = sorted(gg, key=lambda gid: (gg[gid]["date"], gid))
            for i, gid in enumerate(order):
                if i == 0:
                    continue
                pg = order[i - 1]
                # candidates: played the team's previous game, 20+ mpg over their last n
                cands = [s for pid in gg[pg]["players"] if (s := state.get((pid, pg))) and s["mpg"] >= min_mpg]
                leaps = [s for s in cands if s["jump"] >= delta * n]
                opp = [o for o in opp_of[gid] if o != t]
                if not opp:
                    continue
                key = (sea, TO_ESPN.get(t, t), TO_ESPN.get(opp[0], opp[0]), gg[gid]["date"])
                feats[key] = dict(
                    n_leap=len(leaps), n_young=sum(1 for s in leaps if young(s)),
                    leap_war=sum(s["jump"] for s in leaps),
                    young_war=sum(s["jump"] for s in leaps if young(s)),
                    names=[f"{s['name']} ({s['age']:.0f})" if s["age"] else s["name"] for s in leaps],
                    best=max((s["jump"] for s in leaps), default=0.0),
                    cands=[(round(s["jump"], 3), round(s["s_jump"], 3),
                            None if s["p_jump"] is None else round(s["p_jump"], 3), young(s)) for s in cands])
    return feats


def join(rows, feats):
    out, miss = [], 0
    for r in rows:
        d = date.fromisoformat(r["date"])
        f = None
        for dd in (d, d - timedelta(days=1)):
            f = feats.get((r["season"], r["team"], r["opp"], dd.isoformat()))
            if f:
                break
        if f is None:
            miss += 1
            continue
        out.append(dict(r, **f))
    return out, miss


# ------------------------------------------------------------------ ATS

def pval(w, l):
    n = w + l
    if n == 0:
        return 1.0
    z = (w - n / 2) / math.sqrt(n / 4)
    return 0.5 * math.erfc(z / math.sqrt(2))


def ats(sel):
    """Back the selected side. A game where both sides qualify is dropped."""
    by_g = defaultdict(list)
    for r in sel:
        by_g[r["gid"]].append(r)
    w = l = 0
    covers = []
    for rs in by_g.values():
        if len(rs) > 1:
            continue
        c = rs[0]["cover"]
        covers.append(c)
        if c > 0:
            w += 1
        elif c < 0:
            l += 1
    n = w + l
    return dict(w=w, l=l, n=n, pct=round(100 * w / n, 1) if n else None,
                units=round(w - 1.1 * l, 1), p=round(pval(w, l), 4),
                avg_cover=round(sum(covers) / len(covers), 2) if covers else None)


def single(sel):
    cnt = defaultdict(int)
    for r in sel:
        cnt[r["gid"]] += 1
    return [r for r in sel if cnt[r["gid"]] == 1]


def splits(sel):
    sel = single(sel)
    era = lambda r: "2014-20" if r["season"] < "2020-21" else "2020-now"  # noqa: E731
    out = dict(all=ats(sel))
    for k, f in (("era", era),
                 ("half", lambda r: "2014-19" if r["season"] < "2019-20" else "2019-now"),
                 ("side", lambda r: "favorite" if r["line"] < 0 else ("underdog" if r["line"] > 0 else "pk")),
                 ("venue", lambda r: "home" if r["home"] else "away"),
                 ("month", lambda r: r["date"][5:7]),
                 ("window", lambda r: "Dec-Feb" if r["date"][5:7] in ("12", "01", "02") else "other")):
        grp = defaultdict(list)
        for r in sel:
            grp[f(r)].append(r)
        out[k] = {g: ats(v) for g, v in sorted(grp.items())}
    out["season"] = {s: ats([r for r in sel if r["season"] == s]) for s in sorted({r["season"] for r in sel})}
    return out


def backtest():
    G = json.loads((HIST / "war_games.json").read_text())
    rows = [r for r in json.loads((HIST / "rows.json").read_text())
            if r["line"] is not None and r["cover"] is not None and r["season"] >= "2014-15"]
    feats = team_game_features(G)
    J, miss = join(rows, feats)
    print(f"rows 2014-15+: {len(rows)}, joined {len(J)} ({100 * len(J) / len(rows):.1f}%), unmatched {miss}")
    hot = lambda r: r["rec"]["5"]["wins"] >= HOT_WINS  # noqa: E731
    hot_m = lambda r: r["rec"]["5"]["avg_margin"] - r["season_avg_margin"] >= 5  # noqa: E731
    opp = {(r["gid"], r["team"]): r for r in J}
    o = lambda r: opp.get((r["gid"], r["opp"]))  # noqa: E731
    no_opp_leap = lambda r: o(r) is not None and o(r)["n_leap"] == 0  # noqa: E731
    angles = {
        "Leap player (any age)": [r for r in J if r["n_leap"] >= 1],
        "Young leap player (age <= 23)": [r for r in J if r["n_young"] >= 1],
        "Young leap, opponent has none": [r for r in J if r["n_young"] >= 1 and no_opp_leap(r)],
        "Big leap (one player +1.0 WAR over L5 vs baseline)": [r for r in J if r["best"] >= 1.0],
        "Team leap WAR +1.0 or more (sum)": [r for r in J if r["leap_war"] >= 1.0],
        "2+ leap players": [r for r in J if r["n_leap"] >= 2],
        "Leap player AND hot (won 4+ of last 5)": [r for r in J if r["n_leap"] >= 1 and hot(r)],
        "Young leap AND hot (won 4+ of last 5)": [r for r in J if r["n_young"] >= 1 and hot(r)],
        "Leap AND hot (L5 margin +5 vs season)": [r for r in J if r["n_leap"] >= 1 and hot_m(r)],
        "Young leap AND hot, Dec-Feb": [r for r in J if r["n_young"] >= 1 and hot(r) and r["date"][5:7] in ("12", "01", "02")],
        "Hot alone (won 4+ of last 5), control": [r for r in J if hot(r)],
        "Fade leap + hot team": [dict(r, cover=-r["cover"]) for r in J if r["n_leap"] >= 1 and hot(r)],
    }
    def has(r, idx, thr, yng=False):
        return any(c[idx] is not None and c[idx] >= thr * 5 and (c[3] or not yng) for c in r["cands"])
    for thr in (0.15, 0.20, 0.30):
        angles[f"Leap {thr:+.2f} WAR/g vs blended baseline"] = [r for r in J if has(r, 0, thr)]
        angles[f"Young leap {thr:+.2f} WAR/g"] = [r for r in J if has(r, 0, thr, True)]
    angles["Leap vs season-to-date only (+0.10/g)"] = [r for r in J if has(r, 1, 0.10)]
    angles["Leap vs prior season only (+0.10/g)"] = [r for r in J if has(r, 2, 0.10)]
    angles["Young leap vs prior season (+0.10/g)"] = [r for r in J if has(r, 2, 0.10, True)]
    angles["Young leap vs prior season AND hot"] = [r for r in J if has(r, 2, 0.10, True) and hot(r)]
    res = {"joined": len(J), "rows": len(rows), "angles": {}}
    for name, sel in angles.items():
        s = splits(sel)
        res["angles"][name] = s
        a, e = s["all"], s["era"]
        s["all"]["share_of_team_games"] = round(len(sel) / len(J), 3)
        print(f"{name:55s} {a['w']:>4}-{a['l']:<4} {a['pct']}%  n={a['n']}  p={a['p']}  "
              f"avgcov {a['avg_cover']}  | " + "  ".join(f"{k} {v['pct']}% ({v['n']})" for k, v in e.items())
              + "  | " + "  ".join(f"{k} {v['pct']}% ({v['n']})" for k, v in s["side"].items()))
    # does the market already price it? line and margin for leap games vs the team's season-to-date average
    lp = [r for r in J if r["n_leap"] >= 1]
    res["market"] = dict(
        leap_avg_margin_vs_season=round(sum(r["margin"] - r["season_avg_margin"] for r in lp) / len(lp), 2),
        leap_avg_cover=round(sum(r["cover"] for r in lp) / len(lp), 2),
        leap_avg_season_cover=round(sum(r["season_avg_cover"] for r in lp) / len(lp), 2))
    print("market:", res["market"])
    res["persistence"] = persistence(G)
    print("persistence:", res["persistence"])
    for name in ("Leap player (any age)", "Young leap player (age <= 23)", "Leap player AND hot (won 4+ of last 5)"):
        print(name, "by month:", {k: (v["pct"], v["n"]) for k, v in res["angles"][name]["month"].items()},
              "window:", {k: (v["pct"], v["n"]) for k, v in res["angles"][name]["window"].items()})
    (HIST / "war_leap_res.json").write_text(json.dumps(res, indent=1))
    return res


def persistence(G: dict, n=5):
    """Do leap players keep it? WAR per game over the NEXT n games vs the leap window and baseline."""
    out = {}
    for label, yng in (("all", False), ("young", True)):
        l5s, bases, nxt, k = 0.0, 0.0, 0.0, 0
        for sea, games in G.items():
            by_p = defaultdict(list)
            for r in games:
                by_p[r["pid"]].append(r)
            for gs in by_p.values():
                gs.sort(key=lambda g: (g["date"], g["game_id"]))
                cum = 0.0
                for i, g in enumerate(gs):
                    cum += g["war"]
                    m = i + 1
                    if m < n + war.LEAP_MIN_GAMES or m + n > len(gs):
                        continue
                    if yng and not young(g):
                        continue
                    last = gs[m - n:m]
                    if sum(x["min"] for x in last) / n < war.LEAP_MIN_MPG:
                        continue
                    l5 = sum(x["war"] for x in last) / n
                    base = (cum - l5 * n) / (m - n)
                    if l5 - base < war.LEAP_DELTA:
                        continue
                    l5s += l5; bases += base; nxt += sum(x["war"] for x in gs[m:m + n]) / n; k += 1
        out[label] = dict(n=k, leap_window=round(l5s / k, 3), baseline=round(bases / k, 3),
                          next5=round(nxt / k, 3),
                          kept_share=round((nxt - bases) / (l5s - bases), 2))
    return out


# ------------------------------------------------------------------ case study

def espn_line(d: date, team: str, opp: str):
    """Closing spread + result for one game straight from ESPN (games newer than rows.json)."""
    import urllib.request
    url = f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates={d:%Y%m%d}"
    try:
        ev = json.loads(urllib.request.urlopen(url, timeout=30).read())["events"]
    except Exception:
        return None
    for e in ev:
        c = e["competitions"][0]
        ab = {x["team"]["abbreviation"]: x for x in c["competitors"]}
        if team in ab and opp in ab and c["status"]["type"].get("completed"):
            try:
                odds = json.loads(urllib.request.urlopen(
                    f"https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba/events/{e['id']}"
                    f"/competitions/{e['id']}/odds", timeout=30).read())
            except Exception:
                return None
            line = None
            for it in odds.get("items", []):
                if "live" in ((it.get("provider") or {}).get("name") or "").lower():
                    continue
                m = re.match(r"^([A-Z]{2,4})\s+(-?\d+(\.\d+)?)$", (it.get("details") or "").strip())
                if m:
                    line = float(m.group(2)) if m.group(1) == team else -float(m.group(2))
                    break
            if line is None:
                return None
            margin = float(ab[team]["score"]) - float(ab[opp]["score"])
            return dict(opp=opp, line=line, margin=margin, cover=margin + line)
    return None


def flagg():
    G = json.loads((HIST / "war_games.json").read_text())
    sea = sname(SEASONS[-1])
    games = G[sea]
    prev = G[sname(SEASONS[-2])]
    acc = defaultdict(lambda: [0.0, 0])
    for r in prev:
        acc[r["pid"]][0] += r["war"]; acc[r["pid"]][1] += 1
    prior_rate = {p: w / k for p, (w, k) in acc.items() if k >= 20}
    fl = sorted([r for r in games if r["name"] == "Cooper Flagg"], key=lambda r: r["date"])
    rows = {(r["date"], r["team"], r["opp"]): r for r in json.loads((HIST / "rows.json").read_text()) if r["season"] == sea}
    teams_in = defaultdict(set)
    for r in games:
        teams_in[r["game_id"]].add(r["team"])
    last_row = max(d for d, _, _ in rows)
    pr = prior_rate.get(fl[0]["pid"])
    print(f"Cooper Flagg 2025-26 WAR/g {pr:.3f} -> 5-game baseline {5 * pr:.2f} WAR; season 2025-26 WAR "
          f"{acc[fl[0]['pid']][0]:.1f} in {acc[fl[0]['pid']][1]} g")
    out = []
    cum = 0.0
    for i, g in enumerate(fl):
        cum += g["war"]
        last = fl[max(0, i - 4):i + 1]
        l5 = sum(x["war"] for x in last)
        nb = i + 1 - len(last)
        s_rate = (cum - l5) / nb if nb else None
        base = pr if s_rate is None else (s_rate * nb + pr * war.PRIOR_K) / (nb + war.PRIOR_K)
        d = date.fromisoformat(g["date"])
        opp = TO_ESPN.get(o := next(iter(teams_in[g["game_id"]] - {"DAL"})), o)
        rr = rows.get(((d + timedelta(days=1)).isoformat(), "DAL", opp)) or rows.get((d.isoformat(), "DAL", opp))
        if rr is None and g["date"] >= last_row:
            rr = espn_line(d, "DAL", opp)
        out.append(dict(date=g["date"], min=g["min"], bpm=g["bpm"], war=round(g["war"], 3),
                        l5_war=round(l5, 2), base5=round(5 * base, 2), jump=round(l5 - 5 * base, 2),
                        opp=opp, line=rr and rr["line"], margin=rr and rr["margin"],
                        cover=rr and rr["cover"]))
    for o in out:
        print(o)
    # Mavs ATS in games where Flagg entered as a leap player (state after his previous game)
    lp = [out[i] for i in range(1, len(out)) if out[i - 1]["jump"] >= 5 * war.LEAP_DELTA
          and len(fl[:i]) >= 5 + war.LEAP_MIN_GAMES and out[i]["cover"] is not None]
    w = sum(1 for o in lp if o["cover"] > 0); l = sum(1 for o in lp if o["cover"] < 0)
    print(f"Mavs ATS when Flagg came in as a leap player: {w}-{l}")
    allc = [o for o in out if o["cover"] is not None]
    print(f"Mavs ATS in all Flagg games: {sum(o['cover'] > 0 for o in allc)}-{sum(o['cover'] < 0 for o in allc)}")
    a = ages(SEASONS[-1])
    cur = war.leap_players(games, prior_rate, a)
    print("\nCurrent leap players (last game", max(r["date"] for r in games), "):")
    for r in cur[:10]:
        print(r)
    (HIST / "war_flagg.json").write_text(json.dumps(dict(flagg=out, ats_leap=[w, l], current=cur[:15]), indent=1))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "all"
    if cmd in ("build", "all"):
        build()
    if cmd in ("validate", "all"):
        validate()
    if cmd in ("backtest", "all"):
        backtest()
    if cmd in ("flagg", "all"):
        flagg()
