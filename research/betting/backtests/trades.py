"""Midseason trades from box scores -> did acquiring teams cover more after?

A trade = a player who played >= 5 games for team A, then appears for team B in
the same regular season. Team events cluster arrivals within 10 days.
"Upgrade" = the best incoming player scored >= 14 ppg before the trade and the
team took in >= 2 more ppg than it sent out (players who left in the same window
and later played elsewhere). Picks are not in box scores, so "gave up picks"
shows up as incoming value with little outgoing.
"""
import json, os, math, sys
from collections import defaultdict
from datetime import date, datetime, timedelta

H = os.environ.get("NBA_HIST", "nba-hist")
G = json.load(open(f"{H}/games.json"))


def local(iso):
    return (datetime.fromisoformat(iso.replace("Z", "+00:00")) - timedelta(hours=5)).date()


def season_of(d):
    return f"{d.year if d.month >= 10 else d.year - 1}"


# per team-game list with cover, and per-player appearances
TG = defaultdict(list)            # (season, team) -> [dict(date, cover, margin, line, gid, out_names)]
APP = defaultdict(list)           # (season, pid) -> [(date, team, mins, pts, name)]
for g in G:
    d = local(g["date"])
    s = season_of(d)
    for side in ("home", "away"):
        tm = g[side]
        pts, op = (g["hs"], g["as_"]) if side == "home" else (g["as_"], g["hs"])
        line = None if g["hl"] is None else (g["hl"] if side == "home" else -g["hl"])
        box = g["box"].get(tm, {})
        TG[(s, tm)].append(dict(date=d, gid=g["gid"], margin=pts - op, line=line,
                                cover=None if line is None else pts - op + line,
                                opp=g["away" if side == "home" else "home"], home=side == "home",
                                played={pid for pid, (_, m, _) in box.items() if m > 0}))
        for pid, (nm, m, p) in box.items():
            if m > 0:
                APP[(s, pid)].append((d, tm, m, p, nm))
for k in TG:
    TG[k].sort(key=lambda x: x["date"])

moves = []   # (season, pid, name, from, to, last_from_date, first_to_date, ppg_from, mpg_from, gp_from)
for (s, pid), apps in APP.items():
    apps.sort()
    stints = []
    for a in apps:
        if not stints or stints[-1]["team"] != a[1]:
            stints.append(dict(team=a[1], games=[]))
        stints[-1]["games"].append(a)
    for x, y in zip(stints, stints[1:]):
        gp = len(x["games"])
        if gp < 5:
            continue
        moves.append(dict(season=s, pid=pid, name=x["games"][0][4], frm=x["team"], to=y["team"],
                          last_from=x["games"][-1][0], first_to=y["games"][0][0],
                          ppg=sum(g[3] for g in x["games"]) / gp, mpg=sum(g[2] for g in x["games"]) / gp, gp=gp,
                          ppg_to=sum(g[3] for g in y["games"]) / len(y["games"]),
                          mpg_to=sum(g[2] for g in y["games"]) / len(y["games"])))

# team events
events = []
by_team_in = defaultdict(list)
by_team_out = defaultdict(list)
for m in moves:
    by_team_in[(m["season"], m["to"])].append(m)
    by_team_out[(m["season"], m["frm"])].append(m)
for key, ins in by_team_in.items():
    ins.sort(key=lambda m: m["first_to"])
    used = set()
    for m in ins:
        if id(m) in used or m["mpg"] < 15:
            continue
        D = m["first_to"]
        group = [x for x in ins if D <= x["first_to"] <= D + timedelta(days=10)]
        for x in group:
            used.add(id(x))
        outs = [x for x in by_team_out[key] if D - timedelta(days=12) <= x["last_from"] <= D + timedelta(days=3)]
        inc = sum(x["ppg"] for x in group)
        out = sum(x["ppg"] for x in outs)
        best = max(group, key=lambda x: x["ppg"])
        games = TG[key]
        after = [g for g in games if g["date"] >= D]
        before = [g for g in games if g["date"] < D]
        if len(after) < 8 or len(before) < 10:
            continue
        events.append(dict(season=key[0], team=key[1], date=D, best=best["name"], best_ppg=best["ppg"],
                           incoming=[(x["name"], round(x["ppg"], 1), x["frm"]) for x in group],
                           outgoing=[(x["name"], round(x["ppg"], 1), x["to"]) for x in outs],
                           inc=inc, out=out, net=inc - out, after=after, before=before,
                           in_pids={x["pid"] for x in group}))


def rec(gs):
    v = [g["cover"] for g in gs if g["cover"] is not None]
    w = sum(c > 0 for c in v); l = sum(c < 0 for c in v)
    return w, l


def pval(w, l):
    n = w + l
    if not n:
        return 1
    z = (w - n / 2) / math.sqrt(n / 4)
    return 0.5 * math.erfc(z / math.sqrt(2))


def line(label, evs, sl, fade=False, show_seasons=False):
    W = L = 0
    by = defaultdict(lambda: [0, 0])
    mar_b = mar_a = 0; nb = na = 0
    for e in evs:
        w, l = rec(sl(e))
        if fade:
            w, l = l, w
        W += w; L += l
        by[e["season"]][0] += w; by[e["season"]][1] += l
    n = W + L
    s = f"{label:66s} {W:4d}-{L:<4d} {100 * W / n if n else 0:5.1f}%  n={n:4d}  units {W * .909 - L:+6.1f}  p={pval(W, L) if not fade else pval(W, L):.2f}"
    if show_seasons:
        s += "  | " + " ".join(f"{k[2:]}:{v[0]}-{v[1]}" for k, v in sorted(by.items()))
    print(s)
    return W, L


if __name__ == "__main__":
    up = [e for e in events if e["best_ppg"] >= 14 and e["net"] >= 2]
    big = [e for e in up if e["best_ppg"] >= 18]
    sellers = [e for e in events if e["net"] <= -6 and max([o[1] for o in e["outgoing"]] or [0]) >= 14]
    print(f"seasons {sorted({e['season'] for e in events})}  trade events {len(events)}  upgrades {len(up)}  big {len(big)}  sellers {len(sellers)}")
    print("\n== Buyers (got the better player): their ATS")
    line("Before the trade (same season)", up, lambda e: e["before"])
    line("Games 1-10 after", up, lambda e: e["after"][:10], show_seasons=True)
    line("Games 11-25 after", up, lambda e: e["after"][10:25])
    line("Games 26+ after", up, lambda e: e["after"][25:])
    line("All games after", up, lambda e: e["after"], show_seasons=True)
    print()
    line("BIG (18+ ppg in) games 1-10 after", big, lambda e: e["after"][:10])
    line("BIG all after", big, lambda e: e["after"], show_seasons=True)
    line("Buyer was below .500 at trade: all after", [e for e in up if sum(g['margin'] > 0 for g in e['before']) < len(e['before']) / 2], lambda e: e["after"])
    line("Buyer was .500+ at trade: all after", [e for e in up if sum(g['margin'] > 0 for g in e['before']) >= len(e['before']) / 2], lambda e: e["after"])
    line("Deadline-window buyers (Jan 15+), all after", [e for e in up if e['date'].month in (1, 2, 3)], lambda e: e["after"])
    line("Early-season buyers (Nov-Dec), all after", [e for e in up if e['date'].month in (11, 12)], lambda e: e["after"])
    mavsy = [e for e in events if e["inc"] >= 20 and e["net"] >= 8]
    line("Big haul (20+ ppg incoming, net +8): all after", mavsy, lambda e: e["after"], show_seasons=True)
    line("Big haul: games 1-10 after", mavsy, lambda e: e["after"][:10])
    line("Buyers, recent era 2020+: all after", [e for e in up if e["season"] >= "2020"], lambda e: e["after"])
    line("Buyers, 2013-19: all after", [e for e in up if e["season"] < "2020"], lambda e: e["after"])
    line("New guy actually plays (in the lineup) after", up, lambda e: [g for g in e["after"] if g["played"] & e["in_pids"]])
    print("\n== Sellers (gave up the best player): fade them")
    line("Sellers games 1-10 after (bet AGAINST)", sellers, lambda e: e["after"][:10], fade=True)
    line("Sellers all after (bet AGAINST)", sellers, lambda e: e["after"], fade=True)
    print("\n== Margin change (are they better?)")
    for lab, evs in (("buyers", up), ("sellers", sellers)):
        mb = [g["margin"] for e in evs for g in e["before"]]; ma = [g["margin"] for e in evs for g in e["after"]]
        lb = [-g["line"] for e in evs for g in e["before"] if g["line"] is not None]; la = [-g["line"] for e in evs for g in e["after"] if g["line"] is not None]
        print(f"  {lab}: margin {sum(mb)/len(mb):+.1f} -> {sum(ma)/len(ma):+.1f}   market-expected margin {sum(lb)/len(lb):+.1f} -> {sum(la)/len(la):+.1f}")
    json.dump([dict(e, date=e["date"].isoformat(), after=None, before=None, in_pids=list(e["in_pids"])) for e in events],
              open(f"{H}/trade_events.json", "w"), default=str)
