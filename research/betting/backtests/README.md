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

## WAR leap theory (Dec 28)

Phil: players whose WAR over the last five games has jumped (young players take a
leap around this time of year, e.g. Cooper Flagg), and teams playing well with them:
do they cover?

**WAR source.** No public per-game WAR history exists: 538 RAPTOR, hoopR's
player-impact table and Basketball-Reference are season-level, and DARKO only has
scattered dated snapshots. So `war_leap.py` builds per-game WAR from NBA Stats game logs
(`playergamelogs` / `teamgamelogs`, regular season, 2014-15 → today) using the public
GitHub copy [sportsdataverse/hoopR-nba-stats-raw](https://github.com/sportsdataverse/hoopR-nba-stats-raw)
(CC-BY-4.0, updated daily) and **Basketball-Reference's own method**
([BPM 2.0](https://www.basketball-reference.com/about/bpm2.html)): position and offensive-role
regressions, position/role-dependent coefficients, team shooting-context points, a per-game team
adjustment, then VORP = (BPM + 2) × share of team minutes × games/82 and WAR = 2.7 × VORP. Code:
`src/dynasty_bball/betting/war.py`. Everything is pre-game: position/role are re-estimated weekly
from earlier games only, and the game-level team target uses the teams' pre-game net ratings
(bbref uses full-season player BPMs there, which would peek ahead).

Validation against bbref's season tables (Wayback copies; players with 500+ minutes):

| Season | Players | r (VORP) | Mean abs. error VORP | r (BPM) | Mean abs. error BPM |
|---|---|---|---|---|---|
| 2016-17 | 353 | 0.998 | 0.08 | 0.996 | 0.18 |
| 2021-22 | 374 | 0.997 | 0.08 | 0.995 | 0.22 |
| 2023-24 | 360 | 0.998 | 0.09 | 0.995 | 0.24 |
| 2024-25 | 372 | 0.997 | 0.09 | 0.994 | 0.24 |

e.g. Jokić 2023-24 VORP 10.4 (bbref 10.6), LeBron 2016-17 BPM 7.5 (bbref 7.6).

```bash
cd $NBA_HIST/trackraw && git sparse-checkout add \
  '/nba_stats/json/playergamelogs/*/regular-season_base_totals.json' \
  '/nba_stats/json/teamgamelogs/*/regular-season_base_totals.json' \
  '/nba_stats/json/leaguedashplayerbiostats/20*/regular-season_totals.json' '/nba_stats/json/playerindex/*'
python3 war_leap.py build && python3 war_leap.py validate && python3 war_leap.py backtest && python3 war_leap.py flagg
```

**Leap rule (pre-game):** a player's WAR over his last 5 games is 0.5+ above his baseline
(+0.10 WAR per game: season-to-date before those 5 games, blended with 10 games of last season;
15+ games played; 20+ mpg over the 5) and he played the team's last game. Young = age 23 or under.
Hot = won 4+ of the last 5. 25,882 of 25,890 team-games joined (8 unmatched).

| Angle (back the team) | W-L | ATS | n | 2014-20 | 2020-now |
|---|---|---|---|---|---|
| Leap player, any age | 2995-2882 | 51.0% | 5,877 | 50.4% | 51.5% |
| Young leap (age 23 or under) | 1328-1328 | 50.0% | 2,656 | 49.0% | 50.8% |
| Leap AND hot (won 4+ of 5) | 1426-1447 | 49.6% | 2,873 | 48.9% | 50.3% |
| Young leap AND hot | 364-372 | 49.5% | 736 | 52.7% | 47.3% |
| Young leap AND hot, Dec-Feb | 202-212 | 48.8% | 414 | 53.3% | 45.3% |
| Leap AND L5 margin +5 vs season | 1339-1286 | 51.0% | 2,625 | 50.3% | 51.6% |
| Bigger leap (+0.20 WAR/g) | 314-312 | 50.2% | 626 | 48.5% | 51.7% |
| Leap vs prior season only | 2705-2695 | 50.1% | 5,400 | 49.8% | 50.3% |
| Hot alone (control) | 2311-2399 | 49.1% | 4,710 | 49.0% | 49.1% |

Favorites with a leap player: 52.1% (n=3,030); underdogs 49.5%. Dec-Feb 51.1% vs 50.8% the rest
of the season. Only a +0.30 WAR/g leap shows a high rate (12-5), on 17 games.

**Why it fails:** leaps don't last. Over the next 5 games a leap player keeps only 18% of the
jump (young players 21%): WAR/g 0.042 baseline → 0.179 in the leap window → 0.067 next.
Leap teams' margins come in at exactly their season average (+0.0 points) and cover by
+0.1 on average: the 5-game spike is mostly noise, so there is nothing for the line to miss.
**Rejected** (needs 54%). The Betting page shows leap players
for tonight's teams as a 0-point watch flag (`angles.war_leap`, fed by `war.current_leaps`,
four files from the hoopR GitHub copy, about 3 s).

**Mavs / Flagg 2026-27:** Flagg's last-5 WAR was a leap (+0.5 over baseline) after 11 of his
last 13 games (last 5 through Dec 26: 1.75 WAR vs 0.91 baseline; BPM 11.6 vs 7.4 season). Dallas is 8-2 ATS in
the games he entered as a leap player, 12-8 in all graded games (lines start at game 10). Ten
games say nothing next to 5,877.
