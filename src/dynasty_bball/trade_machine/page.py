"""trade_machine.html — ranked likely trades + a vanilla-JS trade builder."""
from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path

from . import cba, engine
from .sources import SOURCES

PAGE_CSS = """
.tm-kpis { display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:10px; margin:0 0 18px; }
.tm-kpis .kpi { padding:10px 14px; }
.tm-kpis .kpi .num { font-size:19px; }
.tm-card { border:1px solid var(--border); border-radius:10px; padding:14px 16px; margin-bottom:14px; background:var(--card); }
.tm-top { display:flex; align-items:center; gap:12px; }
.tm-rank { font-weight:800; color:var(--muted); font-size:13px; min-width:26px; }
.tm-teams { font-weight:700; font-size:15px; flex:1; }
.tm-teams .rec { color:var(--muted); font-weight:500; font-size:12px; }
.tm-score { background:var(--accent); color:#fff; font-weight:800; border-radius:8px; padding:4px 9px; font-size:18px; font-variant-numeric:tabular-nums; }
.tm-score small { font-size:10px; font-weight:600; opacity:.85; display:block; text-align:center; margin-top:-2px; }
.tm-sides { display:grid; grid-template-columns:1fr 1fr; gap:10px; margin:10px 0 6px; }
.tm-side { background:#f8fafc; border-radius:8px; padding:8px 10px; font-size:13px; }
.tm-side h4 { margin:0 0 4px; font-size:11px; text-transform:uppercase; letter-spacing:.05em; color:var(--muted); }
.tm-side .pl { display:flex; justify-content:space-between; gap:6px; }
.tm-side .pl b { font-weight:600; }
.tm-side .sal { font-variant-numeric:tabular-nums; color:var(--muted); white-space:nowrap; }
.tm-side .pk { color:var(--accent-dark); font-weight:600; margin-top:3px; }
.tm-bars { display:grid; grid-template-columns:auto 1fr auto; gap:3px 8px; font-size:11px; align-items:center; margin:8px 0; }
.tm-bars .lbl { color:var(--muted); white-space:nowrap; }
.tm-bars .bar { background:#f1f5f9; border-radius:4px; height:8px; overflow:hidden; }
.tm-bars .bar i { display:block; height:100%; background:var(--accent); border-radius:4px; }
.tm-bars .v { font-variant-numeric:tabular-nums; color:var(--muted); min-width:22px; text-align:right; }
.tm-why { font-size:13px; color:#334155; margin:4px 0 0; }
.tm-chip { display:inline-block; font-size:10px; font-weight:700; padding:1px 6px; border-radius:8px; margin-left:4px; vertical-align:middle; }
.tm-exp { background:#ecfdf5; color:#047857; }
.tm-buzz { background:#fef3c7; color:#92400e; }
.tm-inj { background:#fef2f2; color:#b91c1c; }
.tm-builder .cols { display:grid; grid-template-columns:1fr 1fr; gap:12px; }
.tm-builder select { width:100%; font:inherit; padding:7px 9px; border:1px solid var(--border); border-radius:6px; background:#fff; }
.tm-builder .plist { max-height:340px; overflow:auto; border:1px solid var(--border); border-radius:6px; margin-top:6px; }
.tm-builder label.pr { display:flex; gap:6px; align-items:center; padding:5px 8px; border-bottom:1px solid #f1f5f9; font-size:13px; cursor:pointer; }
.tm-builder label.pr span.s { margin-left:auto; color:var(--muted); font-variant-numeric:tabular-nums; white-space:nowrap; }
.tm-builder .tinfo { font-size:12px; color:var(--muted); margin-top:4px; }
.tm-verdict { margin-top:12px; padding:10px 12px; border-radius:8px; font-size:14px; }
.tm-verdict.ok { background:#ecfdf5; color:#065f46; border:1px solid #a7f3d0; }
.tm-verdict.bad { background:#fef2f2; color:#991b1b; border:1px solid #fecaca; }
.tm-verdict.idle { background:#f8fafc; color:var(--muted); border:1px solid var(--border); }
.tm-src td { font-size:13px; vertical-align:top; }
@media (max-width: 640px) {
  header.site { padding:14px 16px; }
  header.site nav a { margin-left:0; margin-right:14px; display:inline-block; }
  .container { padding:18px 14px; }
  .tm-sides, .tm-builder .cols { grid-template-columns:1fr; }
  .tm-src thead { display:none; }
  .tm-src, .tm-src tbody, .tm-src tr, .tm-src td { display:block; width:100%; }
  .tm-src tr { border-bottom:1px solid var(--border); padding:8px 4px; }
  .tm-src td { border:none; padding:2px 8px; }
  .tm-src td[data-l]::before { content:attr(data-l) ": "; font-weight:600; color:var(--muted); font-size:11px; text-transform:uppercase; letter-spacing:.04em; }
}
"""

BUILDER_JS = r"""
const TM = JSON.parse(document.getElementById('tm-data').textContent);
const C = TM.cba;
const fmt = v => '$' + (v / 1e6).toFixed(1) + 'M';
function maxIncoming(out, payroll) {
  if (payroll >= C.first_apron) return out;
  let std = out * C.pct + C.cushion;
  if (payroll - out + std >= C.first_apron) std = Math.max(out, C.first_apron - payroll + out - 1);
  return Math.max(std, C.cap - payroll + out);
}
function sideOk(out, inc, payroll, n) {
  if (payroll >= C.second_apron && n > 1) return [false, 'over the 2nd apron, so it cannot aggregate salaries'];
  const lim = maxIncoming(out, payroll);
  return inc <= lim + 0.5 ? [true, 'takes back ' + fmt(inc) + ' (max ' + fmt(lim) + ')']
                          : [false, 'takes back ' + fmt(inc) + ', over the ' + fmt(lim) + ' allowed'];
}
const tierLabel = {cap_room:'under cap', over_cap:'over cap', tax:'taxpayer', apron1:'1st apron', apron2:'2nd apron'};
function fill(sel, other) {
  TM.teams.forEach(t => { const o = document.createElement('option'); o.value = t.abbr; o.textContent = t.name; sel.appendChild(o); });
}
const selA = document.getElementById('tm-a'), selB = document.getElementById('tm-b');
fill(selA); fill(selB);
selA.value = TM.default_a; selB.value = TM.default_b;
function team(abbr) { return TM.teams.find(t => t.abbr === abbr); }
function renderList(which) {
  const t = team(which === 'a' ? selA.value : selB.value);
  document.getElementById('tm-' + which + '-info').textContent =
    t.record + ' · payroll ' + fmt(t.payroll) + ' (' + tierLabel[t.tier] + ') · picks: ' + t.picks;
  document.getElementById('tm-' + which + '-list').innerHTML = t.players.map(p =>
    `<label class="pr"><input type="checkbox" data-s="${p.s}" data-side="${which}">` +
    `${p.n} <span style="color:var(--muted);font-size:11px">${p.p}${p.y === 1 ? ' · exp' : p.y ? ' · ' + p.y + 'y' : ''}${p.r ? ' · restricted' : ''}</span>` +
    `<span class="s">${fmt(p.s)}</span></label>`).join('');
  check();
}
function check() {
  const sum = w => [...document.querySelectorAll('input[data-side="' + w + '"]:checked')].reduce((a, i) => a + +i.dataset.s, 0);
  const cnt = w => document.querySelectorAll('input[data-side="' + w + '"]:checked').length;
  const a = team(selA.value), b = team(selB.value), out = document.getElementById('tm-verdict');
  const aOut = sum('a'), bOut = sum('b');
  if (!cnt('a') && !cnt('b')) { out.className = 'tm-verdict idle'; out.textContent = 'Select players on both sides to check salary matching.'; return; }
  if (a.abbr === b.abbr) { out.className = 'tm-verdict bad'; out.textContent = 'Pick two different teams.'; return; }
  const [okA, wA] = sideOk(aOut, bOut, a.payroll, cnt('a'));
  const [okB, wB] = sideOk(bOut, aOut, b.payroll, cnt('b'));
  out.className = 'tm-verdict ' + (okA && okB ? 'ok' : 'bad');
  out.innerHTML = `<strong>${okA && okB ? '✓ Salaries work' : '✗ Salaries don\'t match'}</strong> (simplified 2026-27 rules)<br>` +
    `${a.name} sends ${fmt(aOut)}, ${wA}.<br>${b.name} sends ${fmt(bOut)}, ${wB}.`;
}
selA.addEventListener('change', () => renderList('a'));
selB.addEventListener('change', () => renderList('b'));
document.addEventListener('change', e => { if (e.target.dataset && e.target.dataset.side) check(); });
renderList('a'); renderList('b');
"""


def _esc(s) -> str:
    from ..report import _esc as e
    return e(s)


def _m(x) -> str:
    return f"${(x or 0) / 1e6:.1f}M"


def _date(iso: str | None) -> str:
    if not iso:
        return "—"
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).strftime("%b %d, %Y")
    except Exception:
        return str(iso)[:10]


def _player_line(p: dict) -> str:
    chips = ""
    if (p.get("years") or 9) <= 1:
        chips += '<span class="tm-chip tm-exp">EXPIRING</span>'
    if p.get("injury"):
        chips += f'<span class="tm-chip tm-inj">{_esc(p["injury"])}</span>'
    stat = ""
    if p.get("pts") is not None:
        stat = (f'<div style="font-size:11px;color:var(--muted)">{_esc(p.get("pos"))} · '
                f'{p["pts"]:.1f} pts / {p.get("reb") or 0:.1f} reb / {p.get("ast") or 0:.1f} ast · '
                f'value {p.get("value", 0):.0f}</div>')
    return (f'<div class="pl"><b>{_esc(p["name"])}{chips}</b>'
            f'<span class="sal">{_m(p.get("salary"))}</span></div>{stat}')


def _card(t: dict) -> str:
    bars = "".join(
        f'<span class="lbl">{engine.COMPONENT_LABELS[k]} '
        f'<span style="opacity:.6">×{engine.WEIGHTS[k]:.2f}</span></span>'
        f'<span class="bar"><i style="width:{100 * t["components"][k]:.0f}%"></i></span>'
        f'<span class="v">{100 * t["components"][k]:.0f}</span>'
        for k in engine.WEIGHTS)
    buzz = ""
    if t.get("mentions"):
        buzz += f'<span class="tm-chip tm-buzz">{t["mentions"]} rumor mention{"s" if t["mentions"] != 1 else ""}</span>'
    if t.get("on_board"):
        buzz += '<span class="tm-chip tm-buzz">on SB Nation board</span>'
    return f"""<div class="tm-card" id="trade-{t['rank']}">
  <div class="tm-top">
    <span class="tm-rank">#{t['rank']}</span>
    <span class="tm-teams">{_esc(t['buyer'])} <span class="rec">{_esc(t['buyer_record'])}</span>
      ⇄ {_esc(t['seller'])} <span class="rec">{_esc(t['seller_record'])}</span>{buzz}</span>
    <span class="tm-score">{t['score']}<small>/100</small></span>
  </div>
  <div class="tm-sides">
    <div class="tm-side"><h4>{_esc(t['buyer_name'])} get</h4>{_player_line(t['target'])}</div>
    <div class="tm-side"><h4>{_esc(t['seller_name'])} get</h4>
      {''.join(_player_line(p) for p in t['package'])}
      <div class="pk">+ {_esc(t['picks'])}</div></div>
  </div>
  <div class="tm-bars">{bars}</div>
  <p class="tm-why">{_esc(t['rationale'])}</p>
</div>"""


def _builder_data(league: dict, trades: list[dict], inputs: dict) -> dict:
    picks = (inputs.get("picks") or {}).get("teams") or {}
    teams = []
    for a in sorted(league):
        t = league[a]
        st = t["standing"]
        pk = picks.get(a) or {}
        cap = pk.get("pick_capital")
        teams.append({
            "abbr": a, "name": t["name"],
            "record": f"{st.get('w', '?')}-{st.get('l', '?')}" + (f", {st.get('seed')} {st.get('conf')}" if st else ""),
            "payroll": t["payroll"], "tier": t["tier"],
            "picks": ({0: "no tradeable 1st", 1: "limited 1sts", 2: "own 1st", 3: "extra 1sts"}.get(cap, "?")),
            "players": [{"n": p["name"], "p": p["pos"], "s": p["salary"], "y": p["years"],
                         "r": p["restricted"]}
                        for p in sorted(t["players"], key=lambda p: -p["salary"]) if p["salary"] > 0],
        })
    top = trades[0] if trades else {"buyer": teams[0]["abbr"], "seller": teams[1]["abbr"]}
    return {
        "cba": {"cap": cba.SALARY_CAP, "tax": cba.TAX_LINE, "first_apron": cba.FIRST_APRON,
                "second_apron": cba.SECOND_APRON, "pct": cba.MATCH_PCT, "cushion": cba.MATCH_CUSHION},
        "teams": teams, "default_a": top["buyer"], "default_b": top["seller"],
    }


def build_page(inputs: dict, league: dict, trades: list[dict], today: date | None = None,
               status: dict | None = None) -> str:
    from ..report import _page, _site_header

    days = cba.days_to_deadline(today)
    as_of = {
        "rosters": ((inputs.get("teams") or {}).get("as_of")),
        "contracts": ((inputs.get("contracts_github") or {}).get("as_of")),
        "standings": ((inputs.get("standings") or {}).get("as_of")),
        "stats": ((inputs.get("player_stats") or {}).get("as_of")),
        "rumors": ((inputs.get("rumors") or {}).get("as_of")),
        "boards": ((inputs.get("rumor_boards") or {}).get("as_of")),
        "picks": ((inputs.get("picks") or {}).get("as_of")),
    }
    src_asof = {
        "espn_rosters": as_of["rosters"], "espn_standings": as_of["standings"],
        "espn_stats": as_of["stats"], "hoopsrumors_feed": as_of["rumors"],
        "realgm_wiretap": as_of["rumors"], "espn_news": as_of["rumors"], "yahoo_rss": as_of["rumors"],
        "sbnation_board": as_of["boards"], "hoopsrumors_picks": as_of["picks"],
        "nba_cap": "2026-06-30", "nba_tracker": "2026-12-17",
        "gh_salaries": as_of["contracts"], "gh_bref": as_of["contracts"],
    }
    ts = None
    try:
        ts = datetime.fromisoformat((as_of["rosters"] or "").replace("Z", "+00:00"))
    except Exception:
        ts = None

    cards = "".join(_card(t) for t in trades) or (
        '<div class="callout">No trades passed the filters with the current data snapshot.</div>')

    src_rows = "".join(
        f'<tr><td><a href="{_esc(s["url"])}" target="_blank" rel="noopener">{_esc(s["name"])}</a>'
        f'<div style="color:var(--muted);font-size:12px">{_esc(s["offers"])}</div></td>'
        f'<td data-l="Used for">{_esc(s["used_for"])}</td>'
        f'<td data-l="From Actions">{_esc(s["fetch_actions"])}</td>'
        f'<td data-l="As of" style="white-space:nowrap">{_esc(_date(src_asof.get(s["key"])) if src_asof.get(s["key"]) else s["refresh"])}</td></tr>'
        for s in SOURCES)

    gh = (inputs.get("contracts_github") or {}).get("sources") or {}
    contract_note = ""
    if gh:
        contract_note = (
            f' ESPN has no contract row for players who signed this past summer, so salaries are '
            f'backfilled from <a href="https://github.com/ruhickson/nba-sponsorships">ruhickson/nba-sponsorships</a> '
            f'(MIT, keyed by ESPN id) and years remaining come from a public mirror of Basketball-Reference\'s '
            f'contracts table (<a href="https://github.com/willhatz/willhatzinfovizfinal">willhatz/willhatzinfovizfinal</a>), '
            f'so signed extensions don\'t look like expiring deals. Contracts as of {_esc(_date(as_of["contracts"]))}.')

    status_html = ""
    if status:
        status_html = ('<p style="font-size:12px;color:var(--muted)">Last refresh: ' +
                       " · ".join(f"{_esc(k)}: {_esc(v.split(' (')[0])}" for k, v in status.items()) + "</p>")

    weights = " · ".join(f"{engine.COMPONENT_LABELS[k]} {int(v * 100)}%" for k, v in engine.WEIGHTS.items())
    data = _builder_data(league, trades, inputs)
    data_json = json.dumps(data, separators=(",", ":")).replace("</", "<\\/")

    body = f"""<style>{PAGE_CSS}</style>
<div class="container narrow">
<h2>NBA <span class="accent">Trade Machine</span></h2>
<p class="lede">Hypothetical deadline trades, ranked by how likely they are to happen: a struggling
team with a good player near the end of his contract, a contender missing production at his position,
and salaries plus picks that make it legal. Built from public sources (listed at the bottom) and refreshed
with every site build.</p>

<div class="tm-kpis">
  <div class="kpi"><div class="num">{days}</div><div class="label">days to deadline (Feb 11)</div></div>
  <div class="kpi"><div class="num">{_m(cba.SALARY_CAP)}</div><div class="label">2026-27 cap</div></div>
  <div class="kpi"><div class="num">{_m(cba.FIRST_APRON)}</div><div class="label">1st apron</div></div>
  <div class="kpi"><div class="num">{_m(cba.SECOND_APRON)}</div><div class="label">2nd apron</div></div>
</div>

<h3>Most likely trades</h3>
<p style="font-size:13px;color:var(--muted);margin-top:-6px">Score 0-100 = weighted sum of: {weights}.
Bars show each component (0-100). Data as of {_esc(_date(as_of['rosters']))} (rosters/contracts),
{_esc(_date(as_of['standings']))} (standings), {_esc(_date(as_of['rumors']))} (rumor feeds).</p>
{cards}

<h3 id="builder">Build your own trade</h3>
<div class="card tm-builder">
  <div class="cols">
    <div><select id="tm-a" aria-label="Team A"></select><div class="tinfo" id="tm-a-info"></div><div class="plist" id="tm-a-list"></div></div>
    <div><select id="tm-b" aria-label="Team B"></select><div class="tinfo" id="tm-b-info"></div><div class="plist" id="tm-b-list"></div></div>
  </div>
  <div id="tm-verdict" class="tm-verdict idle">Select players on both sides to check salary matching.</div>
</div>

<h3 id="method">How it works</h3>
<div class="card" style="font-size:14px">
<p><strong>Sellers</strong>: seller motivation = 35% win% below .600, 30% seed (11th+ = full, 9th-10th = partial),
15% losses in the last 10, 20% negative point differential. Only teams scoring 0.40+ sell.
<strong>Buyers</strong>: teams seeded 1st-10th in their conference, weighted toward top-6 seeds.</p>
<p><strong>Player value</strong>: Hollinger Game Score per game from ESPN box stats, as a percentile of
rotation players (10+ min, 5+ games), blended 75/25 with this site's dynasty-model score when the model
covers the player. Headliners must be 55th percentile or better, earn $2.5M+, and have at most two seasons
left (expiring deals score highest).</p>
<p><strong>Positional need</strong>: average Game Score of each team's top two healthy guards, top two
forwards and top center; need is how far below the league average that is (z-score). Fit = 60% need + 40%
how much the player out-produces the buyer's weakest starter at that spot.</p>
<p><strong>Salary matching</strong> (simplified 2026-27 rules): a team takes back at most 125% of
outgoing salary + $250K; a team at or over the first apron ({_m(cba.FIRST_APRON)}) takes back at most 100%;
a team over the second apron ({_m(cba.SECOND_APRON)}) can't combine salaries; a team that would stay under the
{_m(cba.SALARY_CAP)} cap can absorb salary into its room. The buyer sends the fewest, least valuable players
(never its top four by value or top three salaries) that make both sides legal.</p>
<p><strong>Rumor buzz</strong>: full-name mentions in the rumor feeds (rolling window, last 400 items),
+3 for being on the SB Nation trade-candidate board, +2 for each item naming both the player and the buyer.
<strong>Deadline proximity</strong>: rises linearly over the 90 days before the deadline; expiring deals get the full weight.
<strong>Pick assets</strong>: whether the buyer has the first-round capital the deal calls for
(Hoops Rumors 2027 pick ownership + SB Nation/ESPN notes).</p>
<p style="font-size:13px;color:var(--muted)"><strong>Simplifications.</strong> The real CBA matching brackets
are more generous for small salaries (200% + $250K below about $7.5M, outgoing + about $7.5M up to about $29M), so this
page can reject a few trades that are actually legal. It never accepts one that isn't, except for these gaps:
payroll is the sum of current roster salaries (no dead money, cap holds or incentives); trade kickers,
base-year compensation, the hard cap at the apron, the two-month aggregation wait for newly acquired players,
the Stepien rule and pick protections are not modeled; only 2-team, 1-headliner trades are generated; positions
use ESPN's G/F/C. Cap figures: <a href="{cba.CITATIONS['cap']['url']}">NBA.com</a>. Deadline: Thursday
Feb. 11, 2027, 3 p.m. ET (<a href="{cba.CITATIONS['deadline']['url']}">NBA.com</a>,
<a href="{cba.CITATIONS['deadline_alt']['url']}">Hoops Rumors</a>).{contract_note}</p>
{status_html}
</div>

<h3 id="sources">Sources</h3>
<p style="font-size:13px;color:var(--muted);margin-top:-6px">Every trade machine and data source we looked at.
Sites that block cloud servers or sit behind a paywall are cited as references only; we don't work around those blocks.</p>
<table class="tm-src">
<thead><tr><th>Source</th><th>What we use</th><th>Fetchable from GitHub Actions</th><th>As of</th></tr></thead>
<tbody>{src_rows}</tbody>
</table>
</div>
<script type="application/json" id="tm-data">{data_json}</script>
<script>{BUILDER_JS}</script>"""

    return _page("Dynasty Basketball Model — NBA Trade Machine",
                 _site_header("trade_machine", ts, "points_dhk"), body)


def write_trade_machine_page(output_dir: str = "dynasty_site", refresh: bool = False,
                             data_dir: Path = engine.DATA_DIR, today: date | None = None,
                             model_values: dict | None = None) -> dict:
    """Refresh inputs (optional, best-effort), rank trades, write the page.

    Returns a small summary dict. Raises only if the snapshot itself is
    unusable (callers wrap this in try/except).
    """
    status = None
    if refresh:
        from .fetch import refresh_all
        status = refresh_all(data_dir)
    inputs = engine.load_inputs(data_dir)
    league = engine.build_league(inputs, model_values=model_values)
    trades = engine.generate_trades(league, inputs, today=today)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "trade_machine.html").write_text(build_page(inputs, league, trades, today, status),
                                           encoding="utf-8")
    (out / "assets").mkdir(exist_ok=True)
    (out / "assets" / "trade_machine.json").write_text(json.dumps({
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "trades": trades,
    }, separators=(",", ":")), encoding="utf-8")
    return {"path": str(out / "trade_machine.html"), "trades": len(trades), "status": status,
            "top": [(t["score"], t["buyer"], t["seller"], t["target"]["name"]) for t in trades[:5]]}
