"""Dynasty trade calculator — player values, draft-pick values, fairness
math and per-team trade suggestions, baked into ``assets/trade_data.json``
for the static ``trade.html`` page.

Everything below the "pure" banner takes plain dicts so it can be unit
tested without a database or the network. The DB / Sleeper loaders at the
bottom feed it during the headless refresh.

Value scale
-----------
Every player in the composite gets a trade value on a 0–10,000 scale::

    value = 10000 × (score / top_score) ** VALUE_EXP        (VALUE_EXP = 2.5)

The composite score is roughly linear in rank, so a power > 1 is what makes
a top-5 player worth far more than two top-40 players — the dynasty market
pays for stars.

Consolidation (stud premium)
----------------------------
Sides are not compared by naive sums. Each side's *effective* value is::

    effective = (Σ value_i ** STUD_K) ** (1 / STUD_K)       (STUD_K = 1.25)

With k > 1 the best asset dominates: two 5,000 players are worth ≈ 8,700
effective, not 10,000, so the side getting the single best player needs to
add less. For one asset the effective value equals the raw value.

Draft picks
-----------
A rookie pick is worth the player it turns into. The slot curve (model
score expected at rookie pick #k) is fitted from two empirical sources:

1. This league's own rookie drafts (current + previous seasons via
   Sleeper's ``previous_league_id`` chain): the *current* model score of
   the player actually taken at each pick number.
2. Rookie-class depth: the k-th best model score among the two most recent
   NBA classes (``years_exp`` 0 and 1) — what a slot yields if the room
   drafts in model order.

The two are averaged per slot, smoothed (3-pick moving average) and forced
monotone non-increasing (pool-adjacent-violators). Slot scores convert to
values with the same power curve as players. A specific team's pick is the
expectation over a slot distribution centred on that team's projected slot
(weakest projected team → pick 1), widening for later years, times a time
discount of ``FUTURE_DISCOUNT ** years_out``.
"""
from __future__ import annotations

import itertools
import math
from datetime import datetime
from statistics import mean
from typing import Iterable, Optional

VALUE_SCALE = 10000.0
VALUE_EXP = 2.5
STUD_K = 1.25
FUTURE_DISCOUNT = 0.85          # per draft year beyond the next one
N_FUTURE_SEASONS = 3            # Sleeper exposes the next three drafts
FAIR_PCT = 0.05                 # |gap| ≤ 5 % of the larger side → fair
SLIGHT_PCT = 0.12
FAVOR_PCT = 0.25
SLOT_SIGMA_BASE = 1.25          # slot-distribution spread, next draft
SLOT_SIGMA_PER_YEAR = 1.75      # extra spread per year out
MIN_VALUE = 1.0
POSITIONS = ("PG", "SG", "SF", "PF", "C")


# ---------------------------------------------------------------------------
# Pure value math
# ---------------------------------------------------------------------------

def score_to_value(score: Optional[float], top_score: float) -> float:
    """Composite score → 0..10,000 trade value (superlinear)."""
    if not score or score <= 0 or not top_score or top_score <= 0:
        return MIN_VALUE
    ratio = min(1.0, float(score) / float(top_score))
    return max(MIN_VALUE, round(VALUE_SCALE * ratio ** VALUE_EXP, 1))


def effective_value(values: Iterable[float], k: float = STUD_K) -> float:
    """Stud-premium side value: (Σ v^k)^(1/k). Equals the raw value for one asset."""
    vals = [max(0.0, float(v)) for v in values if v]
    if not vals:
        return 0.0
    return sum(v ** k for v in vals) ** (1.0 / k)


def verdict_for(pct: float) -> str:
    a = abs(pct)
    if a <= FAIR_PCT:
        return "Fair"
    if a <= SLIGHT_PCT:
        return "Slightly uneven"
    if a <= FAVOR_PCT:
        return "Uneven"
    return "Lopsided"


def evaluate_trade(a_gives: Iterable[float], b_gives: Iterable[float], k: float = STUD_K) -> dict:
    """Compare what side A sends vs what side B sends.

    ``pct`` > 0 means A sends more (B wins the trade). ``winner`` is the
    side that *receives* more value, or None when fair.
    """
    a = [float(v) for v in a_gives]
    b = [float(v) for v in b_gives]
    ea, eb = effective_value(a, k), effective_value(b, k)
    top = max(ea, eb)
    pct = 0.0 if top <= 0 else (ea - eb) / top
    verdict = verdict_for(pct)
    winner = None
    if verdict != "Fair":
        winner = "B" if ea > eb else "A"
    return {
        "a_raw": round(sum(a), 1), "b_raw": round(sum(b), 1),
        "a_eff": round(ea, 1), "b_eff": round(eb, 1),
        "gap": round(ea - eb, 1), "pct": round(pct, 4),
        "verdict": verdict, "winner": winner,
    }


def balance_options(short_side: list[float], long_side: list[float],
                    pool: list[tuple[str, float]], n: int = 3, k: float = STUD_K) -> list[dict]:
    """Assets from ``pool`` that, added to ``short_side``, best even the trade."""
    base_long = effective_value(long_side, k)
    out = []
    for aid, v in pool:
        eff = effective_value(list(short_side) + [v], k)
        top = max(eff, base_long) or 1.0
        out.append({"id": aid, "value": v, "pct": round((eff - base_long) / top, 4)})
    out.sort(key=lambda o: (abs(o["pct"]), -o["value"]))
    return out[:n]


# ---------------------------------------------------------------------------
# Draft-pick curve
# ---------------------------------------------------------------------------

def isotonic_decreasing(xs: list[float]) -> list[float]:
    """Pool-adjacent-violators fit constrained to be non-increasing."""
    blocks: list[list[float]] = []   # [sum, count]
    for x in xs:
        blocks.append([x, 1])
        while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] < blocks[-1][0] / blocks[-1][1]:
            s, c = blocks.pop()
            blocks[-1][0] += s
            blocks[-1][1] += c
    out: list[float] = []
    for s, c in blocks:
        out.extend([s / c] * c)
    return out


def build_slot_curve(league_samples: dict[int, list[float]],
                     class_depth: list[list[float]],
                     n_slots: int) -> list[dict]:
    """Expected model score at rookie picks 1..n_slots (monotone)."""
    raw: list[Optional[float]] = []
    meta: list[dict] = []
    for k in range(1, n_slots + 1):
        a_vals = league_samples.get(k) or []
        b_vals = [c[k - 1] for c in class_depth if len(c) >= k]
        a = mean(a_vals) if a_vals else None
        b = mean(b_vals) if b_vals else None
        parts = [x for x in (a, b) if x is not None]
        raw.append(mean(parts) if parts else None)
        meta.append({"league_n": len(a_vals), "league_mean": None if a is None else round(a, 2),
                     "class_n": len(b_vals), "class_mean": None if b is None else round(b, 2)})
    # Fill gaps by carrying the previous value forward (or 0 at the start).
    filled: list[float] = []
    for x in raw:
        filled.append(x if x is not None else (filled[-1] if filled else 0.0))
    smooth = []
    for i in range(len(filled)):
        win = filled[max(0, i - 1): i + 2]
        smooth.append(sum(win) / len(win))
    mono = isotonic_decreasing(smooth)
    # Tiny strictly-decreasing epsilon so equal blocks still order by slot.
    mono = [max(0.0, v - 0.001 * i) for i, v in enumerate(mono)]
    return [
        {"pick": i + 1, "raw": None if raw[i] is None else round(raw[i], 2),
         "score": round(mono[i], 3), **meta[i]}
        for i in range(n_slots)
    ]


def slot_distribution(proj_slot: float, n_teams: int, years_out: int) -> list[float]:
    """P(slot = s) for s = 1..n_teams, Gaussian around the projection."""
    sigma = SLOT_SIGMA_BASE + SLOT_SIGMA_PER_YEAR * max(0, years_out)
    w = [math.exp(-((s - proj_slot) ** 2) / (2 * sigma * sigma)) for s in range(1, n_teams + 1)]
    tot = sum(w)
    return [x / tot for x in w]


def pick_value(slot_values: list[float], rnd: int, proj_slot: float,
               years_out: int, n_teams: int) -> float:
    """Expected value of a round-``rnd`` pick for a team projected at ``proj_slot``."""
    dist = slot_distribution(proj_slot, n_teams, years_out)
    ev = 0.0
    for s, p in enumerate(dist, start=1):
        idx = (rnd - 1) * n_teams + s - 1
        v = slot_values[idx] if idx < len(slot_values) else (slot_values[-1] if slot_values else 0.0)
        ev += p * v
    return round(ev * FUTURE_DISCOUNT ** max(0, years_out), 1)


def tier_slots(n_teams: int) -> dict[str, list[int]]:
    third = n_teams / 3.0
    out = {"early": [], "mid": [], "late": []}
    for s in range(1, n_teams + 1):
        if s <= round(third):
            out["early"].append(s)
        elif s <= round(2 * third):
            out["mid"].append(s)
        else:
            out["late"].append(s)
    return out


def tier_for_slot(slot: float, n_teams: int) -> str:
    t = tier_slots(n_teams)
    s = int(round(slot))
    for name, slots in t.items():
        if s in slots:
            return name
    return "mid"


def generic_pick_table(slot_values: list[float], seasons: list[int], rounds: int,
                       n_teams: int) -> dict:
    """{season: {round: {early, mid, late}}} — tier mean × time discount."""
    tiers = tier_slots(n_teams)
    out: dict[str, dict] = {}
    for yi, season in enumerate(seasons):
        disc = FUTURE_DISCOUNT ** yi
        per_round = {}
        for r in range(1, rounds + 1):
            row = {}
            for name, slots in tiers.items():
                vals = []
                for s in slots:
                    idx = (r - 1) * n_teams + s - 1
                    vals.append(slot_values[idx] if idx < len(slot_values) else 0.0)
                row[name] = round(mean(vals) * disc, 1) if vals else 0.0
            per_round[str(r)] = row
        out[str(season)] = per_round
    return out


def ordinal(n: int) -> str:
    return {1: "1st", 2: "2nd", 3: "3rd"}.get(n, f"{n}th")


# ---------------------------------------------------------------------------
# Team profiling + suggestions
# ---------------------------------------------------------------------------

def _z(vals: list[float]) -> list[float]:
    if len(vals) < 2:
        return [0.0] * len(vals)
    mu = mean(vals)
    sd = (sum((v - mu) ** 2 for v in vals) / len(vals)) ** 0.5 or 1.0
    return [(v - mu) / sd for v in vals]


def find_package(target: float, pool: list[dict], tol: float = FAIR_PCT,
                 max_n: int = 3, k: float = STUD_K, width: int = 14) -> Optional[tuple[list[dict], float]]:
    """Smallest/closest combo of pool assets whose effective value ≈ target."""
    cands = [a for a in pool if a["value"] <= target * (1 + tol) and a["value"] >= target * 0.08]
    cands.sort(key=lambda a: -a["value"])
    cands = cands[:width]
    best = None
    for n in range(1, max_n + 1):
        for combo in itertools.combinations(cands, n):
            eff = effective_value([a["value"] for a in combo], k)
            pct = abs(eff - target) / max(eff, target)
            if pct > tol:
                continue
            score = pct + 0.015 * (n - 1)
            if best is None or score < best[0]:
                best = (score, list(combo), pct)
    if best is None:
        return None
    return best[1], best[2]


def suggest_trades(teams: list[dict], assets_by_team: dict[str, list[dict]],
                   per_team: int = 3, max_league_use: int = 2) -> dict[str, list[dict]]:
    """2–3 fair trade ideas per team based on contender/rebuilder profile and need.

    ``teams``: [{roster_id, name, profile, need, ...}]
    ``assets_by_team``: {roster_id: [{id, kind, name, value, age, pos}]}
    """
    by_id = {str(t["roster_id"]): t for t in teams}
    ranked = {}
    for rid, assets in assets_by_team.items():
        players = sorted([a for a in assets if a["kind"] == "player"], key=lambda a: -a["value"])
        ranked[rid] = players

    def core_ids(rid: str, n: int = 2) -> set:
        return {a["id"] for a in ranked.get(rid, [])[:n]}

    def youth_pool(rid: str, bench: bool = True) -> list[dict]:
        """Picks + young non-core players (+ bench depth) — what a team pays with.

        ``bench=False`` is used when the *receiver* is rebuilding: they want
        picks and players 24 or younger, not a 30-year-old reserve.
        """
        core = core_ids(rid)
        players = ranked.get(rid, [])
        out = [a for a in assets_by_team.get(rid, []) if a["kind"] == "pick"]
        for i, a in enumerate(players):
            if a["id"] in core:
                continue
            if (a.get("age") or 99) <= 24 or (bench and i >= 10):
                out.append(a)
        return out

    def depth_pool(rid: str) -> list[dict]:
        core = core_ids(rid, 3)
        players = ranked.get(rid, [])
        out = [a for a in players[3:16] if a["id"] not in core]
        out += [a for a in assets_by_team.get(rid, []) if a["kind"] == "pick" and a.get("round", 9) >= 2]
        return out

    def vet_pool(rid: str) -> list[dict]:
        players = ranked.get(rid, [])
        return [a for a in players[:12] if (a.get("age") or 0) >= 27]

    def names(assets):
        return " + ".join(a["name"] for a in assets)

    def make(a_rid, a_gives, b_rid, b_gives, why, kind):
        ev = evaluate_trade([x["value"] for x in a_gives], [x["value"] for x in b_gives])
        return {
            "kind": kind,
            "team_a": a_rid, "team_b": b_rid,
            "a_gives": [x["id"] for x in a_gives], "b_gives": [x["id"] for x in b_gives],
            "a_names": names(a_gives), "b_names": names(b_gives),
            "why": why, **{k: ev[k] for k in ("a_eff", "b_eff", "pct", "verdict")},
        }

    contenders = [t for t in teams if t["profile"] == "contender"]
    middles = [t for t in teams if t["profile"] == "middle"]
    rebuilders = [t for t in teams if t["profile"] == "rebuilder"]

    out: dict[str, list[dict]] = {}
    league_use: dict[str, int] = {}      # keep ideas varied across the league

    for t in teams:
        rid = str(t["roster_id"])
        ideas: list[dict] = []
        used_assets: set = set()
        used_partners: set = set()

        def add(idea):
            ids = set(idea["a_gives"]) | set(idea["b_gives"])
            if ids & used_assets or any(league_use.get(i, 0) >= max_league_use for i in ids):
                return False
            for i in ids:
                league_use[i] = league_use.get(i, 0) + 1
            ideas.append(idea)
            used_assets.update(ids)
            used_partners.add(idea["team_b"])
            return True

        need = t.get("need")

        def buy(sellers, pay_pool_fn, label):
            """t acquires a veteran from a seller, paying from its own pool."""
            targets = []
            my_floor = ranked[rid][7]["value"] if len(ranked.get(rid, [])) > 7 else 0
            for s in sellers:
                srid = str(s["roster_id"])
                if srid == rid or srid in used_partners:
                    continue
                for a in vet_pool(srid):
                    if a["value"] <= my_floor:
                        continue
                    bonus = 1.15 if need and a.get("pos") == need else 1.0
                    targets.append((a["value"] * bonus, srid, a))
            targets.sort(key=lambda x: -x[0])
            for _, srid, a in targets[:12]:
                if len(ideas) >= per_team or srid in used_partners or a["id"] in used_assets:
                    continue
                pool = [x for x in pay_pool_fn(rid) if x["id"] not in used_assets]
                pkg = find_package(a["value"], pool)
                if not pkg:
                    continue
                need_txt = f" and fills their {need} need" if need and a.get("pos") == need else ""
                why = (f"{t['name']} ({t['profile']}) {label} {a['name']} (age {int(a['age']) if a.get('age') else '?'})"
                       f"{need_txt}; {by_id[srid]['name']} ({by_id[srid]['profile']}) turns a veteran "
                       f"into {names(pkg[0])}".rstrip(".") + ".")
                if add(make(rid, pkg[0], srid, [a], why, "buy")):
                    return True
            return False

        def sell(buyers):
            """t sells a veteran to a buyer for picks / young players."""
            for a in vet_pool(rid)[:4]:
                if len(ideas) >= per_team or a["id"] in used_assets:
                    continue
                for b in buyers:
                    brid = str(b["roster_id"])
                    if brid == rid or brid in used_partners:
                        continue
                    pool = [x for x in youth_pool(brid, bench=False) if x["id"] not in used_assets]
                    pkg = find_package(a["value"], pool)
                    if not pkg:
                        continue
                    why = (f"{t['name']} ({t['profile']}) sells {a['name']} (age {int(a['age']) if a.get('age') else '?'}) "
                           f"for youth/picks: {names(pkg[0])}; {b['name']} ({b['profile']}) adds a "
                           f"win-now piece.")
                    if add(make(rid, [a], brid, pkg[0], why, "sell")):
                        return True
            return False

        def consolidate(partners):
            """2-for-1: t turns depth into one better player at its need position."""
            players = ranked.get(rid, [])
            if len(players) < 6:
                return False
            ceiling = players[0]["value"]
            floor = players[4]["value"]
            for p in partners:
                prid = str(p["roster_id"])
                if prid == rid or prid in used_partners:
                    continue
                for a in ranked.get(prid, [])[2:10]:
                    if not (floor < a["value"] < ceiling) or a["id"] in used_assets:
                        continue
                    if need and a.get("pos") != need:
                        continue
                    pool = [x for x in depth_pool(rid) if x["id"] not in used_assets]
                    pkg = find_package(a["value"], pool)
                    if not pkg or len(pkg[0]) < 2:
                        continue
                    why = (f"Consolidation: {t['name']} packages depth ({names(pkg[0])}) for "
                           f"{a['name']}{' at ' + need if need else ''}. Stud premium applied — "
                           f"the raw sum they send is higher than what they get back.")
                    if add(make(rid, pkg[0], prid, [a], why, "consolidate")):
                        return True
            return False

        others = [x for x in teams if str(x["roster_id"]) != rid]
        if t["profile"] == "rebuilder":
            plan = [lambda: sell(contenders + middles), lambda: sell(contenders + middles),
                    lambda: sell(contenders + middles + rebuilders), lambda: consolidate(others)]
        elif t["profile"] == "contender":
            plan = [lambda: buy(rebuilders + middles, youth_pool, "buys"),
                    lambda: buy(rebuilders + middles, youth_pool, "buys"),
                    lambda: consolidate(others), lambda: buy(others, depth_pool, "buys")]
        else:
            plan = [lambda: buy(rebuilders, youth_pool, "buys"), lambda: consolidate(others),
                    lambda: sell(contenders), lambda: buy(others, depth_pool, "buys"),
                    lambda: sell(others)]
        for step in plan:
            if len(ideas) >= per_team:
                break
            step()
        # Last resort so every team gets at least two ideas.
        for fn in (lambda: sell(others), lambda: buy(others, depth_pool, "buys"),
                   lambda: consolidate(others)):
            if len(ideas) >= 2:
                break
            fn()
        out[rid] = ideas
    return out


# ---------------------------------------------------------------------------
# Assemble the page payload
# ---------------------------------------------------------------------------

def _upcoming_seasons(league: dict, drafts: list[dict]) -> list[int]:
    try:
        base = int(league.get("season"))
    except (TypeError, ValueError):
        base = datetime.utcnow().year
    cur = [d for d in drafts or [] if str(d.get("season")) == str(base)
           and str(d.get("league_id", league.get("league_id"))) == str(league.get("league_id"))]
    first = base if any(d.get("status") != "complete" for d in cur) else base + 1
    return [first + i for i in range(N_FUTURE_SEASONS)]


def _n_starters(league: dict) -> int:
    pos = league.get("roster_positions") or []
    n = sum(1 for p in pos if p not in ("BN", "IR", "TAXI"))
    return n or 10


def match_rostered(roster_ids: Iterable[str], model_by_key: dict[str, dict],
                   directory: dict[str, dict]) -> tuple[dict[str, dict], list[dict]]:
    """Map Sleeper ids → model players (direct id, then canonical name)."""
    from .name_resolver import canonical_key, positions_compatible
    by_name: dict[str, list[dict]] = {}
    for p in model_by_key.values():
        ck = canonical_key(p["name"])
        if ck:
            by_name.setdefault(ck, []).append(p)
    matched: dict[str, dict] = {}
    unmatched: list[dict] = []
    for sid in roster_ids:
        sid = str(sid)
        if sid in model_by_key:
            matched[sid] = model_by_key[sid]
            continue
        info = directory.get(sid) or {}
        ck = canonical_key(info.get("name"))
        cands = [c for c in by_name.get(ck or "", [])
                 if positions_compatible(c.get("pos"), info.get("pos"))] if ck else []
        if len(cands) == 1:
            matched[sid] = {**cands[0], "matched_by": "name"}
            continue
        unmatched.append({"sleeper_id": sid, "name": info.get("name") or f"Sleeper #{sid}",
                          "pos": info.get("pos"), "team": info.get("team"), "age": info.get("age"),
                          "years_exp": info.get("years_exp")})
    return matched, unmatched


def build_trade_data(model_players: list[dict], bundle: Optional[dict] = None,
                     directory: Optional[dict[str, dict]] = None,
                     league_format: str = "points_dhk") -> dict:
    """Assemble the full trade-page payload.

    ``model_players``: [{key, name, pos, team, age, years_exp, score, rank}]
    ``bundle``: output of :func:`fetch_sleeper_bundle` (None → model only)
    ``directory``: {sleeper_id: {name, pos, team, age, years_exp}} for
    resolving rostered players that lack a composite score.
    """
    directory = directory or {}
    players = sorted(model_players, key=lambda p: -(p.get("score") or 0))
    top = players[0]["score"] if players else 1.0
    model_by_key: dict[str, dict] = {}
    for p in players:
        p = dict(p)
        p["value"] = score_to_value(p.get("score"), top)
        model_by_key[str(p["key"])] = p

    league = (bundle or {}).get("league") or {}
    rosters = (bundle or {}).get("rosters") or []
    users = (bundle or {}).get("users") or []
    n_teams = len(rosters) or int(league.get("total_rosters") or 12)
    rounds = int((league.get("settings") or {}).get("draft_rounds") or 2)
    seasons = _upcoming_seasons(league, (bundle or {}).get("drafts") or []) if league else \
        [datetime.utcnow().year + i for i in range(N_FUTURE_SEASONS)]

    # ---- rostered players: match + floor ----------------------------------
    owner_of: dict[str, str] = {}
    for r in rosters:
        for pid in (r.get("players") or []):
            if pid:
                owner_of[str(pid)] = str(r.get("roster_id"))
    matched, unmatched = match_rostered(owner_of.keys(), model_by_key, directory)
    rostered_scores = sorted(m["score"] for m in matched.values() if m.get("score") is not None)
    if rostered_scores:
        floor_score = rostered_scores[max(0, int(len(rostered_scores) * 0.10) - 1)]
    else:
        floor_score = players[min(len(players) - 1, 250)]["score"] if players else 1.0
    floor_value = score_to_value(floor_score, top)
    for u in unmatched:
        key = f"s{u['sleeper_id']}"
        model_by_key[key] = {"key": key, "name": u["name"], "pos": u.get("pos"), "team": u.get("team"),
                             "age": u.get("age"), "years_exp": u.get("years_exp"),
                             "score": floor_score, "rank": None, "value": floor_value,
                             "unmatched": True}
        matched[u["sleeper_id"]] = model_by_key[key]

    # ---- slot curve --------------------------------------------------------
    n_slots = rounds * n_teams
    league_samples: dict[int, list[float]] = {}
    for dp in (bundle or {}).get("draft_picks") or []:
        pk = int(dp.get("pick_no") or 0)
        if pk < 1 or pk > n_slots:
            continue
        m = model_by_key.get(str(dp.get("player_id")))
        if m is None:
            hit, _ = match_rostered([str(dp.get("player_id"))], {k: v for k, v in model_by_key.items()
                                                               if not v.get("unmatched")}, directory)
            m = next(iter(hit.values()), None)
        league_samples.setdefault(pk, []).append(m["score"] if m else floor_score)
    class_depth = []
    for yexp in (0, 1):
        cls = sorted([p["score"] for p in model_by_key.values()
                      if p.get("years_exp") == yexp and not p.get("unmatched")], reverse=True)
        if len(cls) >= n_teams:
            class_depth.append(cls)
    curve = build_slot_curve(league_samples, class_depth, n_slots)
    slot_values = [score_to_value(c["score"], top) for c in curve]
    for c, v in zip(curve, slot_values):
        c["value"] = v
    pick_table = generic_pick_table(slot_values, seasons, rounds, n_teams)

    # ---- teams --------------------------------------------------------------
    user_name = {u.get("user_id"): (u.get("metadata") or {}).get("team_name") or u.get("display_name")
                 or u.get("username") for u in users}
    user_disp = {u.get("user_id"): u.get("display_name") or u.get("username") for u in users}
    n_start = _n_starters(league) if league else 10
    teams: list[dict] = []
    for r in rosters:
        rid = str(r.get("roster_id"))
        mine = [matched[str(p)] | {"sid": str(p)} for p in (r.get("players") or []) if p and str(p) in matched]
        mine.sort(key=lambda p: -p["value"])
        starters = mine[:n_start]
        st = r.get("settings") or {}
        w, l, tie = int(st.get("wins") or 0), int(st.get("losses") or 0), int(st.get("ties") or 0)
        g = w + l + tie
        fpts = float(st.get("fpts") or 0) + float(st.get("fpts_decimal") or 0) / 100.0
        sv = sum(p["value"] for p in starters)
        ages = [(p.get("age"), p["value"]) for p in starters if p.get("age")]
        avg_age = sum(a * v for a, v in ages) / sum(v for _, v in ages) if ages else None
        pos_tot = {pos: 0.0 for pos in POSITIONS}
        for p in mine[:13]:
            if p.get("pos") in pos_tot:
                pos_tot[p["pos"]] += p["value"]
        teams.append({
            "roster_id": rid,
            "owner": user_disp.get(r.get("owner_id")) or f"Team {rid}",
            "name": user_name.get(r.get("owner_id")) or f"Team {rid}",
            "wins": w, "losses": l, "ties": tie,
            "win_pct": (w + 0.5 * tie) / g if g else None,
            "fpts_pg": fpts / g if g else None,
            "starter_value": round(sv, 1),
            "total_value": round(sum(p["value"] for p in mine), 1),
            "avg_age": round(avg_age, 1) if avg_age else None,
            "n_players": len(mine),
            "pos_totals": {k: round(v, 1) for k, v in pos_tot.items()},
            "_players": mine,
        })
    if teams:
        zs = _z([t["starter_value"] for t in teams])
        have_games = all(t["win_pct"] is not None for t in teams)
        zw = _z([t["win_pct"] or 0 for t in teams]) if have_games else [0.0] * len(teams)
        zf = _z([t["fpts_pg"] or 0 for t in teams]) if have_games else [0.0] * len(teams)
        for t, a, b, c in zip(teams, zs, zw, zf):
            t["strength_now"] = round(0.5 * a + 0.25 * b + 0.25 * c, 3) if have_games else round(a, 3)
            t["strength_future"] = round(a, 3)
        for key, rank_key in (("strength_now", "rank_now"), ("strength_future", "rank_future")):
            for i, t in enumerate(sorted(teams, key=lambda t: -t[key]), start=1):
                t[rank_key] = i
        n = len(teams)
        for t in teams:
            t["proj_slot_next"] = n + 1 - t["rank_now"]
            t["proj_slot_future"] = n + 1 - t["rank_future"]
            if t["rank_now"] <= round(n / 3):
                t["profile"] = "contender"
            elif t["rank_now"] > round(2 * n / 3):
                t["profile"] = "rebuilder"
            else:
                t["profile"] = "middle"
            avg_pos = {p: mean([x["pos_totals"][p] for x in teams]) for p in POSITIONS}
            deficits = {p: t["pos_totals"][p] - avg_pos[p] for p in POSITIONS}
            t["need"] = min(deficits, key=deficits.get)
            t["surplus"] = max(deficits, key=deficits.get)

    # ---- picks ---------------------------------------------------------------
    team_by_id = {t["roster_id"]: t for t in teams}
    owner_pick: dict[tuple, str] = {}
    for season in seasons:
        for rnd in range(1, rounds + 1):
            for t in teams:
                owner_pick[(season, rnd, t["roster_id"])] = t["roster_id"]
    for tp in (bundle or {}).get("traded_picks") or []:
        try:
            key = (int(tp.get("season")), int(tp.get("round")), str(tp.get("roster_id")))
        except (TypeError, ValueError):
            continue
        if key in owner_pick and tp.get("owner_id") is not None:
            owner_pick[key] = str(tp.get("owner_id"))
    picks: list[dict] = []
    for (season, rnd, orig), owner in sorted(owner_pick.items()):
        yo = seasons.index(season)
        t = team_by_id[orig]
        slot = t["proj_slot_next"] if yo == 0 else t["proj_slot_future"]
        val = pick_value(slot_values, rnd, slot, yo, n_teams)
        tier = tier_for_slot(slot, n_teams)
        via = "" if orig == owner else f" via {t['name']}"
        picks.append({
            "id": f"pk:{season}:{rnd}:{orig}", "season": season, "round": rnd,
            "orig": orig, "owner": owner, "proj_slot": slot, "tier": tier,
            "value": val, "years_out": yo,
            "name": f"{season} {ordinal(rnd)} ({tier}{via})",
        })
    # Generic picks for "any players" mode.
    generic = []
    for season in seasons:
        for rnd in range(1, rounds + 1):
            for tier in ("early", "mid", "late"):
                generic.append({"id": f"gp:{season}:{rnd}:{tier}", "season": season, "round": rnd,
                                "tier": tier, "value": pick_table[str(season)][str(rnd)][tier],
                                "name": f"{season} {tier} {ordinal(rnd)}"})

    # ---- suggestions -----------------------------------------------------------
    assets_by_team: dict[str, list[dict]] = {}
    for t in teams:
        lst = [{"id": p["key"], "kind": "player", "name": p["name"], "value": p["value"],
                "age": p.get("age"), "pos": p.get("pos")} for p in t["_players"]]
        lst += [{"id": pk["id"], "kind": "pick", "name": pk["name"], "value": pk["value"],
                 "round": pk["round"], "age": None, "pos": None}
                for pk in picks if pk["owner"] == t["roster_id"]]
        assets_by_team[t["roster_id"]] = lst
    suggestions = suggest_trades(teams, assets_by_team) if teams else {}

    owner_by_key = {}
    for t in teams:
        for p in t["_players"]:
            owner_by_key[p["key"]] = t["roster_id"]
        t["roster"] = [p["key"] for p in t["_players"]]
        del t["_players"]

    out_players = []
    for p in sorted(model_by_key.values(), key=lambda p: -p["value"]):
        row = {"k": p["key"], "n": p["name"], "p": p.get("pos"), "t": p.get("team"),
               "a": round(p["age"], 1) if p.get("age") else None,
               "s": round(p["score"], 2) if p.get("score") is not None else None,
               "r": p.get("rank"), "v": p["value"], "o": owner_by_key.get(p["key"])}
        if p.get("unmatched"):
            row["u"] = 1
        if p.get("matched_by") == "name":
            row["m"] = "name"
        out_players.append(row)

    n_rostered = len(owner_of)
    return {
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "league_format": league_format,
        "method": {
            "value_scale": VALUE_SCALE, "value_exp": VALUE_EXP, "stud_k": STUD_K,
            "future_discount": FUTURE_DISCOUNT, "fair_pct": FAIR_PCT,
            "slight_pct": SLIGHT_PCT, "favor_pct": FAVOR_PCT, "top_score": top,
            "floor_score": round(floor_score, 2), "floor_value": floor_value,
            "slot_sigma_base": SLOT_SIGMA_BASE, "slot_sigma_per_year": SLOT_SIGMA_PER_YEAR,
            "league_draft_samples": sum(len(v) for v in league_samples.values()),
            "league_drafts": (bundle or {}).get("draft_seasons") or [],
            "class_depth_sizes": [len(c) for c in class_depth],
        },
        "seasons": seasons, "rounds": rounds, "n_teams": n_teams,
        "slot_curve": curve, "pick_table": pick_table,
        "players": out_players, "picks": picks, "generic_picks": generic,
        "league": None if not league else {
            "league_id": str(league.get("league_id") or ""),
            "name": league.get("name"), "season": league.get("season"),
            "source": (bundle or {}).get("source", "live"),
            "n_rostered": n_rostered,
            "n_matched_direct": sum(1 for s in owner_of if s in model_by_key and not model_by_key[s].get("unmatched")),
            "n_matched_name": sum(1 for s, m in matched.items() if m.get("matched_by") == "name"),
            "unmatched": unmatched,
            "teams": sorted(teams, key=lambda t: t["rank_now"]),
        },
        "suggestions": suggestions,
    }


# ---------------------------------------------------------------------------
# Loaders (DB + Sleeper) — used by the headless refresh
# ---------------------------------------------------------------------------

def _age_of(p) -> Optional[float]:
    if p.age:
        return float(p.age)
    if p.birthdate:
        return round((datetime.utcnow().date() - p.birthdate).days / 365.25, 1)
    return None


def load_model_players(session, league_format: str = "points_dhk") -> tuple[list[dict], dict]:
    """All composite-scored players (latest snapshot) + a sleeper-id directory."""
    from sqlalchemy import select, func
    from .db.models import Player, CompositeScore
    latest = session.execute(
        select(func.max(CompositeScore.generated_at)).where(CompositeScore.league_format == league_format)
    ).scalar_one_or_none()
    out: list[dict] = []
    if latest is not None:
        rows = session.execute(
            select(CompositeScore, Player).join(Player, CompositeScore.player_id == Player.id)
            .where(CompositeScore.league_format == league_format)
            .where(CompositeScore.generated_at == latest)
        ).all()
        for cs, p in rows:
            out.append({
                "key": str(p.sleeper_id) if p.sleeper_id else f"m{p.id}",
                "name": p.full_name, "pos": p.position, "team": p.nba_team,
                "age": _age_of(p), "years_exp": p.years_exp,
                "score": float(cs.score), "rank": cs.overall_rank,
            })
    directory = {}
    for p in session.execute(select(Player).where(Player.sleeper_id.is_not(None))).scalars():
        directory[str(p.sleeper_id)] = {"name": p.full_name, "pos": p.position, "team": p.nba_team,
                                        "age": _age_of(p), "years_exp": p.years_exp}
    return out, directory


def fetch_sleeper_bundle(league_id: str, client=None, max_history: int = 3) -> dict:
    """League, rosters, users, traded picks and rookie-draft picks (this + prior seasons).

    League and rosters are required (raises on failure); everything else
    degrades to empty lists.
    """
    import httpx
    from .config import settings
    from .league import SLEEPER_BASE
    own = client is None
    client = client or httpx.Client(timeout=settings.request_timeout_seconds,
                                    headers={"User-Agent": settings.user_agent}, follow_redirects=True)

    def get(path, required=False):
        try:
            r = client.get(f"{SLEEPER_BASE}{path}")
            r.raise_for_status()
            return r.json()
        except Exception:
            if required:
                raise
            return None

    try:
        league = get(f"/league/{league_id}", required=True) or {}
        rosters = get(f"/league/{league_id}/rosters", required=True) or []
        users = get(f"/league/{league_id}/users") or []
        traded = get(f"/league/{league_id}/traded_picks") or []
        drafts = get(f"/league/{league_id}/drafts") or []
        draft_picks: list[dict] = []
        draft_seasons: list[str] = []
        lid, lg, hops = str(league_id), league, 0
        while lid and hops <= max_history:
            ds = drafts if hops == 0 else (get(f"/league/{lid}/drafts") or [])
            for d in ds:
                rounds = int((d.get("settings") or {}).get("rounds") or 0)
                if d.get("status") != "complete" or not (1 <= rounds <= 5):
                    continue    # skip the startup draft and unfinished drafts
                rows = get(f"/draft/{d.get('draft_id')}/picks") or []
                for row in rows:
                    draft_picks.append({"pick_no": row.get("pick_no"), "round": row.get("round"),
                                        "player_id": str(row.get("player_id") or ""),
                                        "season": d.get("season")})
                if rows:
                    draft_seasons.append(str(d.get("season")))
            prev = (lg or {}).get("previous_league_id")
            if not prev or prev == "0":
                break
            lid = str(prev)
            lg = get(f"/league/{lid}") or {}
            hops += 1
    finally:
        if own:
            client.close()
    return {"league": league, "rosters": rosters, "users": users, "traded_picks": traded,
            "drafts": drafts, "draft_picks": draft_picks, "draft_seasons": sorted(set(draft_seasons)),
            "source": "live"}


def write_trade_data(output_dir: str = "dynasty_site", league_format: str = "points_dhk",
                     league_id: Optional[str] = None, fetch: bool = True) -> dict:
    """Build ``assets/trade_data.json``. Falls back to model-only data if Sleeper fails."""
    import json
    from pathlib import Path
    from .db.session import get_session
    if league_id is None:
        league_id = _default_league_id()
    with get_session() as session:
        model_players, directory = load_model_players(session, league_format)
    bundle, err = None, None
    if fetch and league_id:
        try:
            bundle = fetch_sleeper_bundle(league_id)
        except Exception as e:  # noqa: BLE001
            err = f"{type(e).__name__}: {e}"
    data = build_trade_data(model_players, bundle, directory, league_format)
    if err:
        data["league_error"] = err
    out = Path(output_dir) / "assets" / "trade_data.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    blob = json.dumps(data, separators=(",", ":"), default=str)
    out.write_text(blob, encoding="utf-8")
    # Same payload as a script so trade.html also works from file:// (where
    # fetch() of a local JSON file is blocked).
    (out.parent / "trade_data.js").write_text("window.TRADE_DATA=" + blob + ";\n", encoding="utf-8")
    return data


def _default_league_id() -> Optional[str]:
    import json
    from pathlib import Path
    p = Path(__file__).resolve().parent.parent.parent / "leagues.json"
    try:
        for e in (json.loads(p.read_text()) or {}).get("leagues", []):
            if (e.get("platform") or "").startswith("sleeper"):
                return str(e["league_id"])
    except Exception:
        return None
    return None
