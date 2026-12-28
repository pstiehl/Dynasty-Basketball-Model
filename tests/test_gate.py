from datetime import datetime, timedelta, timezone

from dynasty_bball.betting.gate import decide, first_tip

PRE = "7,37 15-23 * * *"
TIP = datetime(2026, 12, 28, 0, 30, tzinfo=timezone.utc)   # 6:30 PM CT on Dec 27


def test_pretip_fires_about_an_hour_before_first_tip():
    assert decide("schedule", PRE, TIP - timedelta(minutes=53), TIP, "2026-12-27")[0]
    assert decide("schedule", PRE, TIP - timedelta(minutes=23), TIP, "2026-12-27")[0]   # delayed slot still ok
    assert not decide("schedule", PRE, TIP - timedelta(minutes=110), TIP, "2026-12-27")[0]  # too early
    assert not decide("schedule", PRE, TIP - timedelta(minutes=5), TIP, "2026-12-27")[0]    # too late
    assert not decide("schedule", PRE, TIP + timedelta(minutes=30), TIP, "2026-12-27")[0]   # tipped


def test_pretip_runs_once_per_slate_and_needs_games():
    done = {"run_kind": "pretip", "date": "2026-12-27"}
    assert not decide("schedule", PRE, TIP - timedelta(minutes=23), TIP, "2026-12-27", done)[0]
    assert decide("schedule", PRE, TIP - timedelta(minutes=23), TIP, "2026-12-27", {"run_kind": "pretip", "date": "2026-12-26"})[0]
    assert not decide("schedule", PRE, TIP - timedelta(minutes=50), None, "2026-12-27")[0]   # no games


def test_morning_grade_and_manual_slots():
    winter = datetime(2026, 12, 28, 15, 0, tzinfo=timezone.utc)
    assert decide("schedule", "0 15 * * *", winter) == (True, "slate", "morning")
    assert decide("schedule", "37 15 * * *", winter)[0]
    assert not decide("schedule", "0 14 * * *", winter)[0]
    assert decide("schedule", "0 11 * * *", winter) == (True, "grade", "grade")
    assert decide("push", "", winter) == (True, "slate", "manual")
    assert decide("workflow_dispatch", "", winter)[0]


def test_first_tip_picks_earliest():
    ev = [{"date": "2026-12-29T01:00Z"}, {"date": "2026-12-29T00:30Z"}, {"bad": 1}]
    assert first_tip(ev) == datetime(2026, 12, 29, 0, 30, tzinfo=timezone.utc)
    assert first_tip([]) is None
