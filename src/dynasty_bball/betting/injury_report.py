"""Official NBA injury report (the league PDF teams must file before games).

URL pattern (posted several times a day, Eastern time):
    https://ak-static.cms.nba.com/referee/injury/Injury-Report_YYYY-MM-DD_HH_MMAM.pdf

We walk back from "now" in 15-minute steps to the most recent report that
exists, download it and parse it with pdfplumber using the column positions
of the header row (GameDate, GameTime, Matchup, Team, PlayerName,
CurrentStatus, Reason). Team/matchup cells are only printed on the first
row of each block, so they are carried forward.
"""
from __future__ import annotations

import io
import logging
import re
from datetime import datetime, timedelta
from typing import Optional
from zoneinfo import ZoneInfo

import httpx

log = logging.getLogger(__name__)

BASE = "https://ak-static.cms.nba.com/referee/injury/Injury-Report_{d}_{t}.pdf"
ET = ZoneInfo("America/New_York")
STATUSES = {"Out", "Questionable", "Doubtful", "Probable", "Available"}
HEADERS = ["GameDate", "GameTime", "Matchup", "Team", "PlayerName", "CurrentStatus", "Reason"]

# Team display names as they appear in the PDF (spaces stripped) -> abbr.
TEAM_ABBR = {
    "AtlantaHawks": "ATL", "BostonCeltics": "BOS", "BrooklynNets": "BKN",
    "CharlotteHornets": "CHA", "ChicagoBulls": "CHI", "ClevelandCavaliers": "CLE",
    "DallasMavericks": "DAL", "DenverNuggets": "DEN", "DetroitPistons": "DET",
    "GoldenStateWarriors": "GSW", "HoustonRockets": "HOU", "IndianaPacers": "IND",
    "LAClippers": "LAC", "LosAngelesClippers": "LAC", "LosAngelesLakers": "LAL",
    "MemphisGrizzlies": "MEM", "MiamiHeat": "MIA", "MilwaukeeBucks": "MIL",
    "MinnesotaTimberwolves": "MIN", "NewOrleansPelicans": "NOP", "NewYorkKnicks": "NYK",
    "OklahomaCityThunder": "OKC", "OrlandoMagic": "ORL", "Philadelphia76ers": "PHI",
    "PhoenixSuns": "PHX", "PortlandTrailBlazers": "POR", "SacramentoKings": "SAC",
    "SanAntonioSpurs": "SAS", "TorontoRaptors": "TOR", "UtahJazz": "UTA",
    "WashingtonWizards": "WAS",
}


def report_url(ts: datetime) -> str:
    return BASE.format(d=ts.strftime("%Y-%m-%d"), t=ts.strftime("%I_%M%p"))


def find_latest(now: Optional[datetime] = None, client: Optional[httpx.Client] = None,
                max_steps: int = 96) -> Optional[tuple[str, datetime]]:
    """Return (url, report_time_ET) of the newest report, or None."""
    c = client or httpx.Client(timeout=20, follow_redirects=True)
    now = (now or datetime.now(ET)).astimezone(ET)
    t = now.replace(minute=(now.minute // 15) * 15, second=0, microsecond=0)
    for _ in range(max_steps):
        url = report_url(t)
        try:
            r = c.head(url)
            if r.status_code == 200:
                return url, t
        except httpx.HTTPError as e:
            log.debug("injury report HEAD failed %s: %s", url, e)
        t -= timedelta(minutes=15)
    return None


def _col_edges(words) -> Optional[list[float]]:
    hdr = {w["text"]: w["x0"] for w in words if w["text"] in HEADERS}
    if not all(h in hdr for h in HEADERS):
        return None
    xs = [hdr[h] for h in HEADERS]
    # boundary between column i and i+1 = just left of column i+1's header
    return [x - 3 for x in xs[1:]]


def _col(x: float, edges: list[float]) -> int:
    for i, e in enumerate(edges):
        if x < e:
            return i
    return len(edges)


def parse_pdf(data: bytes) -> dict:
    """Parse the PDF bytes. Returns {"rows": [...], "not_submitted": [abbr,...]}."""
    import pdfplumber

    rows: list[dict] = []
    not_submitted: list[str] = []
    team = matchup = None
    edges = None
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for page in pdf.pages:
            words = page.extract_words(keep_blank_chars=False, use_text_flow=False)
            edges = _col_edges(words) or edges
            if not edges:
                continue
            # group words into visual lines by their top coordinate
            lines: dict[int, list] = {}
            for w in words:
                if w["text"] in HEADERS or w["top"] < 100:
                    continue
                key = round(w["top"])
                k = next((k for k in lines if abs(k - key) <= 2), key)
                lines.setdefault(k, []).append(w)
            page_rows: list[dict] = []
            frags: list[tuple[float, str]] = []
            for top in sorted(lines):
                cells: dict[int, str] = {}
                for w in sorted(lines[top], key=lambda w: w["x0"]):
                    ci = _col(w["x0"], edges)
                    cells[ci] = (cells.get(ci, "") + " " + w["text"]).strip()
                if cells.get(2) and "@" in cells[2]:
                    matchup = cells[2]
                if cells.get(3):
                    t = TEAM_ABBR.get(cells[3].replace(" ", ""))
                    if t:
                        team = t
                status = cells.get(5, "")
                reason = cells.get(6, "")
                if "NOTYETSUBMITTED" in (reason + status).replace(" ", "").upper():
                    if team and team not in not_submitted:
                        not_submitted.append(team)
                    continue
                if status in STATUSES and cells.get(4) and team:
                    page_rows.append({
                        "team": team, "matchup": matchup, "player": cells[4],
                        "status": status, "_frags": [(top, reason)] if reason else [], "_top": top,
                    })
                elif reason and not cells.get(4) and not status:
                    frags.append((top, reason))
            # Long reasons wrap onto lines above AND below their row; attach
            # each fragment to the nearest row on the page.
            for top, text in frags:
                if page_rows:
                    min(page_rows, key=lambda r: abs(r["_top"] - top))["_frags"].append((top, text))
            for r in page_rows:
                r["reason"] = " ".join(t for _, t in sorted(r.pop("_frags"))).strip()
                r.pop("_top")
                rows.append(r)
    return {"rows": rows, "not_submitted": not_submitted}


_SUFFIX = re.compile(r"(jr|sr|ii|iii|iv|v)$")


def name_key(first: str, last: str) -> str:
    f = re.sub(r"[^a-z]", "", (first or "").lower())
    l = re.sub(r"[^a-z]", "", (last or "").lower())
    l = _SUFFIX.sub("", l) or l
    return f + l


def report_name_key(player: str) -> str:
    """'Gilgeous-Alexander,Shai' / 'JacksonJr.,Jaren' -> key."""
    if "," in player:
        last, first = player.split(",", 1)
    else:
        first, _, last = player.partition(" ")
    return name_key(first, last)


def fetch(now: Optional[datetime] = None, client: Optional[httpx.Client] = None) -> dict:
    c = client or httpx.Client(timeout=30, follow_redirects=True)
    found = find_latest(now, c)
    if not found:
        return {"url": None, "as_of": None, "rows": [], "not_submitted": []}
    url, ts = found
    r = c.get(url)
    r.raise_for_status()
    parsed = parse_pdf(r.content)
    parsed.update({"url": url, "as_of": ts.isoformat()})
    return parsed
