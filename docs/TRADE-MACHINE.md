# NBA Trade Machine

`trade_machine.html` ranks hypothetical deadline trades by how likely they
are, and includes a vanilla-JS builder for checking salary matching
between any two teams.

* Code: `src/dynasty_bball/trade_machine/` (`fetch.py` → `engine.py` → `page.py`; `cba.py` for cap rules)
* Snapshots: `data/trade_machine/*.json` (committed fallbacks; CI refreshes them in the
  working tree on every build and never commits them back)
* Build step: `launcher_headless.py` step **5b** (best-effort, about 10 s; any failure falls back to
  the snapshots, and a hard failure only skips the tab)
* Manual refresh: `PYTHONPATH=src python -m dynasty_bball.trade_machine.fetch`
* Tests: `tests/test_trade_machine.py`

## 2026-27 numbers used

| Item | Value | Source |
|---|---|---|
| Salary cap | $164,961,000 | [NBA.com](https://www.nba.com/news/nba-salary-cap-2026-27-season) |
| Luxury tax | $200,428,000 | same |
| First apron | $209,015,000 | same |
| Second apron | $221,686,000 | same |
| Trade deadline | Thu Feb 11, 2027, 3 p.m. ET | [NBA.com trade tracker](https://www.nba.com/news/2026-27-nba-trade-tracker), [Hoops Rumors](https://www.hoopsrumors.com/2026/08/2027-nba-trade-deadline-set-for-february-11.html) |

## Likelihood score (0-100)

| Component | Weight | What drives it |
|---|---|---|
| Seller motivation | 25% | win% below .600, seed 11+ (9-10 partial), last-10 losses, negative point diff |
| Fit / need | 20% | buyer's z-scored weakness at the player's G/F/C spot + upgrade over its weakest starter there |
| Contract expiring | 15% | 1.0 expiring, 0.55 one more year (max 2 years left) |
| Rumor buzz | 15% | full-name mentions in rumor feeds, +3 on SB Nation board, +2 per item naming player + buyer |
| Salary works | 10% | legal under the simplified rule; fewer filler players; penalty for pushing buyer into the tax or for apron teams |
| Deadline proximity | 10% | linear over the last 90 days; expiring deals get full weight |
| Pick assets | 5% | buyer's first-round capital vs. what the deal asks for |

## Simplified salary matching

Incoming ≤ 125% of outgoing + $250K; at/over the first apron 100%; over the
second apron no aggregation; a team staying under the cap can absorb into room.
The real CBA brackets are more generous for small salaries. Not modeled: dead
money, cap holds, trade kickers, base-year compensation, hard caps, the two-month
aggregation wait, Stepien rule and pick protections; only 2-team, 1-headliner trades.

## Sources

Probed 2026-12-28 from a cloud host with a browser user-agent. "No" means the
site blocks cloud servers (or is paywalled): it is cited as a reference only,
and we do not work around the block.

| Source | Offers | Used for | Fetchable from Actions | Refresh |
|---|---|---|---|---|
| [ESPN public API — team rosters + contracts](https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/1/roster) | Every roster with 2026-27 salary, years remaining, option type, trade restriction, trade kicker, injuries, position. | Contracts (salary, expiring flag, options), payroll vs cap/aprons, positions, injuries. | yes | every build |
| [ruhickson/nba-sponsorships — nba_players_2026_27.csv (GitHub, MIT)](https://github.com/ruhickson/nba-sponsorships/blob/main/data/nba_players_2026_27.csv) | 2026-27 salary for every rostered player, keyed by ESPN player id (sourced from ESPN + Basketball-Reference). | Salary backfill for players ESPN has no contract row for (summer 2026 signings, 2026 rookies). | yes (raw.githubusercontent.com) | every build |
| [Basketball-Reference contracts table — public GitHub mirror (willhatz/willhatzinfovizfinal)](https://github.com/willhatz/willhatzinfovizfinal/blob/main/data/salaries.csv) | Every player's salary for 2026-27 through 2031-32. | Years remaining (incl. signed extensions, so they don't read as expiring). | yes (raw.githubusercontent.com; B-Ref itself blocks cloud hosts) | every build |
| [ESPN public API — standings](https://site.api.espn.com/apis/v2/sports/basketball/nba/standings) | Record, conference seed, games back, last-10, streak, point differential. | Seller motivation (struggling teams) and buyer profile (contenders). | yes | every build |
| [ESPN public API — season player stats](https://site.web.api.espn.com/apis/common/v3/sports/basketball/nba/statistics/byathlete?season=2027&seasontype=2&limit=600) | Per-game box score for every player this season. | Player production (Hollinger Game Score per game) and team positional needs. | yes | every build |
| [Hoops Rumors RSS](https://www.hoopsrumors.com/feed) | Rolling trade/rumor headlines and summaries (robots.txt allows /feed). | Rumor buzz: player-name mentions. | yes | every build |
| [RealGM Wiretap RSS](https://basketball.realgm.com/rss/wiretap/0/0.xml) | League-wide news/rumor wire. | Rumor buzz: player-name mentions. (RealGM's HTML pages, incl. the tradeable-picks table, block cloud hosts; only the RSS is used.) | yes (RSS only) | every build |
| [ESPN public API — NBA news](https://site.api.espn.com/apis/site/v2/sports/basketball/nba/news?limit=50) | Latest NBA headlines + descriptions. | Rumor buzz: player-name mentions. | yes | every build |
| [Yahoo Sports NBA RSS](https://sports.yahoo.com/nba/rss/) | NBA headlines incl. trade-candidate pieces. | Rumor buzz: player-name mentions. | yes | every build |
| [SB Nation — 77 NBA trade candidates from every team (Dec 11, 2026)](https://www.sbnation.com/nba/1139102/77-nba-trade-candidates-from-every-team-lakers-bulls-celtics-warriors) | Curated per-team trade-candidate board + notes on which teams have tradeable firsts. | Rumor buzz (on-the-board bonus) and pick-capital notes. Snapshot in data/trade_machine/rumor_boards.json. | yes (snapshotted; article is static) | manual snapshot |
| [Hoops Rumors — Traded first-round picks for 2027 NBA draft](https://www.hoopsrumors.com/2026/09/traded-first-round-picks-for-2027-nba-draft.html) | Who owns each team's 2027 1st, protections, Stepien-rule flags. | Pick assets (own 2027 1st / incoming 1sts). Snapshot in data/trade_machine/picks.json. | yes (snapshotted) | manual snapshot |
| [NBA.com — 2026-27 salary cap announcement](https://www.nba.com/news/nba-salary-cap-2026-27-season) | Official cap, tax, apron, MLE numbers. | Cap/apron thresholds in cba.py. | yes | once a season |
| [NBA.com — 2026-27 trade tracker / key dates](https://www.nba.com/news/2026-27-nba-trade-tracker) | Every official trade; deadline Feb 11, 2027, 3 p.m. ET. | Deadline date; sanity-check that suggested players are still on their teams. | yes | reference |
| [Spotrac — contracts, cap tracker, trade machine, trade candidates](https://www.spotrac.com/nba/trade-candidates) | All player contracts, team cap sheets, a trade machine and a 'reported available' trade-candidates list. | Reference / cross-check of cap figures only (search snippet confirms the same $165M cap, $200.4M tax, $209M/$221.7M aprons). | no (403 bot wall from cloud hosts) | reference |
| [HoopsHype — player salaries + rumors](https://hoopshype.com/salaries/players/) | Salary tables by player/team and a rumor aggregator. | Reference only. | no (402 'Access Restricted' from cloud hosts) | reference |
| [Basketball-Reference — player contracts](https://www.basketball-reference.com/contracts/players.html) | Multi-year contract table with options. | Reference only. | no (403 from cloud hosts) | reference |
| [ESPN Trade Machine / Bobby Marks trade preview](https://www.espn.com/nba/story/_/id/50782048/trade-deadline-preview-30-team-priorities) | The original trade machine; Marks' 30-team deadline priorities and pick notes. | Methodology reference (buyer/seller framing, pick notes). | no (trademachine 403; article partly Insider) | reference |
| [John Hollinger (The Athletic) trade value / Game Score](https://www.espn.com/nba/hollinger/statistics) | Hollinger's trade-value rankings (paywalled) and his public Game Score formula. | Production metric: Hollinger Game Score per game computed from ESPN box stats. | formula only (rankings paywalled — not used) | reference |
| [Fanspo NBA Trade Machine](https://fanspo.com/nba/trade-machine) | Popular fan trade machine with salary checks. | UX reference for the builder (team pick → player select → salary verdict). | page yes, no public data feed | reference |
| [JJNBA Trade Machine — full CBA salary matching](https://jjnba.com/trade/) | Up-to-4-team trades checked against 2026-27 matching brackets, aprons, hard caps. | Cross-check of our simplified matching rule vs. full brackets. | page yes, no public data feed | reference |
