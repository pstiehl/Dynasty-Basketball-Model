"""Sleeper NBA current-season stats, recent form and injuries.

Why this source exists
----------------------
Every other production signal in the model is backward-looking by a full
season: ``basketball_reference`` ships a cached ``leaguedash_<season>.json``
for the *previous* season, and the career-arc engine runs on completed
seasons. Nothing told the model what is happening **this** season, or who
is hurt. Sleeper does, and it is the platform Phil's league runs on, so its
stat lines are the ones the league actually scores.

What we pull (all public, no key; same API family as ``sleeper_players``)
--------------------------------------------------------------------------
* ``/v1/state/nba``                         current season + fantasy week
* ``/v1/stats/nba/regular/<season>``        season-to-date totals per player
* ``api.sleeper.com/stats/nba/<season>/<week>?season_type=regular``
                                            per-game lines (with dates) — used
                                            for the last ``RECENT_DAYS`` days
* ``/v1/players/nba``                       injury status / body part / notes

How it enters the model
-----------------------
Fantasy points per game are computed from Sleeper's raw counting stats with
the same ``scoring.LEAGUE_SCORING`` table everyone else uses — including the
DHK double-double / triple-double / technical / flagrant / 40- and 50-point
bonuses that ``basketball_reference`` can't see (Sleeper's totals carry them).

    form_fpg = (1 - RECENT_WEIGHT) * season_fpg + RECENT_WEIGHT * recent_fpg

``recent_fpg`` only counts when the player has ``MIN_RECENT_GAMES`` games in
the window; otherwise ``form_fpg = season_fpg``. ``market_value`` is
``form_fpg`` rescaled so the top player is 100, exactly like
``basketball_reference``. Players under ``MIN_SEASON_GAMES`` are skipped.

Injuries are **shown, not scored**. The model's rule is "no hand-coded
per-player modifiers" (docs/CHANGELOG-model.md), and in dynasty a sprained
ankle shouldn't move a player's value. Status, body part and notes are written
to the ``data/sleeper/current.json`` sidecar and rendered on the rankings
table and player pages.

Default weight 1.0: same as ``basketball_reference`` (realized production),
below DARKO (1.5) and career-arc (1.8), which are the forward-looking signals.
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Iterator, Optional

from .base import BaseSource, RankingRecord

log = logging.getLogger(__name__)

STATE_URL = "https://api.sleeper.app/v1/state/nba"
SEASON_URL = "https://api.sleeper.app/v1/stats/nba/regular/{season}"
WEEK_URL = "https://api.sleeper.com/stats/nba/{season}/{week}"
PLAYERS_URL = "https://api.sleeper.app/v1/players/nba"

SIDECAR = Path("data/sleeper/current.json")
FORMATS = ("points_dhk", "points_default")

MIN_SEASON_GAMES = 5
RECENT_DAYS = 14
MIN_RECENT_GAMES = 3
RECENT_WEIGHT = 0.35

INJURY_ORDER = {"Out": 0, "IR": 0, "Sus": 1, "GTD": 2, "DTD": 3, "Questionable": 3}


# ---------------------------------------------------------------------------
# Pure helpers (fixture-testable, no network)
# ---------------------------------------------------------------------------

def fantasy_points(totals: dict, league_format: str) -> float:
    """Total fantasy points for a stat dict (season totals or one game).

    Unlike ``scoring.per_game_fantasy_points`` this includes the bonus keys:
    Sleeper's totals already count how many 40/50-point games a player had.
    """
    from ..scoring import LEAGUE_SCORING

    scoring = LEAGUE_SCORING.get(league_format, {})
    return sum((totals.get(k) or 0.0) * w for k, w in scoring.items())


def _played(line: dict) -> bool:
    return bool(line) and (line.get("min") or 0) > 0


def aggregate_games(games: list[dict], since: date) -> dict[str, dict]:
    """Sum per-game lines on/after ``since`` by player_id.

    ``games`` is the raw list returned by the weekly endpoint (each entry has
    ``player_id``, ``date`` and ``stats``). Returns {player_id: totals} where
    totals carries a ``gp`` count of games actually played.
    """
    out: dict[str, dict] = {}
    seen: set[tuple[str, str]] = set()
    for g in games:
        pid, d, st = g.get("player_id"), g.get("date"), g.get("stats") or {}
        if not pid or not d or not _played(st):
            continue
        try:
            if date.fromisoformat(d) < since:
                continue
        except ValueError:
            continue
        key = (pid, g.get("game_id") or d)
        if key in seen:  # the same game can appear in two weekly payloads
            continue
        seen.add(key)
        acc = out.setdefault(pid, {"gp": 0, "min": 0.0})
        acc["gp"] += 1
        for k, v in st.items():
            if isinstance(v, (int, float)) and k != "gp":
                acc[k] = acc.get(k, 0.0) + v
    return out


def injury_info(player: dict) -> Optional[dict]:
    status = player.get("injury_status")
    if not status:
        return None
    return {
        "status": status,
        "body_part": player.get("injury_body_part"),
        "notes": player.get("injury_notes"),
        "start": player.get("injury_start_date"),
        "news_updated": player.get("news_updated"),
    }


def summarize(season_totals: dict, recent_totals: dict, players: dict) -> dict[str, dict]:
    """Build the per-player sidecar rows (sleeper_id -> summary)."""
    rows: dict[str, dict] = {}
    for pid, tot in season_totals.items():
        # Sleeper mixes team totals ("TEAM_SAS", ~240 min/G) into the same
        # payload. Only keep ids that are real players in /players/nba.
        if pid not in players or pid.startswith("TEAM_"):
            continue
        gp = int(tot.get("gp") or 0)
        if gp <= 0:
            continue
        rec = recent_totals.get(pid) or {}
        rgp = int(rec.get("gp") or 0)
        row = {
            "name": (players.get(pid) or {}).get("full_name"),
            "team": (players.get(pid) or {}).get("team"),
            "first": (players.get(pid) or {}).get("first_name"),
            "last": (players.get(pid) or {}).get("last_name"),
            "gp": gp,
            "mpg": round((tot.get("min") or 0) / gp, 1),
            "ppg": round((tot.get("pts") or 0) / gp, 1),
            "recent_gp": rgp,
            "recent_mpg": round((rec.get("min") or 0) / rgp, 1) if rgp else None,
        }
        for fmt in FORMATS:
            s = fantasy_points(tot, fmt) / gp
            r = fantasy_points(rec, fmt) / rgp if rgp else None
            use_recent = r is not None and rgp >= MIN_RECENT_GAMES
            row[fmt] = {
                "season_fpg": round(s, 2),
                "recent_fpg": round(r, 2) if r is not None else None,
                "form_fpg": round((1 - RECENT_WEIGHT) * s + RECENT_WEIGHT * r, 2) if use_recent else round(s, 2),
                "trend": round(r - s, 2) if use_recent else None,
            }
        rows[pid] = row
    for pid, p in players.items():
        inj = injury_info(p)
        if inj and p.get("active"):
            rows.setdefault(pid, {
                "name": p.get("full_name"), "first": p.get("first_name"),
                "last": p.get("last_name"), "team": p.get("team"), "gp": 0,
            })["injury"] = inj
    return rows


def build_records(rows: dict[str, dict], league_format: str,
                  captured_at: Optional[datetime] = None) -> list[RankingRecord]:
    captured_at = captured_at or datetime.utcnow()
    scored = [
        (r[league_format]["form_fpg"], pid, r) for pid, r in rows.items()
        if r.get("gp", 0) >= MIN_SEASON_GAMES and league_format in r
    ]
    scored.sort(key=lambda t: t[0], reverse=True)
    if not scored:
        return []
    top = scored[0][0] if scored[0][0] > 0 else 1.0
    return [
        RankingRecord(
            source_slug="sleeper_stats",
            sleeper_id=pid,
            full_name=r.get("name") or "",
            nba_team=r.get("team"),
            overall_rank=rank,
            market_value=round(100.0 * max(0.0, fpg) / top, 3),
            league_format=league_format,
            is_dynasty=True,
            captured_at=captured_at,
        )
        for rank, (fpg, pid, r) in enumerate(scored, start=1)
    ]


# ---------------------------------------------------------------------------
# Adapter
# ---------------------------------------------------------------------------

class SleeperStats(BaseSource):
    slug = "sleeper_stats"
    name = "Sleeper — current-season stats, recent form & injuries"
    category = "model"  # realized production, like basketball_reference
    update_frequency = "daily"
    tos_compliant = True
    default_weight = 1.0
    homepage = "https://docs.sleeper.com/"
    notes = (
        "Season-to-date fantasy points per game from Sleeper (Phil's league platform), "
        f"blended {int(RECENT_WEIGHT * 100)}% with the last {RECENT_DAYS} days. Scored with each "
        "league's own settings, including DD/TD/tech/flagrant and 40/50-point bonuses. "
        "Injury status is displayed but does not change the score."
    )

    def _get(self, url: str, **params):
        resp = self._client.get(url, params=params or None)
        resp.raise_for_status()
        return resp.json()

    def fetch_current(self, today: Optional[date] = None) -> dict[str, dict]:
        today = today or date.today()
        state = self._get(STATE_URL)
        season = str(state.get("season"))
        week = int(state.get("week") or state.get("display_week") or 1)
        season_totals = self._get(SEASON_URL.format(season=season)) or {}
        since = today - timedelta(days=RECENT_DAYS)
        games: list[dict] = []
        for w in range(max(1, week - 2), week + 1):  # fantasy weeks are Mon-Sun; 3 covers 14 days
            try:
                games += self._get(WEEK_URL.format(season=season, week=w), season_type="regular") or []
            except Exception as e:  # recent form is optional; season totals still score
                log.warning("sleeper_stats: week %s fetch failed: %s", w, e)
        players = self._get(PLAYERS_URL) or {}
        rows = summarize(season_totals, aggregate_games(games, since), players)
        SIDECAR.parent.mkdir(parents=True, exist_ok=True)
        SIDECAR.write_text(json.dumps({
            "season": season, "week": week, "as_of": today.isoformat(),
            "recent_days": RECENT_DAYS, "recent_weight": RECENT_WEIGHT,
            "players": rows,
        }, separators=(",", ":")), encoding="utf-8")
        return rows

    def fetch(self) -> Iterator[RankingRecord]:
        rows = self.fetch_current()
        now = datetime.utcnow()
        for fmt in FORMATS:
            yield from build_records(rows, fmt, captured_at=now)


def load_sidecar(path: Path = SIDECAR) -> dict:
    """Read data/sleeper/current.json for the report (empty dict if absent)."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
