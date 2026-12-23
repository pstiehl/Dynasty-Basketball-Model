"""Fixture tests for the Sleeper current-stats + injuries adapter (no network)."""
from datetime import date

import pytest

from dynasty_bball.sources import REGISTRY
from dynasty_bball.sources.sleeper_stats import (
    MIN_SEASON_GAMES,
    RECENT_WEIGHT,
    aggregate_games,
    build_records,
    fantasy_points,
    summarize,
)


def _game(pid, d, gid, **stats):
    stats.setdefault("min", 30.0)
    return {"player_id": pid, "date": d, "game_id": gid, "stats": stats}


def test_registered():
    assert "sleeper_stats" in REGISTRY


def test_fantasy_points_dhk_includes_bonuses():
    # 40 pts, 10 reb, 5 ast, 1 dd, one 40-pt bonus, 2 TO
    line = {"pts": 40, "reb": 10, "ast": 5, "dd": 1, "bonus_pt_40p": 1, "to": 2}
    # 20 + 10 + 5 + 1 + 2 - 2
    assert fantasy_points(line, "points_dhk") == pytest.approx(36.0)
    # default: 40 + 12 + 7.5 - 2 (no dd/bonus keys)
    assert fantasy_points(line, "points_default") == pytest.approx(57.5)


def test_aggregate_games_window_dedupe_and_dnp():
    games = [
        _game("1", "2026-12-20", "g1", pts=20),
        _game("1", "2026-12-20", "g1", pts=20),               # duplicate across weeks
        _game("1", "2026-12-01", "g0", pts=99),               # outside window
        _game("1", "2026-12-22", "g2", pts=10),
        {"player_id": "1", "date": "2026-12-23", "game_id": "g3", "stats": {"min": 0}},  # DNP
        _game("2", "2026-12-21", "g4", pts=5),
    ]
    out = aggregate_games(games, since=date(2026, 12, 9))
    assert out["1"]["gp"] == 2
    assert out["1"]["pts"] == 30
    assert out["2"]["gp"] == 1


def _fixture():
    season = {
        "A": {"gp": 20, "min": 700, "pts": 500, "reb": 200, "ast": 100},   # steady
        "B": {"gp": 20, "min": 600, "pts": 300, "reb": 100, "ast": 60},
        "C": {"gp": 2, "min": 20, "pts": 10},                              # too few games
        "TEAM_SAS": {"gp": 20, "min": 4800, "pts": 2400, "reb": 900},      # team totals
        "999": {"gp": 20, "min": 600, "pts": 300},                         # unknown id
    }
    recent = {
        "A": {"gp": 4, "min": 140, "pts": 100, "reb": 40, "ast": 20},       # same rate
        "B": {"gp": 4, "min": 140, "pts": 120, "reb": 40, "ast": 30},       # hot
        "C": {"gp": 1, "min": 10, "pts": 5},
    }
    players = {
        "A": {"full_name": "Alpha", "team": "DEN", "active": True},
        "B": {"full_name": "Bravo", "team": "SAS", "active": True,
              "injury_status": "Out", "injury_body_part": "Ankle", "injury_notes": "sprain"},
        "C": {"full_name": "Charlie", "team": "OKC", "active": True},
        "D": {"full_name": "Delta", "team": "BOS", "active": True, "injury_status": "IR"},
    }
    return summarize(season, recent, players)


def test_summarize_form_blend_and_injuries():
    rows = _fixture()
    a = rows["A"]["points_dhk"]
    assert a["trend"] == pytest.approx(0.0)
    assert a["form_fpg"] == pytest.approx(a["season_fpg"])
    b = rows["B"]["points_dhk"]
    expected = (1 - RECENT_WEIGHT) * b["season_fpg"] + RECENT_WEIGHT * b["recent_fpg"]
    assert b["form_fpg"] == pytest.approx(expected, abs=0.01)
    assert b["trend"] > 0
    # C has one recent game: recent shown but not blended
    assert rows["C"]["points_dhk"]["trend"] is None
    assert rows["B"]["injury"]["status"] == "Out"
    assert rows["B"]["injury"]["body_part"] == "Ankle"
    # injured player with no games still gets a row for the badge
    assert rows["D"]["injury"]["status"] == "IR" and rows["D"]["gp"] == 0
    assert rows["B"]["mpg"] == 30.0
    assert "TEAM_SAS" not in rows and "999" not in rows


def test_build_records_scales_and_filters():
    rows = _fixture()
    recs = build_records(rows, "points_dhk")
    ids = [r.sleeper_id for r in recs]
    assert "C" not in ids and "D" not in ids          # under MIN_SEASON_GAMES
    assert recs[0].market_value == pytest.approx(100.0)
    assert [r.overall_rank for r in recs] == list(range(1, len(recs) + 1))
    assert all(r.source_slug == "sleeper_stats" for r in recs)
    assert all(r.league_format == "points_dhk" for r in recs)
    assert MIN_SEASON_GAMES > 2
