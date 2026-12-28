"""Generate a multi-page HTML site of the dynasty basketball model.

Output structure::

    dynasty_site/
        index.html                — landing page: methodology, top divergences
        rankings.html             — full top-300 ranking table
        league.html               — paste-a-Sleeper-NBA-league-id evaluator
        trade.html                — dynasty trade calculator + suggestions
        sources.html              — per-source methodology
        players/<slug>.html       — per-player detail page
        assets/style.css          — shared styles
        assets/model_scores.json  — composite scores keyed by sleeper_id

Visual reference: courtconsensus.com (clean white/dark theme, NBA-orange
accents). Built from scratch; no copied code.
"""
from __future__ import annotations
import json
import re
from datetime import datetime
from pathlib import Path
from sqlalchemy import select, func

from .db.session import get_session
from .db.models import Player, CompositeScore, Source


# ---------------------------------------------------------------------------
# Source descriptions (extend as more adapters land)
# ---------------------------------------------------------------------------

SOURCE_DESCRIPTIONS: dict[str, dict] = {
    "darko": {
        "blurb": (
            "Kostya Medvedovsky's Daily Adjusted and Regressed Kalman "
            "Optimized projections — current-season DPM impact metric "
            "plus a survival model for years remaining."
        ),
        "type": "Analytics model",
        "strength": (
            "The only free, public, transparent player-impact metric "
            "(O-DPM / D-DPM) with a built-in longevity signal. Both "
            "inputs are exactly what a dynasty model needs."
        ),
        "weakness": (
            "Hosted as a Shiny app — no documented JSON API, so we scrape "
            "the underlying WebSocket protocol. Outage / breakage risk "
            "is mitigated by a CSV fallback at data/darko/darko_dump.csv."
        ),
        "weight_justification": (
            "Default weight 1.5 — the highest in PR #1. Justified because "
            "DARKO bundles impact metric + longevity in one source, which "
            "no public alternative does. Track-record multiplier will "
            "adjust this once we have NBA production backtests."
        ),
    },
    "court_consensus": {
        "blurb": (
            "Crowdsourced ELO-based dynasty NBA rankings from "
            "courtconsensus.com. Players are ranked via head-to-head "
            "community voting (76k+ data points and growing); the ELO "
            "score is the consensus signal."
        ),
        "type": "Market / consensus",
        "strength": (
            "Anchors the model against community consensus. Rookie ranks "
            "that DARKO's longevity bonus over-inflates are sanded down "
            "by CC's voted-on ranking of those same prospects (typical "
            "CC placement for hyped rookies: #30–60, not the top 15)."
        ),
        "weakness": (
            "Crowd-derived — prone to recency bias and hype. Not an "
            "impact metric or a longevity model; complements DARKO "
            "rather than competing with it."
        ),
        "weight_justification": (
            "Default weight 1.0 — standard consensus baseline. DARKO "
            "remains heavier at 1.5 because it carries impact + "
            "longevity that CC by design lacks."
        ),
    },
    "vecenie": {
        "blurb": (
            "Sam Vecenie's Big Board (The Athletic). The de-facto "
            "industry consensus for pre-NBA prospect evaluation; ranks "
            "are loaded from a local CSV drop because the underlying "
            "board is paywalled."
        ),
        "type": "Expert (single analyst)",
        "strength": (
            "Documented strong track record on NBA draft prospect "
            "translation. The football-side analog would be Lance "
            "Zierlein."
        ),
        "weakness": (
            "Manual CSV drop — only as fresh as the last update. "
            "Rookie-signal source: players who appear ONLY on the Big "
            "Board are filtered out of the top of the composite to "
            "prevent draft-prospect squatting."
        ),
        "weight_justification": (
            "Default weight 1.3 — elevated single-analyst weight. "
            "Track-record multiplier will adjust once we have a "
            "production backtest."
        ),
    },
    "basketball_reference": {
        "blurb": (
            "Realized per-game NBA box-score production via nba_api's "
            "LeagueDashPlayerStats endpoint. The first format-aware "
            "signal in the model — fantasy_ppg is computed per league "
            "format from scoring.LEAGUE_SCORING so points_dhk and "
            "points_default produce different rankings."
        ),
        "type": "Model (realized production)",
        "strength": (
            "Ground truth. Every other source is opinion or projection; "
            "this one is what actually happened on the floor last season. "
            "Drives the divergence between scoring formats."
        ),
        "weakness": (
            "Backward-looking. A player who just broke out mid-season will "
            "be undervalued; a player who just fell off will be overvalued. "
            "DD% / TD% intentionally skipped in v1 to keep API cost low."
        ),
        "weight_justification": (
            "Default weight 1.2. Below DARKO (1.5, forward-looking impact "
            "+ longevity) because BBRef is retrospective; above Court "
            "Consensus (1.0) because it's hard ground truth rather than "
            "crowd opinion. Track-record multiplier will float this once "
            "the backtest pipeline runs."
        ),
    },
    "career_arc": {
        "blurb": (
            "KNN over a 1980-present historical NBA corpus. For each "
            "current player at age A, finds the top-20 historical "
            "player-seasons at age A±1 with matching production profile, "
            "then projects remaining-career fantasy points by aggregating "
            "those comps' actual remaining careers."
        ),
        "type": "Model (similarity)",
        "strength": (
            "The only source in the composite that produces a "
            "forward-looking, longevity-aware dynasty value grounded in "
            "actual historical career arcs. Replaces DARKO's broken "
            "survival curves (Cooper Flagg retiring at 28, etc.) as the "
            "primary longevity input."
        ),
        "weakness": (
            "Historical comps are profile-based, not narrative-based: "
            "a player with an unusual injury history (e.g. an ankle that "
            "will rob 5 years off a long-career comp) gets credit for "
            "the median comp's longevity. Censored comps (players whose "
            "careers are still active at corpus end) are treated as lower "
            "bounds, which biases projections for active-era comps slightly "
            "low. The position bucket is heuristic, derived from stats, "
            "not from official roster designations."
        ),
        "weight_justification": (
            "Default weight 1.8 — the highest in the composite. Justified "
            "because dynasty value is fundamentally about what a player "
            "will produce going forward, and this is the only source that "
            "directly projects that. DARKO's weight dropped 1.5 → 0.8 in "
            "the same release because its longevity signal is now "
            "superseded; DARKO contributes only its current-skill DPM."
        ),
    },
    "historical_nba": {
        "blurb": (
            "Every NBA player-season since 1980, pulled via "
            "nba_api.LeagueDashPlayerStats and cached as JSON under "
            "data/historical_nba/. Backs the career_arc similarity engine; "
            "does not emit Ranking rows directly."
        ),
        "type": "Reference data",
        "strength": "45 seasons of consistent box-score data.",
        "weakness": (
            "Backward-looking by definition. Pre-1980 seasons excluded "
            "because 3PT and full STL/BLK tracking weren't standardized."
        ),
        "weight_justification": (
            "N/A — backs career_arc, not weighted directly."
        ),
    },
    "sleeper_players": {
        "blurb": "Sleeper's canonical NBA player ID map. Used internally; does not contribute to scoring.",
        "type": "Reference data",
        "strength": "Links every source to a single player identity.",
        "weakness": "Not a ranking source.",
        "weight_justification": "N/A — does not contribute to composite scoring.",
    },
}

POSITION_COLOR = {
    "PG": "#ea580c",  # NBA orange
    "SG": "#dc2626",
    "SF": "#16a34a",
    "PF": "#2563eb",
    "C":  "#7c3aed",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _slugify(name: str, player_id: int) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
    return f"{s or 'player'}-{player_id}"


def _esc(s) -> str:
    if s is None:
        return ""
    return (
        str(s)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _pos_badge(pos: str | None) -> str:
    if not pos:
        return '<span class="pos-badge" style="background:#9ca3af">—</span>'
    color = POSITION_COLOR.get(pos.upper(), "#6b7280")
    return f'<span class="pos-badge" style="background:{color}">{_esc(pos)}</span>'



# ---------------------------------------------------------------------------
# Sleeper current-season stats + injuries (sidecar from sources/sleeper_stats)
# ---------------------------------------------------------------------------

_INJ_STYLE = {
    "Out": "#dc2626", "IR": "#7f1d1d", "Sus": "#6b21a8",
    "GTD": "#d97706", "DTD": "#ca8a04", "Questionable": "#ca8a04",
}


def _sleeper_current() -> dict:
    try:
        from .sources.sleeper_stats import load_sidecar
        return load_sidecar()
    except Exception:
        return {}


def _sleeper_row(sc: dict, p) -> dict:
    if not p.sleeper_id:
        return {}
    return (sc.get("players") or {}).get(str(p.sleeper_id)) or {}


def _injury_badge(row: dict) -> str:
    inj = row.get("injury") or {}
    st = inj.get("status")
    if not st:
        return ""
    tip = " · ".join(x for x in (st, inj.get("body_part"), inj.get("notes")) if x)
    color = _INJ_STYLE.get(st, "#6b7280")
    return (
        f' <span title="{_esc(tip)}" style="background:{color};color:white;padding:1px 5px;'
        f'border-radius:3px;font-size:10px;margin-left:4px;vertical-align:middle">{_esc(st)}</span>'
    )


def _form_cell(row: dict, league_format: str) -> str:
    f = row.get(league_format) or {}
    rec, trend = f.get("recent_fpg"), f.get("trend")
    if rec is None:
        szn = f.get("season_fpg")
        return f'<span style="color:var(--muted)">{szn:.1f}</span>' if szn is not None else "—"
    arrow = ""
    if trend is not None and trend >= 2:
        arrow = ' <span style="color:#16a34a">▲</span>'
    elif trend is not None and trend <= -2:
        arrow = ' <span style="color:#dc2626">▼</span>'
    return f"{rec:.1f}{arrow}"


def _divergence_chip(div: int | None) -> str:
    if div is None:
        return '<span class="div-chip div-none">—</span>'
    if div >= 20:
        return f'<span class="div-chip div-up-big">▲ +{div}</span>'
    if div >= 5:
        return f'<span class="div-chip div-up">▲ +{div}</span>'
    if div <= -20:
        return f'<span class="div-chip div-down-big">▼ {div}</span>'
    if div <= -5:
        return f'<span class="div-chip div-down">▼ {div}</span>'
    return f'<span class="div-chip div-flat">{div:+d}</span>'


def _shared_css() -> str:
    return """
:root {
  --bg: #ffffff; --card: #ffffff; --border: #e5e7eb; --text: #0f172a;
  --muted: #64748b; --accent: #ea580c; --accent-dark: #c2410c;
  --hover: #fff7ed; --header-bg: #0f172a; --header-text: #f8fafc;
}
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; }
body {
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
  background: var(--bg); color: var(--text); line-height: 1.55;
}
a { color: var(--accent); text-decoration: none; }
a:hover { text-decoration: underline; }
header.site {
  background: var(--header-bg);
  color: var(--header-text); padding: 20px 36px;
  border-bottom: 3px solid var(--accent);
}
header.site .row { display: flex; align-items: baseline; justify-content: space-between; flex-wrap: wrap; gap: 16px; }
header.site h1 { margin: 0; font-size: 20px; font-weight: 700; letter-spacing: -0.01em; }
header.site h1 a { color: var(--header-text); }
header.site h1 .accent { color: var(--accent); }
header.site nav a {
  color: var(--header-text); opacity: 0.75; margin-left: 22px; font-size: 14px; font-weight: 500;
}
header.site nav a:hover { opacity: 1; text-decoration: none; }
header.site nav a.active { opacity: 1; border-bottom: 2px solid var(--accent); padding-bottom: 4px; }
header.site .meta { opacity: 0.6; font-size: 12px; margin-top: 4px; }
.container { max-width: 1240px; margin: 0 auto; padding: 28px 36px; }
.container.narrow { max-width: 900px; }
h2 { color: var(--text); font-size: 22px; margin-top: 32px; font-weight: 600; }
h2 .accent { color: var(--accent); }
h3 { color: var(--text); font-size: 16px; margin-top: 22px; font-weight: 600; }
.card { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 20px 24px; margin-bottom: 18px; }
.lede { font-size: 15px; color: var(--muted); margin: 8px 0 18px 0; max-width: 720px; }
.kpi-row { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 14px; margin-bottom: 22px; }
.kpi { background: var(--card); border: 1px solid var(--border); border-radius: 8px; padding: 14px 18px; }
.kpi .num { font-size: 24px; font-weight: 700; color: var(--accent); font-variant-numeric: tabular-nums; }
.kpi .label { font-size: 12px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.05em; }
table { width: 100%; background: var(--card); border-collapse: collapse;
  border: 1px solid var(--border); border-radius: 8px; overflow: hidden; }
th { background: #f8fafc; padding: 11px 14px; text-align: left;
  font-size: 11px; text-transform: uppercase; letter-spacing: 0.06em;
  color: var(--muted); border-bottom: 1px solid var(--border); font-weight: 700; }
td { padding: 10px 14px; border-bottom: 1px solid var(--border); font-size: 14px; vertical-align: middle; }
tr:last-child td { border-bottom: none; }
tr.player-row:hover { background: var(--hover); cursor: pointer; }
td.rank { font-weight: 700; color: var(--accent); width: 50px; }
td.name { font-weight: 600; }
td.score { font-weight: 700; text-align: right; font-variant-numeric: tabular-nums; color: var(--accent); }
td.dpm, td.years, td.team, td.tier, td.consensus { color: var(--muted); font-variant-numeric: tabular-nums; }
.pos-badge { display: inline-block; color: white; padding: 3px 8px; border-radius: 4px;
  font-size: 11px; font-weight: 700; min-width: 32px; text-align: center; }
.controls { background: var(--card); border: 1px solid var(--border); border-radius: 8px;
  padding: 14px 18px; margin-bottom: 18px; display: flex; gap: 14px; align-items: center; flex-wrap: wrap; }
.controls input, .controls select { font: inherit; padding: 7px 11px;
  border: 1px solid var(--border); border-radius: 6px; background: white; }
.controls input { flex: 1; min-width: 220px; }
.stats { color: var(--muted); font-size: 13px; margin-left: auto; }
.div-chip { display: inline-block; padding: 3px 9px; border-radius: 12px; font-size: 11px;
  font-weight: 600; font-variant-numeric: tabular-nums; }
.div-up { background: #ecfdf5; color: #047857; }
.div-up-big { background: #16a34a; color: white; }
.div-down { background: #fef2f2; color: #b91c1c; }
.div-down-big { background: #dc2626; color: white; }
.div-flat { background: #f3f4f6; color: #6b7280; }
.div-none { background: #f3f4f6; color: var(--muted); font-style: italic; }
.callout { background: #fff7ed; border: 1px solid #fdba74;
  border-left: 4px solid var(--accent); border-radius: 6px; padding: 14px 18px;
  color: #7c2d12; margin: 16px 0; font-size: 14px; }
.callout strong { color: var(--accent-dark); }
.player-header { background: var(--header-bg); color: var(--header-text); padding: 28px 36px; border-bottom: 3px solid var(--accent); }
.player-header h1 { margin: 0; font-size: 28px; }
.player-header .sub { opacity: 0.75; font-size: 14px; margin-top: 4px; }
.player-header .metrics { display: flex; gap: 28px; margin-top: 18px; flex-wrap: wrap; }
.player-header .metric .num { font-size: 26px; font-weight: 700; font-variant-numeric: tabular-nums; color: var(--accent); }
.player-header .metric .label { opacity: 0.75; font-size: 11px; text-transform: uppercase; letter-spacing: 0.05em; }
footer { color: var(--muted); font-size: 12px; padding: 32px 40px; text-align: center; border-top: 1px solid var(--border); margin-top: 40px; }
.tag { display: inline-block; padding: 2px 9px; border-radius: 10px;
  font-size: 11px; font-weight: 600; background: #eef2ff; color: #4338ca; }
.tag.tag-market { background: #ecfdf5; color: #065f46; }
.tag.tag-aggregator { background: #eff6ff; color: #1d4ed8; }
.tag.tag-expert { background: #fef3c7; color: #92400e; }
.tag.tag-model { background: #fae8ff; color: #86198f; }
"""


def _site_header(active: str, latest_ts: datetime | None, league_format: str) -> str:
    league_label = {
        "points_dhk": "Dynasty Hoop Kings",
        "points_default": "Standard Sleeper NBA points",
    }.get(league_format, league_format)
    ts = latest_ts.strftime("%B %d, %Y at %I:%M %p UTC") if latest_ts else "—"

    def link(href, label, key):
        cls = ' class="active"' if key == active else ""
        return f'<a href="{href}"{cls}>{label}</a>'

    return f"""<header class="site">
  <div class="row">
    <div>
      <h1><a href="index.html">Dynasty Basketball <span class="accent">Model</span></a></h1>
      <div class="meta">Composite ranking · Updated {_esc(ts)} · Format: {_esc(league_label)}</div>
    </div>
    <nav>
      {link("index.html", "Rankings", "index")}
      {link("rankings.html", "Top 300", "rankings")}
      {link("league.html", "League Import", "league")}
      {link("trade.html", "Trade Calculator", "trade")}
      {link("betting.html", "Betting", "betting")}
      {link("trade_machine.html", "NBA Trade Machine", "trade_machine")}
      {link("sources.html", "Sources & Methodology", "sources")}
    </nav>
  </div>
</header>"""


def _footer() -> str:
    return (
        '<footer>'
        'Dynasty Basketball Model · open source on '
        '<a href="https://github.com/pstiehl/Dynasty-Basketball-Model">GitHub</a> · '
        'DARKO data © Kostya Medvedovsky'
        '</footer>'
    )


def _page(title: str, header_html: str, body_html: str) -> str:
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_esc(title)}</title>
<link rel="stylesheet" href="assets/style.css">
</head>
<body>
{header_html}
{body_html}
{_footer()}
</body>
</html>"""


def _page_player(title: str, header_html: str, body_html: str) -> str:
    """Same as _page but relative asset path differs for the players/ subdir."""
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_esc(title)}</title>
<link rel="stylesheet" href="../assets/style.css">
</head>
<body>
{header_html}
{body_html}
{_footer()}
</body>
</html>"""


def _latest_composite(session, league_format: str, limit: int = 300):
    latest_ts = session.execute(
        select(func.max(CompositeScore.generated_at))
        .where(CompositeScore.league_format == league_format)
    ).scalar_one_or_none()
    if latest_ts is None:
        return None, []
    rows = session.execute(
        select(CompositeScore, Player)
        .join(Player, CompositeScore.player_id == Player.id)
        .where(CompositeScore.league_format == league_format)
        .where(CompositeScore.generated_at == latest_ts)
        .order_by(CompositeScore.overall_rank)
        .limit(limit)
    ).all()
    return latest_ts, rows


def _all_sources(session):
    return list(session.execute(select(Source).order_by(Source.slug)).scalars().all())


# ---------------------------------------------------------------------------
# index.html
# ---------------------------------------------------------------------------

def _build_index(rows, sources, latest_ts, league_format: str) -> str:
    n_players = len(rows)
    sc = _sleeper_current()
    n_sources = sum(1 for s in sources if s.last_synced_at)

    # Top 25 table
    top_html = ""
    for cs, p in rows[:25]:
        slug = _slugify(p.full_name, p.id)
        dpm_str = "—"
        # Pull DPM from breakdown if we can.
        try:
            bd = json.loads(cs.breakdown_json or "{}")
        except Exception:
            bd = {}
        # Surface years remaining if available on Player.
        yr_str = f"{p.years_remaining:.1f}" if p.years_remaining is not None else "—"
        age_str = f"{p.age:.1f}" if p.age is not None else "—"
        srow = _sleeper_row(sc, p)
        top_html += f"""<tr class="player-row" onclick="location='players/{slug}.html'">
<td class="rank">{cs.overall_rank}</td>
<td class="name">{_esc(p.full_name)}{_injury_badge(srow)}</td>
<td>{_pos_badge(p.position)}</td>
<td class="team">{_esc(p.nba_team or '—')}</td>
<td class="years">{age_str}</td>
<td class="years">{yr_str}</td>
<td class="tier">T{cs.tier or '—'}</td>
<td class="years">{_form_cell(srow, league_format)}</td>
<td class="score">{cs.score:.1f}</td>
</tr>"""

    body = f"""<div class="container">

<h2>Dynasty Basketball <span class="accent">Top 300</span></h2>
<p class="lede">A composite dynasty NBA ranking blending public analytics
sources (DARKO impact projections + longevity, with more sources landing
each PR). Built using the same deterministic, backtest-driven weighting
model as
<a href="https://github.com/pstiehl/Dynasty-Football-Model">Dynasty-Football-Model</a>.</p>

<div class="kpi-row">
  <div class="kpi"><div class="num">{n_players:,}</div><div class="label">Players ranked</div></div>
  <div class="kpi"><div class="num">{n_sources:,}</div><div class="label">Active sources</div></div>
  <div class="kpi"><div class="num">DHK</div><div class="label">Scoring · Phil's Sleeper league</div></div>
</div>

<div class="callout"><strong>Foundation source:</strong> DARKO. The only free,
public, transparent player-impact metric with a built-in longevity model —
exactly the two inputs a dynasty model wants. See
<a href="sources.html">Sources &amp; Methodology</a> for the full picture.</div>

<h2>Top 25</h2>
<table>
<thead><tr>
  <th>#</th><th>Player</th><th>Pos</th><th>Team</th>
  <th>Age</th><th>Yrs Left</th><th>Tier</th>
  <th title="Fantasy points per game over the last 14 days (Sleeper). ▲/▼ = 2+ FP/G above/below season average. Grey = season average (fewer than 3 recent games).">FP/G L14</th>
  <th style="text-align:right">Value</th>
</tr></thead>
<tbody>{top_html}</tbody>
</table>

<p style="margin-top:14px"><a href="rankings.html">See the full Top 300 →</a></p>

</div>"""

    return _page(
        "Dynasty Basketball Model",
        _site_header("index", latest_ts, league_format),
        body,
    )


# ---------------------------------------------------------------------------
# rankings.html — full top-N
# ---------------------------------------------------------------------------

def _build_rankings(rows, latest_ts, league_format: str) -> str:
    resolver = _load_resolver_sidecar()
    unmatched = _load_unmatched_players()
    # PR #7: rookie detection -- a player is a "rookie" if the
    # career_arc sidecar shows n_nba_seasons ≤ 1, OR they appear in
    # the pure_rookies_by_btv_pid list (no NBA id at all).
    career_arc_sidecar = _load_career_arc_sidecar()
    rookie_by_id: set[str] = set()
    rookie_by_canon: set[str] = set()
    from .name_resolver import canonical_key as _ck
    for nba_id, e in (career_arc_sidecar.get("by_nba_id") or {}).items():
        if (e.get("n_nba_seasons") or 0) <= 1 and e.get("top_college_comparables"):
            rookie_by_id.add(nba_id)
    for _pid, e in (career_arc_sidecar.get("pure_rookies_by_btv_pid") or {}).items():
        rookie_by_canon.add(_ck(e.get("name", "")))
    banner_html = ""
    if resolver:
        merged = max(0, resolver.get("total", 0) - resolver.get("tier1", 0)
                       - resolver.get("unresolved", 0)) and 0
        # Show: "300 players · N duplicates merged · N unmatched"
        tier1 = resolver.get("tier1", 0)
        tier2 = resolver.get("tier2", 0)
        tier3 = resolver.get("tier3", 0)
        alias = resolver.get("alias", 0)
        unresolved_n = resolver.get("unresolved", 0)
        dupes_merged = tier2 + tier3 + alias  # rows that joined onto existing players via name resolution
        banner_html = (
            f'<div class="callout" style="font-size:13px;margin-bottom:14px">'
            f'<strong>{len(rows)} players</strong> · '
            f'{dupes_merged} name variants merged (T1:{tier1} · T2:{tier2} · T3:{tier3} · alias:{alias}) · '
            f'{unresolved_n} unmatched ' + (
                '<a href="sources.html#unmatched">[view]</a>' if unresolved_n else '✓'
            ) + '</div>'
        )
    sc = _sleeper_current()
    rows_html = ""
    for cs, p in rows:
        slug = _slugify(p.full_name, p.id)
        srow = _sleeper_row(sc, p)
        cons_str = str(cs.consensus_rank) if cs.consensus_rank else '—'
        yr_str = f"{p.years_remaining:.1f}" if p.years_remaining is not None else "—"
        age_str = f"{p.age:.1f}" if p.age is not None else "—"
        is_rookie = (p.nba_id in rookie_by_id) or (_ck(p.full_name) in rookie_by_canon)
        rookie_badge = (
            ' <span style="background:var(--accent);color:white;padding:1px 5px;'
            'border-radius:3px;font-size:10px;margin-left:4px;vertical-align:middle">R</span>'
            if is_rookie else ""
        )
        rows_html += f"""<tr class="player-row" data-name="{_esc(p.full_name.lower())}" data-position="{_esc(p.position or '')}" data-rookie="{'1' if is_rookie else '0'}" data-out="{'1' if (srow.get('injury') or {}).get('status') in ('Out', 'IR') else '0'}" onclick="location='players/{slug}.html'">
<td class="rank">{cs.overall_rank}</td>
<td class="name">{_esc(p.full_name)}{rookie_badge}{_injury_badge(srow)}</td>
<td>{_pos_badge(p.position)}</td>
<td class="team">{_esc(p.nba_team or '—')}</td>
<td class="years">{age_str}</td>
<td class="years">{yr_str}</td>
<td class="tier">T{cs.tier or '—'}</td>
<td class="consensus">{cons_str}</td>
<td>{_divergence_chip(cs.rank_divergence)}</td>
<td class="years">{_form_cell(srow, league_format)}</td>
<td class="score">{cs.score:.1f}</td>
</tr>"""

    body = f"""<div class="container">

{banner_html}
<div class="controls">
  <input type="text" id="search" placeholder="Search by player name…">
  <select id="pos-filter">
    <option value="">All positions</option>
    <option value="PG">PG</option><option value="SG">SG</option>
    <option value="SF">SF</option><option value="PF">PF</option>
    <option value="C">C</option>
  </select>
  <label style="font-size:13px;margin-left:8px">
    <input type="checkbox" id="rookies-only"> Rookies only
  </label>
  <label style="font-size:13px;margin-left:8px">
    <input type="checkbox" id="hide-injured"> Hide Out / IR
  </label>
  <span class="stats" id="stats">{len(rows)} players</span>
</div>

<table>
<thead><tr>
  <th>#</th><th>Player</th><th>Pos</th><th>Team</th>
  <th>Age</th><th>Yrs Left</th><th>Tier</th>
  <th>Consensus</th><th>Δ</th>
  <th title="Fantasy points per game over the last 14 days (Sleeper). ▲/▼ = 2+ FP/G above/below season average. Grey = season average (fewer than 3 recent games).">FP/G L14</th>
  <th style="text-align:right">Value</th>
</tr></thead>
<tbody>{rows_html}</tbody>
</table>

<p style="color:var(--muted);font-size:13px;margin-top:14px">
Click any row to see the per-source breakdown that produced the player's score.
</p>

</div>
<script>
const search = document.getElementById('search');
const posFilter = document.getElementById('pos-filter');
const rookiesOnly = document.getElementById('rookies-only');
const hideInjured = document.getElementById('hide-injured');
const rows = document.querySelectorAll('.player-row');
const stats = document.getElementById('stats');
function apply() {{
  const q = search.value.toLowerCase().trim();
  const pos = posFilter.value;
  const ro = rookiesOnly && rookiesOnly.checked;
  let n = 0;
  rows.forEach(r => {{
    const matchName = !q || r.dataset.name.includes(q);
    const matchPos = !pos || r.dataset.position === pos;
    const matchRookie = !ro || r.dataset.rookie === '1';
    const matchHealthy = !(hideInjured && hideInjured.checked) || r.dataset.out !== '1';
    const show = matchName && matchPos && matchRookie && matchHealthy;
    r.style.display = show ? '' : 'none';
    if (show) n++;
  }});
  stats.textContent = n + ' players';
}}
search.addEventListener('input', apply);
posFilter.addEventListener('change', apply);
if (rookiesOnly) rookiesOnly.addEventListener('change', apply);
if (hideInjured) hideInjured.addEventListener('change', apply);
</script>"""

    return _page(
        "Dynasty Basketball Model — Rankings",
        _site_header("rankings", latest_ts, league_format),
        body,
    )


# ---------------------------------------------------------------------------
# sources.html
# ---------------------------------------------------------------------------

def _build_sources_page(sources, latest_ts, league_format: str) -> str:
    resolver = _load_resolver_sidecar()
    unmatched = _load_unmatched_players()
    resolver_html = ""
    if resolver:
        resolver_html = f"""<h3 id="resolver">Name resolver</h3>
<div class="card">
<p>Every incoming source record passes through a 4-tier name resolver before
being joined onto a Player row. This catches diacritic mismatches
("Dončić" ↔ "Doncic"), short-form spellings ("Nic Claxton" ↔ "Nicolas
Claxton"), and Basketball-Reference nicknames ("Bones Hyland" ↔ "Nah'Shon
Hyland") that would otherwise produce duplicate rows in the rankings.</p>
<p style="font-size:13px;color:var(--muted)">Last run resolved
<strong>{resolver.get('total', 0):,}</strong> records:
Tier-1 canonical {resolver.get('tier1', 0)},
Tier-2 last+initial+team {resolver.get('tier2', 0)},
Tier-3 fuzzy {resolver.get('tier3', 0)},
alias-map {resolver.get('alias', 0)},
unresolved {resolver.get('unresolved', 0)}.</p>
</div>
"""
    if unmatched:
        rows_html = "".join(
            f'<li><strong>{_esc(u.get("sleeper_name") or "(unknown)")}</strong> '
            f'— {_esc(u.get("team") or "—")} · {_esc(u.get("position") or "—")} '
            f'<span style="color:var(--muted);font-size:12px">'
            f'(sleeper_id={_esc(u.get("sleeper_id") or "—")})</span></li>'
            for u in unmatched
        )
        resolver_html += f"""<h4 id="unmatched">Players excluded — no Basketball-Reference match ({len(unmatched)})</h4>
<div class="card">
<p style="font-size:13px">These Sleeper-tracked players could not be matched
to a Basketball-Reference row through any of the four resolver tiers, so they
were excluded from the composite rankings. Typically genuine two-way / G-League
players without a major-source presence.</p>
<ul style="font-size:13px;line-height:1.8">{rows_html}</ul>
</div>
"""
    else:
        if resolver:
            resolver_html += """<h4 id="unmatched">Players excluded — no Basketball-Reference match</h4>
<div class="card"><p style="font-size:13px">✓ All Sleeper-tracked players matched to a Basketball-Reference row.</p></div>
"""

    # PR #8 — Draft-stock prior
    draft_stock_html = """<h3 id="draft-stock-prior">Draft-stock prior</h3>
<div class="card">
<p>PR #7's college&rarr;NBA similarity chain surfaced every prospect who passed a
BPM/PPG/USG filter, but mid-major freshmen with one hot season slipped into
the rookie top-20 because the model had no notion of "actually drafted."</p>
<p>The draft-stock prior layers in real NBA draft outcomes from <code>nba_api</code>'s
DraftHistory endpoint (2008-2025) plus the barttorvik prep-recruit percentile
(<code>rec_rank</code>) as a fallback, then multiplies each rookie's
<code>rookie_dynasty_value</code> by a tier-based factor before the cohort
is rescaled to 0-100.</p>
<table style="font-size:13px">
<thead><tr><th>Tier</th><th>NBA draft signal</th><th>Multiplier</th></tr></thead>
<tbody>
<tr><td><strong>top_5</strong></td><td>Pick #1-5</td><td>1.20&times;</td></tr>
<tr><td><strong>lottery</strong></td><td>Pick #6-14</td><td>1.10&times;</td></tr>
<tr><td><strong>first_round</strong></td><td>Pick #15-30</td><td>1.00&times; (baseline)</td></tr>
<tr><td><strong>second_round</strong></td><td>Pick #31-60</td><td>0.85&times;</td></tr>
<tr><td><strong>rec_rank_prior:elite</strong></td><td>Undrafted, consensus top-10 high-school recruit</td><td>0.85&times;</td></tr>
<tr><td><strong>not_on_board:fourstar</strong></td><td>Undrafted, 4-star recruit (rec_rank 95-99.49)</td><td>0.30&times;</td></tr>
<tr><td><strong>noise</strong></td><td>Undrafted, sub-4-star or unranked</td><td>0.30&times;</td></tr>
</tbody>
</table>
<p style="font-size:13px;color:var(--muted)">Name lookups pass through PR #6's
alias map, so "Carlton Carrington" (barttorvik) resolves to the NBA-drafted
"Bub Carrington" record. Cache refreshed via
<code>DYNASTY_BBALL_DRAFT_LIVE=1 python scripts/refresh_draft_stock.py</code>.</p>
</div>
"""
    cards = ""
    for s in sources:
        meta = SOURCE_DESCRIPTIONS.get(s.slug, {})
        last_sync = s.last_synced_at.strftime("%Y-%m-%d %H:%M") if s.last_synced_at else "—"
        cards += f"""<div class="card">
<h3>{_esc(s.name)} <span class="tag tag-{_esc(s.category)}">{_esc(s.category)}</span></h3>
<div style="font-size:13px;color:var(--muted);margin-bottom:10px">
  Weight: <strong>{s.default_weight:.2f}</strong> · Frequency: {_esc(s.update_frequency)} ·
  Last sync: {_esc(last_sync)} ·
  <a href="{_esc(s.url or '#')}" target="_blank">homepage</a>
</div>
<p>{_esc(meta.get("blurb") or s.notes or "")}</p>
{('<p><strong>Strength.</strong> ' + _esc(meta["strength"]) + '</p>') if meta.get("strength") else ""}
{('<p><strong>Weakness.</strong> ' + _esc(meta["weakness"]) + '</p>') if meta.get("weakness") else ""}
{('<p><strong>Weight justification.</strong> ' + _esc(meta["weight_justification"]) + '</p>') if meta.get("weight_justification") else ""}
</div>"""

    body = f"""<div class="container narrow">

<h2>Sources <span class="accent">&amp; methodology</span></h2>
<p class="lede">Every source the model uses, what it brings, and why it gets
the weight it does. The composite score is a weighted average; each source
weight is <code>default_weight × track_record_multiplier</code>. Track-record
multipliers come from backtested Spearman correlation with realized NBA
fantasy production once we have a Production loader (next PR).</p>

<h3>The deterministic weighting model</h3>
<div class="card">
<p>No hand-coded per-(source, position) overrides. No years-pro decay.
Just one number per source, optionally adjusted by a position-specific
backtest correlation. The same source can't show two different weights
for two different players in the breakdown JSON.</p>
<p>This is a direct port of
<a href="https://github.com/pstiehl/Dynasty-Football-Model/blob/main/docs/CHANGELOG-model.md">
Dynasty-Football-Model v0.10's weighting redesign</a>.</p>
</div>

<h3>Active sources</h3>
{cards}

{resolver_html}

{draft_stock_html}

</div>"""

    return _page(
        "Dynasty Basketball Model — Sources",
        _site_header("sources", latest_ts, league_format),
        body,
    )


# ---------------------------------------------------------------------------
# league.html — client-side Sleeper NBA league evaluator
# ---------------------------------------------------------------------------

def _build_league_page(latest_ts, league_format: str) -> str:
    body = """<div class="container">

<h2>Rate my <span class="accent">Sleeper NBA league</span></h2>
<p class="lede">Paste a Sleeper NBA league ID and the page will fetch the
rosters live, then score every team against the latest model snapshot.
Phil's <strong>Dynasty Hoop Kings</strong> is pre-baked below if you
just want to look around.</p>

<div class="card">
<div class="controls" style="margin-bottom:0">
  <input type="text" id="league-id" placeholder="Sleeper NBA league ID, e.g. 1349496244468199424"
         value="1349496244468199424">
  <button id="go" style="background:var(--accent);color:white;border:none;border-radius:6px;padding:8px 16px;cursor:pointer;font:inherit;font-weight:600">
    Evaluate
  </button>
</div>
</div>

<div id="status" style="color:var(--muted);font-size:13px;margin:10px 0"></div>
<div id="result"></div>

</div>

<script>
const SLEEPER_BASE = "https://api.sleeper.app/v1";
const statusEl = document.getElementById("status");
const resultEl = document.getElementById("result");

let modelScores = null;

async function ensureScores() {
  if (modelScores) return modelScores;
  statusEl.textContent = "Loading model scores...";
  const r = await fetch("assets/model_scores.json");
  modelScores = await r.json();
  return modelScores;
}

async function loadPrefetched(slug) {
  try {
    const r = await fetch(`leagues/${slug}.json`);
    if (!r.ok) return null;
    return await r.json();
  } catch (e) { return null; }
}

function renderTeam(t) {
  const top = (t.top_assets || []).map(a =>
    `<li>${a.name} <span style="color:var(--muted)">${a.position||"-"} · rank ${a.rank} · T${a.tier} · ${a.score}</span></li>`
  ).join("");
  return `<div class="card">
    <h3>${t.display_name} — total ${t.total_score.toFixed(1)} · avg ${t.avg_score.toFixed(1)}</h3>
    <div style="font-size:13px;color:var(--muted);margin-bottom:8px">
      ${t.players_evaluated} rated · ${t.players_unrated} unrated
    </div>
    <strong>Top assets</strong>
    <ol>${top}</ol>
  </div>`;
}

function renderReport(report) {
  const pr = (report.power_rankings || []).map(r =>
    `<tr><td class="rank">${r.rank}</td><td class="name">${r.display_name}</td>
     <td class="score">${r.total_score.toFixed(1)}</td>
     <td class="years">${r.vs_league_avg >= 0 ? "+" : ""}${r.vs_league_avg.toFixed(1)}</td></tr>`
  ).join("");
  const teams = (report.teams || []).map(renderTeam).join("");
  resultEl.innerHTML = `
    <h2>${report.name}</h2>
    <p class="lede">League avg roster value: <strong>${report.league_avg_score.toFixed(1)}</strong></p>
    <table>
      <thead><tr><th>#</th><th>Team</th><th style="text-align:right">Total</th><th>vs avg</th></tr></thead>
      <tbody>${pr}</tbody>
    </table>
    <div style="margin-top:22px">${teams}</div>
  `;
}

async function evaluate() {
  const id = document.getElementById("league-id").value.trim();
  if (!id) return;
  statusEl.textContent = "Checking for pre-baked league...";
  const pre = await loadPrefetched(`sleeper_nba-${id}`);
  if (pre && pre.team_report) {
    statusEl.textContent = "Loaded pre-baked snapshot.";
    renderReport(pre.team_report);
    return;
  }
  await ensureScores();
  statusEl.textContent = "Fetching league...";
  try {
    const [league, users, rosters] = await Promise.all([
      fetch(`${SLEEPER_BASE}/league/${id}`).then(r => r.json()),
      fetch(`${SLEEPER_BASE}/league/${id}/users`).then(r => r.json()),
      fetch(`${SLEEPER_BASE}/league/${id}/rosters`).then(r => r.json()),
    ]);
    const userById = {};
    (users || []).forEach(u => userById[u.user_id] = u.display_name || u.username || u.user_id);
    const teams = (rosters || []).map(r => {
      const owner = userById[r.owner_id] || `Team ${r.roster_id}`;
      const playerIds = (r.players || []).filter(Boolean);
      let total = 0, evaluated = 0, unrated = 0;
      const ranked = [];
      playerIds.forEach(pid => {
        const s = modelScores[String(pid)];
        if (s) { total += s.score; evaluated++; ranked.push(s); }
        else { unrated++; }
      });
      ranked.sort((a, b) => b.score - a.score);
      return {
        display_name: owner,
        total_score: total,
        avg_score: evaluated ? total / evaluated : 0,
        players_evaluated: evaluated,
        players_unrated: unrated,
        top_assets: ranked.slice(0, 5).map(s => ({
          name: s.name, position: s.position, rank: s.rank, tier: s.tier, score: s.score,
        })),
      };
    });
    const avg = teams.length ? teams.reduce((a, t) => a + t.total_score, 0) / teams.length : 0;
    teams.sort((a, b) => b.total_score - a.total_score);
    const pr = teams.map((t, i) => ({
      rank: i + 1, display_name: t.display_name,
      total_score: t.total_score, vs_league_avg: t.total_score - avg,
    }));
    renderReport({
      name: league.name || `Sleeper NBA league ${id}`,
      league_avg_score: avg,
      teams,
      power_rankings: pr,
    });
    statusEl.textContent = "Done.";
  } catch (e) {
    statusEl.textContent = "Failed: " + e;
  }
}

document.getElementById("go").addEventListener("click", evaluate);
document.addEventListener("DOMContentLoaded", evaluate);
</script>"""

    return _page(
        "Dynasty Basketball Model — Rate My League",
        _site_header("league", latest_ts, league_format),
        body,
    )


# ---------------------------------------------------------------------------
# players/<slug>.html
# ---------------------------------------------------------------------------

def _load_resolver_sidecar() -> dict:
    """Load the resolver_stats.json sidecar written by sync.

    Returns ``{}`` if absent so the site still builds on a fresh clone
    that has never run a sync.
    """
    path = Path("data/diagnostics/resolver_stats.json")
    if not path.exists():
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _load_unmatched_players() -> list:
    """Load the unmatched_players.json sidecar (players the resolver
    could not match to a Basketball-Reference row).
    """
    path = Path("data/diagnostics/unmatched_players.json")
    if not path.exists():
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _load_career_arc_sidecar() -> dict:
    """Load the career_arc comparables sidecar JSON if present.

    Written by the career_arc adapter during sync. Format::

        {
          "generated_at": iso,
          "current_season": "2025-26",
          "by_nba_id": {
            "<nba_id>": {
              "top_comparables": [{name, season, age, similarity,
                                    remaining_seasons, remaining_games,
                                    remaining_fp_dhk, remaining_fp_default,
                                    bucket_match, censored}, ...],
              "n_comparables": int,
              "by_format": {"points_dhk": {dynasty_value, ...},
                            "points_default": {...}}
            }, ...
          }
        }

    Returns ``{}`` if the file is missing (e.g. historical corpus not
    yet committed) so player pages still render.
    """
    path = Path("data/career_arc/comparables.json")
    if not path.exists():
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _build_player_page(cs, p, all_sources, latest_ts, league_format: str,
                       career_arc_sidecar: dict | None = None) -> str:
    try:
        bd = json.loads(cs.breakdown_json or "{}")
    except Exception:
        bd = {}

    source_by_slug = {s.slug: s for s in all_sources}
    sidecar = career_arc_sidecar or {}
    entry = (sidecar.get("by_nba_id") or {}).get(p.nba_id or "", {})
    comps = entry.get("top_comparables", []) or []
    by_fmt = (entry.get("by_format") or {}).get(league_format, {})

    # PR #7 — rookie college→NBA chain. If this player has bridged
    # NCAA seasons, we have college comps + a rookie projection sidecar.
    college_comps = entry.get("top_college_comparables", []) or []
    rookie_by_fmt = (entry.get("rookie_by_format") or {}).get(league_format, {})
    n_nba_seasons = entry.get("n_nba_seasons")
    blend_strategy = entry.get("blend_strategy")

    # PR #8: draft-stock prior badge (set up for both blended and pure
    # rookie cases; pure-rookie lookup below populates this when needed).
    draft_stock = entry.get("draft_stock") or {}

    # Pure rookies (no NBA seasons yet): look up by Player.canonical_key
    # against the pure_rookies_by_btv_pid sidecar block. We don't have
    # a direct nba_id->btv_pid mapping for pure rookies, so we do a
    # name lookup. Sleeper-resolved names are post-canonicalized.
    if not college_comps and p.nba_id is None or (not college_comps and not entry):
        from .name_resolver import canonical_key as _ck
        ck = _ck(p.full_name)
        for _pid, e in (sidecar.get("pure_rookies_by_btv_pid") or {}).items():
            if _ck(e.get("name", "")) == ck:
                college_comps = e.get("top_college_comparables", []) or []
                rookie_by_fmt = (e.get("by_format") or {}).get(league_format, {})
                n_nba_seasons = 0
                blend_strategy = "rookie_only"
                draft_stock = e.get("draft_stock") or {}
                break

    rows_html = ""
    for slug, info in sorted(bd.items(), key=lambda kv: -kv[1].get("weight", 0)):
        src = source_by_slug.get(slug)
        name = src.name if src else slug
        rows_html += f"""<tr>
<td class="name">{_esc(name)}</td>
<td><span class="tag tag-{_esc(info.get('category') or '')}">{_esc(info.get('category') or '')}</span></td>
<td class="years">{info.get('raw_rank') or '—'}</td>
<td class="score">{info.get('score'):.1f}</td>
<td class="years">{info.get('weight'):.2f}</td>
</tr>"""

    dpm_str = "—"
    yr_str = f"{p.years_remaining:.1f}" if p.years_remaining is not None else "—"
    age_str = f"{p.age:.1f}" if p.age is not None else "—"
    retire_str = f"{p.est_retirement_age:.1f}" if p.est_retirement_age is not None else "—"

    header_html = f"""<div class="player-header">
  <h1>{_esc(p.full_name)}</h1>
  <div class="sub">{_esc(p.position or '—')} · {_esc(p.nba_team or '—')} · Rank #{cs.overall_rank} · Tier {cs.tier}</div>
  <div class="metrics">
    <div class="metric"><div class="num">{cs.score:.1f}</div><div class="label">Composite</div></div>
    <div class="metric"><div class="num">{age_str}</div><div class="label">Age</div></div>
    <div class="metric"><div class="num">{yr_str}</div><div class="label">Yrs Remaining</div></div>
    <div class="metric"><div class="num">{retire_str}</div><div class="label">Est. retirement</div></div>
  </div>
  <div style="margin-top:14px"><a href="../rankings.html" style="color:var(--header-text);opacity:0.8;font-size:13px">← back to rankings</a></div>
</div>"""

    # Career-Arc comparables block. Only render if we have data.
    comps_html = ""
    if comps:
        rows = ""
        for c in comps:
            ppg_key = "remaining_fp_dhk" if league_format == "points_dhk" else "remaining_fp_default"
            ppg = c.get(ppg_key)
            censored_flag = " (still active)" if c.get("censored") else ""
            bucket_flag = "" if c.get("bucket_match") else " · adj. bucket"
            rows += (
                f"<tr>"
                f"<td class=\"name\">{_esc(c.get('name',''))}</td>"
                f"<td class=\"years\">{_esc(c.get('season',''))}</td>"
                f"<td class=\"years\">{c.get('age','')}</td>"
                f"<td class=\"score\">{c.get('similarity', 0):.3f}</td>"
                f"<td class=\"years\">{c.get('remaining_seasons', '')}{censored_flag}{bucket_flag}</td>"
                f"<td class=\"score\">{ppg if ppg is not None else '—'}</td>"
                f"</tr>"
            )
        dv = by_fmt.get("dynasty_value")
        py = by_fmt.get("projected_remaining_years")
        tp = by_fmt.get("projected_total_fantasy_points")
        headline = []
        if dv is not None:
            headline.append(f"dynasty_value <strong>{dv:.1f}</strong>")
        if py is not None:
            headline.append(f"projected remaining years <strong>{py:.1f}</strong>")
        if tp is not None:
            headline.append(f"projected remaining fantasy pts <strong>{int(tp):,}</strong>")
        headline_line = " · ".join(headline) if headline else ""
        comps_html = f"""
<h2>Career-Arc Comparables</h2>
<p class="lede">Top-5 most similar historical NBA player-seasons at this
age (±1), by production profile. The model's dynasty value is the
similarity-weighted projection of these careers' remaining production
(time-discounted 5%/yr).</p>
<p class="lede" style="margin-top:-6px"><em>{headline_line}</em></p>

<table>
<thead><tr>
  <th>Comparable player</th><th>Their season</th><th>Age</th>
  <th style="text-align:right">Similarity</th>
  <th>Their remaining years</th>
  <th style="text-align:right">Their remaining fppg ({_esc(league_format)})</th>
</tr></thead>
<tbody>{rows}</tbody>
</table>
"""

    # ---------------------------------------------------------------
    # College comparables block (PR #7 rookie chain).
    # ---------------------------------------------------------------
    college_html = ""
    if college_comps:
        rows = ""
        for c in college_comps:
            ppg_key = "remaining_fp_dhk" if league_format == "points_dhk" else "remaining_fp_default"
            ppg = c.get(ppg_key)
            yrs = c.get("remaining_seasons", 0)
            if yrs == 0:
                outcome = '<span style="color:var(--muted)">no NBA career</span>'
            else:
                censored_flag = " (still active)" if c.get("censored") else ""
                outcome = f'{yrs} NBA seasons{censored_flag}'
            bucket_flag = "" if c.get("bucket_match") else " · adj. bucket"
            rows += (
                f"<tr>"
                f"<td class=\"name\">{_esc(c.get('name',''))}</td>"
                f"<td class=\"years\">{_esc(c.get('season',''))}</td>"
                f"<td class=\"years\">{c.get('age','')}</td>"
                f"<td class=\"score\">{c.get('similarity', 0):.3f}</td>"
                f"<td class=\"years\">{outcome}{bucket_flag}</td>"
                f"<td class=\"score\">{ppg if ppg is not None else '—'}</td>"
                f"</tr>"
            )
        rk_dv = rookie_by_fmt.get("rookie_dynasty_value")
        rk_yr = rookie_by_fmt.get("projected_remaining_years")
        rk_fp = rookie_by_fmt.get("projected_total_fantasy_points")
        headline = []
        if rk_dv is not None:
            headline.append(f"rookie dynasty_value <strong>{rk_dv:.1f}</strong>")
        if rk_yr is not None:
            headline.append(f"projected NBA seasons <strong>{rk_yr:.1f}</strong>")
        if rk_fp is not None:
            headline.append(f"projected lifetime fppg-pts <strong>{int(rk_fp):,}</strong>")
        # PR #8: draft-stock tier badge -- the prior that scaled the
        # rookie projection up or down.
        ds_tier = draft_stock.get("tier")
        ds_pick = draft_stock.get("pick")
        ds_year = draft_stock.get("draft_year")
        ds_mult = draft_stock.get("multiplier")
        ds_source = draft_stock.get("source")
        if ds_tier:
            if ds_pick and ds_year:
                badge = (
                    f"draft stock <strong>{_esc(ds_tier)}</strong> "
                    f"(pick #{int(ds_pick)} {int(ds_year)}, src={_esc(ds_source or '?')})"
                )
            elif ds_tier.startswith("rec_rank"):
                badge = (
                    f"draft stock <strong>{_esc(ds_tier)}</strong> "
                    f"(no NBA draft entry; rec_rank prior)"
                )
            else:
                badge = (
                    f"draft stock <strong>{_esc(ds_tier)}</strong> "
                    f"(undrafted, not on any board)"
                )
            if ds_mult is not None:
                badge += f" \u00d7{float(ds_mult):.2f}"
            headline.append(badge)
        blend_note = ""
        if blend_strategy == "blend_50_50":
            blend_note = (
                " <em>(blended 50/50 with NBA-side projection: 1 NBA season "
                "is a noisy signal, college comps still informative)</em>"
            )
        elif blend_strategy == "rookie_only":
            blend_note = " <em>(no NBA seasons yet — pure college projection)</em>"
        elif blend_strategy == "nba_only":
            blend_note = (
                " <em>(NBA-side projection used; college comps shown for context)</em>"
            )
        headline_line = " · ".join(headline) if headline else ""
        college_html = f"""
<h2>Rookie / College Comparables</h2>
<p class="lede">Top-5 most similar NCAA D1 player-seasons by production
profile + class + position. Each comp's realized NBA career anchors
the rookie projection (college comps with no pro career still count—they
represent the "didn't make it" outcome).{blend_note}</p>
<p class="lede" style="margin-top:-6px"><em>{headline_line}</em></p>

<table>
<thead><tr>
  <th>College comp</th><th>Their NCAA season</th><th>Age</th>
  <th style="text-align:right">Similarity</th>
  <th>Their NBA career</th>
  <th style="text-align:right">Their NBA fppg ({_esc(league_format)})</th>
</tr></thead>
<tbody>{rows}</tbody>
</table>
"""

    sc = _sleeper_current()
    srow = _sleeper_row(sc, p)
    sleeper_html = ""
    if srow:
        f = srow.get(league_format) or {}
        inj = srow.get("injury") or {}
        def _n(v, fmt="{:.1f}"):
            return fmt.format(v) if v is not None else "—"
        inj_html = ""
        if inj:
            since_html = (
                ' <span style="color:var(--muted);font-size:12px">(since '
                + _esc(inj.get("start")) + ')</span>'
            ) if inj.get("start") else ""
            bits = " · ".join(_esc(x) for x in (inj.get("body_part"), inj.get("notes")) if x)
            inj_html = (
                f'<p style="margin-top:10px"><strong>Injury:</strong>{_injury_badge(srow)}'
                f'{(" " + bits) if bits else ""}'
                f'{since_html}'
                f'<br><span style="color:var(--muted);font-size:12px">Shown for context. Injuries do not change the dynasty score.</span></p>'
            )
        else:
            inj_html = '<p style="margin-top:10px;color:var(--muted);font-size:13px">No injury listed on Sleeper.</p>'
        trend = f.get("trend")
        trend_str = f"{trend:+.1f}" if trend is not None else "—"
        sleeper_html = f"""<h2>This season (Sleeper{(' ' + _esc(sc.get('season'))) if sc.get('season') else ''})</h2>
<div class="card">
<div class="kpi-row">
  <div class="kpi"><div class="num">{_n(f.get('season_fpg'))}</div><div class="label">FP/G season</div></div>
  <div class="kpi"><div class="num">{_n(f.get('recent_fpg'))}</div><div class="label">FP/G last {sc.get('recent_days', 14)} days ({srow.get('recent_gp', 0)} G)</div></div>
  <div class="kpi"><div class="num">{trend_str}</div><div class="label">Trend vs season</div></div>
  <div class="kpi"><div class="num">{srow.get('gp', 0)}</div><div class="label">Games</div></div>
  <div class="kpi"><div class="num">{_n(srow.get('mpg'))}</div><div class="label">Min/G</div></div>
</div>
{inj_html}
<p style="color:var(--muted);font-size:12px">Scored with {_esc(league_format)} settings. As of {_esc(sc.get('as_of') or '—')}.</p>
</div>
"""

    body = f"""<div class="container">

{sleeper_html}

<h2>Per-source breakdown</h2>
<p class="lede">How the composite was built. Each row shows the source's
normalized 0–100 score for {_esc(p.full_name)}, its raw rank within that
source's universe, and the effective weight applied.</p>

<table>
<thead><tr>
  <th>Source</th><th>Category</th><th>Raw rank</th>
  <th style="text-align:right">Score</th><th>Weight</th>
</tr></thead>
<tbody>{rows_html or '<tr><td colspan=5 style="color:var(--muted)">No source contributions yet.</td></tr>'}</tbody>
</table>

{comps_html}

{college_html}

</div>"""

    return _page_player(
        f"{p.full_name} — Dynasty Basketball Model",
        header_html,
        body,
    )


# ---------------------------------------------------------------------------
# generate_site
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# betting.html — Phil's NBA spread model (src/dynasty_bball/betting)
# ---------------------------------------------------------------------------

def _play_chip(play: str) -> str:
    p = (play or "").lower()
    if p.startswith("wait"):
        bg, fg = "#fef3c7", "#92400e"
    elif "half" in p or " 1u" in p:
        bg, fg = "#16a34a", "white"
    elif p.startswith("lean"):
        bg, fg = "#f3f4f6", "#374151"
    else:
        bg, fg = "#f3f4f6", "#6b7280"
    return (f'<span style="background:{bg};color:{fg};padding:3px 8px;border-radius:10px;'
            f'font-size:12px;font-weight:600;white-space:nowrap">{_esc(play or "—")}</span>')


def _tip_ct(iso: str | None) -> str:
    if not iso:
        return "—"
    try:
        from zoneinfo import ZoneInfo
        t = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(ZoneInfo("America/Chicago"))
        return t.strftime("%-I:%M %p")
    except Exception:
        return "—"


def _wl(d: dict, push: bool = False) -> str:
    s = f"{d.get('w', 0)}-{d.get('l', 0)}"
    if push and d.get("p"):
        s += f"-{d['p']}"
    if d.get("pct") is not None:
        s += f" ({d['pct']}%)"
    return s


DRIVER_COLORS = {
    "Team rating": "#ea580c", "Record": "#2563eb", "Home court": "#16a34a", "Injuries": "#dc2626",
    "Rest / B2B": "#9333ea", "Situational angles": "#0891b2", "Blowout shrink": "#64748b",
}


def _svg_donut(parts: list[tuple[str, float]], size: int = 190) -> str:
    import math
    total = sum(v for _, v in parts) or 1.0
    r, cx, cy, sw = 70, size / 2, size / 2, 34
    circ = 2 * math.pi * r
    off = 0.0
    segs = ""
    for name, v in parts:
        frac = v / total
        if frac <= 0:
            continue
        segs += (f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{DRIVER_COLORS.get(name, "#94a3b8")}" '
                 f'stroke-width="{sw}" stroke-dasharray="{frac * circ:.2f} {circ:.2f}" stroke-dashoffset="{-off * circ:.2f}" '
                 f'transform="rotate(-90 {cx} {cy})"><title>{_esc(name)} {100 * frac:.0f}%</title></circle>')
        off += frac
    legend = "".join(
        f'<div style="display:flex;align-items:center;gap:8px;font-size:13px;margin:3px 0">'
        f'<span style="width:12px;height:12px;border-radius:3px;background:{DRIVER_COLORS.get(n, "#94a3b8")}"></span>'
        f'<span style="flex:1">{_esc(n)}</span><strong>{100 * v / total:.0f}%</strong></div>'
        for n, v in parts if v > 0)
    return (f'<div style="display:flex;flex-wrap:wrap;gap:18px;align-items:center">'
            f'<svg width="{size}" height="{size}" viewBox="0 0 {size} {size}" role="img" aria-label="Model drivers">{segs}</svg>'
            f'<div style="min-width:200px;flex:1">{legend}</div></div>')


def _driver_bar(drivers: dict, home: str, away: str) -> str:
    """One stacked bar per game: segments left = toward away team, right = toward home."""
    items = [(k, v) for k, v in drivers.items() if abs(v) >= 0.05]
    scale = max(8.0, sum(abs(v) for _, v in items)) or 1
    left = "".join(f'<span title="{_esc(k)} {v:+.1f}" style="display:inline-block;height:14px;width:{100 * abs(v) / scale:.1f}%;background:{DRIVER_COLORS.get(k, "#94a3b8")}"></span>' for k, v in items if v < 0)
    right = "".join(f'<span title="{_esc(k)} {v:+.1f}" style="display:inline-block;height:14px;width:{100 * abs(v) / scale:.1f}%;background:{DRIVER_COLORS.get(k, "#94a3b8")}"></span>' for k, v in items if v > 0)
    rows = "".join(
        f'<tr><td style="padding:2px 8px 2px 0"><span style="display:inline-block;width:10px;height:10px;border-radius:2px;background:{DRIVER_COLORS.get(k, "#94a3b8")}"></span> {_esc(k)}</td>'
        f'<td style="padding:2px 0;text-align:right;font-variant-numeric:tabular-nums">{abs(v):.1f} → {_esc(home if v > 0 else away)}</td></tr>'
        for k, v in sorted(items, key=lambda kv: -abs(kv[1])))
    return (f'<div style="font-size:12px;color:var(--muted);margin-top:8px">Model drivers (points; left helps {_esc(away)}, right helps {_esc(home)})</div>'
            f'<div style="display:flex;margin:4px 0"><div style="width:50%;display:flex;justify-content:flex-end;border-right:2px solid #0f172a">{left}</div>'
            f'<div style="width:50%;display:flex">{right}</div></div>'
            f'<table style="font-size:12px;border:none;background:none;width:auto">{rows}</table>')


def _svg_backtests(rows: list[dict]) -> str:
    """Horizontal bars: ATS % per backtested angle with 52.4% and 54% markers."""
    lo, hi = 44.0, 60.0
    def x(p):
        return max(0.0, min(100.0, 100 * (p - lo) / (hi - lo)))
    col = {"in model": "#16a34a", "input": "#16a34a", "original": "#2563eb", "watch": "#f59e0b", "rejected": "#94a3b8"}
    out = ""
    for r in rows:
        p = r["pct"]
        out += (f'<div style="margin:8px 0;font-size:13px">'
                f'<div>{_esc(r["name"])} <span style="font-size:11px;color:var(--muted)">· {_esc(r.get("detail", ""))}</span></div>'
                f'<div style="display:flex;align-items:center;gap:8px;margin-top:3px">'
                f'<div style="position:relative;flex:1;height:16px;background:#f1f5f9;border-radius:4px">'
                f'<div style="position:absolute;left:0;top:0;bottom:0;width:{x(p):.1f}%;background:{col.get(r["status"], "#94a3b8")};border-radius:4px"></div>'
                f'<div style="position:absolute;left:{x(52.4):.1f}%;top:-3px;bottom:-3px;border-left:2px dashed #0f172a" title="break-even 52.4%"></div>'
                f'<div style="position:absolute;left:{x(54):.1f}%;top:-3px;bottom:-3px;border-left:2px solid #dc2626" title="54% rule"></div>'
                f'</div>'
                f'<div style="width:112px;flex:none;font-variant-numeric:tabular-nums"><strong>{p:.1f}%</strong> '
                f'<span style="color:var(--muted);font-size:11px">n={r["n"]:,}</span></div>'
                f'</div></div>')
    legend = ('<div style="font-size:12px;color:var(--muted);margin-top:6px;line-height:1.6">'
              '<span style="color:#16a34a">■</span> new angle built in &nbsp; <span style="color:#2563eb">■</span> original model input &nbsp; '
              '<span style="color:#f59e0b">■</span> watch list &nbsp; <span style="color:#94a3b8">■</span> rejected<br>'
              '┆ 52.4% break-even &nbsp; <span style="color:#dc2626">│</span> 54% rule &nbsp; (axis 44–60% ATS)</div>')
    return out + legend


def _load_backtests() -> dict:
    try:
        return json.loads(Path("data/betting/backtests.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


def _build_betting_page(latest: dict) -> str:
    games = [g for g in latest.get("games", []) if "play" in g]
    no_line = [g for g in latest.get("games", []) if "play" not in g]
    rep = latest.get("injury_report") or {}
    rec = latest.get("record") or {}

    def order(g):
        p = g["play"].lower()
        tier = 0 if p.startswith("wait") else 1 if ("half" in p or " 1u" in p) else 2
        return (tier, -g.get("edge", 0))

    rows = ""
    detail = ""
    for g in sorted(games, key=order):
        lock = ' <span title="Tipped: pick frozen from the earlier run" style="color:var(--muted)">🔒</span>' if g.get("locked") else ""
        rows += f"""<tr>
<td class="name">{_esc(g['game'])}{lock}</td>
<td class="years">{_tip_ct(g.get('start'))}</td>
<td class="years">{_esc(g['line'])}</td>
<td class="years">{_esc(g['model'])}</td>
<td class="years">{_esc(g['proj'])}</td>
<td class="score">{g['edge']:.1f}</td>
<td class="years">{round(100 * g['win_prob'])}%</td>
<td>{_play_chip(g['play'])}</td>
</tr>"""
        inj = g.get("injuries") or {}
        parts = []
        for side in ("away", "home"):
            t = inj.get(side) or {}
            lines = "".join(
                f"<li>{_esc(x['player'])} — {_esc(x['status'])}"
                f"{' (long-term, 40%)' if x.get('long_term') else ''}"
                f" · {_esc(x['role'])} · <strong>{x['cost']:.1f}</strong>"
                f"<span style='color:var(--muted)'> [{_esc(x['source'])}{(': ' + _esc(x['detail'])) if x.get('detail') else ''}]</span></li>"
                for x in t.get("players", [])
            ) or "<li style='color:var(--muted)'>No rotation players listed</li>"
            filed = "" if t.get("official_filed", True) else " <em style='color:#b45309'>(official report not filed yet — using Sleeper)</em>"
            parts.append(f"<div><strong>{_esc(t.get('team', ''))}</strong> injury cost "
                         f"<strong>{t.get('cost', 0):.1f}</strong>{filed}<ul style='margin:4px 0 10px 18px;font-size:13px'>{lines}</ul></div>")
        ml = g.get("ml_side")
        extra = []
        if g.get("b2b"):
            extra.append("Back-to-back: " + ", ".join(g["b2b"]))
        if ml not in (None, ""):
            extra.append(f"ML on {g['side']}: {int(ml):+d}")
        if g.get("total"):
            extra.append(f"Total {g['total']:g}")
        if (g.get("inputs") or {}).get("note"):
            extra.append("Override: " + g["inputs"]["note"])
        detail += f"""<details class="card" style="margin-bottom:8px;padding:10px 14px">
<summary><strong>{_esc(g['game'])}</strong> · {_esc(g['play'])}</summary>
<div style="margin-top:8px;font-size:13px;color:var(--muted)">{' · '.join(_esc(x) for x in extra)}</div>
{_driver_bar(g.get("drivers") or {}, g["home"], g["away"]) if g.get("drivers") else ""}
{"".join(f'<div style="font-size:12px;margin-top:4px">🔥 <strong>{_esc(a["name"])}</strong>: {_esc(a["note"])}</div>' for a in (g.get("angles") or []))}
{"".join(f'<div style="font-size:12px;margin-top:4px;color:#b45309">⚠️ {_esc(f["note"])}: {_esc(", ".join(x for x in f["players"] if x))}</div>' for f in (g.get("flags") or []))}
<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:12px;margin-top:8px">{''.join(parts)}</div>
</details>"""

    nl = ""
    if no_line:
        nl = "<p style='color:var(--muted);font-size:13px'>No line posted yet: " + ", ".join(
            f"{_esc(g['away'])} @ {_esc(g['home'])}" for g in no_line) + "</p>"

    bucket_rows = "".join(
        f"<tr><td>{_esc(b['bucket'])}</td><td class='years'>{b['w']}-{b['l']}</td>"
        f"<td class='score'>{'' if b['pct'] is None else str(b['pct']) + '%'}</td></tr>"
        for b in rec.get("buckets", [])
    )
    recent_rows = "".join(
        f"<tr><td class='years'>{_esc(r['date'][5:])}</td><td>{_esc(r['away'])} @ {_esc(r['home'])}</td>"
        f"<td class='years'>{_esc(r['away_pts'])}-{_esc(r['home_pts'])}</td>"
        f"<td class='years'>{_esc(r['side'])} {float(r['side_line']):+g}</td>"
        f"<td class='years'>{_esc(r['edge'])}</td><td>{_esc(r['ats'])}</td><td>{_esc(r['su'])}</td>"
        f"<td style='font-size:12px'>{_esc(r['play'])}</td></tr>"
        for r in latest.get("recent", [])
    ) or "<tr><td colspan=8 style='color:var(--muted)'>No games graded on the site yet. The first results land the morning after the first run.</td></tr>"

    agg: dict[str, float] = {}
    for g in games:
        for k, v in (g.get("drivers") or {}).items():
            agg[k] = agg.get(k, 0.0) + abs(v)
    order = list(DRIVER_COLORS)
    donut = _svg_donut([(k, agg[k]) for k in order if agg.get(k)]) if agg else \
        "<p style='color:var(--muted)'>Shows after the next run.</p>"
    bt = _load_backtests()
    bt_rows = bt.get("angles") or []
    bt_html = _svg_backtests(bt_rows) if bt_rows else "<p style='color:var(--muted)'>—</p>"
    bt_span = f" ({_esc(bt['span'])})" if bt.get("span") else ""

    rep_line = (f'<a href="{_esc(rep["url"])}">official NBA injury report</a> '
                f'({_esc((rep.get("as_of") or "")[11:16])} ET)') if rep.get("url") else "official NBA report not found — Sleeper only"
    run_at = latest.get("run_at_ct") or "—"
    run_kind = {"pretip": " (pre-tip)", "morning": " (morning)"}.get(latest.get("run_kind") or "", "")
    date_label = latest.get("date") or "—"

    body = f"""<div class="container">
<h2>NBA Betting <span class="accent">Model</span> · {_esc(date_label)}</h2>
<p class="lede">Phil's spread model, run automatically at 9 AM Central and again about an hour before the first tip, with the latest injury report. Last run {_esc(run_at)}{_esc(run_kind)}.
Lines and moneylines: DraftKings via ESPN. Injuries: {rep_line} plus Sleeper.
Edge 2–4 = 1 unit, 4+ = half unit, under 2 = lean. WAIT = a questionable star decides the play.</p>

<div class="kpi-row">
  <div class="kpi"><div class="num">{_esc(_wl(rec.get('ats', {}), push=True))}</div><div class="label">ATS, every game</div></div>
  <div class="kpi"><div class="num">{_esc(_wl(rec.get('plays', {}), push=True))}</div><div class="label">Real plays (1u / half)</div></div>
  <div class="kpi"><div class="num">{rec.get('units_since_baseline', 0):+.2f}u</div><div class="label">Play units since Dec 23</div></div>
</div>

<h3>Tonight</h3>
<div style="overflow-x:auto">
<table>
<thead><tr><th>Game</th><th>Tip (CT)</th><th>Line</th><th>Model</th><th>Projected</th>
<th style="text-align:right">Edge</th><th>Win %</th><th>Play</th></tr></thead>
<tbody>{rows or '<tr><td colspan=8 style="color:var(--muted)">No games modeled for this date.</td></tr>'}</tbody>
</table>
</div>
{nl}

<h3>What drives the model</h3>
<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:16px">
<div class="card"><strong>Tonight's picks</strong>
<div style="font-size:12px;color:var(--muted);margin:2px 0 10px">Share of the model's points across tonight's games (average size of each input, either direction).</div>
{donut}</div>
<div class="card"><strong>What has produced edges in backtests</strong>
<div style="font-size:12px;color:var(--muted);margin:2px 0 6px">ATS record of each angle tested on past games{bt_span}. Bars past the red line clear the 54% rule.</div>
{bt_html}</div>
</div>

<h3>Injuries by game (tap a game for its driver breakdown)</h3>
{detail or '<p style="color:var(--muted)">—</p>'}

<h3>Record</h3>
<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:16px">
<table><thead><tr><th>Edge bucket</th><th>ATS</th><th style="text-align:right">%</th></tr></thead><tbody>{bucket_rows}</tbody></table>
<div class="card" style="font-size:14px">
<p><strong>Leans</strong> (quarter unit): {_esc(_wl(rec.get('leans', {})))}</p>
<p><strong>Break-even</strong> at -110 is 52.4%. New rules need ~54%+ in a backtest.</p>
<p style="color:var(--muted);font-size:12px">Baseline through {_esc(rec.get('baseline_through') or '—')} carried over from the handoff;
{rec.get('graded_since', 0)} games graded here since. ML prices before Dec 23 were partly estimated from the spread; from Dec 23 the actual DraftKings price is saved.</p>
</div>
</div>

<h3>Recently graded</h3>
<div style="overflow-x:auto">
<table><thead><tr><th>Date</th><th>Game</th><th>Final</th><th>Model side</th><th>Edge</th><th>ATS</th><th>SU</th><th>Play</th></tr></thead>
<tbody>{recent_rows}</tbody></table>
</div>

<p style="color:var(--muted);font-size:12px;margin-top:18px">Method, injury-cost rules and backtests:
<a href="https://github.com/pstiehl/Dynasty-Basketball-Model/blob/main/docs/BETTING-HANDOFF.md">BETTING-HANDOFF.md</a> ·
code in <code>src/dynasty_bball/betting/</code>. For information only — not betting advice.</p>
</div>"""
    try:
        run_ts = datetime.fromisoformat(latest["run_at"]).astimezone(__import__("zoneinfo").ZoneInfo("UTC"))
    except Exception:
        run_ts = None
    return _page("NBA Betting Model — Dynasty Basketball Model",
                 _site_header("betting", run_ts, "points_dhk"), body)


def _load_betting_latest() -> dict:
    import os
    p = Path(os.environ.get("BETTING_STATE_DIR", "data/betting/state")) / "latest.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def write_betting_page(output_dir: str = "dynasty_site", latest: dict | None = None) -> str:
    out = Path(output_dir) / "betting.html"
    out.write_text(_build_betting_page(latest if latest is not None else _load_betting_latest()),
                   encoding="utf-8")
    return str(out)


# ---------------------------------------------------------------------------
# trade.html — dynasty trade calculator (data: assets/trade_data.json,
# built by dynasty_bball.trade)
# ---------------------------------------------------------------------------

_TRADE_CSS = """<style>
.tc-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
.tc-side h3 { margin: 0 0 10px 0; }
.tc-side select, .tc-side input, .tc-filter select { font: inherit; width: 100%; padding: 8px 10px;
  border: 1px solid var(--border); border-radius: 6px; background: white; margin-bottom: 8px; }
.tc-results { border: 1px solid var(--border); border-radius: 6px; max-height: 260px; overflow-y: auto; display: none; margin-bottom: 8px; }
.tc-results button, .tc-opt { display: flex; justify-content: space-between; width: 100%; gap: 8px; text-align: left;
  font: inherit; font-size: 14px; background: white; border: none; border-bottom: 1px solid var(--border);
  padding: 9px 10px; cursor: pointer; }
.tc-results button:hover, .tc-opt:hover { background: var(--hover); }
.tc-sub { color: var(--muted); font-size: 12px; }
.tc-val { font-weight: 700; color: var(--accent); font-variant-numeric: tabular-nums; white-space: nowrap; }
.tc-item { display: flex; align-items: center; gap: 8px; padding: 8px 0; border-bottom: 1px solid var(--border); }
.tc-item .nm { flex: 1; min-width: 0; }
.tc-item .x { background: none; border: 1px solid var(--border); border-radius: 50%; width: 26px; height: 26px;
  cursor: pointer; color: var(--muted); font-size: 14px; line-height: 1; }
.tc-total { display: flex; justify-content: space-between; margin-top: 10px; font-size: 14px; }
.tc-total strong { font-size: 18px; color: var(--accent); font-variant-numeric: tabular-nums; }
.tc-bar { display: flex; height: 14px; border-radius: 7px; overflow: hidden; background: #f1f5f9; margin: 10px 0; }
.tc-bar div { height: 100%; }
.tc-verdict { font-size: 20px; font-weight: 700; }
.tc-chip { display: inline-block; padding: 2px 9px; border-radius: 10px; font-size: 11px; font-weight: 700;
  text-transform: uppercase; letter-spacing: .04em; }
.tc-chip.contender { background: #ecfdf5; color: #047857; }
.tc-chip.middle { background: #f3f4f6; color: #374151; }
.tc-chip.rebuilder { background: #eff6ff; color: #1d4ed8; }
.tc-idea { border-top: 1px solid var(--border); padding: 12px 0; }
.tc-idea .swap { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; font-size: 14px; }
.tc-idea .why { color: var(--muted); font-size: 13px; margin: 6px 0; }
.tc-btn { background: var(--accent); color: white; border: none; border-radius: 6px; padding: 7px 12px;
  cursor: pointer; font: inherit; font-size: 13px; font-weight: 600; }
.tc-btn.ghost { background: white; color: var(--accent); border: 1px solid var(--accent); }
.tc-scroll { overflow-x: auto; }
.tc-scroll table th { white-space: nowrap; }
@media (max-width: 720px) {
  .container { padding: 18px 14px; }
  header.site { padding: 16px 14px; }
  header.site nav a { margin-left: 0; margin-right: 14px; display: inline-block; }
  .tc-grid { grid-template-columns: 1fr; }
  .card { padding: 16px; }
  td, th { padding: 8px 9px; }
}
</style>"""

_TRADE_JS = r"""<script src="assets/trade_data.js"></script>
<script>
(function () {
let D = null, M = null;
const S = { A: { team: "any", items: [] }, B: { team: "any", items: [] } };
const ASSET = {};
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const fmt = (v) => Math.round(v).toLocaleString();
const fold = (s) => String(s || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
const eff = (vals) => { const k = M.stud_k; const s = vals.reduce((a, v) => a + Math.pow(Math.max(0, v), k), 0); return s > 0 ? Math.pow(s, 1 / k) : 0; };
const raw = (vals) => vals.reduce((a, v) => a + v, 0);
function verdict(pct) { const a = Math.abs(pct); if (a <= M.fair_pct) return "Fair"; if (a <= M.slight_pct) return "Slightly uneven"; if (a <= M.favor_pct) return "Uneven"; return "Lopsided"; }
const teamById = {};
function teamName(id) { if (id === "any") return "Any players"; const t = teamById[id]; return t ? t.name : "Team " + id; }
function sideLabel(side) { return S[side].team === "any" ? "Side " + side : teamName(S[side].team); }

function index() {
  D.players.forEach(p => {
    const own = p.o ? teamName(p.o) : "Free agent / unrostered";
    ASSET[p.k] = { id: p.k, kind: "player", name: p.n, value: p.v, owner: p.o || null,
      sub: [p.p || "—", p.t || "FA", p.a ? "age " + Math.floor(p.a) : null, p.r ? "#" + p.r : "unranked", own].filter(Boolean).join(" · ") + (p.u ? " · not in model (floor value)" : "") };
  });
  (D.picks || []).forEach(k => { ASSET[k.id] = { id: k.id, kind: "pick", name: k.name, value: k.value, owner: k.owner,
      sub: "proj. slot " + k.proj_slot + " · owned by " + teamName(k.owner) }; });
  (D.generic_picks || []).forEach(k => { ASSET[k.id] = { id: k.id, kind: "pick", name: k.name, value: k.value, owner: null, sub: "generic pick" }; });
}

function pool(side) {
  const team = S[side].team;
  if (team === "any") return D.players.map(p => ASSET[p.k]).concat((D.generic_picks || []).map(k => ASSET[k.id]));
  return Object.values(ASSET).filter(a => a.owner === team);
}
function chosen() { return new Set(S.A.items.concat(S.B.items)); }

function renderResults(side) {
  const q = fold($("q" + side).value.trim());
  const box = $("r" + side);
  const used = chosen();
  let list = pool(side).filter(a => !used.has(a.id));
  if (q) list = list.filter(a => fold(a.name).includes(q));
  else if (S[side].team === "any") { box.style.display = "none"; return; }
  list.sort((a, b) => b.value - a.value);
  list = list.slice(0, q ? 10 : 40);
  box.innerHTML = list.length ? list.map(a => `<button type="button" data-id="${esc(a.id)}"><span><strong>${esc(a.name)}</strong><br><span class="tc-sub">${esc(a.sub)}</span></span><span class="tc-val">${fmt(a.value)}</span></button>`).join("")
    : `<div class="tc-sub" style="padding:9px 10px">No match.</div>`;
  box.style.display = "block";
  box.querySelectorAll("button").forEach(b => b.addEventListener("click", () => { S[side].items.push(b.dataset.id); $("q" + side).value = ""; box.style.display = "none"; render(); }));
}

function render() {
  ["A", "B"].forEach(side => {
    const items = S[side].items.map(id => ASSET[id]).filter(Boolean);
    $("l" + side).innerHTML = items.length ? items.map(a => `<div class="tc-item"><div class="nm"><strong>${esc(a.name)}</strong><br><span class="tc-sub">${esc(a.sub)}</span></div><span class="tc-val">${fmt(a.value)}</span><button class="x" data-id="${esc(a.id)}" title="Remove">×</button></div>`).join("")
      : `<div class="tc-sub" style="padding:8px 0">Nothing added yet.</div>`;
    $("l" + side).querySelectorAll(".x").forEach(b => b.addEventListener("click", () => { S[side].items = S[side].items.filter(i => i !== b.dataset.id); render(); }));
    const vals = items.map(a => a.value);
    $("t" + side).innerHTML = `<span>Raw ${fmt(raw(vals))}</span><span>Effective <strong>${fmt(eff(vals))}</strong></span>`;
    $("h" + side).textContent = sideLabel(side) + " sends";
  });
  renderVerdict();
}

function renderVerdict() {
  const box = $("verdict");
  const a = S.A.items.map(id => ASSET[id].value), b = S.B.items.map(id => ASSET[id].value);
  if (!a.length && !b.length) { box.innerHTML = `<div class="tc-sub">Add players or picks to both sides — or load one of the suggested trades below.</div>`; return; }
  const ea = eff(a), eb = eff(b), top = Math.max(ea, eb) || 1, pct = (ea - eb) / top, v = verdict(pct);
  const winner = v === "Fair" ? null : (ea > eb ? "B" : "A");
  const color = v === "Fair" ? "#16a34a" : (v === "Slightly uneven" ? "#ca8a04" : "#dc2626");
  const wa = ea + eb > 0 ? 100 * ea / (ea + eb) : 50;
  let html = `<div class="tc-verdict" style="color:${color}">${v}${winner ? " — favors " + esc(sideLabel(winner)) : ""}</div>
    <div class="tc-bar"><div style="width:${wa}%;background:var(--accent)"></div><div style="width:${100 - wa}%;background:#0f172a"></div></div>
    <div class="tc-sub">${esc(sideLabel("A"))} sends <strong>${fmt(ea)}</strong> effective · ${esc(sideLabel("B"))} sends <strong>${fmt(eb)}</strong> effective · gap ${(Math.abs(pct) * 100).toFixed(1)}%.
    Raw sums ${fmt(raw(a))} vs ${fmt(raw(b))}${(a.length !== b.length && a.length && b.length) ? " — the stud premium is why the side with more pieces needs a bigger raw total" : ""}.</div>`;
  if (v !== "Fair" && a.length && b.length) {
    const short = ea < eb ? "A" : "B", longVals = short === "A" ? b : a, shortVals = short === "A" ? a : b;
    const used = chosen(), base = eff(longVals);
    const opts = pool(short).filter(x => !used.has(x.id)).map(x => { const e = eff(shortVals.concat([x.value])); return { x, pct: (e - base) / Math.max(e, base) }; })
      .sort((p, q) => Math.abs(p.pct) - Math.abs(q.pct)).slice(0, 3);
    if (opts.length) {
      html += `<h3 style="margin-top:16px">To even it, ${esc(sideLabel(short))} adds one of:</h3>` + opts.map(o =>
        `<button class="tc-opt" data-side="${short}" data-id="${esc(o.x.id)}"><span><strong>${esc(o.x.name)}</strong><br><span class="tc-sub">${esc(o.x.sub)} · new gap ${(Math.abs(o.pct) * 100).toFixed(1)}% (${verdict(o.pct)})</span></span><span class="tc-val">+${fmt(o.x.value)}</span></button>`).join("");
    }
  }
  box.innerHTML = html;
  box.querySelectorAll(".tc-opt").forEach(b => b.addEventListener("click", () => { S[b.dataset.side].items.push(b.dataset.id); render(); }));
}

function setTeam(side, team) {
  S[side].team = team; $("s" + side).value = team;
  if (team !== "any") S[side].items = S[side].items.filter(id => ASSET[id] && ASSET[id].owner === team);
  render();
}

function loadIdea(idea, quiet) {
  S.A.team = idea.team_a; S.B.team = idea.team_b; $("sA").value = idea.team_a; $("sB").value = idea.team_b;
  S.A.items = idea.a_gives.slice(); S.B.items = idea.b_gives.slice(); render();
  if (!quiet) $("calc").scrollIntoView({ behavior: "smooth" });
}

function renderSuggestions() {
  const L = D.league, box = $("sugg");
  if (!L) { box.innerHTML = `<div class="callout">League data is unavailable in this build${D.league_error ? " (" + esc(D.league_error) + ")" : ""}. The calculator still works in <strong>Any players</strong> mode with generic pick values.</div>`; return; }
  const f = $("steam").value;
  const ideasAll = [];
  box.innerHTML = L.teams.filter(t => f === "all" || t.roster_id === f).map(t => {
    const ideas = D.suggestions[t.roster_id] || [];
    const rec = `${t.wins}-${t.losses}${t.ties ? "-" + t.ties : ""}`;
    return `<div class="card"><h3 style="margin:0">${esc(t.name)} <span class="tc-sub">${esc(t.owner)}</span></h3>
      <div class="tc-sub" style="margin:4px 0 6px"><span class="tc-chip ${t.profile}">${t.profile}</span> · ${rec} · power #${t.rank_now} · starters ${fmt(t.starter_value)} · avg starter age ${t.avg_age || "—"} · need ${t.need} · proj. ${D.seasons[0]} pick #${t.proj_slot_next}</div>
      ${ideas.length ? ideas.map(i => { ideasAll.push(i); const n = ideasAll.length - 1; return `<div class="tc-idea"><div class="swap"><div><span class="tc-sub">${esc(teamName(i.team_a))} gives</span><br><strong>${esc(i.a_names)}</strong><br><span class="tc-val">${fmt(i.a_eff)}</span></div><div><span class="tc-sub">${esc(teamName(i.team_b))} gives</span><br><strong>${esc(i.b_names)}</strong><br><span class="tc-val">${fmt(i.b_eff)}</span></div></div><div class="why">${esc(i.why)} Gap ${(Math.abs(i.pct) * 100).toFixed(1)}% (${esc(i.verdict)}).</div><button class="tc-btn ghost" data-n="${n}">Load in calculator</button></div>`; }).join("") : `<div class="tc-sub">No fair idea found inside the ±5% band.</div>`}</div>`;
  }).join("");
  box.querySelectorAll("button[data-n]").forEach(b => b.addEventListener("click", () => loadIdea(ideasAll[+b.dataset.n])));
}

function renderPicks() {
  const T = D.pick_table, R = D.rounds, tiers = ["early", "mid", "late"];
  const ord = (r) => r === 1 ? "1st" : r === 2 ? "2nd" : r === 3 ? "3rd" : r + "th";
  const head = "<tr><th>Pick</th>" + tiers.map(t => `<th style="text-align:right">${t}</th>`).join("") + "</tr>";
  let rows = "";
  D.seasons.forEach((s, i) => { for (let r = 1; r <= R; r++) rows += `<tr><td class="name">${s} ${ord(r)}${i === 0 && r === 1 ? ' <span class="tc-sub">next draft</span>' : ""}</td>` + tiers.map(t => `<td class="score">${fmt(T[s][r][t])}</td>`).join("") + "</tr>"; });
  $("picktable").innerHTML = `<table><thead>${head}</thead><tbody>${rows}</tbody></table>`;
  const curve = D.slot_curve.map(c => `<tr><td class="rank">${Math.floor((c.pick - 1) / D.n_teams) + 1}.${String((c.pick - 1) % D.n_teams + 1).padStart(2, "0")}</td><td class="score">${c.score.toFixed(1)}</td><td class="years">${c.league_mean == null ? "—" : c.league_mean.toFixed(1)} <span class="tc-sub">(n=${c.league_n})</span></td><td class="years">${c.class_mean == null ? "—" : c.class_mean.toFixed(1)}</td><td class="score">${fmt(c.value)}</td></tr>`).join("");
  $("curve").innerHTML = `<table><thead><tr><th>Pick</th><th style="text-align:right">Fitted score</th><th>League drafts</th><th>Class depth</th><th style="text-align:right">Value</th></tr></thead><tbody>${curve}</tbody></table>`;
  if (D.picks && D.picks.length) {
    const pk = D.picks.slice().sort((a, b) => b.value - a.value).map(k => `<tr><td class="name">${esc(k.name)}<br><span class="tc-sub">${esc(teamName(k.owner))}</span></td><td class="years">${k.proj_slot}</td><td class="score">${fmt(k.value)}</td></tr>`).join("");
    $("leaguepicks").innerHTML = `<table><thead><tr><th>Pick \u00b7 owner</th><th>Slot</th><th style="text-align:right">Value</th></tr></thead><tbody>${pk}</tbody></table>`;
  }
}

function renderMethod() {
  const L = D.league;
  $("m-k").textContent = M.stud_k; $("m-exp").textContent = M.value_exp; $("m-disc").textContent = M.future_discount;
  $("m-fair").textContent = Math.round(M.fair_pct * 100) + "%";
  $("m-samples").textContent = M.league_draft_samples + " picks" + (M.league_drafts.length ? " (" + M.league_drafts.join(", ") + " rookie drafts)" : "");
  $("m-class").textContent = M.class_depth_sizes.join(" + ") + " players";
  const n2 = eff([5000, 5000]);
  $("m-ex").textContent = fmt(n2);
  let cov = `${D.players.length.toLocaleString()} players valued.`;
  if (L) {
    cov += ` ${L.name}: ${L.n_rostered} rostered players — ${L.n_matched_direct} matched by Sleeper id` + (L.n_matched_name ? `, ${L.n_matched_name} by name` : "") +
      (L.unmatched.length ? `, <strong>${L.unmatched.length} not in the model</strong> (given the floor value ${fmt(M.floor_value)}: ${L.unmatched.map(u => esc(u.name)).join(", ")})` : ", none unmatched") + ".";
    if (L.source !== "live") cov += " (league data from cache)";
  }
  $("coverage").innerHTML = cov;
}

function renderAll() {
  const q = fold($("qall").value.trim());
  const rows = D.players.filter(p => !q || fold(p.n).includes(q)).slice(0, q ? 200 : 700).map(p => `<tr><td class="rank">${p.r || "—"}</td><td class="name">${esc(p.n)}${p.u ? ' <span class="tc-sub">(floor)</span>' : ""}</td><td class="team">${esc(p.p || "—")}</td><td class="team">${p.a ? Math.floor(p.a) : "—"}</td><td>${esc(p.o ? teamName(p.o) : "—")}</td><td class="score">${fmt(p.v)}</td></tr>`).join("");
  $("allp").innerHTML = `<table><thead><tr><th>#</th><th>Player</th><th>Pos</th><th>Age</th><th>League team</th><th style="text-align:right">Value</th></tr></thead><tbody>${rows}</tbody></table>`;
}

async function boot() {
  try { D = window.TRADE_DATA || await (await fetch("assets/trade_data.json", { cache: "no-cache" })).json(); }
  catch (e) { $("status").textContent = "Could not load trade data: " + e; return; }
  M = D.method;
  if (D.league) D.league.teams.forEach(t => teamById[t.roster_id] = t);
  index();
  const opts = `<option value="any">Any players (whole model)</option>` + (D.league ? D.league.teams.map(t => `<option value="${esc(t.roster_id)}">${esc(t.name)} (${esc(t.owner)})</option>`).join("") : "");
  ["A", "B"].forEach(side => {
    $("s" + side).innerHTML = opts;
    $("s" + side).addEventListener("change", e => setTeam(side, e.target.value));
    $("q" + side).addEventListener("input", () => renderResults(side));
    $("q" + side).addEventListener("focus", () => renderResults(side));
  });
  if (D.league) {
    $("steam").innerHTML = `<option value="all">All teams</option>` + D.league.teams.map(t => `<option value="${esc(t.roster_id)}">${esc(t.name)} (${esc(t.owner)})</option>`).join("");
    $("leaguename").textContent = D.league.name;
    const t = D.league.teams;
    setTeam("A", t[0].roster_id); setTeam("B", t[t.length - 1].roster_id);
  }
  $("steam").addEventListener("change", renderSuggestions);
  $("qall").addEventListener("input", renderAll);
  $("status").textContent = "Values as of " + D.generated_at.slice(0, 10) + ".";
  // Preload the first suggested trade so the verdict panel shows an example.
  const first = D.league ? (D.suggestions[D.league.teams[0].roster_id] || [])[0] : null;
  if (first) loadIdea(first, true);
  $("clear").addEventListener("click", () => { S.A.items = []; S.B.items = []; render(); });
  render(); renderSuggestions(); renderPicks(); renderMethod(); renderAll();
}
boot();
})();
</script>"""


def _build_trade_page(latest_ts, league_format: str) -> str:
    body = _TRADE_CSS + """<div class="container">

<h2 id="calc">Dynasty <span class="accent">Trade Calculator</span></h2>
<p class="lede">Every player in the model gets a trade value from the composite
score; draft picks get a value from what that slot has actually produced. Pick
two teams from <strong id="leaguename">the league</strong> (or <em>Any
players</em>), add players and picks to each side, and see who wins — plus
what to add to even it out.</p>
<div id="status" class="tc-sub" style="margin-bottom:10px">Loading…</div>

<div class="tc-grid">
  <div class="card tc-side">
    <h3 id="hA">Side A sends</h3>
    <select id="sA" aria-label="Side A team"></select>
    <input id="qA" type="search" placeholder="Add a player or pick…" autocomplete="off">
    <div id="rA" class="tc-results"></div>
    <div id="lA"></div>
    <div id="tA" class="tc-total"></div>
  </div>
  <div class="card tc-side">
    <h3 id="hB">Side B sends</h3>
    <select id="sB" aria-label="Side B team"></select>
    <input id="qB" type="search" placeholder="Add a player or pick…" autocomplete="off">
    <div id="rB" class="tc-results"></div>
    <div id="lB"></div>
    <div id="tB" class="tc-total"></div>
  </div>
</div>
<div id="verdict" class="card"></div>
<p style="margin-top:-6px"><button id="clear" class="tc-btn ghost" type="button">Clear both sides</button></p>

<h2>Suggested <span class="accent">trades</span></h2>
<p class="lede">Two or three fair ideas per team (gap ≤ <span id="m-fair">5%</span>), built from each
team's profile: <strong>contenders</strong> (top third of the league on starter value + record)
buy veterans with picks and young players, <strong>rebuilders</strong> (bottom third) sell
players 27+ for picks and players 24 and under, and everyone gets a consolidation idea
aimed at their thinnest position.</p>
<div class="controls tc-filter"><select id="steam" aria-label="Filter by team"><option value="all">All teams</option></select></div>
<div id="sugg"></div>

<h2>Draft pick <span class="accent">values</span></h2>
<p class="lede">Generic value of an early / mid / late pick in each upcoming draft (12 teams:
slots 1–4, 5–8, 9–12 of the round), already discounted for future years.</p>
<div class="tc-scroll" id="picktable"></div>
<details style="margin-top:14px"><summary><strong>Every pick in the league, with projected slot</strong></summary>
<div class="tc-scroll" id="leaguepicks" style="margin-top:10px"></div></details>
<details style="margin-top:10px"><summary><strong>Slot curve — expected score at each rookie pick</strong></summary>
<div class="tc-scroll" id="curve" style="margin-top:10px"></div></details>

<h2>How the <span class="accent">values work</span></h2>
<div class="card">
<p><strong>Player value.</strong> <code>value = 10,000 × (score / top score)<sup><span id="m-exp">2.5</span></sup></code>,
from the latest composite score. The power makes stars worth much more than depth.
<span id="coverage"></span> Rostered players with no composite score are matched by name;
any still missing get a floor value (a 10th-percentile rostered player) so nobody is dropped.</p>
<p><strong>Consolidation / stud premium.</strong> Sides are compared on
<code>effective = (Σ value<sup>k</sup>)<sup>1/k</sup></code> with k = <span id="m-k">1.25</span>, not on a plain sum.
Two 5,000 players add up to <span id="m-ex">—</span> effective, not 10,000, so the side getting
the single best player needs to add less. One asset is worth exactly its value.</p>
<p><strong>Draft picks.</strong> A pick is worth the player it turns into. For each rookie pick
number we average (1) the current model score of the player this league actually took there in
its own rookie drafts — <span id="m-samples">—</span> — and (2) the k-th best model score in the last two
NBA rookie classes (<span id="m-class">—</span>). That curve is smoothed, forced to only go down by pick,
and turned into value with the same formula as players. A team's own pick uses its projected slot
(worst projected team picks first: starter value blended with record and points for this season;
roster value alone for later years), averaged over a spread of nearby slots that widens each year
out, then discounted ×<span id="m-disc">0.85</span> per year after the next draft. Because later
drafts are less certain, a contender's 2029 1st can be worth more than its 2027 1st (which is
almost surely late), and a rebuilder's later 1sts are worth less than its next one. Traded picks come from
Sleeper's <code>traded_picks</code> endpoint.</p>
<p><strong>Verdict.</strong> Fair ≤ 5% gap, slightly uneven ≤ 12%, uneven ≤ 25%, lopsided beyond.
The “to even it” list is the single asset from the short side's roster that closes the gap best.</p>
</div>

<details style="margin-top:10px"><summary><strong>All player values</strong></summary>
<div class="controls" style="margin-top:10px"><input id="qall" type="search" placeholder="Search players…"></div>
<div class="tc-scroll" id="allp"></div></details>

</div>
""" + _TRADE_JS
    return _page(
        "Dynasty Basketball Model — Trade Calculator",
        _site_header("trade", latest_ts, league_format),
        body,
    )


def write_trade_page(output_dir: str = "dynasty_site", latest_ts=None,
                     league_format: str = "points_dhk") -> str:
    out = Path(output_dir) / "trade.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(_build_trade_page(latest_ts, league_format), encoding="utf-8")
    return str(out)


def generate_site(
    output_dir: str = "dynasty_site",
    league_format: str = "points_dhk",
    limit: int = 300,
) -> str:
    """Generate the multi-page site. Returns the absolute path to index.html."""
    out_root = Path(output_dir).resolve()
    out_root.mkdir(parents=True, exist_ok=True)
    (out_root / "assets").mkdir(exist_ok=True)
    (out_root / "players").mkdir(exist_ok=True)
    (out_root / "leagues").mkdir(exist_ok=True)

    (out_root / "assets" / "style.css").write_text(_shared_css(), encoding="utf-8")

    with get_session() as session:
        latest_ts, rows = _latest_composite(session, league_format, limit)
        sources = _all_sources(session)

        if not rows:
            (out_root / "index.html").write_text(_page(
                "Dynasty Basketball Model — No Data",
                _site_header("index", None, league_format),
                """<div class="container narrow">
<div class="callout"><strong>No rankings have been generated yet.</strong>
Run the launcher again — make sure the sync step completes successfully.</div>
</div>""",
            ), encoding="utf-8")
            return str(out_root / "index.html")

        (out_root / "index.html").write_text(
            _build_index(rows, sources, latest_ts, league_format), encoding="utf-8"
        )
        (out_root / "rankings.html").write_text(
            _build_rankings(rows, latest_ts, league_format), encoding="utf-8"
        )
        (out_root / "sources.html").write_text(
            _build_sources_page(sources, latest_ts, league_format), encoding="utf-8"
        )
        write_betting_page(str(out_root))

        # Unbounded model_scores.json keyed by sleeper_id (for live league.html).
        all_rows_for_json = session.execute(
            select(CompositeScore, Player)
            .join(Player, CompositeScore.player_id == Player.id)
            .where(CompositeScore.league_format == league_format)
            .where(CompositeScore.generated_at == latest_ts)
            .order_by(CompositeScore.overall_rank)
        ).all()
        scores_lookup: dict[str, dict] = {}
        for cs, p in all_rows_for_json:
            if not p.sleeper_id:
                continue
            scores_lookup[str(p.sleeper_id)] = {
                "name": p.full_name,
                "position": p.position,
                "team": p.nba_team,
                "score": round(cs.score, 2),
                "rank": cs.overall_rank,
                "tier": cs.tier,
                "position_rank": cs.position_rank,
            }
        (out_root / "assets" / "model_scores.json").write_text(
            json.dumps(scores_lookup, separators=(",", ":")), encoding="utf-8"
        )
        (out_root / "league.html").write_text(
            _build_league_page(latest_ts, league_format), encoding="utf-8"
        )
        # Trade calculator: page shell + model-only trade_data.json. The
        # headless refresh overwrites the JSON with the Sleeper-league
        # version (rosters, traded picks, suggestions) after pre-fetch.
        write_trade_page(str(out_root), latest_ts, league_format)
        try:
            from .trade import write_trade_data
            write_trade_data(str(out_root), league_format=league_format, fetch=False)
        except Exception as e:  # noqa: BLE001
            print(f"  WARN: trade data (model-only) failed: {e}")

        career_arc_sidecar = _load_career_arc_sidecar()
        for cs, p in rows:
            slug = _slugify(p.full_name, p.id)
            (out_root / "players" / f"{slug}.html").write_text(
                _build_player_page(
                    cs, p, sources, latest_ts, league_format,
                    career_arc_sidecar=career_arc_sidecar,
                ),
                encoding="utf-8",
            )

    return str(out_root / "index.html")
