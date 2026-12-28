"""NBA Trade Machine: salary matching, score monotonicity, offline page build."""
from datetime import date
from pathlib import Path

import pytest

from dynasty_bball.trade_machine import cba, engine, fetch
from dynasty_bball.trade_machine.page import write_trade_machine_page

M = 1_000_000
SNAP = Path(__file__).resolve().parent.parent / "data" / "trade_machine"


# --------------------------------------------------------------------------- CBA
def test_cap_numbers_match_nba_announcement():
    assert cba.SALARY_CAP == 164_961_000
    assert cba.TAX_LINE == 200_428_000
    assert cba.FIRST_APRON == 209_015_000
    assert cba.SECOND_APRON == 221_686_000
    assert cba.TRADE_DEADLINE.date() == date(2027, 2, 11)
    assert cba.days_to_deadline(date(2026, 12, 28)) == 45


def test_standard_125_plus_250k_rule():
    payroll = 180 * M                      # over cap, under tax/aprons
    assert cba.max_incoming(20 * M, payroll) == pytest.approx(25.25 * M)
    assert cba.side_ok(20 * M, 25.25 * M, payroll)[0]
    assert not cba.side_ok(20 * M, 25.26 * M, payroll)[0]


def test_first_apron_team_limited_to_100_percent():
    payroll = 212 * M
    assert cba.max_incoming(20 * M, payroll) == 20 * M
    assert cba.side_ok(20 * M, 20 * M, payroll)[0]
    assert not cba.side_ok(20 * M, 20.5 * M, payroll)[0]


def test_trade_that_would_push_team_over_first_apron_is_capped():
    payroll = 205 * M                      # 4M under the 1st apron
    lim = cba.max_incoming(20 * M, payroll)
    assert lim < 25.25 * M                 # can't use the full 125%
    assert payroll - 20 * M + lim < cba.FIRST_APRON


def test_second_apron_cannot_aggregate():
    ok, why = cba.side_ok(20 * M, 18 * M, 225 * M, n_outgoing=2)
    assert not ok and "aggregate" in why
    assert cba.side_ok(20 * M, 18 * M, 225 * M, n_outgoing=1)[0]


def test_cap_room_team_can_absorb():
    payroll = 130 * M                      # ~35M of room
    assert cba.side_ok(0, 30 * M, payroll)[0]
    assert not cba.side_ok(0, 40 * M, payroll)[0]


def test_trade_ok_checks_both_sides():
    ok, _ = cba.trade_ok(10 * M, 12 * M, 180 * M, 180 * M)
    assert ok
    ok, why = cba.trade_ok(10 * M, 20 * M, 180 * M, 180 * M)
    assert not ok and "allowed" in why[0]


def test_apron_tiers():
    assert cba.apron_tier(150 * M) == "cap_room"
    assert cba.apron_tier(170 * M) == "over_cap"
    assert cba.apron_tier(201 * M) == "tax"
    assert cba.apron_tier(210 * M) == "apron1"
    assert cba.apron_tier(222 * M) == "apron2"


# --------------------------------------------------------------------------- scoring
BASE = {"seller": 0.5, "fit": 0.5, "contract": 0.55, "buzz": 0.3,
        "salary": 0.9, "deadline": 0.3, "assets": 0.6}


@pytest.mark.parametrize("key", list(engine.WEIGHTS))
def test_likelihood_monotonic_in_each_component(key):
    lo, hi = dict(BASE), dict(BASE)
    lo[key], hi[key] = 0.2, 0.9
    assert engine.likelihood_raw(hi) > engine.likelihood_raw(lo)


def test_weights_sum_to_one_and_score_bounds():
    assert sum(engine.WEIGHTS.values()) == pytest.approx(1.0)
    assert engine.likelihood({k: 0 for k in engine.WEIGHTS}) == 0
    assert engine.likelihood({k: 1 for k in engine.WEIGHTS}) == 100


def test_seller_motivation_monotonic():
    good = {"w": 20, "l": 10, "seed": 4, "l10w": 7, "l10l": 3, "diff": 4.0}
    bad = {"w": 8, "l": 22, "seed": 14, "l10w": 2, "l10l": 8, "diff": -9.0}
    worse = dict(bad, w=5, l=25, l10w=0, l10l=10, diff=-12.0)
    assert engine.seller_motivation(good) < engine.seller_motivation(bad) < engine.seller_motivation(worse)


def test_contract_and_deadline_and_fit_monotonic():
    assert engine.contract_score(1) > engine.contract_score(2) > engine.contract_score(3)
    assert engine.deadline_score(10, 1) > engine.deadline_score(60, 1)
    assert engine.deadline_score(30, 1) > engine.deadline_score(30, 2)
    assert engine.fit_score(0.9, 15, 8) > engine.fit_score(0.3, 15, 8)
    assert engine.fit_score(0.5, 18, 8) > engine.fit_score(0.5, 10, 8)
    assert engine.buzz_score(4, True) > engine.buzz_score(4, False) > engine.buzz_score(0, False)
    assert engine.contention({"w": 25, "l": 8, "seed": 1}) > engine.contention({"w": 16, "l": 16, "seed": 9})
    assert engine.contention({"w": 9, "l": 24, "seed": 13}) == 0


def test_game_score_formula():
    s = {"pts": 20, "fgm": 8, "fga": 16, "ftm": 3, "fta": 4, "reb": 10,
         "stl": 1, "ast": 5, "blk": 1, "pf": 2, "tov": 3}
    expect = 20 + 3.2 - 11.2 - 0.4 + 4.0 + 1 + 3.5 + 0.7 - 0.8 - 3
    assert engine.game_score(s) == pytest.approx(expect)


def test_canon_handles_diacritics_and_suffixes():
    assert engine.canon("Luka Dončić") == engine.canon("Luka Doncic")
    assert engine.canon("Jaime Jaquez Jr.") == "jaime jaquez"


# --------------------------------------------------------------------------- parsers
def test_parse_rss_and_bref_csv():
    xml = ("<rss><channel><item><title>Bucks open to &amp; trading Herro</title>"
           "<description>&lt;p&gt;Tyler Herro talk&lt;/p&gt;</description>"
           "<link>https://x/1</link><pubDate>Mon</pubDate></item></channel></rss>")
    items = fetch.parse_rss(xml, "t")
    assert items[0]["title"] == "Bucks open to & trading Herro"
    assert items[0]["summary"] == "Tyler Herro talk"
    csv = (',,,Salary,Salary,Salary,Salary,Salary,Salary,,-additional\n'
           'Rk,Player,Tm,2026-27,2027-28,2028-29,2029-30,2030-31,2031-32,Guaranteed,-9999\n'
           '1,A Player,MIL,"$33,000,000",,,,,,"$33,000,000",x\n'
           '2,B Player,MEM,"$9,000,000","$9,500,000",,,,,"$18,500,000",y\n')
    rows = fetch.parse_bref_csv(csv)
    assert rows["A Player"]["years"] == 1 and rows["A Player"]["salary"] == 33_000_000
    assert rows["B Player"]["years"] == 2


# --------------------------------------------------------------------------- offline build
@pytest.fixture
def no_network(monkeypatch):
    import httpx

    def boom(*a, **k):
        raise AssertionError("network used in an offline build")

    monkeypatch.setattr(httpx.Client, "send", boom)
    monkeypatch.setattr(httpx, "get", boom)


def test_page_builds_from_committed_snapshot_without_network(tmp_path, no_network):
    res = write_trade_machine_page(str(tmp_path), refresh=False, data_dir=SNAP,
                                   today=date(2026, 12, 28))
    html = (tmp_path / "trade_machine.html").read_text(encoding="utf-8")
    assert res["trades"] >= 10
    assert "NBA <span class=\"accent\">Trade Machine</span>" in html
    assert 'href="trade_machine.html" class="active"' in html
    assert html.count('class="tm-card"') == res["trades"]
    assert "id=\"tm-data\"" in html and "maxIncoming" in html
    assert "nba.com/news/nba-salary-cap-2026-27-season" in html
    assert "spotrac.com" in html and "hoopsrumors.com" in html
    assert (tmp_path / "assets" / "trade_machine.json").exists()


def test_generated_trades_are_legal_and_sorted():
    inputs = engine.load_inputs(SNAP)
    league = engine.build_league(inputs)
    trades = engine.generate_trades(league, inputs, today=date(2026, 12, 28))
    assert trades
    raws = [t["raw"] for t in trades]
    assert raws == sorted(raws, reverse=True)
    for t in trades:
        b, s = league[t["buyer"]], league[t["seller"]]
        ok, _ = cba.trade_ok(t["salary_out"], t["salary_in"], b["payroll"], s["payroll"],
                             a_n=len(t["package"]), b_n=1)
        assert ok, t["rationale"]
        assert engine.seller_motivation(s["standing"]) >= 0.40
        assert (t["target"]["years"] or 1) <= 2
        assert 0 <= t["score"] <= 100


def test_refresh_all_never_raises_offline(tmp_path, no_network):
    status = fetch.refresh_all(tmp_path)
    assert all(v.startswith("snapshot fallback") for v in status.values())
    assert not list(tmp_path.glob("*.json"))     # nothing overwritten on failure
