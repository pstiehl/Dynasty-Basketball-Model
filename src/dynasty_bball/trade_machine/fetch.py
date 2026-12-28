"""Refresh trade-machine inputs from public, cloud-reachable sources.

Each ``refresh_*`` writes one snapshot under ``data/trade_machine/`` only
when the fetch succeeds, so a failed call leaves the committed snapshot
in place. ``refresh_all`` never raises.

    PYTHONPATH=src python -m dynasty_bball.trade_machine.fetch
"""
from __future__ import annotations

import json
import re
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from html import unescape
from pathlib import Path

import httpx

DATA_DIR = Path("data/trade_machine")
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124 Safari/537.36 (Dynasty-Basketball-Model trade machine; "
      "+https://github.com/pstiehl/Dynasty-Basketball-Model)")
TIMEOUT = 20.0

ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
STANDINGS = "https://site.api.espn.com/apis/v2/sports/basketball/nba/standings"
STATS = ("https://site.web.api.espn.com/apis/common/v3/sports/basketball/nba/statistics/"
         "byathlete?region=us&lang=en&contentorigin=espn&isqualified=false&page=1"
         "&limit=700&season={season}&seasontype=2")
SEASON_ESPN = 2027          # ESPN labels 2026-27 as season 2027

RUMOR_FEEDS = {
    "hoopsrumors_feed": "https://www.hoopsrumors.com/feed",
    "realgm_wiretap": "https://basketball.realgm.com/rss/wiretap/0/0.xml",
    "yahoo_rss": "https://sports.yahoo.com/nba/rss/",
    "espn_news": f"{ESPN}/news?limit=50",
}

# ESPN abbreviation -> abbreviations used elsewhere in the repo.
ABBR = {"WSH": "WAS", "NO": "NOP", "NY": "NYK", "GS": "GSW", "SA": "SAS", "UTAH": "UTA"}


def norm(abbr: str) -> str:
    return ABBR.get(abbr, abbr)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _client() -> httpx.Client:
    return httpx.Client(headers={"User-Agent": UA}, timeout=TIMEOUT, follow_redirects=True)


def _write(name: str, payload: dict, data_dir: Path) -> Path:
    data_dir.mkdir(parents=True, exist_ok=True)
    p = data_dir / name
    p.write_text(json.dumps(payload, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return p


# --------------------------------------------------------------------------- rosters
def _parse_player(a: dict) -> dict:
    c = a.get("contract") or {}
    salary = c.get("salary")
    if salary is None:
        # fall back to this season's line in the contract history
        for row in a.get("contracts") or []:
            if (row.get("season") or {}).get("year") == SEASON_ESPN:
                salary = row.get("salary")
    inj = (a.get("injuries") or [{}])[0] if a.get("injuries") else {}
    return {
        "id": str(a.get("id")),
        "name": a.get("fullName") or a.get("displayName"),
        "pos": ((a.get("position") or {}).get("abbreviation") or "").upper(),
        "age": a.get("age"),
        "salary": int(salary) if salary else None,
        "years": c.get("yearsRemaining"),
        "option": c.get("optionType"),
        "restricted": bool(c.get("tradeRestriction")),
        "kicker": bool((c.get("tradeKicker") or {}).get("active")),
        "injury": (inj.get("status") or None),
        "injury_detail": ((inj.get("details") or {}).get("type") or inj.get("shortComment") or None),
    }


def parse_roster(payload: dict) -> list[dict]:
    return [_parse_player(a) for a in payload.get("athletes") or []]


def refresh_rosters(data_dir: Path = DATA_DIR) -> int:
    with _client() as cl:
        teams = cl.get(f"{ESPN}/teams").json()
        tl = [t["team"] for t in teams["sports"][0]["leagues"][0]["teams"]]

        def one(t):
            r = cl.get(f"{ESPN}/teams/{t['id']}/roster")
            r.raise_for_status()
            return {
                "abbr": norm(t["abbreviation"]),
                "espn_id": t["id"],
                "name": t.get("displayName"),
                "players": parse_roster(r.json()),
            }

        with ThreadPoolExecutor(max_workers=6) as ex:
            out = list(ex.map(one, tl))
    if len(out) < 30 or sum(len(t["players"]) for t in out) < 300:
        raise RuntimeError(f"roster fetch looks incomplete ({len(out)} teams)")
    out.sort(key=lambda t: t["abbr"])
    _write("teams.json", {"as_of": _now(), "source": "espn_rosters", "teams": out}, data_dir)
    return sum(len(t["players"]) for t in out)


# --------------------------------------------------------------------------- standings
def parse_standings(payload: dict) -> dict:
    out = {}
    for conf in payload.get("children") or []:
        cname = "East" if "East" in conf.get("name", "") else "West"
        for e in (conf.get("standings") or {}).get("entries") or []:
            st = {s.get("name") or s.get("type"): s for s in e.get("stats") or []}

            def num(k, default=0.0):
                v = (st.get(k) or {}).get("value")
                return float(v) if v is not None else default

            def disp(k):
                return (st.get(k) or {}).get("displayValue")

            l10 = disp("Last Ten Games") or (st.get("lasttengames") or {}).get("displayValue") or "0-0"
            for s in e.get("stats") or []:
                if s.get("type") == "lasttengames":
                    l10 = s.get("displayValue") or l10
            try:
                l10w, l10l = (int(x) for x in l10.split("-")[:2])
            except Exception:
                l10w, l10l = 0, 0
            out[norm(e["team"]["abbreviation"])] = {
                "name": e["team"].get("displayName"),
                "conf": cname,
                "w": int(num("wins")), "l": int(num("losses")),
                "pct": num("winPercent"),
                "seed": int(num("playoffSeed", 15)),
                "gb": num("gamesBehind"),
                "diff": num("differential"),
                "streak": disp("streak"),
                "l10w": l10w, "l10l": l10l,
            }
    return out


def refresh_standings(data_dir: Path = DATA_DIR) -> int:
    with _client() as cl:
        r = cl.get(STANDINGS)
        r.raise_for_status()
        teams = parse_standings(r.json())
    if len(teams) < 30:
        raise RuntimeError(f"standings incomplete ({len(teams)})")
    _write("standings.json", {"as_of": _now(), "source": "espn_standings", "teams": teams}, data_dir)
    return len(teams)


# --------------------------------------------------------------------------- stats
_STAT_KEYS = {
    "gamesPlayed": "gp", "avgMinutes": "min", "avgRebounds": "reb", "avgFouls": "pf",
    "avgPoints": "pts", "avgFieldGoalsMade": "fgm", "avgFieldGoalsAttempted": "fga",
    "avgFreeThrowsMade": "ftm", "avgFreeThrowsAttempted": "fta",
    "avgThreePointFieldGoalsMade": "tpm", "avgAssists": "ast", "avgTurnovers": "tov",
    "avgSteals": "stl", "avgBlocks": "blk",
}


def parse_stats(payload: dict) -> dict:
    names = {c["name"]: c.get("names") or [] for c in payload.get("categories") or []}
    out = {}
    for row in payload.get("athletes") or []:
        ath = row.get("athlete") or {}
        rec = {
            "name": ath.get("displayName"),
            "team": norm(ath.get("teamShortName") or ""),
            "pos": ((ath.get("position") or {}).get("abbreviation") or "").upper(),
        }
        for cat in row.get("categories") or []:
            for k, v in zip(names.get(cat.get("name"), []), cat.get("values") or []):
                if k in _STAT_KEYS:
                    rec[_STAT_KEYS[k]] = round(float(v), 2)
        out[str(ath.get("id"))] = rec
    return out


def refresh_stats(data_dir: Path = DATA_DIR) -> int:
    with _client() as cl:
        r = cl.get(STATS.format(season=SEASON_ESPN), timeout=60.0)
        r.raise_for_status()
        players = parse_stats(r.json())
    if len(players) < 300:
        raise RuntimeError(f"stats incomplete ({len(players)})")
    _write("player_stats.json", {"as_of": _now(), "source": "espn_stats",
                                 "season": "2026-27", "players": players}, data_dir)
    return len(players)


# --------------------------------------------------------------------------- rumors
_TAG = re.compile(r"<[^>]+>")


def _clean(s: str | None, n: int = 600) -> str:
    return re.sub(r"\s+", " ", unescape(_TAG.sub(" ", s or ""))).strip()[:n]


def parse_rss(xml_text: str, source: str) -> list[dict]:
    root = ET.fromstring(xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text)
    items = []
    for it in root.iter("item"):
        items.append({
            "source": source,
            "title": _clean(it.findtext("title"), 300),
            "summary": _clean(it.findtext("description"), 600),
            "link": (it.findtext("link") or "").strip(),
            "date": (it.findtext("pubDate") or "").strip(),
        })
    return items


def parse_espn_news(payload: dict) -> list[dict]:
    return [{
        "source": "espn_news",
        "title": _clean(a.get("headline"), 300),
        "summary": _clean(a.get("description"), 600),
        "link": ((a.get("links") or {}).get("web") or {}).get("href", ""),
        "date": a.get("published", ""),
    } for a in payload.get("articles") or []]


def refresh_rumors(data_dir: Path = DATA_DIR) -> int:
    items: list[dict] = []
    ok_sources = []
    with _client() as cl:
        for key, url in RUMOR_FEEDS.items():
            try:
                r = cl.get(url)
                r.raise_for_status()
                got = parse_espn_news(r.json()) if key == "espn_news" else parse_rss(r.text, key)
                items.extend(got)
                ok_sources.append(key)
                time.sleep(1.0)  # Hoops Rumors robots.txt asks for crawl-delay 1
            except Exception as e:  # one feed down is fine
                print(f"    rumor feed {key}: {e}")
    if not items:
        raise RuntimeError("no rumor feeds reachable")
    # merge with the previous snapshot so buzz accumulates over a rolling window
    prev = load_json("rumors.json", data_dir).get("items") or []
    seen, merged = set(), []
    for it in items + prev:
        k = it.get("link") or it.get("title")
        if k in seen:
            continue
        seen.add(k)
        merged.append(it)
    merged = merged[:400]
    _write("rumors.json", {"as_of": _now(), "sources": ok_sources, "items": merged}, data_dir)
    return len(items)


# --------------------------------------------------------------------------- contracts
# ESPN has no contract row for anyone who signed this past summer (new FA
# deals, 2026 rookies). Two public GitHub datasets fill the gap:
#   * ruhickson/nba-sponsorships (MIT) — 2026-27 salary keyed by ESPN id.
#   * willhatz/willhatzinfovizfinal — mirror of Basketball-Reference's
#     contracts table (every future season), used for years remaining so
#     signed extensions don't look "expiring".
GH_SALARY_CSV = "https://raw.githubusercontent.com/ruhickson/nba-sponsorships/HEAD/data/nba_players_2026_27.csv"
GH_BREF_CSV = "https://raw.githubusercontent.com/willhatz/willhatzinfovizfinal/HEAD/data/salaries.csv"


def _money(s: str) -> int | None:
    s = (s or "").replace("$", "").replace(",", "").strip()
    return int(float(s)) if s else None


def parse_gh_salary_csv(text: str) -> dict:
    import csv, io
    out = {}
    for r in csv.DictReader(io.StringIO(text)):
        sal = _money(r.get("current_salary_usd", ""))
        if r.get("player_id") and sal:
            out[r["player_id"]] = {"name": r.get("player_name"), "salary": sal,
                                   "team": norm(r.get("current_team_abbr") or "")}
    return out


def parse_bref_csv(text: str) -> dict:
    import csv, io
    rows = list(csv.reader(io.StringIO(text)))
    out = {}
    for r in rows:
        if len(r) < 9 or not r[1] or r[1] == "Player" or not r[3].strip():
            continue
        seasons = [_money(x) for x in r[3:9]]
        years = 0
        for s in seasons:            # contiguous seasons from 2026-27
            if not s:
                break
            years += 1
        out[r[1].strip()] = {"team": r[2].strip(), "salary": seasons[0], "years": years,
                             "next": seasons[1]}
    return out


def refresh_contracts(data_dir: Path = DATA_DIR) -> int:
    with _client() as cl:
        a = cl.get(GH_SALARY_CSV); a.raise_for_status()
        b = cl.get(GH_BREF_CSV); b.raise_for_status()
    sal, bref = parse_gh_salary_csv(a.text), parse_bref_csv(b.text)
    if len(sal) < 300 or len(bref) < 300:
        raise RuntimeError(f"contract datasets look incomplete ({len(sal)}, {len(bref)})")
    _write("contracts_github.json", {
        "as_of": _now(),
        "sources": {"salary_by_espn_id": GH_SALARY_CSV, "bref_mirror": GH_BREF_CSV},
        "salary_by_espn_id": sal, "bref_by_name": bref,
    }, data_dir)
    return len(sal) + len(bref)


# --------------------------------------------------------------------------- helpers
def load_json(name: str, data_dir: Path = DATA_DIR) -> dict:
    try:
        return json.loads((data_dir / name).read_text(encoding="utf-8"))
    except Exception:
        return {}


def refresh_all(data_dir: Path = DATA_DIR) -> dict:
    """Best-effort refresh of every live input. Never raises."""
    status = {}
    for label, fn in (("rosters", refresh_rosters), ("contracts", refresh_contracts),
                      ("standings", refresh_standings),
                      ("stats", refresh_stats), ("rumors", refresh_rumors)):
        t0 = time.time()
        try:
            n = fn(data_dir)
            status[label] = f"ok ({n}, {time.time() - t0:.1f}s)"
        except Exception as e:
            status[label] = f"snapshot fallback ({type(e).__name__}: {e})"
    return status


if __name__ == "__main__":
    for k, v in refresh_all().items():
        print(f"{k:>10}: {v}")
