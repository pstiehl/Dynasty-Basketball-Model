"""Betting model: parity with slate.py math, injury report parsing, grading, scheduling."""
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from dynasty_bball.betting import injuries, injury_report, ledger, model
from dynasty_bball.betting.run import pick_slate_day, should_slate

FIX = Path(__file__).parent / "fixtures" / "nba_injury_report_2026-12-23_0500PM.pdf"
PROXY = {"AAA": 2.0, "BBB": -1.0}


def _g(**kw):
    g = dict(away="AAA", home="BBB", home_line=3.5, total=220.0, away_w=20, away_l=10,
             home_w=10, home_l=20, away_inj=0.0, home_inj=0.0, rest_home=0.0,
             ml_home=140, ml_away=-166, hold="")
    g.update(kw)
    return g


def test_model_matches_slate_py_formula():
    g = _g(home_line=-3.5)
    rec = lambda w, l: (w / (w + l) * 82 - 41) / 2.7  # noqa: E731
    expect = (0.5 * -1.0 + 0.35 * rec(10, 20)) - (0.5 * 2.0 + 0.35 * rec(20, 10)) + 1.63
    r = model.project(PROXY, g)
    assert r["model_home"] == pytest.approx(round(expect, 1))
    assert r["edge"] == pytest.approx(round(abs(expect - 3.5), 1))
    assert r["side"] == "AAA" and r["play"].endswith("half")   # edge >= 4
    assert r["ml_side"] == -166


def test_blowout_shrink_and_labels():
    big = model.project({"AAA": 10.0, "BBB": -10.0}, _g(home_line=-1.0, away_w=25, away_l=5, home_w=5, home_l=25))
    raw = model.rating({"AAA": 10.0, "BBB": -10.0}, "BBB", 5, 25) - model.rating({"AAA": 10.0, "BBB": -10.0}, "AAA", 25, 5) + 1.63
    assert big["model_home"] == pytest.approx(round(raw + 0.45, 1))
    assert model.play_label(1.9, "X +2", "") == "lean X +2"
    assert model.play_label(2.0, "X +2", "") == "X +2 1u"
    assert model.play_label(5, "X +2", "Star questionable").startswith("WAIT")


def test_injury_pdf_parse():
    p = injury_report.parse_pdf(FIX.read_bytes())
    assert len(p["rows"]) > 100
    ban = next(r for r in p["rows"] if r["player"] == "Banchero,Paolo")
    assert ban["team"] == "ORL" and ban["status"] == "Out"
    assert "Ankle" in ban["reason"]
    assert {r["status"] for r in p["rows"]} <= injury_report.STATUSES


def test_name_keys_match_suffixes():
    assert injury_report.report_name_key("JacksonJr.,Jaren") == injury_report.name_key("Jaren", "Jackson Jr.")
    assert injury_report.report_name_key("Gilgeous-Alexander,Shai") == injury_report.name_key("Shai", "Gilgeous-Alexander")


def _team():
    mk = lambda pid, first, last, ppg, mpg, inj=None, recent=5: {  # noqa: E731
        pid: {"name": f"{first} {last}", "first": first, "last": last, "team": "TTT", "gp": 20,
              "ppg": ppg, "mpg": mpg, "recent_gp": recent, "injury": inj,
              "points_dhk": {"season_fpg": ppg}}}
    rows = {}
    rows.update(mk("1", "Star", "Guy", 28.0, 35.0))
    rows.update(mk("2", "Second", "Star", 20.0, 33.0))
    rows.update(mk("3", "Bench", "Guy", 6.0, 18.0))
    rows.update(mk("4", "Hurt", "Longtime", 15.0, 30.0, {"status": "Out"}, recent=0))
    return rows


def test_team_cost_rules():
    rows = _team()
    rep = {"rows": [
        {"team": "TTT", "player": "Guy,Star", "status": "Out", "reason": ""},
        {"team": "TTT", "player": "Star,Second", "status": "Out", "reason": ""},
        {"team": "TTT", "player": "Guy,Bench", "status": "Questionable", "reason": ""},
    ], "not_submitted": []}
    t = injuries.team_cost("TTT", rows, rep, mvps=set())
    by = {x["player"]: x for x in t["players"]}
    assert by["Star Guy"]["cost"] == pytest.approx(2.8)          # 2.0 + 0.1*(28-20)
    assert by["Second Star"]["cost"] == pytest.approx(1.7)       # 0.085 * 20
    assert by["Bench Guy"]["cost"] == pytest.approx(0.26, abs=0.01)  # 0.5 * max(0.27 mins, 0.085*6 pts)
    # official report silent, Sleeper says Out -> charged, long-term at 40%
    assert by["Hurt Longtime"]["long_term"] and by["Hurt Longtime"]["source"] == "Sleeper"
    assert "Multi-starter penalty" in by
    assert t["cost"] == pytest.approx(sum(x["cost"] for x in t["players"]), abs=0.02)


def test_mvp_cost():
    rows = _team()
    rep = {"rows": [{"team": "TTT", "player": "Guy,Star", "status": "Doubtful", "reason": ""}], "not_submitted": []}
    t = injuries.team_cost("TTT", rows, rep, mvps={"1"})
    assert t["players"][0]["cost"] == pytest.approx(4.0 * 0.85)


def test_grading_and_record():
    pend = [
        {"date": "2026-12-23", "away": "POR", "home": "BOS", "home_line": "-10.0", "model_home": "6.3",
         "ml_side": "", "kind": "real", "play": "POR +10 1u"},
        {"date": "2026-12-23", "away": "DEN", "home": "LAL", "home_line": "-3.5", "model_home": "4.3",
         "ml_side": "-160", "kind": "real", "play": "lean LAL -3.5"},
        {"date": "2026-12-24", "away": "X", "home": "Y", "home_line": "1", "model_home": "1",
         "ml_side": "", "kind": "real", "play": "lean X"},
    ]
    finals = {("2026-12-23", "POR", "BOS"): (100, 108), ("2026-12-23", "DEN", "LAL"): (110, 110 + 3)}
    graded, keep = ledger.grade(pend, finals)
    assert len(graded) == 2 and len(keep) == 1
    por = graded[0]
    assert por["side"] == "POR" and por["ats"] == "W" and por["su"] == "L" and por["stake"] == 1.0
    lal = graded[1]
    assert lal["ats"] == "L" and lal["su"] == "W" and lal["ml"] == -160   # won by 3, line -3.5
    rec = ledger.record(graded, {"ats_all": [10, 5, 0], "ats_bucket": {}, "ml": {"w": 0, "l": 0, "units": 0},
                                 "plays": [0, 0, 0], "leans": [0, 0]})
    assert rec["ats"]["w"] == 11 and rec["ats"]["l"] == 6
    assert rec["plays"]["w"] == 1 and rec["leans"]["l"] == 1


def test_should_slate_handles_dst():
    winter = datetime(2026, 12, 23, 12, tzinfo=ZoneInfo("UTC"))
    summer = datetime(2027, 4, 1, 12, tzinfo=ZoneInfo("UTC"))
    assert should_slate("0 15 * * *", winter) and should_slate("0 23 * * *", winter)
    assert not should_slate("0 14 * * *", winter) and not should_slate("0 22 * * *", winter)
    assert should_slate("0 14 * * *", summer) and should_slate("0 22 * * *", summer)
    assert not should_slate("0 11 * * *", winter)
    assert should_slate("", winter)


def test_pick_slate_day_rolls_past_empty_days():
    from datetime import date
    xmas_eve, xmas = date(2026, 12, 24), date(2026, 12, 25)
    games = {xmas: [{"home": "NYK"}]}
    assert pick_slate_day(xmas_eve, lambda d: games.get(d, [])) == xmas
    assert pick_slate_day(xmas, lambda d: games.get(d, [])) == xmas
    assert pick_slate_day(date(2026, 7, 1), lambda d: []) == date(2026, 7, 1)   # offseason: stay put
