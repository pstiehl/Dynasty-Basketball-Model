"""Every external source the trade machine looked at, and how it is used.

``fetch_actions``: whether a plain HTTP client on a cloud host (this
build box and GitHub Actions runners) can read it. Probed 2026-12-28 with
curl + a browser UA; "no" sources are cited as references only — we do
not work around bot blocks or paywalls.
"""
from __future__ import annotations

SOURCES: list[dict] = [
    {
        "key": "espn_rosters",
        "name": "ESPN public API — team rosters + contracts",
        "url": "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/1/roster",
        "offers": "Every roster with 2026-27 salary, years remaining, option type, trade "
                  "restriction, trade kicker, injuries, position.",
        "used_for": "Contracts (salary, expiring flag, options), payroll vs cap/aprons, "
                    "positions, injuries.",
        "fetch_actions": "yes",
        "refresh": "every build",
    },
    {
        "key": "gh_salaries",
        "name": "ruhickson/nba-sponsorships — nba_players_2026_27.csv (GitHub, MIT)",
        "url": "https://github.com/ruhickson/nba-sponsorships/blob/main/data/nba_players_2026_27.csv",
        "offers": "2026-27 salary for every rostered player, keyed by ESPN player id "
                  "(sourced from ESPN + Basketball-Reference).",
        "used_for": "Salary backfill for players ESPN has no contract row for (summer 2026 "
                    "signings, 2026 rookies).",
        "fetch_actions": "yes (raw.githubusercontent.com)",
        "refresh": "every build",
    },
    {
        "key": "gh_bref",
        "name": "Basketball-Reference contracts table — public GitHub mirror (willhatz/willhatzinfovizfinal)",
        "url": "https://github.com/willhatz/willhatzinfovizfinal/blob/main/data/salaries.csv",
        "offers": "Every player's salary for 2026-27 through 2031-32.",
        "used_for": "Years remaining (incl. signed extensions, so they don't read as expiring).",
        "fetch_actions": "yes (raw.githubusercontent.com; B-Ref itself blocks cloud hosts)",
        "refresh": "every build",
    },
    {
        "key": "espn_standings",
        "name": "ESPN public API — standings",
        "url": "https://site.api.espn.com/apis/v2/sports/basketball/nba/standings",
        "offers": "Record, conference seed, games back, last-10, streak, point differential.",
        "used_for": "Seller motivation (struggling teams) and buyer profile (contenders).",
        "fetch_actions": "yes",
        "refresh": "every build",
    },
    {
        "key": "espn_stats",
        "name": "ESPN public API — season player stats",
        "url": "https://site.web.api.espn.com/apis/common/v3/sports/basketball/nba/statistics/byathlete?season=2027&seasontype=2&limit=600",
        "offers": "Per-game box score for every player this season.",
        "used_for": "Player production (Hollinger Game Score per game) and team positional needs.",
        "fetch_actions": "yes",
        "refresh": "every build",
    },
    {
        "key": "hoopsrumors_feed",
        "name": "Hoops Rumors RSS",
        "url": "https://www.hoopsrumors.com/feed",
        "offers": "Rolling trade/rumor headlines and summaries (robots.txt allows /feed).",
        "used_for": "Rumor buzz: player-name mentions.",
        "fetch_actions": "yes",
        "refresh": "every build",
    },
    {
        "key": "realgm_wiretap",
        "name": "RealGM Wiretap RSS",
        "url": "https://basketball.realgm.com/rss/wiretap/0/0.xml",
        "offers": "League-wide news/rumor wire.",
        "used_for": "Rumor buzz: player-name mentions. (RealGM's HTML pages, incl. the "
                    "tradeable-picks table, block cloud hosts; only the RSS is used.)",
        "fetch_actions": "yes (RSS only)",
        "refresh": "every build",
    },
    {
        "key": "espn_news",
        "name": "ESPN public API — NBA news",
        "url": "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/news?limit=50",
        "offers": "Latest NBA headlines + descriptions.",
        "used_for": "Rumor buzz: player-name mentions.",
        "fetch_actions": "yes",
        "refresh": "every build",
    },
    {
        "key": "yahoo_rss",
        "name": "Yahoo Sports NBA RSS",
        "url": "https://sports.yahoo.com/nba/rss/",
        "offers": "NBA headlines incl. trade-candidate pieces.",
        "used_for": "Rumor buzz: player-name mentions.",
        "fetch_actions": "yes",
        "refresh": "every build",
    },
    {
        "key": "sbnation_board",
        "name": "SB Nation — 77 NBA trade candidates from every team (Dec 11, 2026)",
        "url": "https://www.sbnation.com/nba/1139102/77-nba-trade-candidates-from-every-team-lakers-bulls-celtics-warriors",
        "offers": "Curated per-team trade-candidate board + notes on which teams have tradeable firsts.",
        "used_for": "Rumor buzz (on-the-board bonus) and pick-capital notes. Snapshot in "
                    "data/trade_machine/rumor_boards.json.",
        "fetch_actions": "yes (snapshotted; article is static)",
        "refresh": "manual snapshot",
    },
    {
        "key": "hoopsrumors_picks",
        "name": "Hoops Rumors — Traded first-round picks for 2027 NBA draft",
        "url": "https://www.hoopsrumors.com/2026/09/traded-first-round-picks-for-2027-nba-draft.html",
        "offers": "Who owns each team's 2027 1st, protections, Stepien-rule flags.",
        "used_for": "Pick assets (own 2027 1st / incoming 1sts). Snapshot in "
                    "data/trade_machine/picks.json.",
        "fetch_actions": "yes (snapshotted)",
        "refresh": "manual snapshot",
    },
    {
        "key": "nba_cap",
        "name": "NBA.com — 2026-27 salary cap announcement",
        "url": "https://www.nba.com/news/nba-salary-cap-2026-27-season",
        "offers": "Official cap, tax, apron, MLE numbers.",
        "used_for": "Cap/apron thresholds in cba.py.",
        "fetch_actions": "yes",
        "refresh": "once a season",
    },
    {
        "key": "nba_tracker",
        "name": "NBA.com — 2026-27 trade tracker / key dates",
        "url": "https://www.nba.com/news/2026-27-nba-trade-tracker",
        "offers": "Every official trade; deadline Feb 11, 2027, 3 p.m. ET.",
        "used_for": "Deadline date; sanity-check that suggested players are still on their teams.",
        "fetch_actions": "yes",
        "refresh": "reference",
    },
    {
        "key": "spotrac",
        "name": "Spotrac — contracts, cap tracker, trade machine, trade candidates",
        "url": "https://www.spotrac.com/nba/trade-candidates",
        "offers": "All player contracts, team cap sheets, a trade machine and a 'reported "
                  "available' trade-candidates list.",
        "used_for": "Reference / cross-check of cap figures only (search snippet confirms the "
                    "same $165M cap, $200.4M tax, $209M/$221.7M aprons).",
        "fetch_actions": "no (403 bot wall from cloud hosts)",
        "refresh": "reference",
    },
    {
        "key": "hoopshype",
        "name": "HoopsHype — player salaries + rumors",
        "url": "https://hoopshype.com/salaries/players/",
        "offers": "Salary tables by player/team and a rumor aggregator.",
        "used_for": "Reference only.",
        "fetch_actions": "no (402 'Access Restricted' from cloud hosts)",
        "refresh": "reference",
    },
    {
        "key": "bbref",
        "name": "Basketball-Reference — player contracts",
        "url": "https://www.basketball-reference.com/contracts/players.html",
        "offers": "Multi-year contract table with options.",
        "used_for": "Reference only.",
        "fetch_actions": "no (403 from cloud hosts)",
        "refresh": "reference",
    },
    {
        "key": "espn_tm",
        "name": "ESPN Trade Machine / Bobby Marks trade preview",
        "url": "https://www.espn.com/nba/story/_/id/50782048/trade-deadline-preview-30-team-priorities",
        "offers": "The original trade machine; Marks' 30-team deadline priorities and pick notes.",
        "used_for": "Methodology reference (buyer/seller framing, pick notes).",
        "fetch_actions": "no (trademachine 403; article partly Insider)",
        "refresh": "reference",
    },
    {
        "key": "hollinger",
        "name": "John Hollinger (The Athletic) trade value / Game Score",
        "url": "https://www.espn.com/nba/hollinger/statistics",
        "offers": "Hollinger's trade-value rankings (paywalled) and his public Game Score formula.",
        "used_for": "Production metric: Hollinger Game Score per game computed from ESPN box stats.",
        "fetch_actions": "formula only (rankings paywalled — not used)",
        "refresh": "reference",
    },
    {
        "key": "fanspo",
        "name": "Fanspo NBA Trade Machine",
        "url": "https://fanspo.com/nba/trade-machine",
        "offers": "Popular fan trade machine with salary checks.",
        "used_for": "UX reference for the builder (team pick → player select → salary verdict).",
        "fetch_actions": "page yes, no public data feed",
        "refresh": "reference",
    },
    {
        "key": "jjnba",
        "name": "JJNBA Trade Machine — full CBA salary matching",
        "url": "https://jjnba.com/trade/",
        "offers": "Up-to-4-team trades checked against 2026-27 matching brackets, aprons, hard caps.",
        "used_for": "Cross-check of our simplified matching rule vs. full brackets.",
        "fetch_actions": "page yes, no public data feed",
        "refresh": "reference",
    },
]
