#!/usr/bin/env python3
"""Designed newspaper PDF for a Kindle Paperwhite (6.8"). Pages are fixed: one section = one page."""
import base64, datetime as dt, hashlib, html, io, json, os, re, sys, time
import feedparser, qrcode, requests, yaml
from PIL import Image, ImageOps
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
_cfg_path = os.path.join(HERE, "config.yaml")
if not os.path.exists(_cfg_path):
    print("[info] config.yaml not found, using config.example.yaml (copy it to config.yaml to customise)", file=sys.stderr)
    _cfg_path = os.path.join(HERE, "config.example.yaml")
CFG = yaml.safe_load(open(_cfg_path, encoding="utf-8"))

FONTS = {  # Google Fonts (SIL Open Font License), downloaded on first run instead of being stored in the repo
    "Unifraktur.ttf": "unifrakturcook/UnifrakturCook-Bold.ttf",
    "PlayfairDisplay.ttf": "playfairdisplay/PlayfairDisplay%5Bwght%5D.ttf",
    "PlayfairDisplay-Italic.ttf": "playfairdisplay/PlayfairDisplay-Italic%5Bwght%5D.ttf",
    "SourceSerif.ttf": "sourceserif4/SourceSerif4%5Bopsz%2Cwght%5D.ttf",
    "SourceSerif-Italic.ttf": "sourceserif4/SourceSerif4-Italic%5Bopsz%2Cwght%5D.ttf",
}
def ensure_fonts():
    d = os.path.join(HERE, "fonts"); os.makedirs(d, exist_ok=True)
    for name, path in FONTS.items():
        f = os.path.join(d, name)
        if not os.path.exists(f) or os.path.getsize(f) < 10000:
            print(f"[info] downloading font {name}", file=sys.stderr)
            r = requests.get("https://raw.githubusercontent.com/google/fonts/main/ofl/" + path, timeout=60); r.raise_for_status()
            open(f, "wb").write(r.content)
TZ = ZoneInfo(CFG["timezone"]); NOW = dt.datetime.now(TZ)
UA = {"User-Agent": "DailyTribune/1.0"}
PAGE_W, PAGE_H = 4.12, 5.49      # inches, Paperwhite 11th gen screen (1236x1648 @300ppi)

esc = lambda s: html.escape(s or "", quote=True)
def strip_tags(s): return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(s or ""))).strip()
def get(url, **kw):
    r = requests.get(url, headers=UA, timeout=20, **kw); r.raise_for_status(); return r
def clip(s, n): s = s.strip(); return s if len(s) <= n else s[:n].rsplit(" ", 1)[0] + "…"

def qr_uri(url, px=140):
    img = qrcode.make(url, box_size=3, border=1).convert("L").resize((px, px), Image.NEAREST)
    b = io.BytesIO(); img.save(b, "PNG"); return "data:image/png;base64," + base64.b64encode(b.getvalue()).decode()
def photo_uri(url, w=700, art=False):
    """Download, grayscale, boost contrast for e-ink."""
    try:
        im = Image.open(io.BytesIO(get(url).content)).convert("L")
        if art:
            im.thumbnail((1000, 1000)); im = im.quantize(16)
            b = io.BytesIO(); im.save(b, "PNG", optimize=True); return "data:image/png;base64," + base64.b64encode(b.getvalue()).decode()
        im = ImageOps.autocontrast(im, cutoff=1); im.thumbnail((w, w * 2))
        b = io.BytesIO(); im.save(b, "JPEG", quality=82); return "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode()
    except Exception as ex:
        print(f"[warn] photo: {ex}", file=sys.stderr); return None

# ---------------- last-good cache ----------------
CACHE_DIR = os.path.join(HERE, "cache")
CACHE_MAX_AGE_H = 48
SRC = {}   # source label -> ("ok",) | ("stale", hours_old) | ("failed",); shown in the printer's note
def _enc(o):
    if isinstance(o, dt.date): return {"__date__": o.isoformat()}
    raise TypeError(f"not JSON serializable: {type(o)}")
def _dec(d): return dt.date.fromisoformat(d["__date__"]) if set(d) == {"__date__"} else d

def remember(label, fn, *a, good=bool):
    """Run fn(*a) and keep its last good result in cache/. When it fails or comes back empty,
    reuse the cached result if it is at most CACHE_MAX_AGE_H old. Returns None if there is nothing."""
    path = os.path.join(CACHE_DIR, re.sub(r"[^\w.-]+", "_", label.lower()) + ".json")
    try:
        v = fn(*a); err = "empty result"
        if v and good(v):
            os.makedirs(CACHE_DIR, exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f: json.dump({"ts": time.time(), "data": v}, f, default=_enc)
            os.replace(tmp, path); SRC[label] = ("ok",); return v
    except Exception as ex: err = str(ex)[:120]
    try:
        with open(path, encoding="utf-8") as f: c = json.load(f, object_hook=_dec)
        age = (time.time() - c["ts"]) / 3600
        if age <= CACHE_MAX_AGE_H:
            print(f"[stale] {label}: {err}; using data from {age:.0f}h ago", file=sys.stderr)
            SRC[label] = ("stale", age); return c["data"]
    except FileNotFoundError: pass
    except Exception as ex: print(f"[warn] cache {label}: {ex}", file=sys.stderr)
    print(f"[warn] {label}: {err}", file=sys.stderr); SRC[label] = ("failed",); return None

def printers_note():
    """One line for the front page: when it was built and which sources were not fresh."""
    def names(labels):   # "Yahoo Apple", "Yahoo Tesla" -> "Yahoo ×2"
        groups = {}
        for l in labels: groups.setdefault(l.split()[0], []).append(l)
        xs = [g[0] if len(g) == 1 else f"{k} ×{len(g)}" for k, g in groups.items()]
        return ", ".join(xs[:6]) + (f" +{len(xs) - 6} more" if len(xs) > 6 else "")
    stale = [k for k, v in SRC.items() if v[0] == "stale"]
    failed = [k for k, v in SRC.items() if v[0] == "failed"]
    fresh = len(SRC) - len(stale) - len(failed)
    parts = [f"Printed {NOW:%H:%M} {NOW:%Z}"]
    if not stale and not failed: parts.append(f"all {fresh} sources fresh")
    elif not fresh and stale: parts.append(f"offline: everything is from the last good build ({max(SRC[k][1] for k in stale):.0f}h ago)")
    else:
        parts.append(f"{fresh} of {len(SRC)} sources fresh")
        if stale: parts.append(f"earlier data (up to {max(SRC[k][1] for k in stale):.0f}h old): {names(stale)}")
    if failed: parts.append("missing: " + names(failed))
    return " · ".join(parts) + "."

# ---------------- data ----------------
def weather():
    L = CFG["location"]
    j = get("https://api.open-meteo.com/v1/forecast", params={
        "latitude": L["lat"], "longitude": L["lon"], "timezone": CFG["timezone"], "temperature_unit": CFG.get("temperature_unit", "celsius"), "forecast_days": 1,
        "current": "temperature_2m,weather_code", "hourly": "temperature_2m,weather_code",
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunset"}).json()
    codes = {0:"Clear",1:"Mostly clear",2:"Partly cloudy",3:"Overcast",45:"Fog",48:"Fog",51:"Drizzle",53:"Drizzle",55:"Drizzle",
             61:"Rain",63:"Rain",65:"Heavy rain",71:"Snow",73:"Snow",75:"Heavy snow",80:"Showers",81:"Showers",82:"Heavy showers",95:"Storms"}
    icon = lambda c: "☀" if c in (0,1) else "☁" if c in (2,3,45,48) else "☂" if c < 70 or c >= 80 else "❄"
    hrs = [(h, j["hourly"]["temperature_2m"][h], j["hourly"]["weather_code"][h]) for h in (7, 10, 13, 16, 19)]
    d = j["daily"]
    return {"city": CFG["location"]["name"], "now": round(j["current"]["temperature_2m"]), "desc": codes.get(j["current"]["weather_code"], ""),
            "hi": round(d["temperature_2m_max"][0]), "lo": round(d["temperature_2m_min"][0]), "rain": d["precipitation_probability_max"][0],
            "sunset": d["sunset"][0][-5:], "hours": [(f"{(h%12) or 12}{'A' if h<12 else 'P'}", round(t), icon(c)) for h, t, c in hrs]}

def air():
    """US AQI now and today's peak UV index (Open-Meteo air-quality API, free, no key)."""
    L = CFG["location"]
    j = get("https://air-quality-api.open-meteo.com/v1/air-quality", params={"latitude": L["lat"], "longitude": L["lon"], "timezone": CFG["timezone"],
            "forecast_days": 1, "current": "us_aqi", "hourly": "uv_index"}).json()
    aqi = j["current"]["us_aqi"]; uvs = [u for u in j["hourly"]["uv_index"] if u is not None]
    if aqi is None or not uvs: return None
    uv = max(uvs); peak = j["hourly"]["uv_index"].index(uv)
    aq = next(l for lim, l in ((50, "Good"), (100, "Moderate"), (150, "Unhealthy for some"), (200, "Unhealthy"), (300, "Very unhealthy"), (10**6, "Hazardous")) if aqi <= lim)
    ul = next(l for lim, l in ((2, "Low"), (5, "Moderate"), (7, "High"), (10, "Very high"), (99, "Extreme")) if uv < lim + 1)
    return {"aqi": round(aqi), "aqi_label": aq, "uv": round(uv), "uv_label": ul, "uv_peak": f"{(peak % 12) or 12}{'am' if peak < 12 else 'pm'}"}

def rss_feed(f, n):
    out = []
    d = feedparser.parse(get(f["url"]).content)
    for e in d.entries[:n]:
        img = None
        for k in ("media_thumbnail", "media_content"):
            if e.get(k): img = e[k][-1].get("url"); break
        if not img:
            for l in e.get("links", []):
                if l.get("type", "").startswith("image"): img = l["href"]
        out.append({"src": f["name"], "title": strip_tags(e.get("title", "")), "sum": strip_tags(e.get("summary", "")),
                    "link": e.get("link", ""), "img": img})
    return out

def rss(feeds, n):
    out = []
    for f in feeds: out += remember(f["name"], rss_feed, f, n) or []
    return out

STOP = set("the a an and or of to in on for with at by from as is are was were be been has have had it its this that after over into than more new says said will can not but who what how why amid about up out off".split())
def _words(t): return {w for w in re.findall(r"[a-z0-9]+", t.lower()) if len(w) > 2 and w not in STOP}
def same_story(a, b):
    """Two headlines about the same event: most of the shorter one's key words appear in the other."""
    A, B = _words(a), _words(b); common = len(A & B)
    return common >= 3 and common / max(1, min(len(A), len(B))) >= 0.5

def interleave(items, n):
    """Round-robin across sources, skipping a story another source already covered."""
    by = {}
    for i in items: by.setdefault(i["src"], []).append(i)
    out = []
    while len(out) < n and any(by.values()):
        for k in list(by):
            if by[k]:
                it = by[k].pop(0)
                if not any(same_story(it["title"], o["title"]) for o in out): out.append(it)
    return out[:n]

def hn(n):
    out = []
    for i in get("https://hacker-news.firebaseio.com/v0/topstories.json").json()[:n]:
        s = get(f"https://hacker-news.firebaseio.com/v0/item/{i}.json").json()
        out.append({"title": s["title"], "score": s.get("score", 0), "link": s.get("url") or f"https://news.ycombinator.com/item?id={i}"})
    return out

def sports():
    out = []
    for t in CFG.get("sports", []):
        try:
            base = f"https://site.api.espn.com/apis/site/v2/sports/{t['sport']}/{t['league']}"
            team = get(f"{base}/teams/{t['team'].lower()}").json()["team"]
            rec = team.get("record", {}).get("items", [{}])[0].get("summary", "")
            nxt = (team.get("nextEvent") or [{}])[0]
            sched = get(f"{base}/teams/{t['team'].lower()}/schedule").json().get("events", [])
            last = ""
            done = [e for e in sched if e["competitions"][0]["status"]["type"]["completed"]]
            if done:
                c = done[-1]["competitions"][0]
                last = "  ".join(f"{x['team']['abbreviation']} {x.get('score',{}).get('displayValue','')}" for x in c["competitors"])
            sc = sch2 = None
            upcoming = []
            for e in sched:
                if not e["competitions"][0]["status"]["type"]["completed"]:
                    upcoming.append((e.get("shortName", ""), e.get("date", "")))
            news = []
            try:
                arts = get(f"{base}/news", params={"team": team.get("id")}).json().get("articles", [])
                key = t["label"].split()[-1].lower()
                mine = [a for a in arts if key in (a["headline"] + a.get("description", "")).lower()]
                for a in (mine or arts)[:3]:
                    news.append({"h": a["headline"], "d": a.get("description", ""), "img": (a.get("images") or [{}])[0].get("url"), "mine": bool(mine)})
            except Exception: pass
            table = []
            try:
                st = get(f"https://site.api.espn.com/apis/v2/sports/{t['sport']}/{t['league']}/standings").json()
                for conf in st.get("children", []):
                    ents = conf["standings"]["entries"]
                    if any(x["team"]["abbreviation"] == t["team"] for x in ents):
                        def val(x, k):
                            for q in x["stats"]:
                                if q["name"] == k: return q.get("value", 0)
                            return 0
                        ents.sort(key=lambda x: val(x, "playoffSeed") or 99)
                        table = [(x["team"]["abbreviation"], f"{int(val(x,'wins'))}-{int(val(x,'losses'))}", x["team"]["abbreviation"] == t["team"]) for x in ents[:7]]
                        conf_name = conf["abbreviation"]
            except Exception as ex: print(f"[warn] standings: {ex}", file=sys.stderr)
            out.append({"upcoming": upcoming[:4], "news": news, "table": table, "team_abbr": t["team"], "league": t["league"].upper(),
                        "label": t["label"], "record": rec, "next": nxt.get("name", ""), "next_date": nxt.get("date", ""), "last": last})
        except Exception as ex: print(f"[warn] sports: {ex}", file=sys.stderr)
    return out

def scoreboards():
    out, seen = [], set()
    for t in CFG.get("sports", []):
        k = (t["sport"], t["league"])
        if k in seen: continue
        seen.add(k)
        try:
            j = get(f"https://site.api.espn.com/apis/site/v2/sports/{t['sport']}/{t['league']}/scoreboard").json()
            games = []
            for e in j.get("events", [])[:8]:
                c = e["competitions"][0]["competitors"]
                games.append((" ".join(f"{x['team']['abbreviation']} {x.get('score','')}".strip() for x in c), e["status"]["type"]["shortDetail"]))
            out.append((t["league"].upper(), games))
        except Exception as ex: print(f"[warn] scoreboard: {ex}", file=sys.stderr)
    return out

WIKI_H = {"User-Agent": "DailyTribune/1.0 (personal e-ink newspaper)"}
MONTHS = {m: i for i, m in enumerate(["january","february","march","april","may","june","july","august","september","october","november","december"], 1)}

def wiki_tour(year):
    from bs4 import BeautifulSoup
    j = requests.get("https://en.wikipedia.org/w/api.php", headers=WIKI_H, timeout=30, params={"action": "parse", "page": f"{year} BWF World Tour", "prop": "text", "format": "json", "redirects": 1}).json()
    return BeautifulSoup(j["parse"]["text"]["*"], "html.parser")

def badminton():
    out = {"champs": [], "next": [], "news": []}
    today = NOW.date(); dates = {}; winners = []
    for year in (NOW.year, NOW.year + 1):
        try: soup = wiki_tour(year)
        except Exception as ex: print(f"[warn] wiki {year}: {ex}", file=sys.stderr); continue
        tables = soup.select("table.wikitable")
        if year == NOW.year:
            rows = []
            for tr in tables[1].select("tr") if len(tables) > 1 else []:
                is_id = lambda c: any(a.get("title") == "Indonesia" for a in c.select("span.flagicon a"))
                cells = [("★ " if is_id(c) else "") + c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
                if len(cells) >= 7 and cells[0] != "Tour" and cells[2]: rows.append(cells)
            winners = rows
        for t in tables:
            hdr = [c.get_text(strip=True) for c in t.select("tr")[0].find_all(["th", "td"])] if t.select("tr") else []
            if hdr[:2] != ["Date", "Tournament"]: continue
            for tr in t.select("tr")[1:]:
                cells = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
                if len(cells) < 2 or not re.match(r"\d", cells[0]): continue
                m = re.match(r"(\d{1,2})", cells[0]); mon = next((MONTHS[w.lower()] for w in re.findall(r"[A-Za-z]+", cells[0]) if w.lower() in MONTHS), None)
                if not m or not mon: continue
                d0 = dt.date(year, mon, int(m.group(1)))
                name = cells[1].split(" (")[0].strip()
                if year == NOW.year: dates[name.lower()] = d0
                if d0 >= today: out["next"].append((d0, name, cells[0]))
    out["next"] = sorted(set(out["next"]))[:7]
    done = [(dates[w[0].lower()], w) for w in winners if w[0].lower() in dates and dates[w[0].lower()] <= today]
    out["champs"] = [w for _, w in sorted(done, key=lambda x: x[0], reverse=True)[:4]]
    try:
        keys = ("bulu tangkis", "badminton", "bwf", "indonesia masters", "indonesia open", "thomas", "uber", "kevin sanjaya", "jonatan", "gregoria", "fajar", "apriyani")
        items = rss([{"name": "Antara Olahraga", "url": CFG.get("badminton_news_feed", "")}], 40) if CFG.get("badminton_news_feed") else []
        mine = [i for i in items if any(k in (i["title"] + i["sum"]).lower() for k in keys)]
        out["news"] = (mine or items)[:4]; out["news_is_badminton"] = bool(mine)
    except Exception as ex: print(f"[warn] badminton news: {ex}", file=sys.stderr)
    return out

def liquipedia_matches(wiki):
    from bs4 import BeautifulSoup
    j = requests.get(f"https://liquipedia.net/{wiki}/api.php", headers={**WIKI_H, "Accept-Encoding": "gzip"}, timeout=40,
                     params={"action": "parse", "page": "Liquipedia:Matches", "prop": "text", "format": "json"}).json()
    soup = BeautifulSoup(j["parse"]["text"]["*"], "html.parser"); now = NOW.timestamp(); up, done = [], []
    for c in soup.select(".match-ticker-card"):
        try:
            ts = int(c["data-match-timestamp"])
            names = [(o.select_one(".team-shortname") or o.select_one(".team-name")).get_text(strip=True) for o in c.select(".match-ticker-card__opponent")]
            full = [(o.select_one(".team-name") or o).get_text(strip=True) for o in c.select(".match-ticker-card__opponent")]
            sc = [x.get_text(strip=True) for x in c.select(".match-ticker-card__opponent-score")]
            tour = c.select_one(".match-ticker-card-tournament-name").get_text(strip=True)
            fmt = (c.select_one(".match-ticker-card__header-info") or c).get_text(" ", strip=True)[:40]
        except Exception: continue
        if len(names) < 2: continue
        row = {"ts": ts, "a": names[0], "b": names[1], "fa": full[0], "fb": full[1], "sa": sc[0] if sc else "", "sb": sc[1] if len(sc) > 1 else "", "tour": tour, "fmt": fmt}
        finished = ts < now and row["sa"].isdigit() and row["sb"].isdigit() and int(row["sa"]) + int(row["sb"]) > 0
        (done if finished else up).append(row)
    up = [r for r in up if r["ts"] > now - 4 * 3600]
    return sorted(up, key=lambda r: r["ts"]), sorted(done, key=lambda r: -r["ts"])

def mpl_id_standings():
    """Latest MPL Indonesia regular-season table from Liquipedia: (season, [(rank, team, matches, points)])."""
    from bs4 import BeautifulSoup
    api = "https://liquipedia.net/mobilelegends/api.php"; H = {**WIKI_H, "Accept-Encoding": "gzip"}
    pages = requests.get(api, headers=H, timeout=40, params={"action": "query", "list": "prefixsearch", "pssearch": "MPL/Indonesia/Season", "pslimit": 100, "format": "json"}).json()["query"]["prefixsearch"]
    seasons = sorted({int(m.group(1)) for p in pages if (m := re.fullmatch(r"MPL/Indonesia/Season (\d+)/Regular Season", p["title"]))})
    if not seasons: return None
    time.sleep(31)    # Liquipedia API terms: one parse request per 30 seconds
    j = requests.get(api, headers=H, timeout=40, params={"action": "parse", "page": f"MPL/Indonesia/Season {seasons[-1]}/Regular Season", "prop": "text", "format": "json"}).json()
    t = BeautifulSoup(j["parse"]["text"]["*"], "html.parser").select_one("table.table2__table")
    rows = t.select("tr[data-toggle-area-content]") if t else []
    if not rows: return None
    last = max(rows, key=lambda r: int(r["data-toggle-area-content"]))["data-toggle-area-content"]
    out = []
    for r in (r for r in rows if r["data-toggle-area-content"] == last):
        c = r.find_all("td")
        if len(c) >= 6: out.append((c[0].get_text(strip=True), c[2].get("aria-label") or c[2].get_text(" ", strip=True), c[3].get_text(" ", strip=True), c[5].get_text(strip=True)))
    return {"season": seasons[-1], "rows": out} if out else None

def esports():
    E = CFG.get("esports") or {}; hl = [h.lower() for h in E.get("highlight", [])]; n = E.get("per_list", 5); out = {}
    first = True
    for key, wiki in (("Valorant", "valorant"), ("Mobile Legends: Bang Bang", "mobilelegends")):
        if not first: time.sleep(31)    # Liquipedia API terms: one parse request per 30 seconds
        first = False
        try:
            res = remember(f"Liquipedia {wiki}", liquipedia_matches, wiki, good=lambda v: v[0] or v[1])
            if not res: continue
            up, done = res
            up = [r for r in up if r["ts"] > NOW.timestamp() - 4 * 3600]   # cached lists may hold matches already played
            hot =lambda r: any(h in (r["fa"] + " " + r["fb"] + " " + r["a"] + " " + r["b"]).lower() for h in hl)
            pick = lambda rows: sorted(rows, key=lambda r: (not hot(r),))[:n] if len(rows) > n else rows
            up_p = sorted(pick(up), key=lambda r: r["ts"]); done_p = sorted(pick(done), key=lambda r: -r["ts"])
            for r in up_p + done_p: r["hot"] = hot(r)
            out[key] = {"up": up_p, "done": done_p}
        except Exception as ex: print(f"[warn] esports {wiki}: {ex}", file=sys.stderr)
    try:
        if E.get("valorant_news"): out["_news"] = rss([{"name": "VLR.gg", "url": E["valorant_news"]}], 4)
    except Exception: pass
    if E.get("mpl_id", True):   # waits 31 s inside, before its parse request
        out["_mpl"] = remember("Liquipedia MPL ID", mpl_id_standings)
    return out

def calendar():
    url = CFG.get("calendar_ics_url")
    if not url: return None
    from icalendar import Calendar; import recurring_ical_events
    cal = Calendar.from_ical(get(url).content)
    start = NOW.replace(hour=0, minute=0, second=0, microsecond=0)
    def fmt(e):
        s = e["DTSTART"].dt
        return (s.astimezone(TZ).strftime("%I:%M %p").lstrip("0") if isinstance(s, dt.datetime) else "All day", str(e.get("SUMMARY", "")))
    key = lambda e: str(e["DTSTART"].dt)
    today = sorted(recurring_ical_events.of(cal).between(start, start + dt.timedelta(days=1)), key=key)
    later = sorted(recurring_ical_events.of(cal).between(start + dt.timedelta(days=1), start + dt.timedelta(days=7)), key=key)
    lf = []
    for e in later:
        s = e["DTSTART"].dt
        lf.append(((s.strftime("%a") if hasattr(s, "strftime") else ""), fmt(e)[0], str(e.get("SUMMARY", ""))))
    return {"today": [fmt(e) for e in today], "later": lf}

def instagram():
    ig = CFG.get("instagram", {})
    if not ig.get("access_token"): return None
    u, tok, g = ig["user_id"], ig["access_token"], "https://graph.facebook.com/v21.0"
    p = get(f"{g}/{u}", params={"fields": "username,followers_count,media_count", "access_token": tok}).json()
    ins = get(f"{g}/{u}/insights", params={"metric": "reach,profile_views", "period": "day", "access_token": tok}).json().get("data", [])
    return {"user": p.get("username"), "followers": p.get("followers_count"), "posts": p.get("media_count"),
            "metrics": [(m["title"], m["values"][-1]["value"]) for m in ins]}

def xkcd():
    j = get("https://xkcd.com/info.0.json").json(); out = []
    for n in range(j["num"], j["num"] - 12, -1):
        if len(out) >= 3: break
        k = j if n == j["num"] else get(f"https://xkcd.com/{n}/info.0.json").json()
        u2 = k["img"].replace(".png", "_2x.png")
        try: requests.head(u2, headers=UA, timeout=10).raise_for_status()
        except Exception: u2 = k["img"]
        uri = photo_uri(u2, art=True)
        try:
            im = Image.open(io.BytesIO(get(u2).content)); ar = im.width / im.height
        except Exception: continue
        if 0.9 <= ar <= 3.2 and uri: out.append({"title": k["title"], "alt": k["alt"], "img": uri})
    return out

_gem_model = [None]
def ai_provider():
    p = (CFG.get("ai") or {}).get("provider", "none")
    key = {"gemini": "GEMINI_API_KEY", "groq": "GROQ_API_KEY", "claude": "ANTHROPIC_API_KEY"}.get(p)
    return (p, os.environ.get(key, "")) if key else ("none", "")

def llm(prompt, n=500):
    """Free-tier friendly: keys come from environment variables, never from config.yaml. Records its status for the printer's note."""
    try:
        t = _llm(prompt, n)
        if t and SRC.get("AI") != ("failed",): SRC["AI"] = ("ok",)
        return t
    except Exception:
        SRC["AI"] = ("failed",); raise

def _llm(prompt, n=500):
    p, key = ai_provider()
    if not key: return None
    model = (CFG.get("ai") or {}).get("model", "")
    if p == "gemini":
        h = {"x-goog-api-key": key}
        if model: cands = [model]
        else:
            if not _gem_model[0]:
                ms = requests.get("https://generativelanguage.googleapis.com/v1beta/models", headers=h, timeout=30, params={"pageSize": 200}).json().get("models", [])
                bad = ("lite", "image", "tts", "live", "thinking", "exp", "preview", "latest", "omni", "audio", "robotics", "computer", "embedding", "learnlm")
                ok = [m["name"].split("/")[-1] for m in ms if "generateContent" in m.get("supportedGenerationMethods", []) and "flash" in m["name"] and not any(x in m["name"] for x in bad)]
                ok = sorted(ok, reverse=True)
                _gem_model[0] = ok[:4] + ["gemini-flash-latest", "gemini-2.5-flash"]
                print("[info] gemini candidates:", _gem_model[0], file=sys.stderr)
            cands = _gem_model[0]
        last = None
        for m in cands:
            try:
                r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent", headers=h, timeout=60,
                                  json={"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"maxOutputTokens": max(n * 8, 4096), "temperature": 0.8}})   # newer models spend part of this on thinking
                r.raise_for_status(); _gem_model[0] = [m] + [x for x in cands if x != m]
                return r.json()["candidates"][0]["content"]["parts"][0]["text"]
            except Exception as ex: last = ex; print(f"[info] gemini model {m} failed: {str(ex)[:90]}", file=sys.stderr)
        raise last
    if p == "groq":
        r = requests.post("https://api.groq.com/openai/v1/chat/completions", headers={"Authorization": f"Bearer {key}"}, timeout=60,
                          json={"model": model or "llama-3.3-70b-versatile", "max_tokens": n, "messages": [{"role": "user", "content": prompt}]})
        r.raise_for_status(); return r.json()["choices"][0]["message"]["content"]
    if p == "claude":
        r = requests.post("https://api.anthropic.com/v1/messages", timeout=60, headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
                          json={"model": model or "claude-haiku-5-5", "max_tokens": n, "messages": [{"role": "user", "content": prompt}]})
        r.raise_for_status(); return r.json()["content"][0]["text"]
    return None

claude = llm   # old name still used below

PROMPTS = ["Describe a place you return to in your mind often.", "Write about a small decision that changed everything.",
 "What would you tell yourself one year ago?", "Write a letter to something you've lost.", "Describe today in six words, then expand.",
 "What are you avoiding, and why?", "Write about a stranger you noticed recently."]

QUOTES = [("The best way to predict the future is to invent it.", "Alan Kay"), ("Well done is better than well said.", "Benjamin Franklin"),
 ("What we do every day matters more than what we do once in a while.", "Gretchen Rubin"), ("Make it work, make it right, make it fast.", "Kent Beck"),
 ("Done is better than perfect.", "Sheryl Sandberg"), ("The secret of getting ahead is getting started.", "Mark Twain"), ("Simplicity is the ultimate sophistication.", "Leonardo da Vinci")]

def markets():
    M = CFG.get("markets")
    if not M: return None
    out = {"stocks": [], "crypto": [], "fx": [], "fx_base": M.get("fx_base", "IDR")}
    def stock(st):
        r = get(f"https://query1.finance.yahoo.com/v8/finance/chart/{requests.utils.quote(st['symbol'])}", params={"range": "5d", "interval": "1d"}).json()["chart"]["result"][0]
        cl = [c for c in r["indicators"]["quote"][0]["close"] if c is not None]
        price = r["meta"]["regularMarketPrice"]; prev = cl[-2] if len(cl) > 1 else r["meta"].get("chartPreviousClose", price)
        return (st["label"], price, (price - prev) / prev * 100, r["meta"].get("currency", ""))
    def crypto():
        ids = ",".join(c["id"] for c in M.get("crypto", []))
        j = get("https://api.coingecko.com/api/v3/simple/price", params={"ids": ids, "vs_currencies": "usd,idr", "include_24hr_change": "true"}).json()
        return [(c["label"], j[c["id"]]["usd"], j[c["id"]]["idr"], j[c["id"]]["usd_24h_change"]) for c in M.get("crypto", [])]
    def fx():
        rates = get("https://open.er-api.com/v6/latest/USD").json()["rates"]; base = out["fx_base"]
        return [(c, rates[base] / rates[c]) for c in M.get("fx", []) if c != base]
    for st in M.get("stocks", []):
        v = remember(f"Yahoo {st['label']}", stock, st)
        if v: out["stocks"].append(v)
    if M.get("crypto"): out["crypto"] = remember("CoinGecko", crypto) or []
    if M.get("fx"): out["fx"] = remember("FX rates", fx) or []
    return out

def almanac():
    a = {}
    try:
        q = get("https://zenquotes.io/api/today").json()[0]; a["quote"] = (q["q"], q["a"])
    except Exception as ex:
        print(f"[warn] quote: {ex}", file=sys.stderr)
        a["quote"] = QUOTES[NOW.toordinal() % len(QUOTES)]
    def word():
        d = feedparser.parse(get("https://www.merriam-webster.com/wotd/feed/rss2").content).entries[0]
        parts = [x.strip() for x in strip_tags(d.summary).split("•")]
        txt = parts[-1] if len(parts) > 1 else parts[0]
        txt = re.sub(r"^(adjective|noun|verb|adverb)\s*", lambda m: m.group(1) + " — ", txt)
        return (d.title, clip(txt.split("//")[0], 230), parts[1] if len(parts) > 2 else "")
    w = remember("Word of the day", word)
    if w: a["word"] = w
    try: a["prompt"] = claude(f"One short original journaling prompt for {NOW:%A, %B %d}. Output only the prompt.", 120)
    except Exception as ex: print(f"[warn] claude: {ex}", file=sys.stderr)
    try:
        ev = get(f"https://api.wikimedia.org/feed/v1/wikipedia/en/onthisday/events/{NOW:%m}/{NOW:%d}").json()["events"]
        ev = sorted(ev, key=lambda e: -len(e.get("pages", [])))[:6]
        a["otd"] = sorted([(e["year"], clip(e["text"], 120)) for e in ev])
    except Exception as ex: print(f"[warn] otd: {ex}", file=sys.stderr)
    a["prompt"] = (a.get("prompt") or PROMPTS[NOW.toordinal() % len(PROMPTS)]).strip()
    try:
        a["horo"] = get("https://horoscope-app-api.vercel.app/api/v1/get-horoscope/daily",
                        params={"sign": CFG["horoscope_sign"], "day": "TODAY"}).json()["data"]["horoscope"]
    except Exception as ex: print(f"[warn] horoscope: {ex}", file=sys.stderr)
    return a

def briefing(heads):
    """'Today in 60 seconds': five one-line takeaways from the day's headlines. None without an AI key."""
    if not ai_provider()[1] or not heads: return None
    t = llm("You write the 'Today in 60 seconds' box of a morning newspaper for a reader in Bali, Indonesia. "
            "From these headlines, write exactly 5 bullet points covering the most important news, world first, then Indonesia, then tech. "
            "Each bullet is one plain sentence of at most 16 words, states the fact, no opinion, no emoji, no markdown. "
            "Output only the 5 lines, each starting with '- '.\n\n" + "\n".join(heads), 400)
    lines = [re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", l).replace("**", "").strip() for l in (t or "").splitlines()]
    lines = [l for l in lines if len(l) > 15][:5]
    return lines if len(lines) >= 3 else None

def video_ideas(heads):
    if not ai_provider()[1]: return None
    t = claude("You help a short-form video creator. From these headlines give 4 punchy video ideas, each a numbered line with a one-line hook. Plain text.\n\n" + "\n".join(heads))
    return [l for l in (t or "").splitlines() if l.strip()]

# ---------------- layout ----------------
CSS = f"""
@font-face{{font-family:Fraktur;src:url(fonts/Unifraktur.ttf)}}
@font-face{{font-family:Playfair;src:url(fonts/PlayfairDisplay.ttf);font-weight:400 900}}
@font-face{{font-family:Playfair;src:url(fonts/PlayfairDisplay-Italic.ttf);font-weight:400 900;font-style:italic}}
@font-face{{font-family:Serif;src:url(fonts/SourceSerif.ttf);font-weight:200 900}}
@font-face{{font-family:Serif;src:url(fonts/SourceSerif-Italic.ttf);font-weight:200 900;font-style:italic}}
@page{{size:{PAGE_W}in {PAGE_H}in;margin:0}}
*{{box-sizing:border-box;margin:0;padding:0}}
body{{font-family:Serif,serif;color:#000;font-size:6.3pt;line-height:1.25}}
.page{{width:{PAGE_W}in;height:{PAGE_H}in;padding:.17in .22in .2in;overflow:hidden;page-break-after:always;background:#fff;display:flex;flex-direction:column}}
.pb{{flex:1;min-height:0;overflow:hidden}}
a{{color:inherit;text-decoration:none}}
/* running head + titles */
.rh{{display:flex;justify-content:space-between;align-items:flex-end;border-bottom:1.3px solid #000;padding-bottom:1px;margin-bottom:2px}}
.rh .n{{font:9.5pt Fraktur}} .rh .d{{font:700 4.8pt Serif;letter-spacing:.07em;text-transform:uppercase}}
.tt{{display:flex;justify-content:space-between;align-items:flex-end;border-bottom:.6px solid #000;padding-bottom:2px;margin-bottom:4px}}
.tt .t{{font:italic 900 20pt/1 Playfair}} .tt .s{{font:italic 5.6pt/1.2 Serif;text-align:right;color:#222;max-width:46%}}
.sec{{display:flex;justify-content:space-between;align-items:baseline;border-bottom:.6px solid #000;margin:4px 0 3px;padding-bottom:1px}}
.sec b{{font:700 8.6pt Playfair}} .sec i{{font:700 4.6pt Serif;letter-spacing:.08em;text-transform:uppercase;font-style:normal}}
.chip{{display:inline-block;background:#000;color:#fff;font:700 4.4pt Serif;letter-spacing:.09em;text-transform:uppercase;padding:.6px 2.6px;margin-bottom:1.5px}}
.pr{{display:inline-block;border:.5px solid #000;font:700 4.4pt Serif;padding:0 2px;margin-left:2px}}
h1{{font:900 13pt/1.04 Playfair;margin:1px 0 2px}}
h2{{font:700 9pt/1.08 Playfair;margin:1px 0 2px}}
h3{{font:700 7.2pt/1.08 Playfair;margin-bottom:1px}}
h4{{font:700 6.3pt/1.1 Playfair;margin-bottom:.5px}}
.dek{{font-style:italic;color:#222;margin-bottom:2px}}
.cols{{column-count:2;column-gap:.12in;column-rule:.5px solid #888;text-align:justify;hyphens:auto}}
.grid{{display:grid;gap:.12in}} .g2{{grid-template-columns:1.5fr 1fr}} .e2{{grid-template-columns:1fr 1fr}}
.vr{{border-left:.5px solid #888;padding-left:.1in}}
img.photo{{width:100%;display:block;border:.5px solid #000;filter:grayscale(1) contrast(1.15)}}
.cap{{font:italic 5pt/1.2 Serif;color:#333;margin:1px 0 3px}} .cap b{{font:700 4.6pt Serif;letter-spacing:.05em;text-transform:uppercase;font-style:normal}}
.box{{border:1px solid #000;padding:3px 4px;margin-bottom:5px}}
.box .bt{{font:700 5.2pt Serif;letter-spacing:.14em;text-transform:uppercase;text-align:center;border-bottom:.5px solid #000;margin-bottom:2px;padding-bottom:1px}}
.row{{display:flex;justify-content:space-between;align-items:baseline;border-bottom:.5px dotted #888;padding:1.2px 0;gap:4px}} .row b{{font-weight:700}}
.temp{{font:900 22pt/1 Playfair}} .hrs{{display:flex;justify-content:space-between;text-align:center;font-size:5.4pt;margin-top:2px}} .hrs span{{display:block;font-size:8pt}}
.num{{display:grid;grid-template-columns:8pt 1fr auto;gap:4px;align-items:baseline;border-bottom:.5px solid #000;padding:2px 0}}
.num .k{{font:900 8pt Playfair}} .num .st{{font:700 5pt Serif;letter-spacing:.04em;text-transform:uppercase;text-align:right;max-width:1.2in}}
.src{{font:700 4.6pt Serif;text-transform:uppercase;letter-spacing:.07em;color:#333}}
img.qr{{width:.34in;height:.34in;flex:none}} .it{{display:flex;gap:4px;align-items:flex-start;break-inside:avoid;border-bottom:.5px solid #000;padding:2px 0}}
.brief{{column-count:2;column-gap:.12in;column-rule:.5px solid #888}} .brief>div{{break-inside:avoid;margin-bottom:3px;padding-bottom:2px;border-bottom:.5px solid #bbb}}
.ft{{flex:none;margin-top:4px;display:flex;justify-content:space-between;align-items:center}}
.ft span,.ft a{{border:.5px solid #000;font:700 4.6pt Serif;letter-spacing:.09em;text-transform:uppercase;padding:1px 3px}}
.mast{{font-family:Fraktur;font-size:31pt;text-align:center;line-height:1;margin-bottom:2px}}
.dateline{{display:flex;justify-content:space-between;font:700 5pt Serif;letter-spacing:.07em;text-transform:uppercase;border-top:1.2px solid #000;border-bottom:.5px solid #000;padding:1.5px 0;margin-bottom:4px}}
.toc a{{display:flex;justify-content:space-between;border-bottom:.5px dotted #666;padding:1px 0;font-weight:600}}
.quote{{font:italic 600 12pt/1.2 Playfair;text-align:center;margin:4px 0 2px}}
.big{{font:900 17pt Playfair;text-align:center;line-height:1}}
.won{{font:italic 900 15pt/1.1 Playfair}}
.story{{font-size:6.6pt;line-height:1.32}} .story p{{margin-bottom:3px;text-indent:8px}} .story p:first-child{{text-indent:0}}
.aq>div{{display:flex;justify-content:space-between}} .aq{{border-top:.5px solid #000;margin-top:2px;padding-top:1.5px;font-size:5.4pt}}
.b60{{margin:4px 0 0}} .b60i{{padding:1px 0 1px 7px;text-indent:-7px;border-bottom:.5px dotted #888;font-size:6.1pt}} .b60i:before{{content:"■ ";font-size:4.5pt;vertical-align:1px}} .b60i:last-child{{border:none}}
.pn{{font:italic 4.9pt/1.25 Serif;color:#222;border-top:.5px solid #000;margin-top:3px;padding-top:1.5px}} .pn b{{font:700 4.6pt Serif;letter-spacing:.07em;text-transform:uppercase;font-style:normal}}
"""
PAGE_TOTAL = [0]
def run_head(): return f'<div class="rh"><span class="n">{esc(CFG["paper_name"])}</span><span class="d">{NOW:%A, %B %d, %Y}</span></div>'
def title(t, sub): return f'<div class="tt"><span class="t">{esc(t)}</span><span class="s">{sub}</span></div>'
def sec(t, via=""): return f'<div class="sec"><b>{esc(t)}</b><i>{esc(via)}</i></div>'
def chip(t): return f'<span class="chip">{esc(t)}</span>'
def qr_img(url): return f'<img class="qr" src="{qr_uri(url)}"/>' if url else ""
def link(url, inner): return f'<a href="{esc(url)}">{inner}</a>' if url else inner
def fdate(iso):
    try: return dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(TZ).strftime("%a, %b %d · %I:%M %p").replace(" 0", " ")
    except Exception: return iso[:10]

# ---------------- full stories ----------------
STORIES = []   # (item, paragraphs), in the order they were linked; each gets a page at the back
STORY_UA = {"User-Agent": "Mozilla/5.0 (X11; Linux aarch64) DailyTribune/1.0 (personal e-ink newspaper)"}

def full_story(it, max_words=950):
    """Article text as paragraphs, or None when the page has no usable text (paywall, video, blocked)."""
    import trafilatura
    r = requests.get(it["link"], headers=STORY_UA, timeout=20); r.raise_for_status()
    t = trafilatura.extract(r.text, include_comments=False, include_tables=False, favor_precision=True) or ""
    paras, n = [], 0
    for p in (p.strip() for p in t.split("\n")):
        w = len(p.split())
        if w < 6 or p.lower().startswith(("- published", "published", "image caption", "image source", "watch:", "read more", "baca juga")): continue
        paras.append(p); n += w
        if n >= max_words: break
    return paras if n >= 150 else None

def story(it):
    """(href, html) for a headline: a jump to its full-story page when the text could be fetched, else the web link."""
    k = next((i for i, (s, _) in enumerate(STORIES) if s is it or s["link"] == it["link"]), None)
    if k is None and it.get("link"):
        try: paras = full_story(it)
        except Exception as ex: print(f"[warn] full story {it['src']}: {str(ex)[:100]}", file=sys.stderr); paras = None
        if paras: STORIES.append((it, paras)); k = len(STORIES) - 1
    if k is None: return it.get("link", ""), ""
    return f"#s{k}", f'<div class="src" style="margin-top:1px"><a href="#s{k}">Full story, page @@S{k}@@ ›</a></div>'

def story_pages():
    out = []
    for k, (it, paras) in enumerate(STORIES):
        b = (run_head() + f'<div id="s{k}">{chip(it["src"])}</div><h1 style="font-size:12pt">{esc(it["title"])}</h1>'
             + (f'<div class="dek">{esc(clip(it["sum"], 200))}</div>' if it["sum"] else "")
             + f'<div class="cols story" lang="{"id" if it["src"] in ("Antara", "Antara Bali", "BBC Indonesia", "CNBC Indonesia") else "en"}">' + "".join(f'<p class="fit">{esc(p)}</p>' for p in paras) + "</div>"
             + f'<div class="it" style="border:none;margin-top:3px">{qr_img(it["link"])}<div class="cap">Continue reading or see photos at {esc(it["src"])}: scan the code. '
               f'Text fetched for personal reading.</div></div>')
        out.append((f"Story: {it['src']}", b))
    return out

def build_pages():
    got = {}
    cached = lambda label, fn, **kw: (lambda: remember(label, fn, **kw))   # sources that fall back to their last good result
    for name, fn in (("wx", cached("Weather", weather)), ("air", cached("Air quality", air)),("cal", calendar), ("sp", sports), ("ig", instagram), ("comic", cached("xkcd", xkcd)),
                     ("alm", almanac), ("mk", markets), ("bd", cached("Badminton", badminton, good=lambda v: v["champs"] or v["next"])), ("es", esports)):
        try: got[name] = fn()
        except Exception as ex: print(f"[warn] {name}: {ex}", file=sys.stderr); got[name] = None
    wx, events, sp, ig, comics, alm = (got[k] for k in ("wx", "cal", "sp", "ig", "comic", "alm"))
    news = interleave(rss(CFG["news_feeds"], 12), 14)
    tech = interleave(rss(CFG.get("niche_feeds", []), 10), 10)
    hnl = (remember("Hacker News", hn, 6) or []) if CFG.get("hacker_news") else []
    try: ideas = video_ideas([t["title"] for t in tech[:8]])
    except Exception as ex: print(f"[warn] ideas: {ex}", file=sys.stderr); ideas = None

    try: SB = scoreboards()
    except Exception: SB = []
    P = []   # (name, html)
    # ---- The World
    if len(news) > 3:
        lead = news[1]; ph = photo_uri(lead["img"], 600) if lead["img"] else None
        href, more = story(lead)
        top = (f'<div class="grid g2"><div>{chip(lead["src"])}<h2>{link(href, esc(lead["title"]))}</h2><div class="dek">{esc(clip(lead["sum"], 230))}</div>{more}'
               f'</div><div>{"<img class=photo src=" + chr(34) + ph + chr(34) + "/>" if ph else ""}</div></div>')
        cells = "".join(f'<div class="fit" style="break-inside:avoid;margin-bottom:4px;padding-bottom:3px;border-bottom:.5px solid #000"><div style="display:flex;gap:4px"><div style="flex:1">{chip(n["src"])}'
                        f'<h4>{link(n["link"], esc(clip(n["title"], 85)))}</h4><div>{esc(clip(n["sum"], 85))}</div></div>{qr_img(n["link"])}</div></div>' for n in news[2:10])
        P.append(("The World", run_head() + title("The World", "What is happening today,<br/>scan a code for the full story.") + top + sec("More headlines", "Via BBC · NPR") + f'<div class="brief">{cells}</div>'))
    # ---- Nusantara (Indonesia + Bali)
    ind = rss(CFG.get("indonesia_feeds", []), 8)
    if ind:
        by = lambda names: [i for i in ind if i["src"] in names]
        national = interleave(by(("BBC Indonesia", "Antara", "CNBC Indonesia")), 8)
        bali = interleave(by(("Antara Bali", "The Bali Sun")), 6)
        lead = next((n for n in national if n["img"]), national[0] if national else None)
        b = run_head() + title("Nusantara", "Kabar Indonesia dan Bali,<br/>untuk pagi ini.")
        if lead:
            ph = photo_uri(lead["img"], 500) if lead["img"] else None
            href, more = story(lead)
            b += (f'<div class="grid" style="grid-template-columns:{"1.4fr 1fr" if ph else "1fr"}"><div>{chip(lead["src"])}<h2>{link(href, esc(lead["title"]))}</h2>'
                  f'<div class="dek">{esc(clip(lead["sum"], 190))}</div>{more}</div>' + (f'<div><img class="photo" src="{ph}"/></div>' if ph else "") + "</div>")
        rest = [n for n in national if n is not lead][:4]
        b += sec("Indonesia", "Nasional") + '<div class="brief">' + "".join(f'<div class="fit">{chip(n["src"])}<h4>{link(n["link"], esc(clip(n["title"], 85)))}</h4></div>' for n in rest) + "</div>"
        b += sec("Bali", "Pulau Dewata") + "".join(f'<div class="it fit">{"<div style=flex:1>" + chip(n["src"]) + "<h4>" + link(n["link"], esc(clip(n["title"], 95))) + "</h4><div>" + esc(clip(n["sum"], 80)) + "</div></div>"}{qr_img(n["link"])}</div>' for n in bali[:4])
        P.append(("Nusantara", b))
    # ---- The Wire
    if tech or hnl:
        b = run_head() + title("The Wire", "What the world is talking about,<br/>and what your corner of it is building.")
        if hnl:
            b += sec("Trending on Hacker News", "Points") + "".join(
                f'<div class="num"><span class="k">{i+1}</span><span>{link(h["link"], "<b>" + esc(clip(h["title"], 78)) + "</b>")}</span><span class="st">{h["score"]} pts</span></div>' for i, h in enumerate(hnl[:6]))
        if tech:
            f0 = tech[0]; ph = photo_uri(f0["img"], 500) if f0["img"] else None
            b += sec("Your Beat", "Tech & creators")
            b += (f'<div class="grid" style="grid-template-columns:{"1fr 1.3fr" if ph else "1fr"}">' + (f'<div><img class="photo" src="{ph}"/><div class="cap"><b>Image</b> · {esc(f0["src"])}</div></div>' if ph else "")
                  + f'<div>{chip(f0["src"])}<h3>{link(story(f0)[0], esc(f0["title"]))}</h3><div>{esc(clip(f0["sum"], 260))}</div>{story(f0)[1]}</div></div>')
            b += sec("In Brief") + '<div class="brief">' + "".join(
                f'<div>{chip(n["src"])}<h4>{link(n["link"], esc(clip(n["title"], 80)))}</h4><div>{esc(clip(n["sum"], 110))}</div></div>' for n in tech[1:6]) + "</div>"
        P.append(("The Wire", b))
    # ---- Idea desk / studio
    if ig or ideas:
        b = run_head() + title("Idea Desk", "Built from today's news.<br/>Pick one, film the whoa.")
        if ig:
            b += sec(f"Instagram · @{ig['user']}", "Your numbers") + f'<div class="big">{ig["followers"]:,}</div><div style="text-align:center" class="src">followers</div>'
            b += "".join(f'<div class="row"><span>{esc(k)}</span><b>{v}</b></div>' for k, v in ig["metrics"])
        if ideas:
            b += sec("Video ideas for today", "Pick one") + "".join(f'<div class="num" style="grid-template-columns:1fr"><span>{esc(l)}</span></div>' for l in ideas)
        P.append(("Idea Desk", b))
    # ---- Markets
    mk = got.get("mk")
    if mk and (mk["stocks"] or mk["crypto"] or mk["fx"]):
        arrow = lambda c: ("▲ " if c >= 0 else "▼ ") + f"{abs(c):.2f}%"
        b = run_head() + title("The Markets", "Numbers worth a glance<br/>before coffee.")
        if mk["stocks"]:
            b += sec("Stocks & indices", "Last close") + "".join(f'<div class="num" style="grid-template-columns:1fr auto 52px"><span><b>{esc(l)}</b></span><span>{p:,.2f} <span class="src">{esc(cur)}</span></span><span class="st">{arrow(c)}</span></div>' for l, p, c, cur in mk["stocks"])
        if mk["crypto"]:
            b += sec("Crypto", "24 hours") + "".join(f'<div class="num" style="grid-template-columns:1fr auto 52px"><span><b>{esc(l)}</b></span><span>${u:,.0f} · Rp{i/1e6:,.1f}M</span><span class="st">{arrow(c)}</span></div>' for l, u, i, c in mk["crypto"])
        if mk["fx"]:
            b += sec(f"Currency · 1 unit in {mk['fx_base']}", "Exchange rates") + '<div class="brief">' + "".join(f'<div><b>{esc(c)}</b> <span style="float:right">{r:,.0f}</span></div>' for c, r in mk["fx"]) + "</div>"
        P.append(("The Markets", b))
    # ---- Courtside (badminton)
    bd = got.get("bd")
    if bd and (bd["champs"] or bd["next"] or bd["news"]):
        b = run_head() + title("Courtside", "Badminton: latest champions,<br/>what's next on the tour.")
        if bd["champs"]:
            b += sec("Latest champions", "BWF World Tour")
            for r in bd["champs"][:4]:
                evs = ["MS", "WS", "MD", "WD", "XD"]
                b += (f'<div class="box" style="padding:2px 4px"><div class="bt" style="text-align:left;margin-bottom:1px">{esc(r[0])}</div><div class="brief">'
                      + "".join(f'<div style="border:none;margin:0 0 1px;padding:0"><span class="src">{e}</span> <b>{esc(clip(v, 30))}</b></div>' for e, v in zip(evs, r[2:7])) + "</div></div>")
        if bd["next"]:
            b += sec("On the calendar", "Next up") + "".join(f'<div class="row"><b>{esc(n)}</b><span class="src">{esc(dr)}</span></div>' for d0, n, dr in bd["next"][:6])
        if bd["news"] and bd.get("news_is_badminton"):
            b += sec("Badminton news", "Antara") + "".join(
                f'<div class="it">{"<div style=flex:1><h4>" + link(n["link"], esc(clip(n["title"], 90))) + "</h4></div>"}{qr_img(n["link"])}</div>' for n in bd["news"][:3])
        b += '<div class="cap" style="margin-top:3px">★ Indonesian winner · Results: Wikipedia (CC BY-SA) · News: Antara</div>'
        P.append(("Courtside", b))
    # ---- Esports
    es = got.get("es")
    if es and any(k for k in es if not k.startswith("_")):
        b = run_head() + title("The Arena", "Esports: Valorant<br/>and Mobile Legends.")
        tm = lambda ts: dt.datetime.fromtimestamp(ts, TZ).strftime("%a %d · %H:%M")
        for game, d in es.items():
            if game.startswith("_"): continue
            b += sec(game, "Upcoming & results")
            if d["up"]:
                b += "".join(f'<div class="row fit"><span>{"<b>" if r["hot"] else ""}{esc(r["a"])} vs {esc(r["b"])}{"</b>" if r["hot"] else ""} <span class="src">{esc(clip(r["tour"], 26))}</span></span><span class="src">{esc(tm(r["ts"]))}</span></div>' for r in d["up"])
            if d["done"]:
                b += '<div class="src" style="margin-top:2px">Recent results</div>' + "".join(
                    f'<div class="row fit"><span>{"<b>" if int(r["sa"]) > int(r["sb"]) else ""}{esc(r["a"])}{"</b>" if int(r["sa"]) > int(r["sb"]) else ""} <b>{r["sa"]}–{r["sb"]}</b> {"<b>" if int(r["sb"]) > int(r["sa"]) else ""}{esc(r["b"])}{"</b>" if int(r["sb"]) > int(r["sa"]) else ""}</span><span class="src">{esc(clip(r["tour"], 24))}</span></div>' for r in d["done"])
            if not d["up"] and not d["done"]: b += "<i>No matches listed right now.</i>"
        if es.get("_mpl"):
            hl = [h.lower() for h in (CFG.get("esports") or {}).get("highlight", [])]
            b += sec(f"MPL ID Season {es['_mpl']['season']}", "Regular season") + '<div class="brief">' + "".join(
                f'<div style="display:flex;justify-content:space-between;margin:0;padding:.6px 0"><span><b>{esc(r)}</b> {"<b>" if any(h in t_.lower() for h in hl) else ""}{esc(clip(t_, 22))}{"</b>" if any(h in t_.lower() for h in hl) else ""}</span>'
                f'<span class="src">{esc(m)} · {esc(p)} pts</span></div>' for r, t_, m, p in es["_mpl"]["rows"]) + "</div>"
        if es.get("_news"):
            b += '<div class="fitgroup">' + sec("Valorant news", "VLR.gg") + "".join(f'<div class="it fit"><div style="flex:1"><h4>{link(n["link"], esc(clip(n["title"], 95)))}</h4></div></div>' for n in es["_news"][:3]) + "</div>"
        b += f'<div class="cap" style="margin-top:3px">Match data: Liquipedia (CC BY-SA 3.0) · times in {esc(CFG["timezone"])}</div>'
        P.append(("The Arena", b))
    # ---- Bleachers
    if sp:
        t = sp[0]
        b = run_head() + title("The Bleachers", f'{esc(t["label"])}<br/>{esc(t["record"])}')
        if t["news"]:
            n0 = t["news"][0]; ph = photo_uri(n0["img"], 500) if n0["img"] else None
            b += (f'<div class="grid" style="grid-template-columns:1.4fr 1fr"><div>{chip("Stadium news" if n0.get("mine") else "League news")}<h2>{esc(n0["h"])}</h2><div class="dek">{esc(clip(n0["d"], 200))}</div></div>'
                  + (f'<div><img class="photo" src="{ph}"/><div class="cap"><b>Photo</b> · ESPN</div></div>' if ph else "<div></div>") + "</div>")
        b += '<div class="grid e2" style="margin-top:4px">'
        b += f'<div class="box"><div class="bt">Last game</div><div class="won">{esc(t["last"])}</div></div>'
        b += f'<div class="box" style="background:#000;color:#fff"><div class="bt" style="border-color:#fff">Next game</div><div style="font:italic 900 11pt Playfair;line-height:1.05">{esc(t["next"])}</div><div>{esc(fdate(t["next_date"]))}</div></div></div>'
        b += '<div class="grid e2">'
        if t["table"]:
            b += f'<div>{sec(t["league"] + " playoff picture", "Seed order")}' + "".join(
                f'<div class="row"><span>{"<b>" if me else ""}{esc(a)}{"</b>" if me else ""}{" ◂" if me else ""}</span><b>{esc(r)}</b></div>' for a, r, me in t["table"]) + "</div>"
        if t["upcoming"]:
            b += f'<div class="vr">{sec("The road ahead", "Schedule")}' + "".join(
                f'<div class="row"><span><b>{esc(n)}</b></span><span class="src">{esc(fdate(d))}</span></div>' for n, d in t["upcoming"]) + "</div>"
        b += "</div>"
        for lg, games in SB:
            b += sec(f"{lg} scoreboard", "This week") + '<div class="brief">' + "".join(f'<div><b>{esc(g)}</b> <span class="src">{esc(d)}</span></div>' for g, d in games) + "</div>"
        P.append(("The Bleachers", b))
    # ---- Comics
    if comics:
        b = run_head() + title("Comics", "A few laughs<br/>with your coffee.")
        for c in comics[:2]:
            b += sec(c["title"], "xkcd") + (f'<img class="photo" style="filter:none;border:none;max-height:1.6in;width:auto;max-width:100%;margin:0 auto" src="{c["img"]}"/>' if c["img"] else "") + f'<div class="cap">{esc(clip(c["alt"], 130))}</div>'
        P.append(("Comics", b))
    # ---- Almanac
    if alm:
        SUN = (f'<div class="row" style="margin-top:4px"><span>Sunset today</span><b>{esc(wx["sunset"])}</b></div><div class="row"><span>High / Low</span><b>{wx["hi"]}° / {wx["lo"]}°</b></div>' if wx else "")
        b = run_head() + title("The Almanac", "Words, prompts<br/>and a little perspective.")
        if "word" in alm:
            b += f'<div class="grid e2"><div class="box"><div class="bt">Word of the day</div><h2 style="text-align:center">{esc(alm["word"][0])}</h2><div class="src" style="text-align:center">{esc(alm["word"][2])}</div><div>{esc(alm["word"][1])}</div></div>'
        else: b += '<div class="grid e2"><div></div>'
        b += f'<div class="box"><div class="bt">Today\'s prompt</div><div style="font:italic 700 8pt/1.2 Playfair">{esc(alm["prompt"])}</div>{SUN}</div></div>'
        if "horo" in alm: b += sec(f"Horoscope · {CFG['horoscope_sign']}", "For entertainment") + f'<div class="cols">{esc(alm["horo"])}</div>'
        if "otd" in alm: b += sec("On this day") + "".join(f'<div class="row"><b>{y}</b><span>{esc(t_)}</span></div>' for y, t_ in alm["otd"])
        if "quote" in alm: b += f'<div class="quote">“{esc(alm["quote"][0])}”</div><div style="text-align:center;font-variant:small-caps">— {esc(alm["quote"][1])}</div>'
        P.append(("Almanac", b))
    # ---- Day Ahead
    if events:
        b = run_head() + title("The Day Ahead", "Your schedule,<br/>at a glance.") + sec("Today", f"{NOW:%A}")
        b += "".join(f'<div class="num" style="grid-template-columns:42px 1fr"><b>{esc(w)}</b><span>{esc(s)}</span></div>' for w, s in events["today"]) or "<i>Nothing scheduled.</i>"
        if events["later"]: b += sec("Later this week") + "".join(f'<div class="row"><b>{esc(d)} · {esc(w)}</b><span>{esc(s)}</span></div>' for d, w, s in events["later"])
        P.insert(0, ("The Day Ahead", b))

    # ---- front page
    lead = news[0] if news else None
    front = (f'<div class="mast">{esc(CFG["paper_name"])}</div><div class="dateline"><span>{NOW:%A, %B %d, %Y}</span><span>Vol. I · No. {NOW.timetuple().tm_yday}</span><span>{esc(CFG["location"]["name"])}</span></div>')
    left = ""
    if lead:
        ph = photo_uri(lead["img"]) if lead["img"] else None
        href, more = story(lead)
        left = (f'{chip("Top story · " + lead["src"])}<h1>{link(href, esc(lead["title"]))}</h1>' + (f'<img class="photo" src="{ph}"/><div class="cap"><b>Photo</b> · {esc(lead["src"])}</div>' if ph else "")
                + f'<div class="dek" style="font-style:normal">{esc(clip(lead["sum"], 240 if more else 380))}</div>' + (more or f'<div class="src">{link(lead["link"], "Full story online ›")}</div>'))
    right = ""
    if wx:
        right += (f'<div class="box"><div class="bt">{esc(wx["city"])}</div><div style="display:flex;align-items:center;gap:6px"><span class="temp">{wx["now"]}°</span>'
                  f'<span>{esc(wx["desc"])}<br/>Hi {wx["hi"]}° / Lo {wx["lo"]}°<br/>Rain {wx["rain"]}%</span></div>'
                  '<div class="hrs">' + "".join(f'<div>{h}<span>{ic}</span>{t}°</div>' for h, t, ic in wx["hours"]) + "</div>"
                  + (f'<div class="aq"><div><span>Air quality</span><span><b>{aq["aqi"]}</b> {esc(aq["aqi_label"])}</span></div>'
                     f'<div><span>UV peak {aq["uv_peak"]}</span><span><b>{aq["uv"]}</b> {esc(aq["uv_label"])}</span></div></div>' if (aq := got.get("air")) else "")
                  + "</div>")
    toc = "".join(f'<a href="#p{i+2}"><span>{esc(n)}</span><span>{i+2}</span></a>' for i, (n, _) in enumerate(P))
    if STORIES: toc += f'<a href="#p{len(P)+2}"><span>Full stories</span><span>{len(P)+2}</span></a>'
    right += f'<div class="box toc"><div class="bt">Inside</div>{toc}</div>'
    also = news[10:13] + tech[7:10]
    alsoh = ('<div class="fitgroup">' + sec("Also today", "Tap or scan") + '<div class="brief">' + "".join(
        f'<div class="fit" style="display:flex;gap:4px">{"<div>" + chip(n["src"]) + "<h4>" + link(n["link"], esc(clip(n["title"], 80))) + "</h4></div>"}{qr_img(n["link"])}</div>' for n in also) + "</div></div>") if also else ""
    try: brief = briefing([n["title"] for n in news[:10]] + [n["title"] for n in (ind or [])[:6]] + [n["title"] for n in tech[:4]])
    except Exception as ex: print(f"[warn] briefing: {ex}", file=sys.stderr); brief = None
    briefh = (f'<div class="box b60"><div class="bt">Today in 60 seconds</div>' + "".join(f'<div class="b60i">{esc(l)}</div>' for l in brief) + "</div>") if brief else ""
    front += f'<div class="grid g2"><div>{left}</div><div class="vr">{right}</div></div>' + briefh + alsoh
    front += f'<div class="pn"><b>Printer\'s note</b> · {esc(printers_note())}</div>'
    print(f"[note] {printers_note()}", file=sys.stderr)
    pages = [("Front", front)] + P + story_pages()
    total = len(pages)
    out = []
    for i, (n, b) in enumerate(pages, 1):
        nxt = f'<a href="#p{i+1}">{esc(pages[i][0])} →</a>' if i < total else "<span style='border:none'></span>"
        out.append(f'<section class="page" id="p{i}"><div class="pb">{b}</div><div class="ft"><span>No. 1 · Printed at home</span><span style="border:none">{i} / {total}</span>{nxt}</div></section>')
    doc = "".join(out)
    for k in range(len(STORIES)): doc = doc.replace(f"@@S{k}@@", str(len(P) + 2 + k))   # story pages follow the sections
    return doc, total

def write_opds(outdir):
    """Backup delivery: an OPDS catalog KOReader can browse (Search > OPDS catalog). Links are relative to opds.xml."""
    stamp = NOW.strftime("%Y-%m-%dT%H:%M:%S%z"); stamp = stamp[:-2] + ":" + stamp[-2:]
    name = esc(CFG["paper_name"])
    def entry(eid, title_, href, summary):
        return (f'<entry><title>{esc(title_)}</title><id>urn:tribune:{eid}</id><updated>{stamp}</updated><author><name>{name}</name></author>'
                f'<summary>{esc(summary)}</summary>'
                f'<link rel="http://opds-spec.org/image" href="frontpage.png" type="image/png"/>'
                f'<link rel="http://opds-spec.org/image/thumbnail" href="frontpage.png" type="image/png"/>'
                f'<link rel="http://opds-spec.org/acquisition" href="{href}" type="application/pdf"/></entry>')
    entries = [entry("latest", f"{CFG['paper_name']} - today", "latest.pdf", f"Edition of {NOW:%A, %B %d, %Y}")]
    for f in sorted((x for x in os.listdir(outdir) if x.startswith("tribune-") and x.endswith(".pdf")), reverse=True):
        d = f[len("tribune-"):-4]
        entries.append(entry(d, f"{CFG['paper_name']} - {d}", f, f"Edition of {d}"))
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n<feed xmlns="http://www.w3.org/2005/Atom" xmlns:opds="http://opds-spec.org/2010/catalog">'
           f'<id>urn:tribune:catalog</id><title>{name}</title><updated>{stamp}</updated><author><name>{name}</name></author>'
           '<link rel="self" href="opds.xml" type="application/atom+xml;profile=opds-catalog;kind=acquisition"/>'
           '<link rel="start" href="opds.xml" type="application/atom+xml;profile=opds-catalog;kind=acquisition"/>'
           + "".join(entries) + "</feed>")
    open(os.path.join(outdir, "opds.xml"), "w", encoding="utf-8").write(xml)

def main():
    ensure_fonts()
    body, n = build_pages()
    outdir = os.path.join(HERE, "out"); os.makedirs(outdir, exist_ok=True)
    doc = f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>{esc(CFG["paper_name"])} {NOW:%Y-%m-%d}</title><style>{CSS}</style></head><body>{body}</body></html>'
    hp = os.path.join(HERE, "paper.html"); open(hp, "w", encoding="utf-8").write(doc)
    from playwright.sync_api import sync_playwright
    pdf = os.path.join(outdir, f"tribune-{NOW:%Y-%m-%d}.pdf")
    FIT_JS = """[...document.querySelectorAll('.pb')].map((pb, i) => {
        let k = 0;
        while (pb.scrollHeight - pb.clientHeight > 1) {
            const items = pb.querySelectorAll('.fit');
            if (!items.length) break;
            items[items.length - 1].remove(); k++;
        }
        pb.querySelectorAll('.fitgroup').forEach(g => { if (!g.querySelector('.fit')) g.remove(); });   // no heading without items
        return [i + 1, k];
    }).filter(x => x[1] > 0)"""
    with sync_playwright() as p:
        br = p.chromium.launch(); pg = br.new_page()
        pg.goto("file:///" + hp.replace("\\", "/")); pg.wait_for_timeout(800); pg.evaluate("document.fonts.ready")
        # Auto-fit: on a page that is too tall, drop its bottom-most optional item (class "fit") until it fits.
        cut = pg.evaluate(FIT_JS)
        for i, k in cut: print(f"[fit] page {i}: dropped {k} item(s) to fit", file=sys.stderr)
        bad = pg.evaluate("[...document.querySelectorAll('.pb')].map((e,i)=>[i+1,e.scrollHeight-e.clientHeight]).filter(x=>x[1]>1)")
        for i, d in bad: print(f"[OVERFLOW] page {i}: content is {d}px too tall", file=sys.stderr)
        pg.pdf(path=pdf, width=f"{PAGE_W}in", height=f"{PAGE_H}in", print_background=True, prefer_css_page_size=True); br.close()
    import shutil; shutil.copyfile(pdf, os.path.join(outdir, "latest.pdf"))
    # front page as a full-screen sleep-screen image (Paperwhite 11: 1236x1648)
    import pymupdf
    pix = pymupdf.open(pdf)[0].get_pixmap(dpi=300, colorspace=pymupdf.csGRAY)
    im = Image.frombytes("L", (pix.width, pix.height), pix.samples).resize((1236, 1648), Image.LANCZOS)
    im.save(os.path.join(outdir, "frontpage.png"), optimize=True)
    for f in sorted(x for x in os.listdir(outdir) if x.startswith("tribune-"))[:-8]: os.remove(os.path.join(outdir, f))
    write_opds(outdir)
    print("built", pdf, f"({n} pages, {os.path.getsize(pdf)//1024} KB)")

if __name__ == "__main__": main()
