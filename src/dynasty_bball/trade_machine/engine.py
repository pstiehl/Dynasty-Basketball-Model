"""Generate hypothetical deadline trades and score how likely each one is.

A likely trade (Phil's spec): a struggling team near the deadline, with a
good player near the end of his contract, who would help a contender that
is missing production at his position, and the contracts/picks work.

Score = 100 × Σ weight·component, every component in [0, 1]:

    seller      0.25  how motivated the selling team is (record, seed, form, point diff)
    fit         0.20  buyer's need at the player's position + size of the upgrade
    contract    0.15  expiring (1.0) / one more year (0.55)
    buzz        0.15  rumor-feed mentions + curated trade-candidate boards
    salary      0.10  passes matching cleanly with few filler players, no new tax bill
    deadline    0.10  proximity to Feb 11, 2027 (stronger for expiring deals)
    assets      0.05  buyer has the picks the deal needs

Each component is monotonic in its inputs, so the total is too.
"""
from __future__ import annotations

import itertools
import json
import re
import unicodedata
from datetime import date
from pathlib import Path

from . import cba

DATA_DIR = Path("data/trade_machine")

WEIGHTS = {
    "seller": 0.25, "fit": 0.20, "contract": 0.15, "buzz": 0.15,
    "salary": 0.10, "deadline": 0.10, "assets": 0.05,
}
COMPONENT_LABELS = {
    "seller": "Seller motivation", "fit": "Fit / need", "contract": "Contract expiring",
    "buzz": "Rumor buzz", "salary": "Salary works", "deadline": "Deadline proximity",
    "assets": "Pick assets",
}
SLOTS = {"G": 2, "F": 2, "C": 1}
BUCKET_LABEL = {"G": "guard", "F": "forward", "C": "center"}
REPLACEMENT_GMSC = 4.0
MIN_SALARY_TRADE = 2_500_000      # ignore min-contract guys as headliners


# --------------------------------------------------------------------------- utils
def _load(name: str, data_dir: Path) -> dict:
    try:
        return json.loads((data_dir / name).read_text(encoding="utf-8"))
    except Exception:
        return {}


def load_inputs(data_dir: Path = DATA_DIR) -> dict:
    return {k: _load(f"{k}.json", data_dir) for k in (
        "teams", "standings", "player_stats", "rumors", "rumor_boards",
        "picks", "contracts_github")}


def canon(name: str) -> str:
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z ]", "", s.lower().replace("-", " "))
    s = re.sub(r"\b(jr|sr|ii|iii|iv)\b", "", s)
    return re.sub(r"\s+", " ", s).strip()


def bucket(pos: str) -> str:
    p = (pos or "").upper()
    if p in ("C", "FC"):
        return "C"
    if p in ("PG", "SG", "G", "GF"):
        return "G"
    return "F"


def clip(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def game_score(s: dict) -> float:
    """Hollinger Game Score per game from ESPN per-game box stats.

    GmSc = PTS + 0.4 FGM − 0.7 FGA − 0.4 (FTA − FTM) + 0.7 ORB + 0.3 DRB
           + STL + 0.7 AST + 0.7 BLK − 0.4 PF − TOV
    ESPN's public feed has total rebounds only, so 0.7·ORB + 0.3·DRB is
    approximated as 0.4·REB (league ORB share ≈ 25%).
    """
    g = lambda k: float(s.get(k) or 0.0)  # noqa: E731
    return (g("pts") + 0.4 * g("fgm") - 0.7 * g("fga") - 0.4 * (g("fta") - g("ftm"))
            + 0.4 * g("reb") + g("stl") + 0.7 * g("ast") + 0.7 * g("blk")
            - 0.4 * g("pf") - g("tov"))


def _m(x: float) -> str:
    return f"${x / 1e6:.1f}M"


# --------------------------------------------------------------------------- players
def build_league(inputs: dict, model_values: dict | None = None) -> dict:
    """Return {abbr: team dict with players, payroll, needs, standing}."""
    stats = (inputs.get("player_stats") or {}).get("players") or {}
    gh = inputs.get("contracts_github") or {}
    gh_sal = gh.get("salary_by_espn_id") or {}
    bref = {canon(k): v for k, v in (gh.get("bref_by_name") or {}).items()}
    standings = (inputs.get("standings") or {}).get("teams") or {}
    model_values = {canon(k): v for k, v in (model_values or {}).items()}

    league: dict[str, dict] = {}
    all_gmsc = []
    for t in (inputs.get("teams") or {}).get("teams") or []:
        players = []
        for p in t.get("players") or []:
            s = stats.get(p["id"]) or {}
            br = bref.get(canon(p["name"])) or {}
            salary = p.get("salary") or (gh_sal.get(p["id"]) or {}).get("salary") or br.get("salary")
            years = br.get("years") or p.get("years")
            gp = float(s.get("gp") or 0)
            gs = game_score(s) if gp else 0.0
            rec = {
                "id": p["id"], "name": p["name"], "pos": p.get("pos") or s.get("pos") or "",
                "bucket": bucket(p.get("pos") or s.get("pos")),
                "age": p.get("age"),
                "salary": int(salary) if salary else 0,
                "years": int(years) if years else None,
                "restricted": bool(p.get("restricted")),
                "injury": p.get("injury"),
                "gp": int(gp), "min": float(s.get("min") or 0),
                "pts": s.get("pts"), "reb": s.get("reb"), "ast": s.get("ast"),
                "gmsc": round(gs, 2),
                "model": model_values.get(canon(p["name"])),
            }
            players.append(rec)
            if gp >= 5 and rec["min"] >= 10:
                all_gmsc.append(gs)
        league[t["abbr"]] = {
            "abbr": t["abbr"], "name": t.get("name") or t["abbr"],
            "players": players,
            "payroll": sum(p["salary"] for p in players),
            "standing": standings.get(t["abbr"]) or {},
        }

    # value = Game Score percentile among rotation players (0-100), blended
    # 75/25 with the dynasty model's score when the model knows the player.
    all_gmsc.sort()
    n = len(all_gmsc) or 1

    def pct(x):
        lo, hi = 0, len(all_gmsc)
        while lo < hi:
            mid = (lo + hi) // 2
            if all_gmsc[mid] <= x:
                lo = mid + 1
            else:
                hi = mid
        return 100.0 * lo / n

    for team in league.values():
        for p in team["players"]:
            v = pct(p["gmsc"]) if p["gp"] >= 5 and p["min"] >= 10 else min(30.0, pct(p["gmsc"]))
            if p["model"] is not None:
                v = 0.75 * v + 0.25 * float(p["model"])
            p["value"] = round(v, 1)
        team["players"].sort(key=lambda p: -p["value"])
        team["tier"] = cba.apron_tier(team["payroll"])
    _team_needs(league)
    return league


def _team_needs(league: dict) -> None:
    """Positional strength = mean Game Score of the top-k healthy players
    in each bucket (k = starter slots: 2 G, 2 F, 1 C); need = league z-score
    of weakness, mapped to [0, 1]."""
    strength: dict[str, dict] = {}
    for abbr, t in league.items():
        st = {}
        for b, k in SLOTS.items():
            pool = sorted((p["gmsc"] for p in t["players"]
                           if p["bucket"] == b and p["injury"] != "Out" and p["gp"] >= 3),
                          reverse=True)[:k]
            pool += [REPLACEMENT_GMSC] * (k - len(pool))
            st[b] = sum(pool) / k
            t.setdefault("starter_floor", {})[b] = min(pool)
        strength[abbr] = st
    for b in SLOTS:
        vals = [strength[a][b] for a in league]
        mu = sum(vals) / len(vals)
        sd = (sum((v - mu) ** 2 for v in vals) / len(vals)) ** 0.5 or 1.0
        ranked = sorted(league, key=lambda a: strength[a][b])   # weakest first
        for a in league:
            z = (mu - strength[a][b]) / sd
            league[a].setdefault("need", {})[b] = round(clip((z + 1.5) / 3.0), 3)
            league[a].setdefault("strength", {})[b] = round(strength[a][b], 2)
            league[a].setdefault("pos_rank", {})[b] = 30 - ranked.index(a)  # 1 = best
    for t in league.values():
        t["weakest"] = max(t["need"], key=lambda b: t["need"][b])


# --------------------------------------------------------------------------- team profiles
def seller_motivation(st: dict) -> float:
    """0-1: bad record, below the play-in, losing lately, bad point diff."""
    if not st:
        return 0.0
    games = (st.get("w", 0) + st.get("l", 0)) or 1
    pct = st.get("w", 0) / games
    seed = st.get("seed", 15)
    seed_c = 1.0 if seed >= 11 else 0.55 if seed >= 9 else 0.25 if seed >= 7 else 0.0
    l10 = (st.get("l10w", 0) + st.get("l10l", 0)) or 1
    form = st.get("l10l", 0) / l10
    diff = clip(-float(st.get("diff", 0.0)) / 12.0)
    return round(0.35 * clip((0.60 - pct) / 0.40) + 0.30 * seed_c + 0.15 * form + 0.20 * diff, 3)


def contention(st: dict) -> float:
    """0-1: how much a team is a buyer (seed + record)."""
    if not st:
        return 0.0
    seed = st.get("seed", 15)
    if seed > 10:
        return 0.0
    games = (st.get("w", 0) + st.get("l", 0)) or 1
    pct = st.get("w", 0) / games
    seed_c = 1.0 - 0.06 * (seed - 1) if seed <= 6 else 0.55 if seed <= 8 else 0.35
    return round(clip(0.7 * seed_c + 0.3 * clip((pct - 0.40) / 0.35)), 3)


def contract_score(years: int | None) -> float:
    if years is None:
        return 0.3
    return 1.0 if years <= 1 else 0.55 if years == 2 else 0.15


def deadline_score(days: int, years: int | None) -> float:
    prox = clip(1.0 - days / 90.0)
    return round(prox * (1.0 if (years or 9) <= 1 else 0.6), 3)


def fit_score(need: float, player_gmsc: float, buyer_floor: float) -> float:
    upgrade = clip((player_gmsc - buyer_floor) / 8.0 + 0.5)
    return round(0.6 * need + 0.4 * upgrade, 3)


def buzz_score(mentions: int, on_board: bool, co_mentions: int = 0) -> float:
    return round(clip((mentions + 3 * int(on_board) + 2 * co_mentions) / 8.0), 3)


def salary_score(n_filler: int, crosses_tax: bool, over_apron: bool) -> float:
    s = 1.0 - 0.12 * max(0, n_filler - 1) - (0.2 if crosses_tax else 0.0) - (0.1 if over_apron else 0.0)
    return round(clip(s), 3)


def assets_score(pick_capital: int, needs_first: bool) -> float:
    if not needs_first:
        return round(0.6 + 0.4 * pick_capital / 3, 3)
    return round(0.15 + 0.85 * pick_capital / 3, 3)


def likelihood_raw(components: dict) -> float:
    return 100.0 * sum(WEIGHTS[k] * clip(components.get(k, 0.0)) for k in WEIGHTS)


def likelihood(components: dict) -> int:
    return int(round(likelihood_raw(components)))


# --------------------------------------------------------------------------- rumors
TEAM_WORDS = {
    "ATL": "Hawks", "BOS": "Celtics", "BKN": "Nets", "CHA": "Hornets", "CHI": "Bulls",
    "CLE": "Cavaliers", "DAL": "Mavericks", "DEN": "Nuggets", "DET": "Pistons",
    "GSW": "Warriors", "HOU": "Rockets", "IND": "Pacers", "LAC": "Clippers", "LAL": "Lakers",
    "MEM": "Grizzlies", "MIA": "Heat", "MIL": "Bucks", "MIN": "Timberwolves",
    "NOP": "Pelicans", "NYK": "Knicks", "OKC": "Thunder", "ORL": "Magic", "PHI": "76ers",
    "PHX": "Suns", "POR": "Trail Blazers", "SAC": "Kings", "SAS": "Spurs", "TOR": "Raptors",
    "UTA": "Jazz", "WAS": "Wizards",
}


def rumor_index(inputs: dict) -> tuple[list[str], set[str]]:
    items = (inputs.get("rumors") or {}).get("items") or []
    texts = [canon(f"{i.get('title', '')} {i.get('summary', '')}") for i in items]
    board = set()
    for b in (inputs.get("rumor_boards") or {}).get("boards") or []:
        for names in (b.get("players_by_team") or {}).values():
            board.update(canon(n) for n in names)
    return texts, board


def mentions(name: str, texts: list[str], team_word: str | None = None) -> tuple[int, int]:
    c = canon(name)
    if not c:
        return 0, 0
    pat = re.compile(rf"\b{re.escape(c)}\b")
    tw = canon(team_word) if team_word else None
    hit = co = 0
    for t in texts:
        if pat.search(t):
            hit += 1
            if tw and tw in t:
                co += 1
    return hit, co


# --------------------------------------------------------------------------- generator
def _filler_pool(team: dict, target_value: float = 100.0) -> list[dict]:
    """Players a buyer would plausibly send out: never its top-4 by value
    or top-3 by salary (stars/max guys, incl. injured ones), and never
    anyone worth more than the player coming back."""
    core = {p["id"] for p in team["players"][:4]}
    core |= {p["id"] for p in sorted(team["players"], key=lambda p: -p["salary"])[:3]}
    pool = [p for p in team["players"]
            if p["id"] not in core and p["salary"] > 0 and not p["restricted"]
            and p["value"] < target_value]
    # cheapest value-per-dollar first; keep the search small
    pool.sort(key=lambda p: (p["value"], -(p["years"] or 1)))
    return pool[:12]


def best_package(buyer: dict, seller: dict, target: dict) -> dict | None:
    """Fewest/least valuable buyer players that make salaries legal for both."""
    pool = _filler_pool(buyer, target["value"])
    best = None
    for n in (1, 2, 3):
        if buyer["tier"] == "apron2" and n > 1:
            break
        for combo in itertools.combinations(pool, n):
            out = sum(p["salary"] for p in combo)
            ok, why = cba.trade_ok(out, target["salary"], buyer["payroll"], seller["payroll"],
                                   a_n=n, b_n=1)
            if not ok:
                continue
            # sellers prefer short money back; buyers prefer giving low value
            cost = (sum(p["value"] for p in combo)
                    + 6 * sum(max(0, (p["years"] or 1) - 1) for p in combo)
                    + abs(out - target["salary"]) / 2e6)
            if best is None or cost < best["cost"]:
                best = {"players": list(combo), "out": out, "cost": cost, "why": why, "n": n}
        if best:
            break  # prefer the smallest legal package
    return best


def pick_ask(value: float, years: int | None) -> tuple[str, bool]:
    if value >= 80 or (value >= 70 and (years or 1) >= 2):
        return "1st", True
    if value >= 65:
        return "1st or two 2nds", False
    return "2nd", False


def _pick_label(ask: str, picks: dict) -> str:
    if ask.startswith("1st"):
        own = picks.get("own_2027")
        inc = picks.get("incoming_2027") or []
        if own == "own":
            base = "2027 1st (own)"
        elif inc:
            base = f"2027 1st ({inc[0]})"
        elif (picks.get("pick_capital") or 0) > 0:
            base = "future 1st"
        else:
            base = "two 2nds (no tradeable 1st)"
        return base + (" — or two 2nds" if ask == "1st or two 2nds" and "2nds" not in base else "")
    return "2nd-round pick"


def _ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def generate_trades(league: dict, inputs: dict, today: date | None = None,
                    top_n: int = 25, per_player: int = 2, per_team: int = 3) -> list[dict]:
    days = cba.days_to_deadline(today)
    texts, board = rumor_index(inputs)
    picks_all = (inputs.get("picks") or {}).get("teams") or {}

    sellers = {a: seller_motivation(t["standing"]) for a, t in league.items()}
    buyers = {a: contention(t["standing"]) for a, t in league.items()}

    trades = []
    for s_abbr, mot in sellers.items():
        if mot < 0.40:
            continue
        seller = league[s_abbr]
        for target in seller["players"]:
            if (target["salary"] < MIN_SALARY_TRADE or target["restricted"]
                    or target["value"] < 55 or (target["years"] or 9) > 2 or target["gp"] < 5):
                continue
            m_all, _ = mentions(target["name"], texts)
            for b_abbr, cont in buyers.items():
                if cont < 0.35 or b_abbr == s_abbr:
                    continue
                buyer = league[b_abbr]
                b = target["bucket"]
                fit = fit_score(buyer["need"][b], target["gmsc"], buyer["starter_floor"][b])
                if fit < 0.40:
                    continue
                pkg = best_package(buyer, seller, target)
                if not pkg:
                    continue
                _, co = mentions(target["name"], texts, TEAM_WORDS.get(b_abbr))
                ask, needs_first = pick_ask(target["value"], target["years"])
                bp = picks_all.get(b_abbr) or {}
                new_payroll = buyer["payroll"] - pkg["out"] + target["salary"]
                comps = {
                    "seller": mot,
                    "fit": round(fit * (0.85 + 0.15 * cont), 3),
                    "contract": contract_score(target["years"]),
                    "buzz": buzz_score(m_all, canon(target["name"]) in board, co),
                    "salary": salary_score(pkg["n"],
                                           buyer["payroll"] < cba.TAX_LINE <= new_payroll,
                                           buyer["tier"] in ("apron1", "apron2")),
                    "deadline": deadline_score(days, target["years"]),
                    "assets": assets_score(int(bp.get("pick_capital") or 0), needs_first),
                }
                score = likelihood(comps)
                raw = likelihood_raw(comps)
                st, bst = seller["standing"], buyer["standing"]
                yrs = "expiring" if (target["years"] or 9) <= 1 else "one more year left on his"
                rationale = (
                    f"{seller['name']} ({st.get('w')}-{st.get('l')}, {_ordinal(st.get('seed', 15))} in the "
                    f"{st.get('conf')}, {st.get('l10w')}-{st.get('l10l')} in their last 10) can cash in "
                    f"{target['name']}'s {yrs} {_m(target['salary'])} deal; {buyer['name']} "
                    f"({bst.get('w')}-{bst.get('l')}) rank {_ordinal(buyer['pos_rank'][b])} of 30 at "
                    f"{BUCKET_LABEL[b]} and "
                    f"{' + '.join(p['name'] for p in pkg['players'])} "
                    f"{'makes' if pkg['n'] == 1 else 'make'} the money work."
                )
                trades.append({
                    "score": score, "raw": raw, "components": comps,
                    "seller": s_abbr, "buyer": b_abbr,
                    "seller_name": seller["name"], "buyer_name": buyer["name"],
                    "seller_record": f"{st.get('w')}-{st.get('l')}",
                    "buyer_record": f"{bst.get('w')}-{bst.get('l')}",
                    "target": _pub(target),
                    "package": [_pub(p) for p in pkg["players"]],
                    "picks": _pick_label(ask, bp),
                    "salary_in": target["salary"], "salary_out": pkg["out"],
                    "salary_check": pkg["why"],
                    "mentions": m_all, "on_board": canon(target["name"]) in board,
                    "rationale": rationale,
                })
    trades.sort(key=lambda t: (-t["raw"], -t["target"]["value"]))
    out, per_p, per_t = [], {}, {}
    for t in trades:
        pid = t["target"]["id"]
        if per_p.get(pid, 0) >= per_player or per_t.get(t["buyer"], 0) >= per_team:
            continue
        per_p[pid] = per_p.get(pid, 0) + 1
        per_t[t["buyer"]] = per_t.get(t["buyer"], 0) + 1
        out.append(t)
        if len(out) >= top_n:
            break
    for i, t in enumerate(out, 1):
        t["rank"] = i
    return out


def _pub(p: dict) -> dict:
    return {k: p.get(k) for k in ("id", "name", "pos", "bucket", "salary", "years",
                                  "value", "gmsc", "pts", "reb", "ast", "injury", "age")}


def model_values_from_db(league_format: str = "points_dhk") -> dict:
    """Latest dynasty-model composite score by player name (best-effort)."""
    try:
        from sqlalchemy import select, func
        from ..db.session import get_session
        from ..db.models import CompositeScore, Player
        with get_session() as s:
            ts = s.execute(select(func.max(CompositeScore.generated_at))
                           .where(CompositeScore.league_format == league_format)).scalar_one_or_none()
            if ts is None:
                return {}
            rows = s.execute(select(CompositeScore.score, Player.full_name)
                             .join(Player, CompositeScore.player_id == Player.id)
                             .where(CompositeScore.league_format == league_format)
                             .where(CompositeScore.generated_at == ts)).all()
            return {name: float(score) for score, name in rows if name}
    except Exception:
        return {}
