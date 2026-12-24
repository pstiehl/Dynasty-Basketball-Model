"""Fade depleted teams (HANDOFF §7 watch list): bet AGAINST a team missing 4+ regulars.
Regular = handoff definition: >= 20 mpg, played >= 50% of team games, appeared in last 10."""
import json, os, math
from collections import defaultdict

R = json.load(open(os.path.join(os.environ.get("NBA_HIST", "nba-hist"), "rows.json")))
R = [r for r in R if r["line"] is not None and r["cover"] is not None]


def pval(w, l):
    n = w + l
    z = (w - n / 2) / math.sqrt(n / 4) if n else 0
    return 0.5 * math.erfc(z / math.sqrt(2))


def fade(label, sel, seasons=False, out=None):
    games = defaultdict(list)
    for r in sel:
        games[r["gid"]].append(r)
    w = l = 0
    by = defaultdict(lambda: [0, 0])
    covs = []
    for gid, rs in games.items():
        if len(rs) > 1:
            continue
        r = rs[0]
        c = -r["cover"]
        covs.append(r["cover"])
        if c > 0:
            w += 1; by[r["season"]][0] += 1
        elif c < 0:
            l += 1; by[r["season"]][1] += 1
    n = w + l
    mc = sum(covs) / len(covs) if covs else 0
    s = f"{label:62s} {w:4d}-{l:<4d} {100 * w / n if n else 0:5.1f}%  n={n:4d}  u {w * .909 - l:+6.1f}  p={pval(w, l):.3f}  depleted team avg cover {mc:+.2f}"
    if seasons:
        s += "\n     " + "  ".join(f"{k[2:]}:{v[0]}-{v[1]}" for k, v in sorted(by.items(), key=lambda kv: kv[0]))
    print(s)
    if out is not None:
        out[label] = dict(w=w, l=l, pct=round(100 * w / n, 1) if n else None, n=n, avg_cover=round(mc, 2))
    return w, l


seas = sorted({r["season"] for r in R})
print("seasons", seas[0], "->", seas[-1], " team-games", len(R))
res = {}
for k in (2, 3, 4, 5):
    fade(f"fade team missing {k}+ regulars", [r for r in R if r["n_out20"] >= k], out=res)
fade("fade 4+ out, opponent missing 0-1", [r for r in R if r["n_out20"] >= 4 and (r["opp_n_out20"] or 0) <= 1], out=res)
fade("fade 4+ out, opponent missing 0-2", [r for r in R if r["n_out20"] >= 4 and (r["opp_n_out20"] or 0) <= 2], out=res)
fade("fade 3+ out, opponent missing 0", [r for r in R if r["n_out20"] >= 3 and (r["opp_n_out20"] or 0) == 0], out=res)
fade("fade 80+ regular minutes out", [r for r in R if r["min_out20"] >= 80], out=res)
fade("fade 100+ regular minutes out", [r for r in R if r["min_out20"] >= 100], out=res)
print()
fade("MAIN: fade 4+ regulars out", [r for r in R if r["n_out20"] >= 4], seasons=True)
fade("  depleted team is the underdog", [r for r in R if r["n_out20"] >= 4 and r["line"] > 0])
fade("  depleted team is the favorite", [r for r in R if r["n_out20"] >= 4 and r["line"] < 0])
fade("  depleted team at home", [r for r in R if r["n_out20"] >= 4 and r["home"]])
fade("  depleted team away", [r for r in R if r["n_out20"] >= 4 and not r["home"]])
fade("  after Mar 1 (tanking/rest season)", [r for r in R if r["n_out20"] >= 4 and r["date"][5:7] in ("03", "04")])
fade("  before Mar 1", [r for r in R if r["n_out20"] >= 4 and r["date"][5:7] not in ("03", "04")])
fade("  excluding 2019-20 bubble/2020-21 covid", [r for r in R if r["n_out20"] >= 4 and r["season"] not in ("2019-20", "2020-21")])
old = [r for r in R if r["season"] < "2020-21"]; new = [r for r in R if r["season"] >= "2020-21"]
fade("  2013-14 .. 2019-20", [r for r in old if r["n_out20"] >= 4])
fade("  2020-21 .. now", [r for r in new if r["n_out20"] >= 4])
json.dump(res, open(os.path.join(os.environ.get("NBA_HIST", "nba-hist"), "depleted_res.json"), "w"))
