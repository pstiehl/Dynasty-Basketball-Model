"""Trade calculator: values, pick curve, fairness math, league build, Sleeper fetch."""
from __future__ import annotations

import json
import random

import httpx
import pytest

from dynasty_bball import trade as T


# ---------------------------------------------------------------------------
# Synthetic league fixture
# ---------------------------------------------------------------------------

N_TEAMS = 12
POS = ("PG", "SG", "SF", "PF", "C")


def _model_players(n: int = 260) -> list[dict]:
    rng = random.Random(7)
    out = []
    for i in range(n):
        score = max(0.5, 90.0 * (1 - i / (n * 1.05)))
        out.append({
            "key": str(1000 + i), "name": f"Player {i}", "pos": POS[i % 5], "team": "AAA",
            "age": float(rng.randint(19, 36)), "years_exp": (0 if i % 9 == 0 else (1 if i % 9 == 1 else 4)),
            "score": round(score, 2), "rank": i + 1,
        })
    # A model player with no sleeper id (key "m…"), reachable by name only.
    out.append({"key": "m77", "name": "Name Only Guy", "pos": "SF", "team": "BBB", "age": 24.0,
                "years_exp": 2, "score": 40.0, "rank": n + 1})
    return out


def _bundle(model: list[dict]) -> dict:
    keys = [p["key"] for p in model if not p["key"].startswith("m")]
    rosters = []
    for r in range(N_TEAMS):
        # snake-ish distribution so teams differ in strength
        mine = keys[r::N_TEAMS][:15]
        rosters.append({"roster_id": r + 1, "owner_id": f"u{r + 1}", "players": mine,
                        "settings": {"wins": 20 - r, "losses": r, "ties": 0, "fpts": 2500 - 20 * r}})
    rosters[0]["players"].append("999999")        # unknown to the model + directory
    rosters[1]["players"].append("555")           # resolves by name → m77
    users = [{"user_id": f"u{r + 1}", "display_name": f"owner{r + 1}",
              "metadata": {"team_name": f"Team {r + 1}"}} for r in range(N_TEAMS)]
    league = {"league_id": "L1", "name": "Test League", "season": "2026", "total_rosters": N_TEAMS,
              "settings": {"draft_rounds": 2},
              "roster_positions": ["UTIL"] * 10 + ["BN"] * 8 + ["IR"]}
    drafts = [{"draft_id": "d1", "league_id": "L1", "season": "2026", "status": "complete",
               "settings": {"rounds": 2}}]
    draft_picks = [{"pick_no": k, "round": 1 + (k - 1) // N_TEAMS, "player_id": keys[k * 3], "season": "2026"}
                   for k in range(1, 2 * N_TEAMS + 1)]
    traded = [{"season": "2027", "round": 1, "roster_id": 12, "owner_id": 1, "previous_owner_id": 12},
              {"season": "2026", "round": 1, "roster_id": 3, "owner_id": 4}]   # past season: ignored
    return {"league": league, "rosters": rosters, "users": users, "traded_picks": traded,
            "drafts": drafts, "draft_picks": draft_picks, "draft_seasons": ["2026"], "source": "live"}


@pytest.fixture(scope="module")
def data():
    model = _model_players()
    directory = {"555": {"name": "Name Only Guy", "pos": "SF", "team": "BBB", "age": 24, "years_exp": 2}}
    return T.build_trade_data(model, _bundle(model), directory)


# ---------------------------------------------------------------------------
# Player values
# ---------------------------------------------------------------------------

def test_value_scale_superlinear_and_capped():
    assert T.score_to_value(90, 90) == 10000
    assert T.score_to_value(45, 90) < 10000 / 4          # power > 1: half score < quarter value
    vals = [T.score_to_value(s, 90) for s in (90, 70, 50, 30, 10)]
    assert vals == sorted(vals, reverse=True)
    assert T.score_to_value(0, 90) == T.MIN_VALUE
    assert T.score_to_value(None, 90) == T.MIN_VALUE


def test_every_rostered_player_has_a_value(data):
    L = data["league"]
    by_key = {p["k"]: p for p in data["players"]}
    rostered = [k for t in L["teams"] for k in t["roster"]]
    assert len(rostered) == L["n_rostered"] == N_TEAMS * 15 + 2
    for k in rostered:
        assert k in by_key and by_key[k]["v"] > 0


def test_unmatched_player_gets_floor_not_dropped(data):
    L = data["league"]
    assert [u["sleeper_id"] for u in L["unmatched"]] == ["999999"]
    p = next(p for p in data["players"] if p["k"] == "s999999")
    assert p.get("u") == 1
    assert p["v"] == data["method"]["floor_value"] > 0
    assert p["o"] == "1"


def test_name_resolution_for_rostered_player_without_score(data):
    assert data["league"]["n_matched_name"] == 1
    team2 = next(t for t in data["league"]["teams"] if t["roster_id"] == "2")
    assert "m77" in team2["roster"]


def test_all_model_players_exported(data):
    keys = {p["k"] for p in data["players"]}
    assert {p["key"] for p in _model_players()} <= keys


# ---------------------------------------------------------------------------
# Fairness math
# ---------------------------------------------------------------------------

def test_effective_value_single_asset_is_identity():
    assert T.effective_value([4321]) == pytest.approx(4321)
    assert T.effective_value([]) == 0


def test_stud_premium_two_for_one_is_not_naive_sum():
    two = T.effective_value([5000, 5000])
    assert two < 10000
    assert two > 5000
    ev = T.evaluate_trade([10000], [5000, 5000])      # A sends the stud
    assert ev["a_raw"] == ev["b_raw"] == 10000
    assert ev["a_eff"] > ev["b_eff"]
    assert ev["winner"] == "B"                          # B receives the stud → B wins


def test_verdict_bands():
    assert T.evaluate_trade([1000], [1000])["verdict"] == "Fair"
    assert T.evaluate_trade([1000], [970])["verdict"] == "Fair"
    assert T.evaluate_trade([1000], [900])["verdict"] == "Slightly uneven"
    assert T.evaluate_trade([1000], [800])["verdict"] == "Uneven"
    assert T.evaluate_trade([1000], [400])["verdict"] == "Lopsided"
    ev = T.evaluate_trade([400], [1000])
    assert ev["pct"] < 0 and ev["winner"] == "A"


def test_balance_options_close_the_gap():
    pool = [("a", 100.0), ("b", 600.0), ("c", 3000.0)]
    opts = T.balance_options([1000], [1500], pool)
    assert opts[0]["id"] == "b"
    assert abs(opts[0]["pct"]) < abs(T.evaluate_trade([1000], [1500])["pct"])


def test_find_package_respects_tolerance():
    pool = [{"id": str(i), "value": v} for i, v in enumerate([3000, 2500, 1200, 800, 400])]
    pkg, pct = T.find_package(3000, pool)
    assert pct <= T.FAIR_PCT
    assert [a["id"] for a in pkg] == ["0"]              # exact single beats any combo
    assert T.find_package(100000, pool) is None


# ---------------------------------------------------------------------------
# Pick values
# ---------------------------------------------------------------------------

def test_isotonic_decreasing():
    assert T.isotonic_decreasing([5, 6, 4, 4.5, 1]) == pytest.approx([5.5, 5.5, 4.25, 4.25, 1])


def test_slot_curve_monotone(data):
    scores = [c["score"] for c in data["slot_curve"]]
    assert len(scores) == data["rounds"] * data["n_teams"]
    assert all(a > b for a, b in zip(scores, scores[1:]))


def test_pick_tiers_monotone(data):
    t = data["pick_table"][str(data["seasons"][0])]
    assert t["1"]["early"] > t["1"]["mid"] > t["1"]["late"] > t["2"]["early"] > t["2"]["mid"] > t["2"]["late"]


def test_future_discount(data):
    s0, s1, s2 = (str(s) for s in data["seasons"])
    for rnd in ("1", "2"):
        for tier in ("early", "mid", "late"):
            a, b, c = (data["pick_table"][s][rnd][tier] for s in (s0, s1, s2))
            assert a > b > c
            assert b == pytest.approx(a * T.FUTURE_DISCOUNT, rel=0.01)


def test_pick_value_function():
    sv = [10000 - 250 * i for i in range(24)]
    early1 = T.pick_value(sv, 1, 1, 0, 12)
    late1 = T.pick_value(sv, 1, 12, 0, 12)
    early2 = T.pick_value(sv, 2, 1, 0, 12)
    assert early1 > late1 > early2
    assert T.pick_value(sv, 1, 6, 1, 12) < T.pick_value(sv, 1, 6, 0, 12)
    assert sum(T.slot_distribution(4, 12, 2)) == pytest.approx(1.0)


def test_upcoming_seasons_skip_completed_draft(data):
    assert data["seasons"] == [2027, 2028, 2029]
    lg = {"league_id": "L", "season": "2026"}
    assert T._upcoming_seasons(lg, [{"league_id": "L", "season": "2026", "status": "pre_draft"}])[0] == 2026


def test_traded_pick_ownership(data):
    pk = next(p for p in data["picks"] if p["id"] == "pk:2027:1:12")
    assert pk["owner"] == "1" and "via" in pk["name"]
    # every team × season × round exists exactly once
    assert len(data["picks"]) == N_TEAMS * 3 * data["rounds"]
    # the weakest team's own next 1st projects early, the strongest's late
    weakest = next(t for t in data["league"]["teams"] if t["rank_now"] == N_TEAMS)
    strongest = next(t for t in data["league"]["teams"] if t["rank_now"] == 1)
    w = next(p for p in data["picks"] if p["id"] == f"pk:2027:1:{weakest['roster_id']}")
    s = next(p for p in data["picks"] if p["id"] == f"pk:2027:1:{strongest['roster_id']}")
    assert w["tier"] == "early" and s["tier"] == "late" and w["value"] > s["value"]


# ---------------------------------------------------------------------------
# Team profiles + suggestions
# ---------------------------------------------------------------------------

def test_profiles_split_league(data):
    profiles = [t["profile"] for t in data["league"]["teams"]]
    assert profiles.count("contender") == 4 and profiles.count("rebuilder") == 4
    assert all(t["need"] in T.POSITIONS for t in data["league"]["teams"])


def test_suggestions_fair_and_owned(data):
    owner = {p["k"]: p["o"] for p in data["players"]}
    pick_owner = {p["id"]: p["owner"] for p in data["picks"]}
    total = 0
    for rid, ideas in data["suggestions"].items():
        assert len(ideas) >= 2, rid
        for i in ideas:
            total += 1
            assert abs(i["pct"]) <= T.FAIR_PCT
            assert i["verdict"] == "Fair"
            for side, team in (("a_gives", i["team_a"]), ("b_gives", i["team_b"])):
                for aid in i[side]:
                    assert (owner.get(aid) or pick_owner.get(aid)) == team
    assert total >= 2 * N_TEAMS


def test_rebuilder_sells_for_youth(data):
    rebuilders = {t["roster_id"] for t in data["league"]["teams"] if t["profile"] == "rebuilder"}
    ages = {p["k"]: p["a"] for p in data["players"]}
    for rid in rebuilders:
        for i in data["suggestions"][rid]:
            if i["kind"] == "sell":
                assert all(aid.startswith("pk:") or (ages.get(aid) or 99) <= 24 for aid in i["b_gives"])


def test_model_only_fallback():
    d = T.build_trade_data(_model_players(), None)
    assert d["league"] is None and d["suggestions"] == {}
    assert d["generic_picks"] and d["pick_table"]
    assert len(d["players"]) == len(_model_players())


# ---------------------------------------------------------------------------
# Sleeper fetch (mocked transport)
# ---------------------------------------------------------------------------

def _mock_client(fail_traded: bool = False, fail_league: bool = False) -> httpx.Client:
    base = "/v1"
    routes = {
        f"{base}/league/L2": {"league_id": "L2", "season": "2026", "previous_league_id": "L1"},
        f"{base}/league/L2/rosters": [{"roster_id": 1, "owner_id": "u1", "players": ["1"]}],
        f"{base}/league/L2/users": [{"user_id": "u1", "display_name": "me"}],
        f"{base}/league/L2/traded_picks": [{"season": "2027", "round": 1, "roster_id": 1, "owner_id": 1}],
        f"{base}/league/L2/drafts": [{"draft_id": "d2", "season": "2026", "status": "complete", "settings": {"rounds": 3}}],
        f"{base}/draft/d2/picks": [{"pick_no": 1, "round": 1, "player_id": "1"}],
        f"{base}/league/L1": {"league_id": "L1", "season": "2025", "previous_league_id": "L0"},
        f"{base}/league/L1/drafts": [{"draft_id": "d1", "season": "2025", "status": "complete", "settings": {"rounds": 3}}],
        f"{base}/draft/d1/picks": [{"pick_no": 1, "round": 1, "player_id": "2"}],
        f"{base}/league/L0": {"league_id": "L0", "season": "2024", "previous_league_id": None},
        f"{base}/league/L0/drafts": [{"draft_id": "d0", "season": "2024", "status": "complete", "settings": {"rounds": 18}}],
    }

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if fail_traded and path.endswith("/traded_picks"):
            return httpx.Response(500)
        if fail_league and path == f"{base}/league/L2":
            return httpx.Response(503)
        if path in routes:
            return httpx.Response(200, json=routes[path])
        return httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_fetch_bundle_walks_previous_leagues_and_skips_startup():
    b = T.fetch_sleeper_bundle("L2", client=_mock_client())
    assert b["draft_seasons"] == ["2025", "2026"]           # 18-round startup draft skipped
    assert {p["player_id"] for p in b["draft_picks"]} == {"1", "2"}
    assert b["traded_picks"] and b["rosters"]


def test_fetch_bundle_degrades_gracefully():
    b = T.fetch_sleeper_bundle("L2", client=_mock_client(fail_traded=True))
    assert b["traded_picks"] == []
    with pytest.raises(Exception):
        T.fetch_sleeper_bundle("L2", client=_mock_client(fail_league=True))


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------

def test_trade_page_and_nav(tmp_path):
    from dynasty_bball import report
    html = report._build_trade_page(None, "points_dhk")
    assert 'href="trade.html" class="active"' in html
    assert "assets/trade_data.js" in html and "assets/style.css" in html
    assert 'href="trade.html"' in report._site_header("index", None, "points_dhk")
    out = report.write_trade_page(str(tmp_path))
    assert (tmp_path / "trade.html").exists() and out.endswith("trade.html")


def test_payload_is_json_serialisable(data):
    blob = json.dumps(data)
    assert "suggestions" in blob
