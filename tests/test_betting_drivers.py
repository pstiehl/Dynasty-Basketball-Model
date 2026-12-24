from datetime import date

import pytest

from dynasty_bball.betting import angles, model

PROXY = {"AAA": 2.0, "BBB": -1.0}


def _g(**kw):
    g = dict(away="AAA", home="BBB", home_line=3.5, total=220.0, away_w=20, away_l=10,
             home_w=10, home_l=20, away_inj=1.0, home_inj=2.5, rest_home=1.6,
             ml_home=140, ml_away=-166, hold="")
    g.update(kw)
    return g


@pytest.mark.parametrize("kw", [{}, {"adj_home": -1.2}, {"away_w": 28, "away_l": 2, "home_w": 2, "home_l": 28}])
def test_contributions_sum_to_model(kw):
    g = _g(**kw)
    c = model.contributions(PROXY, g)
    assert sum(c.values()) == pytest.approx(model.model_home(PROXY, g))
    r = model.project(PROXY, g)
    assert sum(r["drivers"].values()) == pytest.approx(r["model_home"], abs=0.1)


def test_angle_adj_moves_model_without_changing_base():
    base = model.model_home(PROXY, _g())
    assert model.model_home(PROXY, _g(adj_home=1.2)) == pytest.approx(base + 1.2)


class _Resp:
    def __init__(self, data):
        self._d = data

    def raise_for_status(self):
        pass

    def json(self):
        return self._d


class FakeESPN:
    """Team AAA: season of +0 margins, last 3 games +12; star 'Kyrie Irving' missed the last 4."""

    def __init__(self, missed=4, hot=12):
        self.missed, self.hot = missed, hot

    def get(self, url, params=None):
        if "schedule" in url:
            ev = []
            for i in range(20):
                m = self.hot if i >= 17 else (-2 if i % 2 else 2)
                d = date(2026, 11, 1 + i).isoformat() + "T23:00Z"
                ev.append({"id": str(i), "date": d, "seasonType": {"type": 2}, "competitions": [{
                    "status": {"type": {"completed": True}},
                    "competitors": [
                        {"team": {"abbreviation": "AAA"}, "score": {"value": 100 + m}},
                        {"team": {"abbreviation": "ZZZ"}, "score": {"value": 100}}]}]})
            return _Resp({"events": ev})
        i = int(params["event"])
        names = ["Role Guy"] + ([] if i >= 20 - self.missed else ["Kyrie Irving"])
        return _Resp({"boxscore": {"players": [{"team": {"abbreviation": "AAA"}, "statistics": [{
            "labels": ["MIN", "PTS"],
            "athletes": [{"athlete": {"displayName": n}, "stats": ["30", "20"]} for n in names]}]}]}})


PLAYERS = [
    {"sleeper_id": "1", "name": "Kyrie Irving", "gp": 15, "mpg": 34, "ppg": 24, "recent_gp": 0},
    {"sleeper_id": "2", "name": "Role Guy", "gp": 20, "mpg": 28, "ppg": 10, "recent_gp": 5},
]
OUT = {"1": ("Out", "report", "ankle")}


def test_hot_without_key_fires():
    a = angles.hot_without_key("AAA", True, PLAYERS, OUT, FakeESPN(), date(2026, 12, 1))
    assert a and a["adj"] == angles.HOT_ADJ and a["player"] == "Kyrie Irving" and a["streak"] == 4


@pytest.mark.parametrize("why", ["underdog", "not_hot", "just_hurt", "playing"])
def test_hot_without_key_needs_every_condition(why):
    fav = why != "underdog"
    esp = FakeESPN(hot=3 if why == "not_hot" else 12, missed=1 if why == "just_hurt" else 4)
    st = {} if why == "playing" else OUT
    assert angles.hot_without_key("AAA", fav, PLAYERS, st, esp, date(2026, 12, 1)) is None


def test_depleted_is_flag_only():
    pl = [{"sleeper_id": str(i), "name": f"P{i}", "gp": 20, "mpg": 25, "ppg": 10} for i in range(5)]
    st = {str(i): ("Out", "", "") for i in range(4)}
    d = angles.depleted("AAA", pl, st, 25)
    assert d and d["n"] == 4 and "adj" not in d
    assert angles.depleted("AAA", pl, {"0": ("Out", "", "")}, 25) is None


def test_page_renders_drivers_section():
    from dynasty_bball.report import _build_betting_page
    r = model.project(PROXY, _g())
    g = dict(r, away="AAA", home="BBB", start="2026-12-24T00:00Z", state="pre", book="ESPN BET",
             inputs=_g(), injuries={"home": {"players": [], "cost": 0}, "away": {"players": [], "cost": 0}},
             angles=[{"name": "Hot without a key guy", "note": "AAA +1.2: test"}],
             flags=[{"note": "BBB missing 4 regulars", "players": ["P1"]}])
    html = _build_betting_page({"games": [g], "date": "2026-12-24"})
    assert "What drives the model" in html and "<svg" in html
    assert "Hot without a key guy" in html and "missing 4 regulars" in html
    assert "54% rule" in html
