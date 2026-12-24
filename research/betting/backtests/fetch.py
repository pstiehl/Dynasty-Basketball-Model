"""Cache ESPN NBA regular-season games 2022-23 .. today: scoreboard, summary (box), odds."""
import json, os, sys, time, concurrent.futures as cf
from datetime import date, timedelta
import urllib.request, urllib.error
C = os.path.join(os.environ.get("NBA_HIST", "nba-hist"), "cache")
os.makedirs(C + "/sb", exist_ok=True); os.makedirs(C + "/sum", exist_ok=True); os.makedirs(C + "/odds", exist_ok=True)
def get(url, path):
    if os.path.exists(path) and os.path.getsize(path) > 50:
        return json.load(open(path))
    for i in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            txt = urllib.request.urlopen(req, timeout=30).read().decode()
            open(path, "w").write(txt); return json.loads(txt)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                open(path, "w").write("{}" + " " * 60); return {}
        except Exception:
            pass
        time.sleep(2 * (i + 1))
    return None
SEASONS = [(date(2013,10,25), date(2014,4,17)), (date(2014,10,27), date(2015,4,16)),
           (date(2015,10,26), date(2016,4,14)), (date(2016,10,24), date(2017,4,13)),
           (date(2017,10,16), date(2018,4,12)), (date(2018,10,15), date(2019,4,11)),
           (date(2019,10,21), date(2020,8,15)), (date(2020,12,21), date(2021,5,17)),
           (date(2021,10,18), date(2022,4,11)),
           (date(2022,10,18), date(2023,4,9)), (date(2023,10,24), date(2024,4,14)),
           (date(2024,10,22), date(2025,4,13)), (date(2025,10,21), date(2026,4,12)),
           (date(2026,10,20), date.today() - timedelta(days=1))]
days = []
for a, b in SEASONS:
    d = a
    while d <= b: days.append(d); d += timedelta(days=1)
with cf.ThreadPoolExecutor(8) as ex:
    sbs = list(ex.map(lambda d: (d, get(f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates={d:%Y%m%d}", f"{C}/sb/{d:%Y%m%d}.json")), days))
ids = []
for d, sb in sbs:
    for e in (sb or {}).get("events", []):
        if e.get("season", {}).get("type") == 2 and e["status"]["type"].get("completed"):
            ids.append(e["id"])
print("games", len(ids), flush=True)
def both(i):
    get(f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event={i}", f"{C}/sum/{i}.json")
    get(f"https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba/events/{i}/competitions/{i}/odds", f"{C}/odds/{i}.json")
with cf.ThreadPoolExecutor(12) as ex:
    for n, _ in enumerate(ex.map(both, ids)):
        if n % 500 == 0: print(n, flush=True)
print("done")
