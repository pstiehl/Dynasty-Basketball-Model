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
