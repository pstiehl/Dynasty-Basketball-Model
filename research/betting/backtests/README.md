# Betting backtests (Dec 2026)

Data: every NBA regular-season game 2013-14 → 2026-12-23 from ESPN (scoreboard, box
scores, closing spread) — 16,146 games, 16,128 with a line. Stdlib only.

```bash
export NBA_HIST=/path/to/nba-hist     # cache dir (~1.5 GB of JSON)
python3 fetch.py        # downloads scoreboards, summaries, odds (resumable)
python3 build.py        # -> games.json, rows.json (one row per team-game)
python3 analyze.py      # hot teams / missing players
python3 depleted.py     # fade depleted teams
python3 trades.py       # midseason trade buyers/sellers
python3 mavs_trade.py   # 2024 Mavs P.J. Washington / Gafford case study
```

Rule (HANDOFF): a new angle needs ~54% ATS in a backtest to be scored. Break-even at -110 is 52.4%.

| Angle | ATS | n | Decision |
|---|---|---|---|
| Hot without a key guy, favorite (L3/L4 margin +6 vs season, key player out 3-15 games) | 55.9% | 521 | **Scored +1.2 pts** (`betting/angles.py`). 2013-22 53.2%, 2022-now 59.7% |
| Same, underdog | 50.0% | 746 | not used |
| Fade depleted (4+ regulars out), all seasons | 52.6% | 1,472 | Flag only. Fails 54% |
| Fade depleted, 2020-21 → now | 55.6% | 547 | Watch (2013-20: 50.8%) |
| Trade buyers (got the better player), games 1-10 after | 53.2% | 481 | Rejected |
| Trade buyers, all games after | 50.3% | 1,432 | Rejected (49.1% before the trade) |
| Trade buyers that were below .500 | 52.9% | 614 | Rejected |
| Fade trade sellers | 49.8% | 2,295 | Rejected |
| Hot teams alone (L4 average cover +5) | 51.5% | 4,857 | Rejected |
| Fade team on B2B vs rested | 51.5% | 3,720 | Already a model input (rest 1.6) |
| Bet against team missing top-2 scorer | 50.7% | 6,411 | Rejected |
| Home teams (control) | 49.4% | 13,830 | — |

Trade detection: a player with 5+ games for team A who then plays for team B the same
season; arrivals within 10 days grouped into one event. Picks aren't in box scores.
Buyer margin moved -0.4 → 0.0 after trades and the market moved -0.2 → +0.1: the
market prices the upgrade right away.

## Style / energy theory (Dec 24)

Do teams that run good half-court offense, take transition chances and play
engaged defense cover more? Two data sources, all features pre-game
(season-to-date or last 10), ranked within the league on that date:

* **Play-by-play possessions 2013-14 → 2024-25** (pbpstats logs via
  [shufinskiy/nba_data](https://github.com/shufinskiy/nba_data); `parse_pbp.py`, `style.py`).
  Transition = live-ball possession ending within 8 s; half-court = > 8 s.
* **ESPN box scores 2013-14 → now** (`espn_style.py`): fast-break points,
  assists per FG made, steals + blocks + forced turnovers.

| Angle (team top 20%, opponent not) | ATS | n |
|---|---|---|
| Defensive engagement, last 10 (opp half-court pts/poss) | 51.3% | 4,100 |
| Forced turnovers per poss | 51.3% | 4,104 |
| Transition efficiency, last 10 | 51.0% | 4,070 |
| Transition frequency | 50.2% | 4,052 |
| Half-court offense | 49.5% | 4,045 |
| Pace | 49.1% | 4,068 |
| Complete team (top third half-court O + transition + D) | 49.1% | 2,480 |
| ESPN: all three top third, last 10 | 50.0% | 1,683 |
| ESPN: assist rate (structure) | 51.5% | 3,772 |

None clear break-even. Good-style teams win more, but their lines already reflect it.

**Tracking (miles run, speed, touches, passes, contested shots):** NBA.com's
per-game tracking box scores for every regular-season game 2013-14 → Dec 2026
(16,049 games), from the public GitHub copy
[sportsdataverse/hoopR-nba-stats-raw](https://github.com/sportsdataverse/hoopR-nba-stats-raw)
(CC-BY-4.0, `nba_stats/json/boxscoreplayertrackv3`). No NBA.com request is made.
`track.py` reads a sparse clone:

```bash
git init trackraw && cd trackraw
git remote add origin https://github.com/sportsdataverse/hoopR-nba-stats-raw.git
git fetch --depth 1 --filter=blob:none origin main
git sparse-checkout set --no-cone '/nba_stats/json/boxscoreplayertrackv3/20*/002*' '/nba_stats/json/scheduleleaguev2/*'
git checkout FETCH_HEAD
```

| Angle (team top 20%, opponent not) | ATS | n |
|---|---|---|
| Outran opponent (season miles minus opponent's) | 52.4% | 4,373 |
| Shots left open for us, last 10 | 52.4% | 4,500 |
| Fade the lowest-miles team | 52.0% | 4,375 |
| Miles run, last 10 | 51.1% | 4,456 |
| Defensive contests | 51.2% | 4,386 |
| High energy: top third miles AND speed | 51.5% | 5,891 |
| Energy rising (last-10 miles + contests vs season) | 49.7% | 2,960 |
| Energy + half-court + transition (top third all, to 2024-25) | 48.0% | 611 |

Small, steady leans (51-52%) but none near 54%. Deflections and loose balls
(hustle box scores) have no public per-game copy, so they are not tested.
