"""Per-game WAR (BPM 2.0 -> VORP -> WAR) and the WAR-leap flag."""
from datetime import date

import pytest

from dynasty_bball.betting import angles, war


def test_raw_bpm_matches_bbref_lebron_2017_example():
    # basketball-reference.com/about/bpm2.html worked example: 2017 LeBron per 100 poss,
    # position 2.3, offensive role 1.0 -> raw BPM 15.6 (before the team adjustment)
    p = dict(min=48.0, pts=34.9, fg3m=2.2, ast=11.5, tov=5.4, oreb=1.7, dreb=9.7, stl=1.6,
             blk=0.8, pf=2.4, fga=24.0, fta=9.5)
    tsa = 24.0 + 0.44 * 9.5
    ppt = 1.0 + 4.5 / tsa          # team context that turns 34.9 pts into 30.4 adjusted
    assert war.raw_bpm(p, 2.3, 1.0, team_poss=100.0, team_min=240.0, tm_pts_per_tsa=ppt) == pytest.approx(15.6, abs=0.15)


def _team(gid, ab, pts, d="2026-11-01"):
    return dict(game_id=gid, team_abbreviation=ab, game_date=d, pts=pts, fga=88, fgm=40, fta=22,
                oreb=10, dreb=34, tov=13)


def _player(gid, ab, pid, mins, pts, d="2026-11-01"):
    return dict(game_id=gid, team_abbreviation=ab, game_date=d, player_id=pid, player_name=f"P{pid}",
                min=mins, pts=pts, fgm=pts // 2.5, fga=pts / 1.2, fg3m=1, fta=3, ftm=2, oreb=1, dreb=4,
                ast=3, tov=2, stl=1, blk=0.5, pf=2)


def test_team_adjustment_sums_to_target_and_vorp_formula():
    teams = [_team("g1", "AAA", 110), _team("g1", "BBB", 100)]
    pl = [_player("g1", "AAA", i, 48.0, 22) for i in range(5)] + \
         [_player("g1", "BBB", 10 + i, 48.0, 20) for i in range(5)]
    rows = war.game_war(pl, teams, war.season_roles(pl))
    a = [r for r in rows if r["team"] == "AAA"]
    poss = war._poss(teams[0], teams[1])
    nr = 100 * 10 / poss
    target = nr / 2 + 0.175 * 5          # Q = 0 (no history), half the net rating, lead effect
    assert sum(r["bpm"] for r in a) == pytest.approx(target, abs=0.01)   # 5 players x full share
    for r in rows:
        assert r["vorp"] == pytest.approx((r["bpm"] + 2.0) * 1.0 / 82, abs=1e-4)
        assert r["war"] == pytest.approx(2.7 * r["vorp"], abs=1e-4)


def _g(pid, i, w, mins=30.0, team="AAA"):
    return dict(pid=pid, name="Young Star", team=team, game_id=f"g{i:03d}",
                date=f"2026-11-{i + 1:02d}", min=mins, bpm=0.0, war=w)


def test_leap_players_flags_a_real_jump_only():
    steady = [_g(1, i, 0.05) for i in range(20)]
    jump = [_g(2, i, 0.05) for i in range(15)] + [_g(2, i, 0.25) for i in range(15, 20)]
    low_min = [_g(3, i, 0.05) for i in range(15)] + [_g(3, i, 0.25, mins=12) for i in range(15, 20)]
    out = war.leap_players(steady + jump + low_min, ages={2: 20})
    assert [r["pid"] for r in out] == [2]
    assert out[0]["jump"] == pytest.approx(1.0, abs=0.01)     # +0.2/g over 5 games
    assert out[0]["age"] == 20
    # a strong prior season raises the baseline and removes the leap
    assert war.leap_players(jump, prior_rate={2: 0.5}) == []


def test_war_leap_is_flag_only():
    leaps = {"DAL": [dict(name="Cooper Flagg", age=20.0, jump=0.84)]}
    f = angles.war_leap("DAL", leaps)
    assert f and "adj" not in f
    assert f["players"] == ["Cooper Flagg (20) +0.84 WAR last 5"]
    assert "not scored" in f["note"]
    assert angles.war_leap("BOS", leaps) is None
    assert angles.war_leap("BOS", {}) is None


def test_season_end():
    assert war.season_end(date(2026, 12, 28)) == 2027
    assert war.season_end(date(2027, 3, 1)) == 2027
    assert war.season_end(date(2027, 10, 21)) == 2028


def test_page_shows_war_leap_flag():
    from dynasty_bball.betting import model
    from dynasty_bball.report import _build_betting_page
    proxy = {"AAA": 1.0, "BBB": -1.0}
    inp = dict(away="AAA", home="BBB", home_line=-2.0, total=220.0, away_w=10, away_l=10, home_w=10,
               home_l=10, away_inj=0.0, home_inj=0.0, rest_home=0.0, ml_home=None, ml_away=None, hold="")
    r = model.project(proxy, inp)
    f = angles.war_leap("AAA", {"AAA": [dict(name="Cooper Flagg", age=20.0, jump=0.84)]})
    g = dict(r, start="2026-12-28T00:00Z", state="pre", book="ESPN BET", inputs=inp,
             injuries={"home": {"players": [], "cost": 0}, "away": {"players": [], "cost": 0}},
             angles=[], flags=[f])
    html = _build_betting_page({"games": [g], "date": "2026-12-28"})
    assert "WAR leap" in html and "Cooper Flagg (20) +0.84 WAR last 5" in html
    assert r["model_home"] == model.project(proxy, inp)["model_home"]   # flag adds 0 points
