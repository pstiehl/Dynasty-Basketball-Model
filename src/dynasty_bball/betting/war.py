"""Per-game WAR (Basketball-Reference definition) from NBA box scores.

No public source publishes a per-game WAR history (538 RAPTOR, hoopR's
player-impact table and Basketball-Reference are all season-level; DARKO only
has scattered dated snapshots), so this builds one:

* Box Plus/Minus 2.0, as published at basketball-reference.com/about/bpm2.html
  (Daniel Myers): regression coefficients that vary with the player's
  estimated position and offensive role, the team shooting-context points
  adjustment, the position / role constants, and a per-game team adjustment
  so the minutes-weighted player sum equals the team's rating for that game.
* VORP per game = (BPM + 2.0) * share of team minutes / 82
  (sums to bbref's season VORP = (BPM + 2) * %poss * games/82),
  WAR = 2.7 * VORP.

Input: NBA Stats ``playergamelogs`` and ``teamgamelogs`` (regular season,
base, totals) rows, as mirrored daily on GitHub by
sportsdataverse/hoopR-nba-stats-raw (CC-BY-4.0). Stdlib only.

Team target per game (pre-game information only, so a past game's value
never depends on later games): Q + NR/2 + 0.175 * avg_lead, where
Q = average of the two teams' season-to-date net ratings before the game
(shrunk n/(n+10); prior season's final net rating fills in early), NR = the
game's net rating (points per 100 possessions), avg_lead ~ margin / 2.
bbref uses the players' full-season BPMs for Q; that peeks at later games, so
it is replaced by the pre-game team rating here.
"""
from __future__ import annotations

from collections import defaultdict

# BPM 2.0 coefficients: (position 1 value, position 5 value)
POS_COEF = {
    "ast": (0.580, 1.034), "tov": (-0.964, -0.964), "oreb": (0.613, 0.181),
    "dreb": (0.116, 0.181), "stl": (1.369, 1.008), "blk": (1.327, 0.703),
    "pf": (-0.367, -0.367),
}
ROLE_COEF = {"fga": (-0.560, -0.780), "fta": (-0.246, -0.343)}
C_PTS, C_3PM = 0.860, 0.389
POS_CONST_1 = -0.818        # at position 1, linear to 0 at position 3, 0 above
ROLE_CONST_5 = 2.774        # -2.774 at role 1, 0 at 3, +2.774 at 5
BASE_PTS_PER_TSA = 1.0      # regression baseline (2017 LeBron: 34.9 -> 30.4 pts/100 on CLE 1.16)
LISTED = {"G": 1.5, "G-F": 2.5, "F-G": 3.0, "F": 3.5, "F-C": 4.0, "C-F": 4.5, "C": 5.0}
REPL, WAR_PER_VORP, LEAD_EFFECT = -2.0, 2.7, 0.35

STATS = ("min", "pts", "fgm", "fga", "fg3m", "fta", "ftm", "oreb", "dreb", "ast", "tov", "stl", "blk", "pf")


def rows_from_nba(payload: dict) -> list[dict]:
    """NBA Stats resultSets payload -> list of lower-case dicts."""
    rs = payload["resultSets"][0]
    h = [c.lower() for c in rs["headers"]]
    return [dict(zip(h, r)) for r in rs["rowSet"]]


def _lerp(pair, x):
    a, b = pair
    return a + (b - a) * (min(max(x, 1.0), 5.0) - 1.0) / 4.0


def _poss(t: dict, o: dict) -> float:
    def one(x, y):
        return x["fga"] + 0.4 * x["fta"] - 1.07 * (x["oreb"] / max(x["oreb"] + y["dreb"], 1)) * (x["fga"] - x["fgm"]) + x["tov"]
    return 0.5 * (one(t, o) + one(o, t))


def _normalize(vals: dict, mins: dict, target=3.0):
    """Shift raw values so the minutes-weighted team mean is ``target`` (clipped 1..5)."""
    tot = sum(mins.values()) or 1.0
    shift = 0.0
    for _ in range(30):
        cur = sum(min(max(v + shift, 1.0), 5.0) * mins[k] for k, v in vals.items()) / tot
        if abs(cur - target) < 1e-4:
            break
        shift += target - cur
    return {k: min(max(v + shift, 1.0), 5.0) for k, v in vals.items()}


def season_roles(players: list[dict], listed: dict | None = None) -> dict:
    """Estimated position and offensive role per (player_id, team), from the season so far.

    players: game rows (lower-case keys incl. player_id, team_abbreviation, game_id).
    Returns {(pid, team): (position, role)}.
    """
    listed = listed or {}
    tot = defaultdict(lambda: defaultdict(float))     # (pid, team) -> stat sums
    team_tot = defaultdict(lambda: defaultdict(float))
    for r in players:
        k = (r["player_id"], r["team_abbreviation"])
        m = r.get("min") or 0.0
        if m <= 0:
            continue
        for s in STATS:
            tot[k][s] += r.get(s) or 0.0
        tot[k]["reb"] += (r.get("oreb") or 0) + (r.get("dreb") or 0)
    for k, v in tot.items():
        for s, x in v.items():
            team_tot[k[1]][s] += x
    pos_raw, role_raw, mins = defaultdict(dict), defaultdict(dict), defaultdict(dict)
    for (pid, team), v in tot.items():
        tt = team_tot[team]
        share = v["min"] / (tt["min"] / 5.0) if tt["min"] else 0.0
        if share <= 0:
            continue

        def pct(s):
            return v[s] / (tt[s] * share) if tt[s] else 0.0
        p = 2.130 + 8.668 * pct("reb") - 2.486 * pct("stl") + 0.992 * pct("pf") - 3.536 * pct("ast") + 1.667 * pct("blk")
        lp = LISTED.get(listed.get(pid) or "", 3.0)
        p = (p * v["min"] + lp * 50) / (v["min"] + 50)
        # offensive role: threshold points = points above (team pts/TSA - 0.33) per TSA
        t_tsa = tt["fga"] + 0.44 * tt["fta"]
        thr = (tt["pts"] / t_tsa - 0.33) if t_tsa else 0.0
        my_thr = v["pts"] - thr * (v["fga"] + 0.44 * v["fta"])
        team_thr = tt["pts"] - thr * t_tsa
        pct_thr = my_thr / (team_thr * share) if team_thr else 0.0
        role = 6.00 - 6.642 * pct("ast") - 8.544 * pct_thr
        role = (role * v["min"] + 4.0 * 50) / (v["min"] + 50)
        pos_raw[team][pid], role_raw[team][pid], mins[team][pid] = p, role, v["min"]
    out = {}
    for team in pos_raw:
        pn = _normalize(pos_raw[team], mins[team])
        rn = _normalize(role_raw[team], mins[team])
        for pid in pn:
            out[(pid, team)] = (pn[pid], rn[pid])
    return out


def raw_bpm(p: dict, pos: float, role: float, team_poss: float, team_min: float, tm_pts_per_tsa: float) -> float:
    """Raw BPM for one player-game (stats translated to per 100 team possessions on court)."""
    m = p.get("min") or 0.0
    if m <= 0 or team_poss <= 0:
        return 0.0
    f = 100.0 / (team_poss * m / (team_min / 5.0))
    g = lambda s: (p.get(s) or 0.0) * f  # noqa: E731
    tsa = g("fga") + 0.44 * g("fta")
    adj_pts = g("pts") + tsa * (BASE_PTS_PER_TSA - tm_pts_per_tsa)
    v = C_PTS * adj_pts + C_3PM * g("fg3m")
    for s, pair in POS_COEF.items():
        v += _lerp(pair, pos) * g(s)
    for s, pair in ROLE_COEF.items():
        v += _lerp(pair, role) * g(s)
    v += POS_CONST_1 * (3.0 - min(max(pos, 1.0), 3.0)) / 2.0
    v += ROLE_CONST_5 * (min(max(role, 1.0), 5.0) - 3.0) / 2.0
    return v


def game_war(players: list[dict], teams: list[dict], roles: dict, prior_nr: dict | None = None,
             shrink: float = 10.0) -> list[dict]:
    """Per player-game BPM / VORP / WAR for one season.

    players / teams: lower-case game-log rows for the season. roles: season_roles().
    prior_nr: {team: last season's net rating} to seed early-season team quality.
    Returns one dict per player-game with pid, name, team, game_id, date, min, bpm, vorp, war.
    """
    prior_nr = prior_nr or {}
    by_game = defaultdict(dict)
    for t in teams:
        by_game[t["game_id"]][t["team_abbreviation"]] = t
    pl_by = defaultdict(list)
    for r in players:
        pl_by[(r["game_id"], r["team_abbreviation"])].append(r)
    nr_hist = defaultdict(list)         # team -> net ratings of games so far (in date order)
    out = []
    for gid in sorted(by_game, key=lambda g: (str(next(iter(by_game[g].values()))["game_date"]), g)):
        tm = by_game[gid]
        if len(tm) != 2:
            continue
        (a, ta), (b, tb) = tm.items()
        poss = _poss(ta, tb)
        if poss <= 0:
            continue
        quality = {}
        for t in (a, b):
            h = nr_hist[t]
            n = len(h)
            cur = sum(h) / n if n else 0.0
            quality[t] = (cur * n + prior_nr.get(t, 0.0) * 0.5 * shrink) / (n + shrink)
        q = 0.5 * (quality[a] + quality[b])
        for t, tt, ot in ((a, ta, tb), (b, tb, ta)):
            rows = [r for r in pl_by[(gid, t)] if (r.get("min") or 0) > 0]
            team_min = sum(r["min"] for r in rows) or 240.0
            tsa = tt["fga"] + 0.44 * tt["fta"]
            ppt = tt["pts"] / tsa if tsa else 1.0
            nr = 100.0 * (tt["pts"] - ot["pts"]) / poss
            margin = tt["pts"] - ot["pts"]
            target = q + nr / 2.0 + (LEAD_EFFECT / 2.0) * (margin / 2.0)
            raws = []
            for r in rows:
                pos, role = roles.get((r["player_id"], t), (3.0, 4.0))
                share = r["min"] / (team_min / 5.0)
                raws.append((r, raw_bpm(r, pos, role, poss, team_min, ppt), share))
            tot_share = sum(s for _, _, s in raws) or 5.0
            c = (target - sum(v * s for _, v, s in raws)) / tot_share
            for r, v, s in raws:
                bpm = v + c
                vorp = (bpm - REPL) * s / 82.0
                out.append(dict(pid=r["player_id"], name=r.get("player_name"), team=t, game_id=gid,
                                date=str(r["game_date"])[:10], min=round(r["min"], 2),
                                bpm=round(bpm, 3), vorp=round(vorp, 5), war=round(WAR_PER_VORP * vorp, 5)))
        for t, tt, ot in ((a, ta, tb), (b, tb, ta)):
            nr_hist[t].append(100.0 * (tt["pts"] - ot["pts"]) / poss)
    return out


def season_net(teams: list[dict]) -> dict:
    by_game = defaultdict(dict)
    for t in teams:
        by_game[t["game_id"]][t["team_abbreviation"]] = t
    acc = defaultdict(lambda: [0.0, 0.0])
    for tm in by_game.values():
        if len(tm) != 2:
            continue
        (a, ta), (b, tb) = tm.items()
        p = _poss(ta, tb)
        for t, x, y in ((a, ta, tb), (b, tb, ta)):
            acc[t][0] += x["pts"] - y["pts"]
            acc[t][1] += p
    return {t: 100.0 * d / p for t, (d, p) in acc.items() if p}


# ---------------------------------------------------------------- leap players

LEAP_MIN_MPG = 20.0       # last-5 minutes per game
LEAP_MIN_GAMES = 10       # season games before the last 5, for a baseline
LEAP_DELTA = 0.10         # last-5 WAR per game minus baseline WAR per game
PRIOR_K = 10.0            # prior-season games of weight in the baseline


def leap_players(games: list[dict], prior_rate: dict | None = None, ages: dict | None = None,
                 n: int = 5, min_mpg: float = LEAP_MIN_MPG, delta: float = LEAP_DELTA) -> list[dict]:
    """Players whose WAR over their last ``n`` games jumped above their own baseline.

    games: game_war() rows for ONE season, only games already played (pre-game view).
    prior_rate: {pid: last season's WAR per game}. Baseline = season-to-date WAR/g
    over the games before the last n, blended with PRIOR_K games of last season.
    Returns rows sorted by jump (desc) with team = the player's latest team.
    """
    prior_rate = prior_rate or {}
    ages = ages or {}
    by_p = defaultdict(list)
    for g in games:
        by_p[g["pid"]].append(g)
    out = []
    for pid, gs in by_p.items():
        gs.sort(key=lambda g: (g["date"], g["game_id"]))
        if len(gs) < n + LEAP_MIN_GAMES:
            continue
        last, before = gs[-n:], gs[:-n]
        mpg = sum(g["min"] for g in last) / n
        if mpg < min_mpg:
            continue
        l5 = sum(g["war"] for g in last) / n
        s_rate = sum(g["war"] for g in before) / len(before)
        pr = prior_rate.get(pid)
        base = s_rate if pr is None else (s_rate * len(before) + pr * PRIOR_K) / (len(before) + PRIOR_K)
        jump = l5 - base
        if jump < delta:
            continue
        mw = sum(g["min"] for g in last) or 1.0
        out.append(dict(pid=pid, name=gs[-1]["name"], team=gs[-1]["team"], age=ages.get(pid),
                        l5_war=round(l5 * n, 2), base_war=round(base * n, 2), jump=round(jump * n, 2),
                        l5_bpm=round(sum(g["bpm"] * g["min"] for g in last) / mw, 1),
                        base_bpm=round(sum(g["bpm"] * g["min"] for g in before) / (sum(g["min"] for g in before) or 1), 1),
                        l5_mpg=round(mpg, 1), last_date=gs[-1]["date"]))
    return sorted(out, key=lambda r: -r["jump"])


# ---------------------------------------------------------------- live (Betting page)

RAW_URL = "https://raw.githubusercontent.com/sportsdataverse/hoopR-nba-stats-raw/main/nba_stats/json"


def season_end(d) -> int:
    return d.year + 1 if d.month >= 8 else d.year


def _get(client, path: str) -> list[dict]:
    r = client.get(f"{RAW_URL}/{path}", timeout=60)
    r.raise_for_status()
    rows = rows_from_nba(r.json())
    for x in rows:
        if "game_date" in x:
            x["game_date"] = str(x["game_date"])[:10]
    return rows


def current_leaps(client, today) -> dict[str, list[dict]]:
    """Leap players per team (NBA tricode) from games before ``today``.

    Four small files from the hoopR GitHub mirror (updated daily; ~14 MB, a few
    seconds). Only players who played their team's most recent game count.
    """
    y = season_end(today)
    cut = today.isoformat()
    pl = [r for r in _get(client, f"playergamelogs/{y}/regular-season_base_totals.json") if r["game_date"] < cut]
    tm = [r for r in _get(client, f"teamgamelogs/{y}/regular-season_base_totals.json") if r["game_date"] < cut]
    if not pl:
        return {}
    pl0 = _get(client, f"playergamelogs/{y - 1}/regular-season_base_totals.json")
    tm0 = _get(client, f"teamgamelogs/{y - 1}/regular-season_base_totals.json")
    try:
        ages = {r["player_id"]: r["age"] for r in _get(client, f"leaguedashplayerbiostats/{y}/regular-season_totals.json")}
    except Exception:  # noqa: BLE001
        ages = {}
    prev = game_war(pl0, tm0, season_roles(pl0))
    acc = defaultdict(lambda: [0.0, 0])
    for r in prev:
        acc[r["pid"]][0] += r["war"]
        acc[r["pid"]][1] += 1
    prior_rate = {p: w / k for p, (w, k) in acc.items() if k >= 20}
    games = game_war(pl, tm, season_roles(pl), season_net(tm0))
    team_last = defaultdict(str)
    for g in games:
        team_last[g["team"]] = max(team_last[g["team"]], g["date"])
    out = defaultdict(list)
    for r in leap_players(games, prior_rate, ages):
        if r["last_date"] == team_last[r["team"]]:
            out[r["team"]].append(r)
    return dict(out)
