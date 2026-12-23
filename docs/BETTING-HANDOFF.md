# NBA betting model: handoff (as of Dec 23, 2026)

## 1. Goal and standards (Philip's standing rules)
- Find edges vs. the book's spread and moneyline. Bar for a new rule: **~54%+ ATS** (or ML equivalent) in a historical backtest. Break-even is 52.4%.
- **Every run:**
  1. Grade **all** projected games since the last run (plays and passes), with correct game dates.
  2. Research injuries thoroughly from multiple sources.
  3. Show every game's model spread, projected score, line, edge and play.
  4. Update the **one cumulative record**: ATS overall and by edge bucket, plus moneyline straight up on every model side.
- **Injuries:** check every player's status across multiple sources (official NBA report, team news, beat writers, Sleeper). Include long-term "out X weeks" news. **Never treat "couldn't find it" as playing.**
- **Misses:** treat each miss as a case study. Check the box score, injuries and shooting luck, frame any theory as a null hypothesis, backtest it, and build it in only if it clears 54%.
- **Initiative:** generate and test hypotheses proactively; don't wait for Philip's ideas.
- **Output:** text-friendly tables (monospace), easy to read on a phone.

## 2. The model (slate.py)
```
rating(team) = 0.5 * proxy_rating + 0.5 * 0.7 * ((W% * 82 - 41) / 2.7)
model_home   = rating(home) - rating(away) + 1.63 (home court)
               - home_injury_cost + away_injury_cost + rest_adj
if |model_home| >= 9: shrink 0.45 toward 0      (blowout cap)
edge         = model_home + home_line            (>0 = bet home, <0 = bet away)
projected score: away = (total - m)/2, home = (total + m)/2
win prob     = Phi(m / 12.5)
```
- **proxy_ratings.csv:** built Dec 1 by ridge-regressing earlier model projections (research/proxy.py). It is stale; the win% half keeps it current.
- **Rest:** -1.6 for a team on the 2nd night of a back-to-back. rest_home = +1.6 if the away team is on a back-to-back, -1.6 if the home team is.
- **Injury cost** (points, per team, typed into the slate file):
  - Top scorer / star out: about 2.0 plus an on/off bonus. Range 2.0–3.0; MVP-level (e.g. SGA, Jokic) 4+.
  - Other rotation players out: about 0.5x their star value. Starter 0.5–1.2; bench 0.2–0.5.
  - Multi-starter penalty: +1.2 when the top scorer is out along with other starters.
  - **Long-term absences (out weeks) are already in the record and ratings.** Only charge part of it, or the absence is counted twice.
  - Questionable: weight by play probability (Probable 0.9, GTD/DTD 0.6, Questionable 0.5, Doubtful 0.15, Out 0).
  - Typical values: Dec 23 TOR without Barnes (28 ppg), Leonard and TJD = 4.6; PHI without LeBron and Embiid = 4.5; POR without Lillard, Sharpe, Krejci, Morant doubtful = 4.0.

## 3. Play rules
- Edge **2–4: 1 unit**. Edge **4+: half unit** (the 4+ bucket has not outperformed). Edge **<2: lean** (quarter unit / tracking only).
- **WAIT** if a questionable star decides the edge. Re-run once his status is known.
- Moneyline: consider ML on **+3 to +5.5 underdogs** with an edge (Mavs +3.5 / +125 won outright Dec 22).
- If the line moves a lot from open, assume the market knows an injury. Find it before betting.

## 4. Record (through Dec 22 games)
```
Every game ATS   125-102 (55.1%)
0-1              44-26
1-2              26-28
2-3              22-17
3-4              16-17
4+               17-14
under 2          70-54
2+               55-48
```
- Moneyline on every model side (Dec 2 onward): 21–30, −2.4u. Prices are estimated from the spread when the actual price wasn't saved.
- Real plays: 48–41–1. Quarter-unit leans: 6–9.

**What's in the record:**
- **Before Dec 2:** an aggregate hard-coded in grade.py (`pre=`): all 97–79; 0-1 35–22, 1-2 18–19, 2-3 18–14, 3-4 13–12, 4+ 13–12.
- **Dec 2 onward:** game-level in data/ledger.csv. kind=retro (Dec 2–7, re-run after the fact) or real.
- **Pending:** data/pending.csv holds the **Dec 23** 15-game slate, not yet graded. Picks:
  - 1 unit: POR +10, PHX −2.5, WAS +7.5, MEM −6.5, BKN +11.5.
  - Half unit: LAC +5.5.
  - WAIT: NYK −6.5 (Brunson), MIL +10.5 (Herro), OKC +1.5 (SGA).
  - Leans: MIA −8.5, CHA +3.5, LAL −3.5, DET +2.5, SAC +7.5, PHI +5.5.

## 5. Daily process
1. **Grade:** find finals for every game in data/pending.csv (nba.com game pages, AP / ESPN recaps). Write data/finals/finals_<date>.csv (date,away,home,away_pts,home_pts[,ml_side as American odds on the model side if known]). Run `python3 grade.py <file>`. Update data/record.md.
2. **Study misses:** any 8+ point miss vs. the line gets a case study and a backtest.
3. **Lines:** Philip's bettommyk screenshot if sent. Otherwise handicappershideaway.com daily pages, sportsbrackets, covers, DraftKings.
4. **Injuries:**
   - Sleeper feed (sleeper/sleeper_read.py).
   - The official NBA injury report PDF (ak-static.cms.nba.com/referee/injury/Injury-Report_YYYY-MM-DD_HH_MMAM.pdf).
   - athlonsports "<Team> vs <Team> injury report <date>" pages.
   - talkbasket daily report.
   - ESPN and covers injury pages.
   - Team and beat-writer news for long-term absences.
5. **Records:** update W-L for every team (handicappershideaway lists them; ESPN standings).
6. **Slate file:** write slates/YYYY-MM-DD.csv, run slate.py, and send Philip the full table: model spread, projected score, line, edge, play. Add the injury notes and WAIT conditions.
7. **Timing:** about 12:45 PM CT daily, plus a re-check close to tip for WAIT games.

## 6. Sleeper data
- Philip's repo **pstiehl/Dynasty-Basketball-Model** merged PR #9 (`src/dynasty_bball/sources/sleeper_stats.py`). Each run pulls Sleeper:
  - injury status, body part and notes;
  - season minutes per game and last-14-day minutes per game;
  - fantasy points per game, including recent form.
- It writes data/sleeper/current.json, which is **gitignored**, so nothing is published yet.
- **sleeper/sleeper-data.yml** (add to that repo as .github/workflows/sleeper-data.yml, with Workflow permissions set to read/write) runs every 2 hours. It force-pushes current.json to branch **sleeper-data**.
- Reader: `python3 sleeper/sleeper_read.py NYK MIL OKC` lists injured rotation players with play probabilities, plus players whose recent minutes moved 5+ from their season average.
- A GitHub-native agent can also just run SleeperStats().fetch_current() directly. The Sleeper API needs no key: api.sleeper.app/v1/players/nba, /v1/state/nba, /v1/stats/nba/regular/<season>, api.sleeper.com/stats/nba/<season>/<week>.
- The GitHub Pages site (pstiehl.github.io/Dynasty-Basketball-Model) still showed a July 21 build on Dec 23. The daily-refresh workflow appears to be failing; check it.

## 7. Backtests already run (none built in)
Data used:
- NocturneBear NBA box scores and team totals 2010–2024 (Kaggle / GitHub "NBA Data 2010-2024").
- kyleskom/NBA-Machine-Learning-Sports-Betting `Data/OddsData.sqlite`. Spread is positive when home is favored; Win_Margin = home − away. **Only 2022-23 onward is reliable**: pre-2022 home ATS of about 42% signals bad data.

| Hypothesis | Result |
|---|---|
| Recent defensive activity (steals/blocks per 100, forced TOs, opp 3PA rate, L5/L10 vs season) | Best 53.3% (138–121) 2022–24; the market already prices recent form (closing-line coefficient 0.157 vs actual 0.149). Rejected. |
| Hot players (L5 game score vs season) / rotation players gaining minutes | 47–50% ATS 2022–24 (1,918 games). Rejected. |
| Rotation depth ("Moneyball" Memphis theory) | No edge. |
| Wembanyama vs 7-footers | Small sample, no edge. |
| Fade depleted teams (4+ regulars out) | 54.6%. **Watch list** (small sample), not built in. |
| Star out → bet against | Priced in. No edge. |
| Bounce-back after big loss | No edge. |
| Edge-bucket pattern | 0–1 bucket has the best record; 4+ no better than 2–3. Hence half units at 4+. |
| Also tested or discussed | Back-to-back/travel (kept as the 1.6 rest adjustment), strength of schedule, blowout cap (kept: shrink 0.45 at 9+), altitude, officiating, sharp-money line moves, coaching, role clarity |

## 8. Known weaknesses / todo
1. **Rebuild team ratings from this season's results** (net rating or margin-based, with recency weighting) to replace the stale Dec 1 proxy. Highest priority.
2. Automate injury costs from Sleeper minutes: cost = f(player's mpg × on/off or BPM) instead of hand-typed numbers.
3. Save actual moneyline prices in every slate so ML grading uses real odds.
4. Record closing lines to measure closing-line value (the best early signal of real edge).
5. Lesson (Dec 21): stale sources listed Mobley out when he was starting. Always confirm against the latest official report or Sleeper before tip.
