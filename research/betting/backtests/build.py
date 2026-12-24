"""Build team-game rows (pregame info only) from the ESPN cache -> rows.json."""
import glob, json, os, re
from collections import defaultdict

C = os.path.join(os.environ.get("NBA_HIST", "nba-hist"), "cache")
PREF = ["DraftKings", "ESPN BET", "consensus", "Caesars Sportsbook", "teamrankings", "numberfire"]


def _local(iso):  # ESPN dates are UTC; shift to ET calendar day
    from datetime import datetime, timedelta
    return (datetime.fromisoformat(iso.replace("Z", "+00:00")) - timedelta(hours=5)).date().isoformat()


def season_of(d):  # '2023-01-05' -> '2022-23'
    y, m = int(d[:4]), int(d[5:7])
    s = y if m >= 10 else y - 1
    return f"{s}-{str(s + 1)[2:]}"


def home_line(odds, home, away):
    items = [i for i in odds.get("items", []) if "live" not in (i.get("provider", {}).get("name", "").lower())]
    items.sort(key=lambda i: PREF.index(i["provider"]["name"]) if i.get("provider", {}).get("name") in PREF else 99)
    for i in items:
        det = (i.get("details") or "").strip()
        if det.upper() in ("EVEN", "PK", "PICK"):
            return 0.0
        m = re.match(r"^([A-Z]{2,4})\s+(-?\d+(\.\d+)?)$", det)
        if not m:
            continue
        team, x = m.group(1), float(m.group(2))
        if team == home:
            return x
        if team == away:
            return -x
    return None


games = []
for f in glob.glob(f"{C}/sum/*.json"):
    try:
        s = json.load(open(f))
    except Exception:
        continue
    if "header" not in s:
        continue
    gid = os.path.basename(f)[:-5]
    comp = s["header"]["competitions"][0]
    t = {c["homeAway"]: c for c in comp["competitors"]}
    if "home" not in t or not t["home"].get("score"):
        continue
    home, away = t["home"]["team"]["abbreviation"], t["away"]["team"]["abbreviation"]
    try:
        odds = json.load(open(f"{C}/odds/{gid}.json"))
    except Exception:
        odds = {}
    hl = home_line(odds, home, away)
    box = {}
    for tb in s.get("boxscore", {}).get("players", []):
        ab = tb["team"]["abbreviation"]
        st = tb["statistics"][0]
        labels = st.get("labels", [])
        im, ip = labels.index("MIN") if "MIN" in labels else 0, labels.index("PTS") if "PTS" in labels else 1
        pl = {}
        for a in st.get("athletes", []):
            sts = a.get("stats") or []
            try:
                mins = float(sts[im]) if sts and sts[im] not in ("", "--") else 0.0
                pts = float(sts[ip]) if sts and sts[ip] not in ("", "--") else 0.0
            except (ValueError, IndexError):
                mins, pts = 0.0, 0.0
            if a.get("didNotPlay"):
                mins = pts = 0.0
            pl[a["athlete"]["id"]] = (a["athlete"]["displayName"], mins, pts)
        box[ab] = pl
    date = comp["date"][:10]
    games.append(dict(gid=gid, date=comp["date"], home=home, away=away,
                      hs=int(t["home"]["score"]), as_=int(t["away"]["score"]), hl=hl, box=box))

games.sort(key=lambda g: g["date"])
json.dump(games, open(os.path.join(os.environ.get("NBA_HIST", "nba-hist"), "games.json"), "w"))
print("games", len(games), "with line", sum(g["hl"] is not None for g in games))

# team-game sequence per season
seq = defaultdict(list)
for g in games:
    sea = season_of(g["date"][:10])
    for side in ("home", "away"):
        tm = g[side]
        opp = g["away" if side == "home" else "home"]
        pts, opts = (g["hs"], g["as_"]) if side == "home" else (g["as_"], g["hs"])
        line = None if g["hl"] is None else (g["hl"] if side == "home" else -g["hl"])
        seq[(sea, tm)].append(dict(gid=g["gid"], date=g["date"], team=tm, opp=opp, home=side == "home",
                                   margin=pts - opts, line=line,
                                   cover=None if line is None else pts - opts + line,
                                   players=g["box"].get(tm, {})))

rows = []
for (sea, tm), gl in seq.items():
    names, mins_hist = {}, defaultdict(list)  # pid -> list of mins per team game (0 if absent)
    pts_hist = defaultdict(list)
    for i, g in enumerate(gl):
        # ---- pregame features from games 0..i-1
        if i >= 10:
            n = i
            regs = []
            for pid, mh in mins_hist.items():
                played = [m for m in mh if m > 0]
                if not played:
                    continue
                mpg = sum(played) / len(played)
                ppg = sum(p for p, m in zip(pts_hist[pid], mh) if m > 0) / len(played)
                share = len(played) / n
                if mpg >= 24 and share >= 0.4:
                    streak = 0
                    for m in reversed(mh):
                        if m > 0:
                            break
                        streak += 1
                    regs.append(dict(pid=pid, name=names[pid], mpg=mpg, ppg=ppg, streak=streak))
            # Phil's handoff definition (absences.py): mpg>=20, played >=50% of
            # team games, appeared in one of the last 10 team games.
            n_out20 = 0
            min_out20 = 0.0
            for pid, mh in mins_hist.items():
                played = [m for m in mh if m > 0]
                if not played:
                    continue
                mpg = sum(played) / len(played)
                if mpg >= 20 and len(played) / n >= 0.5 and any(m > 0 for m in mh[-10:]):
                    if pid not in {p for p, (_, m, _) in g["players"].items() if m > 0}:
                        n_out20 += 1
                        min_out20 += mpg
            team_ppg_rank = sorted(regs, key=lambda r: -r["ppg"])
            top2 = {r["pid"] for r in team_ppg_rank[:2]}
            played_now = {pid for pid, (_, m, _) in g["players"].items() if m > 0}
            out = [dict(r, top2=r["pid"] in top2) for r in regs if r["pid"] not in played_now and r["streak"] < 40]
            prev = gl[:i]
            rec = {}
            for N in (3, 4, 5, 7, 10):
                last = [p for p in prev[-N:] if p["cover"] is not None]
                rec[N] = dict(
                    covers=sum(p["cover"] > 0 for p in last), n=len(last),
                    avg_cover=sum(p["cover"] for p in last) / len(last) if last else None,
                    wins=sum(p["margin"] > 0 for p in prev[-N:]),
                    avg_margin=sum(p["margin"] for p in prev[-N:]) / N,
                )
            season_cover = [p["cover"] for p in prev if p["cover"] is not None]
            from datetime import date as _d
            b2b = bool(prev) and (_d.fromisoformat(_local(g["date"])) - _d.fromisoformat(_local(prev[-1]["date"]))).days == 1
            rows.append(dict(season=sea, gid=g["gid"], date=g["date"][:10], team=tm, opp=g["opp"], home=g["home"],
                             line=g["line"], cover=g["cover"], margin=g["margin"], gnum=i, b2b=b2b,
                             out=out, rec=rec, n_out20=n_out20, min_out20=round(min_out20, 1),
                             season_avg_cover=sum(season_cover) / len(season_cover) if season_cover else 0,
                             season_avg_margin=sum(p["margin"] for p in prev) / len(prev)))
        # ---- update history with game i
        seen = set()
        for pid, (nm, m, p) in g["players"].items():
            if pid not in mins_hist:
                mins_hist[pid] = [0.0] * i
                pts_hist[pid] = [0.0] * i
            names[pid] = nm
            mins_hist[pid].append(m)
            pts_hist[pid].append(p)
            seen.add(pid)
        for pid in mins_hist:
            if pid not in seen:
                mins_hist[pid].append(0.0)
                pts_hist[pid].append(0.0)

# opponent features join
idx = {(r["gid"], r["team"]): r for r in rows}
for r in rows:
    o = idx.get((r["gid"], r["opp"]))
    r["opp_out"] = len(o["out"]) if o else None
    r["opp_b2b"] = o["b2b"] if o else None
    r["opp_n_out20"] = o["n_out20"] if o else None
json.dump(rows, open(os.path.join(os.environ.get("NBA_HIST", "nba-hist"), "rows.json"), "w"))
print("rows", len(rows))
