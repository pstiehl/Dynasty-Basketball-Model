"""pbpstats possession logs (shufinskiy/nba_data) -> per team-game style stats.

Transition possession = possession that ends (shot / turnover / foul) within 8 s
of starting, excluding starts off a timeout / dead ball / made FT inbound pass
after which teams rarely run (those are still counted if <= 8 s from a live ball).
Half-court possession = everything else lasting > 8 s.
Points per possession counts FG makes + made free throws in the possession.
"""
import csv, glob, json, os, re, sys
from collections import defaultdict

csv.field_size_limit(10**9)
D = os.environ.get("NBA_HIST", "nba-hist")
LIVE = ("Steal", "Miss", "Block")       # live-ball starts


def secs(t):
    m, s = t.split(":")
    return int(m) * 60 + float(s)


def team_games(path):
    poss = {}
    teams = defaultdict(set)
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            key = (r["GAMEID"], r["PERIOD"], r["STARTTIME"], r["ENDTIME"], r["OPPONENT"])
            teams[r["GAMEID"]].add(r["OPPONENT"])
            if key in poss:
                continue
            ev = r["EVENTS"] or ""
            ftm = sum(1 for ln in ev.split("\n") if "Free Throw" in ln and not ln.startswith("MISS"))
            pts = 2 * int(r["FG2M"] or 0) + 3 * int(r["FG3M"] or 0) + ftm
            try:
                dur = secs(r["STARTTIME"]) - secs(r["ENDTIME"])
            except Exception:
                continue
            poss[key] = (r["GAMEDATE"], r["STARTTYPE"], dur, pts, int(r["TURNOVERS"] or 0),
                         int(r["FG2A"] or 0) + int(r["FG3A"] or 0))
    out = defaultdict(lambda: defaultdict(float))
    for (gid, per, st, et, opp), (gd, stype, dur, pts, to, fga) in poss.items():
        tm = [t for t in teams[gid] if t != opp]
        if len(tm) != 1:
            continue
        o = out[(gid, tm[0])]
        o["date"] = gd; o["opp"] = opp
        if dur <= 0 and pts == 0 and fga == 0 and to == 0:
            continue
        o["poss"] += 1; o["pts"] += pts; o["to"] += to; o["secs"] += max(dur, 0)
        live = any(k in stype for k in LIVE)
        if live:
            o["live_poss"] += 1
        if dur <= 8 and live:
            o["tr_poss"] += 1; o["tr_pts"] += pts
        elif dur > 8:
            o["hc_poss"] += 1; o["hc_pts"] += pts
        if "Steal" in stype:
            o["steal_starts"] += 1
    return out


if __name__ == "__main__":
    allrows = []
    for p in sorted(glob.glob(f"{D}/pbp/pbpstats_20*.csv")):
        y = int(re.search(r"(\d{4})", os.path.basename(p)).group(1))
        tg = team_games(p)
        for (gid, tm), o in tg.items():
            allrows.append(dict(o, gid=gid, team=tm, season=f"{y}-{str(y + 1)[2:]}"))
        print(os.path.basename(p), len(tg), flush=True)
    json.dump(allrows, open(f"{D}/pbp_team_games.json", "w"))
    print("rows", len(allrows))
