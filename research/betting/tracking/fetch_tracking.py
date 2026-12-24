"""Pull NBA.com team tracking stats one game-day at a time (stdlib only).

For each date in a season, team rows (only teams that played that day) for:
  * SpeedDistance  - miles run, avg speed (offense/defense)          2013-14+
  * Passing        - passes made, potential assists                  2013-14+
  * Hustle         - deflections, contested shots, loose balls,
                     charges, screen assists, box-outs               2015-16+
One day = that game's numbers, so a pre-game rolling average can be built.

stats.nba.com blocks most cloud servers; this runs from a GitHub Actions
runner. Usage: python fetch_tracking.py 2023-24 out_dir
"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request

H = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Referer": "https://www.nba.com/",
    "Origin": "https://www.nba.com",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "x-nba-stats-origin": "stats",
    "x-nba-stats-token": "true",
}
BASE = "https://stats.nba.com/stats/"
HEADER_SETS = [
    {"Host": "stats.nba.com", "Referer": "https://stats.nba.com/",
     "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15"},
    {"Host": "stats.nba.com", "Referer": "https://stats.nba.com/"},
    H,
]


def probe():
    """Pick the first header set that stats.nba.com answers."""
    global H
    url = BASE + "leaguegamelog?Counter=0&Direction=ASC&LeagueID=00&PlayerOrTeam=T&Season=2023-24&SeasonType=Regular%20Season&Sorter=DATE"
    for i, hs in enumerate(HEADER_SETS):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=hs), timeout=25) as r:
                json.load(r)
            print(f"header set {i} works", flush=True)
            H = hs
            return True
        except Exception as e:  # noqa: BLE001
            print(f"header set {i}: {e}", flush=True)
    return False


def get(ep, params, tries=5):
    url = BASE + ep + "?" + urllib.parse.urlencode(params)
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=H), timeout=40) as r:
                return json.load(r)
        except Exception as e:  # noqa: BLE001
            wait = 3 * (i + 1)
            print(f"  retry {i + 1} {ep} {e} (sleep {wait})", flush=True)
            time.sleep(wait)
    return None


def table(js):
    rs = js["resultSets"][0] if isinstance(js.get("resultSets"), list) else js["resultSet"]
    return [dict(zip(rs["headers"], row)) for row in rs["rowSet"]]


def common(season, d):
    return {
        "College": "", "Conference": "", "Country": "", "DateFrom": d, "DateTo": d, "Division": "",
        "DraftPick": "", "DraftYear": "", "GameScope": "", "Height": "", "LastNGames": 0, "LeagueID": "00",
        "Location": "", "Month": 0, "OpponentTeamID": 0, "Outcome": "", "PORound": 0, "PerMode": "Totals",
        "PlayerExperience": "", "PlayerPosition": "", "Season": season, "SeasonSegment": "",
        "SeasonType": "Regular Season", "StarterBench": "", "TeamID": 0, "VsConference": "",
        "VsDivision": "", "Weight": "",
    }


def main(season, out_dir):
    if not probe():
        print("could not reach stats.nba.com with any header set", flush=True)
        sys.exit(2)
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, f"tracking_{season}.json")
    out = json.load(open(out_path)) if os.path.exists(out_path) else {}
    gl = get("leaguegamelog", {"Counter": 0, "Direction": "ASC", "LeagueID": "00", "PlayerOrTeam": "T",
                               "Season": season, "SeasonType": "Regular Season", "Sorter": "DATE"})
    if not gl:
        print("could not reach stats.nba.com", flush=True)
        sys.exit(2)
    games = table(gl)
    dates = sorted({g["GAME_DATE"] for g in games})
    print(f"{season}: {len(games)} team-games on {len(dates)} dates", flush=True)
    hustle_ok = season >= "2015-16"
    for n, iso in enumerate(dates):
        if iso in out:
            continue
        y, m, dd = iso.split("-")
        d = f"{m}/{dd}/{y}"
        day = {}
        for mt in ("SpeedDistance", "Passing"):
            js = get("leaguedashptstats", dict(common(season, d), PlayerOrTeam="Team", PtMeasureType=mt))
            day[mt] = table(js) if js else None
            time.sleep(0.6)
        if hustle_ok:
            p = common(season, d)
            js = get("leaguehustlestatsteam", p)
            day["Hustle"] = table(js) if js else None
            time.sleep(0.6)
        out[iso] = day
        if n % 10 == 0:
            json.dump(out, open(out_path, "w"))
            print(f"  {iso} ({n + 1}/{len(dates)})", flush=True)
    json.dump(out, open(out_path, "w"))
    json.dump([{k: g[k] for k in ("GAME_ID", "GAME_DATE", "TEAM_ABBREVIATION", "MATCHUP", "PTS", "PLUS_MINUS")}
               for g in games], open(os.path.join(out_dir, f"gamelog_{season}.json"), "w"))
    print("done", season, flush=True)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
