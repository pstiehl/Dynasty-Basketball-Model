"""NBA Trade Machine — hypothetical deadline trades ranked by likelihood.

Pipeline:

    fetch.py   — refresh public inputs (ESPN rosters+contracts, standings,
                 player stats, rumor feeds) into data/trade_machine/*.json.
                 Every step is best-effort; committed snapshots are the
                 fallback so the page never breaks.
    cba.py     — 2026-27 cap thresholds + simplified salary matching.
    engine.py  — team needs, seller/buyer profiles, trade generator and
                 the 0-100 likelihood score.
    page.py    — trade_machine.html (ranked cards + vanilla-JS builder).
"""
