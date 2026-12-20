#!/usr/bin/env python3
"""Designed newspaper PDF for a Kindle Paperwhite (6.8"). Pages are fixed: one section = one page."""
import base64, datetime as dt, hashlib, html, io, json, os, re, sys, time
import feedparser, qrcode, requests, yaml
from PIL import Image, ImageOps
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
_cfg_path = os.environ.get("TRIBUNE_CONFIG") or os.path.join(HERE, "config.yaml")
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
PAGE_W, PAGE_H = 1236, 1648      # px: Paperwhite 11th gen screen. The PDF page is this many CSS px, so design numbers are used as is

esc = lambda s: html.escape(s or "", quote=True)
def strip_tags(s): return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(s or ""))).strip()
def get(url, **kw):
    r = requests.get(url, headers=UA, timeout=20, **kw); r.raise_for_status(); return r
def clip(s, n): s = s.strip(); return s if len(s) <= n else s[:n].rsplit(" ", 1)[0] + "…"

def qr_uri(url, px=140):
    img = qrcode.make(url, box_size=4, border=1).convert("L")
    b = io.BytesIO(); img.save(b, "PNG"); return "data:image/png;base64," + base64.b64encode(b.getvalue()).decode()
def bigger(url):
    """BBC feeds link 240 px thumbnails; the same picture exists at 976 px."""
    return re.sub(r"/(ws|standard|news)/\d{3}/", r"/\1/976/", url) if url and "ichef.bbci.co.uk" in url else url

def photo_uri(url, w=700, art=False):
    """Download, grayscale, boost contrast for e-ink."""
    try:
        try: im = Image.open(io.BytesIO(get(bigger(url)).content)).convert("L")
        except Exception: im = Image.open(io.BytesIO(get(url).content)).convert("L")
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

# ---------------- more data ----------------
def almanac():
    """Word of the day, six 'on this day' events and a quote. Each part fails on its own."""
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
    def otd():
        ev = get(f"https://api.wikimedia.org/feed/v1/wikipedia/en/onthisday/events/{NOW:%m}/{NOW:%d}").json()["events"]
        ev = sorted(ev, key=lambda e: (len(e["text"]) > 120, -len(e.get("pages", []))))[:8]   # well-known events, short ones first
        return sorted([(e["year"], clip(e["text"], 120)) for e in ev])
    o = remember("On this day", otd)
    if o: a["otd"] = o
    return a

def briefing(heads):
    """'Today in 60 seconds': five short takeaways from the day's headlines. None without an AI key."""
    if not ai_provider()[1] or not heads: return None
    t = llm("You write the 'Today in 60 seconds' box of a morning newspaper for a reader in Bali, Indonesia. "
            "From these headlines, write exactly 5 bullet points covering the most important news, world first, then Indonesia, then tech. "
            "Each bullet is one plain factual sentence of at most 9 words (about 55 characters), no opinion, no emoji, no markdown. "
            "Output only the 5 lines, each starting with '- '.\n\n" + "\n".join(heads), 400)
    lines = [re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", l).replace("**", "").strip() for l in (t or "").splitlines()]
    lines = [clip(l, 70) for l in lines if len(l) > 15][:5]
    return lines if len(lines) >= 3 else None

def html_paras(body, max_words=700):
    """Readable paragraphs from a feed item's HTML (no images, buttons, or 'read more' links).
    Line breaks are kept, so poems stay poems: <pre> blocks and <br> become newlines, and a short stanza counts as a paragraph."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(body, "html.parser")
    for t in soup(["figure", "button", "svg", "script", "style", "hr", "picture", "iframe", "label"]): t.decompose()
    for br in soup.find_all("br"): br.replace_with("\n")
    tidy = lambda t: "\n".join(l for l in (re.sub(r"[ \t]+", " ", x).strip() for x in t.split("\n")) if l)
    out, n = [], 0
    for el in soup.find_all(["pre", "p", "h2", "h3", "blockquote", "li"]):
        if el.name == "pre": chunks = [tidy(c) for c in re.split(r"\n\s*\n", el.get_text())]
        else: chunks = [tidy(el.get_text(" ", strip=True))]
        for t in chunks:
            if not t or (len(t.split()) < 6 and "\n" not in t) or t.lower().startswith(("read more", "subscribe", "share ", "get the app", "forwarded this email", "view in browser", "unsubscribe", "this post is public", "watch on youtube", "★")): continue
            out.append(t); n += len(t.split())
        if n >= max_words: break
    return out

def subtitle(raw):
    t = re.sub(r"^(Listen|Watch|Read) now \| ", "", strip_tags(raw))
    return "" if len(re.sub(r"\W", "", t)) < 8 or re.match(r"(?i)(watch|listen|read) (on|now|and)", t) else t    # some feeds only have "..." or a "watch on YouTube" line

def substack():
    """The newest post of each configured Substack publication, from its public RSS feed; if there are fewer than three
    publications, their next-newest posts top the page up to three cards.
    Free posts carry their full text; paid posts only a preview (the feed ends with a 'Read more' link)."""
    per_pub = []
    for p in CFG.get("substack") or []:
        url = p["url"].rstrip("/")
        if not url.endswith("/feed"): url += "/feed"
        def one(p=p, url=url):
            d = feedparser.parse(get(url).content)
            if not d.entries: raise ValueError("no posts in feed")
            posts = []
            for e in d.entries[:3]:
                body = e.content[0].value if e.get("content") else e.get("summary", "")
                paid = bool(re.search(r"Read more\s*</a>\s*</p>\s*$", body.strip()))
                paras = html_paras(body)
                norm = lambda t: re.sub(r"\W+", " ", t).strip().lower()
                tn = norm(strip_tags(e.title))
                paras = [x for x in paras if not (len(norm(x)) < len(tn) + 60 and norm(x).startswith(tn))]
                when = dt.datetime(*e.published_parsed[:6]) if e.get("published_parsed") else NOW
                posts.append({"name": p.get("name") or strip_tags(d.feed.get("title", "Substack")), "title": strip_tags(e.title),
                              "sub": subtitle(e.get("summary", "")), "link": e.link, "date": f"{when:%b} {when.day}", "paid": paid,
                              "paras": paras, "words": sum(len(x.split()) for x in paras)})
            return posts
        v = remember(f"Substack {p.get('name') or url}", one)
        if isinstance(v, dict): v = [v]          # cache written by an older version
        if v: per_pub.append(v)
    out = [x[0] for x in per_pub]
    for i in (1, 2): out += [x[i] for x in per_pub if len(x) > i]
    return out[:3]

# ---------------- layout ----------------
# The PDF page is 1236 x 1648 CSS px, the Paperwhite's real screen size, so every number below is a screen pixel.
# Type scale: cover headline and page titles 84 · lead headline 60 · feature and section heading 44 · item headline 36 ·
# body 34 · labels, captions and footer 28 (nothing smaller). See "Design system" in the design file.
CSS = r"""
@font-face{font-family:Fraktur;src:url(fonts/Unifraktur.ttf)}
@font-face{font-family:Playfair;src:url(fonts/PlayfairDisplay.ttf);font-weight:400 900}
@font-face{font-family:Playfair;src:url(fonts/PlayfairDisplay-Italic.ttf);font-weight:400 900;font-style:italic}
@font-face{font-family:Serif;src:url(fonts/SourceSerif.ttf);font-weight:200 900}
@font-face{font-family:Serif;src:url(fonts/SourceSerif-Italic.ttf);font-weight:200 900;font-style:italic}
@page{size:1236px 1648px;margin:0}
*{box-sizing:border-box;margin:0;padding:0}
body{font:34px/1.28 Serif,serif;color:#000}
a{color:inherit;text-decoration:none}
.page{width:1236px;height:1648px;padding:51px 66px 60px;overflow:hidden;page-break-after:always;background:#fff;display:flex;flex-direction:column}
.pb{flex:1;min-height:0;overflow:hidden;display:flex;flex-direction:column}
.pb>*{flex:none}
/* header */
.rh{display:flex;justify-content:space-between;align-items:flex-end;padding-bottom:4px}
.rh .n{font:44px/1 Fraktur} .rh .d{font:700 28px/1.2 Serif;letter-spacing:1.2px;text-transform:uppercase}
.r5{height:5px;background:#000} .r4{height:4px;background:#000} .r3{height:3px;background:#000} .r2{height:2px;background:#000} .rg{height:2px;background:#999}
.tt{display:flex;justify-content:space-between;align-items:flex-end;padding:12px 0 10px;border-bottom:2px solid #000}
.tt .t{font:italic 900 84px/1 Playfair} .tt .s{font:italic 28px/1.2 Serif;color:#333}
/* text styles */
.chip{align-self:flex-start;display:inline-block;background:#000;color:#fff;font:700 28px/1.2 Serif;letter-spacing:2px;text-transform:uppercase;padding:5px 14px}
.lab{font:700 28px/1.2 Serif;letter-spacing:1.5px;text-transform:uppercase;color:#444}
.hl{font:900 60px/1.04 Playfair} .hf{font:900 44px/1.04 Playfair} .hs{font:700 44px/1 Playfair} .hi{font:700 36px/1.08 Playfair}
.dek{font:34px/1.28 Serif;color:#111} .cap{font:italic 28px/1.25 Serif;color:#333}
.more{font:700 28px/1.2 Serif;letter-spacing:1.5px;text-transform:uppercase}
.sh{display:flex;justify-content:space-between;align-items:flex-end;padding-bottom:6px;border-bottom:4px solid #000}
.sh i{font:italic 28px/1.2 Serif;color:#333}
.sec{padding-top:28px} .first{padding-top:20px}
.col{display:flex;flex-direction:column;gap:12px}
.ph{display:block;width:100%;object-fit:cover;background:#7a7a7a}
.qr{width:84px;height:84px;flex:none}
.g2{display:grid;grid-template-columns:1fr 1fr;column-gap:36px;align-items:start}
.it{padding:12px 0 14px;border-bottom:2px solid #999} .it:last-child{border-bottom:none}
.it .hi{margin-top:6px}
/* footer */
.ft{flex:none;display:flex;justify-content:space-between;align-items:center;padding-top:14px}
.ft .btn{border:2px solid #000;background:#fff;font:700 28px/1.2 Serif;letter-spacing:1.2px;text-transform:uppercase;padding:5px 14px}
.ft .pg{font:700 28px/1.2 Serif;letter-spacing:1.2px;color:#000}
.ft .note{font:italic 28px/1.2 Serif;color:#666}
.ft .note.alert{border:2px solid #000;color:#000;font-weight:700;font-style:normal;padding:5px 14px}
/* cover */
.cv{gap:16px}
.mast{font:129px/1 Fraktur;text-align:center}
.dl{display:flex;justify-content:space-between;border-top:5px solid #000;border-bottom:2px solid #000;padding:8px 0;font:700 28px/1.2 Serif;letter-spacing:1.2px;text-transform:uppercase}
.wx{display:flex;justify-content:space-between;align-items:center;background:#efefef;padding:10px 20px}
.wx .tp{font:900 68px/1 Playfair} .wx .cd{font:600 30px/1.2 Serif} .wx .aq{font:28px/1.2 Serif;text-align:right}
.lead{flex:1 1 0;min-height:0;display:flex;flex-direction:column;gap:12px}
.lead>*{flex:none} .lead>.ph{flex:1 1 0;min-height:0;height:0}
.lead>.cvbig{flex:1 1 0;min-height:0;overflow:hidden;display:flex;align-items:center;border-left:0;border-top:4px solid #000;border-bottom:4px solid #000;padding:12px 0;margin:6px 0}
.lead .h84{font:900 84px/1.04 Playfair} .lead .dek36{font:36px/1.28 Serif;color:#111}
/* page 2 */
.b60{border:4px solid #000;padding:16px 22px 20px;margin:20px 0 6px}
.b60 .bt{font:700 32px/1.2 Serif;letter-spacing:4px;text-align:center;text-transform:uppercase;border-bottom:2px solid #000;padding-bottom:12px}
.b60 p{font:40px/1.25 Serif;padding-left:36px;text-indent:-36px;margin-top:12px} .b60 p:before{content:"\25AA  "}
.ixh{font:italic 900 72px/1 Playfair;padding:22px 0 14px;border-bottom:2px solid #000}
.ix{display:flex;align-items:center;gap:24px;padding:17px 0;border-bottom:2px solid #999}
.ix .no{width:80px;text-align:right;font:900 52px/1 Playfair} .ix .nm{font:700 42px/1.1 Playfair}
.ix .ds{margin-left:auto;font:italic 28px/1.25 Serif;color:#333;text-align:right}
/* world */
.card{display:flex;flex-direction:column;gap:10px;margin-bottom:24px} .card .row{display:flex;justify-content:space-between;align-items:center}
.cards{padding-top:16px}
.dekbig{font:italic 400 44px/1.22 Playfair;border-left:6px solid #000;padding:6px 0 6px 24px;margin:8px 0;color:#111}
/* nusantara */
.colh{display:flex;justify-content:space-between;align-items:flex-end;padding-bottom:6px;border-bottom:4px solid #000}
.colh b{font:700 44px/1 Playfair} .colh i{font:italic 28px/1.2 Serif;color:#333}
/* wire */
.hn{display:flex;align-items:center;gap:20px;padding:8px 0;border-bottom:2px solid #999}
.hn .rk{width:50px;text-align:right;font:900 52px/1 Playfair} .hn .tl{flex:1;font:600 36px/1.15 Serif} .hn .pt{width:150px;text-align:right;font:700 28px/1.2 Serif;color:#444}
.feat{display:flex;gap:28px;align-items:flex-start;padding-top:6px} .feat .ph{width:420px;height:340px;flex:none}
/* markets */
.hero{display:flex;justify-content:space-between;align-items:center;background:#efefef;padding:26px 30px}
.hero .v{font:900 140px/1 Playfair} .hero .r{display:flex;flex-direction:column;gap:8px;align-items:flex-end;font:600 34px/1.2 Serif}
.tiles{display:grid;grid-template-columns:1fr 1fr;column-gap:36px;row-gap:40px;padding-top:40px}
.tile{border-top:4px solid #000;display:flex;flex-direction:column;gap:4px}
.tile .v{font:900 100px/1 Playfair} .tile .c{font:700 46px/1.2 Serif}
.mv{display:grid;grid-template-columns:1fr 300px 230px;gap:20px;align-items:center;padding:18px 0;border-bottom:2px solid #999;font:42px/1.2 Serif}
.mv b{font-weight:600} .mv .p{text-align:right} .mv .c{text-align:right;font-weight:700}
/* substack */
.post{display:flex;gap:28px;align-items:flex-start;padding:28px 0;border-bottom:3px solid #000}
.post .tx{flex:1;display:flex;flex-direction:column;gap:12px} .post .meta{display:flex;gap:16px;align-items:center;font:italic 28px/1.2 Serif;color:#444}
/* comics */
.strip{padding:22px 0 14px;display:flex;flex-direction:column;gap:12px;border-bottom:3px solid #000} .strip:last-child{border-bottom:none}
.strip .sh2{display:flex;justify-content:space-between;align-items:flex-end} .strip .sh2 i{font:italic 28px/1.2 Serif;color:#333}
.comic{display:flex;justify-content:center} .comic img{display:block;height:440px;width:auto;max-width:100%;object-fit:contain;border:2px solid #000}
/* almanac */
.word{background:#efefef;padding:22px 28px 24px;display:flex;flex-direction:column;gap:6px}
.word .w{font:900 100px/1 Playfair} .word .pr{font:italic 32px/1.2 Serif;color:#333} .word .df{font:34px/1.28 Serif;color:#111}
.otd{display:flex;gap:22px;align-items:flex-start;padding:12px 0;border-bottom:2px solid #999} .otd:last-child{border-bottom:none}
.otd .y{width:120px;text-align:right;font:900 46px/1.1 Playfair;flex:none} .otd .e{font:36px/1.25 Serif;color:#111}
.quote{padding-top:30px;text-align:center} .quote q{display:block;quotes:none;font:italic 60px/1.12 Playfair} .quote q:before{content:"\201C"} .quote q:after{content:"\201D"}
.quote .by{font:700 28px/1.2 Serif;letter-spacing:2.5px;color:#444;margin-top:8px;text-transform:uppercase}
/* day ahead */
.day{display:flex;gap:24px;padding:14px 0;border-bottom:2px solid #999;font:36px/1.2 Serif} .day b{width:200px;flex:none}
/* story pages */
.sthead{display:flex;flex-direction:column;gap:12px;padding:20px 0 16px;border-bottom:2px solid #000} .sthead .dek{font-style:italic;color:#333}
.art{padding-top:20px} .art p{font:34px/1.34 Serif;margin-bottom:16px;white-space:pre-line}
.cont{display:flex;gap:22px;align-items:center;padding-top:26px} .cont .qr{width:110px;height:110px} .cont .cap{font-size:30px}
"""

def short_note():
    """(text, alert) for the cover footer: when it was printed, and whether every source was fresh."""
    bad = [k for k, v in SRC.items() if v[0] != "ok"]
    if not bad: return f"Printed {NOW:%H:%M} · all sources fresh", False
    return f"Printed {NOW:%H:%M} · {len(bad)} source{'s' if len(bad) > 1 else ''} out of date", True

def printers_note():
    """Long version, for the build log: which sources were not fresh."""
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
    else:
        parts.append(f"{fresh} of {len(SRC)} sources fresh")
        if stale: parts.append(f"earlier data (up to {max(SRC[k][1] for k in stale):.0f}h old): {names(stale)}")
        if failed: parts.append("missing: " + names(failed))
    return " · ".join(parts) + "."

DATE_LINE = f"{NOW:%A, %b} {NOW.day}, {NOW.year}"
def head(title_=None, sub=""):
    h = f'<div class="rh"><span class="n">{esc(CFG["paper_name"])}</span><span class="d">{DATE_LINE}</span></div><div class="r5"></div>'
    if title_: h += f'<div class="tt"><span class="t">{esc(title_)}</span><span class="s">{esc(sub)}</span></div>'
    return h
def sh(t, hint=""): return f'<div class="sh"><b class="hs">{esc(t)}</b><i>{esc(hint)}</i></div>'
def chip(t): return f'<span class="chip">{esc(t)}</span>'
def lab(t): return f'<span class="lab">{esc(t)}</span>'
def qr_img(url, px=84): return f'<img class="qr" style="width:{px}px;height:{px}px" src="{qr_uri(url)}"/>' if url else ""
def link(url, inner): return f'<a href="{esc(url)}">{inner}</a>' if url else inner
def photo(url, h, w=1200, width=None, grow=0):
    """h = height in px (0 = let CSS decide); grow = how many px more layout.js may add when the page has spare room."""
    uri = photo_uri(url, w) if url else None
    if not uri: return ""
    st = (f"height:{h}px" if h else "") + (f";width:{width}px;flex:none" if width else "")
    return f'<img class="ph" style="{st}"' + (f' data-max="{h + grow}"' if grow else "") + f' src="{uri}"/>'

# ---------------- full stories ----------------
STORIES = []   # (item, paragraphs), in the order they were linked; each gets a page after the sections
STORY_UA = {"User-Agent": "Mozilla/5.0 (X11; Linux aarch64) DailyTribune/1.0 (personal e-ink newspaper)"}

def full_story(it, max_words=400):
    """Article text as paragraphs, or None when the page has no usable text (paywall, video, blocked)."""
    import trafilatura
    r = requests.get(it["link"], headers=STORY_UA, timeout=20); r.raise_for_status()
    if not it.get("img"):
        m = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)', r.text)
        if m: it["img"] = html.unescape(m.group(1))
    t = trafilatura.extract(r.text, include_comments=False, include_tables=False, favor_precision=True) or ""
    paras, n = [], 0
    title = it["title"].lower().strip(" .…")
    for p in (p.strip() for p in t.split("\n")):
        w = len(p.split())
        if w < 6 or p.startswith("- ") or p.lower().startswith(("published", "image caption", "image source", "watch:", "read more", "baca juga")): continue
        if title[:40] and p.lower().startswith(title[:40]): continue   # the headline repeated as the first line
        paras.append(re.sub(r",\s*external(?=[\s,.;:])", "", p)); n += w
        if n >= max_words: break
    return paras if n >= 150 else None

def story(it, paras=None):
    """(href, 'full story' line) for a headline: a jump to its page at the back when the text is available, else the web link."""
    k = next((i for i, (s, _) in enumerate(STORIES) if s["link"] == it["link"]), None)
    if k is None and it.get("link"):
        if paras is None:
            try: paras = full_story(it)
            except Exception as ex: print(f"[warn] full story {it['src']}: {str(ex)[:100]}", file=sys.stderr)
        if paras: STORIES.append((it, paras)); k = len(STORIES) - 1
    if k is None:
        return it.get("link", ""), (f'<div class="more">{link(it.get("link"), "Full story online ›")}</div>' if it.get("link") else "")
    return f"#s{k}", f'<div class="more"><a href="#s{k}">Full story, page @@S{k}@@ ›</a></div>'

def story_pages():
    out = []
    for k, (it, paras) in enumerate(STORIES):
        b = (f'<div class="rh"><span class="n">{esc(CFG["paper_name"])}</span><span class="d">Full story · {NOW:%a}, {NOW:%b} {NOW.day}</span></div><div class="r5"></div>'
             f'<div class="sthead" id="s{k}">{chip(it["src"])}<div class="hl">{esc(it["title"])}</div>'
             + (f'<div class="dek">{esc(clip(it["sum"], 160))}</div>' if it.get("sum") else "") + '</div>'
             '<div class="art">' + "".join(f"<p>{esc(p)}</p>" for p in paras) + '</div>'
             f'<div class="cont">{qr_img(it["link"], 110)}<div class="cap">Read it online or see more: scan the code. Text from {esc(it["src"])}, for personal reading.</div></div>')
        out.append((f"Story: {it['src']}", b, "FULL STORIES" if k == 0 else "NEXT STORY", "PREV STORY"))
    return out

def lead_visual(it, photo_h, grow, big=300):
    """The picture when the story has one (plus its summary); otherwise the summary set large, so the page keeps its weight."""
    ph = photo(it["img"], photo_h, grow=grow)
    if ph: return ph + f'<div class="dek">{esc(clip(it["sum"], 150))}</div>'
    return f'<div class="dekbig">{esc(clip(it["sum"], big))}</div>'

# ---------------- number formatting for the markets page ----------------
def fmt_price(label, price, cur):
    if re.search(r"IHSG|S&P|Nasdaq|Dow|Nikkei|FTSE|Index", label, re.I): return f"{price:,.1f}"
    sym = {"USD": "$", "IDR": "Rp", "EUR": "€", "GBP": "£", "SGD": "S$", "AUD": "A$", "JPY": "¥"}.get(cur, "")
    return f"{sym}{price:,.0f}" if price >= 1000 else f"{sym}{price:,.2f}"
arrow = lambda c: ("▲ " if c >= 0 else "▼ ") + f"{abs(c):.2f}%"

# ---------------- page sections ----------------
def sec_world(news):
    if len(news) < 3: return None
    lead = next((n for n in news[:5] if n["img"]), news[0]); href, more = story(lead)
    news = [n for n in news if n is not lead]
    card = lambda n: (f'<div class="card fit"><div class="r3"></div><div class="row">{lab(n["src"])}{qr_img(n["link"])}</div>'
                      f'<div class="hi">{link(n["link"], esc(clip(n["title"], 82)))}</div></div>')
    return (f'<div class="first col">{chip(lead["src"])}<div class="hl">{link(href, esc(lead["title"]))}</div>{lead_visual(lead, 290, 240, 320)}{more}</div>'
            f'<div class="sec">{sh("More headlines", "Scan a code to read online")}<div class="g2 cards">{"".join(card(n) for n in news[:8])}</div></div>')

def sec_nusantara(ind):
    if not ind: return None
    by = lambda names: [i for i in ind if i["src"] in names]
    national = interleave(by(("BBC Indonesia", "Antara", "CNBC Indonesia")), 8)
    bali = interleave(by(("Antara Bali", "The Bali Sun")), 6)
    lead = next((n for n in national if n["img"]), national[0] if national else None)
    b = ""
    if lead:
        href, more = story(lead)
        b += (f'<div class="first col">{chip(lead["src"])}<div class="hl">{link(href, esc(lead["title"]))}</div>{lead_visual(lead, 210, 210, 260)}{more}</div>')
    item = lambda n: f'<div class="it fit">{lab(n["src"])}<div class="hi">{link(n["link"], esc(clip(n["title"], 90)))}</div></div>'
    rest = [n for n in national if n is not lead][:5]
    colh = lambda t, s: f'<div class="colh"><b>{t}</b><i>{s}</i></div>'
    b += (f'<div class="g2 sec"><div>{colh("Indonesia", "Nasional")}{"".join(item(n) for n in rest)}</div>'
          f'<div>{colh("Bali", "Pulau Dewata")}{"".join(item(n) for n in bali[:5])}</div></div>')
    return b

def sec_wire(tech, hnl):
    if not tech and not hnl: return None
    b = ""
    if hnl:
        rows = "".join(f'<div class="hn fit"><span class="rk">{i + 1}</span><span class="tl">{link(h["link"], esc(clip(h["title"], 70)))}</span><span class="pt">{h["score"]:,} pts</span></div>' for i, h in enumerate(hnl[:8]))
        b += f'<div class="first">{sh("Trending on Hacker News", "Points")}{rows}</div>'
    if tech:
        f0 = next((t for t in tech[:5] if t["img"]), tech[0]); href, more = story(f0); tech = [t for t in tech if t is not f0]
        b += (f'<div class="sec">{sh("Your Beat", "Tech and creators")}<div class="feat">{photo(f0["img"], 340, 500, 420, grow=120)}'
              f'<div class="col">{chip(f0["src"])}<div class="hf">{link(href, esc(clip(f0["title"], 90)))}</div><div class="dek">{esc(clip(f0["sum"], 110))}</div>{more}</div></div></div>')
        items = "".join(f'<div class="it fit">{lab(n["src"])}<div class="hi">{link(n["link"], esc(clip(n["title"], 70)))}</div></div>' for n in tech[:7])
        b += f'<div class="sec">{sh("In brief")}<div class="g2">{items}</div></div>'
    return b

def sec_markets(mk):
    if not mk or not (mk["stocks"] or mk["crypto"] or mk["fx"]): return None
    M = CFG.get("markets") or {}
    pool = [(l, p, c, cur) for l, p, c, cur in mk["stocks"]] + [(l, u, c, "USD") for l, u, i, c in mk["crypto"]]
    want = M.get("tiles") or [l for l, *_ in pool[:4]]
    tiles = [next((x for x in pool if x[0] == w), None) for w in want]
    tiles = [t for t in tiles if t][:4]
    movers = sorted((x for x in pool if x not in tiles), key=lambda x: -abs(x[2]))[:3]
    b = ""
    if mk["fx"]:
        side = list(mk["fx"][1:4])
        sym = {"SGD": "S$", "AUD": "A$", "EUR": "€", "GBP": "£", "USD": "US$", "JPY": "¥", "MYR": "RM", "CNY": "CN¥"}
        base = "Rp" if mk.get("fx_base") == "IDR" else mk.get("fx_base", "")
        c0, r0 = mk["fx"][0]
        b += (f'<div class="hero"><div><div class="lab">Rupiah · {sym.get(c0, c0)}1 =</div><div class="v">{base}{r0:,.0f}</div></div>'
              f'<div class="r">{"".join(f"<span>{sym.get(c, c)}1 = {base}{r:,.0f}</span>" for c, r in side)}</div></div>')
    if tiles:
        b += '<div class="tiles">' + "".join(f'<div class="tile"><span class="lab">{esc(l)}</span><div class="v">{esc(fmt_price(l, p, cur))}</div><div class="c">{arrow(c)}</div></div>' for l, p, c, cur in tiles) + "</div>"
    if movers:
        rows = "".join(f'<div class="mv fit"><b>{esc(l)}</b><span class="p">{esc(fmt_price(l, p, cur))}</span><span class="c">{arrow(c)}</span></div>' for l, p, c, cur in movers)
        b += f'<div class="sec fitgroup" style="padding-top:48px">{sh("Also moving", "Biggest moves of the day")}{rows}<div class="cap" style="padding-top:10px">Last close. Change is against the previous close.</div></div>'
    return b

def sec_substack(posts):
    if not posts: return None
    b = ""
    n_show = min(3, len(posts)); excerpt = {1: 460, 2: 340}.get(n_show, 260)      # layout.js shortens them if the page is too tall
    for p in posts[:3]:
        free = not p["paid"] and p["words"] >= 20     # a poem is short but it is the whole post
        it = {"src": p["name"], "title": p["title"], "sum": p["sub"], "link": p["link"]}
        if free: href, more = story(it, p["paras"])
        else: href, more = p["link"], '<div class="more">Preview only · scan to read</div>'
        meta = f'{p["date"]}' + (f' · {max(1, round(p["words"] / 220))} min' if free else "") + (" · Free" if free else " · Paid")
        ex = p["sub"]
        if len(ex) < excerpt * 0.6 and p["paras"]: ex = (ex + " " if ex else "") + p["paras"][0].replace("\n", " ")    # short subtitle: add the opening
        b += (f'<div class="post fit"><div class="tx"><div class="meta">{chip(p["name"])}<span>{esc(meta)}</span></div>'
              f'<div class="hl" style="font-size:56px">{link(href, esc(clip(p["title"], 95)))}</div><div class="dek trim">{esc(clip(ex, excerpt))}</div>{more}</div>{qr_img(p["link"], 110)}</div>')
    return b + '<div class="cap" style="padding-top:14px">Free posts continue on their own page. Paid posts show a preview.</div>'

def sec_comics(comics):
    if not comics: return None
    return "".join(f'<div class="strip fit"><div class="sh2"><b class="hs">{esc(c["title"])}</b><i>xkcd</i></div>'
                   f'<div class="comic"><img data-max="520" src="{c["img"]}"/></div><div class="cap" style="font-size:30px">{esc(clip(c["alt"], 130))}</div></div>' for c in comics[:3])

def sec_almanac(alm):
    if not alm: return None
    b = ""
    if "word" in alm:
        w = alm["word"]
        b += f'<div class="word"><span class="lab">Word of the day</span><div class="w">{esc(w[0])}</div><div class="pr">{esc(w[2])}</div><div class="df">{esc(w[1])}</div></div>'
    if "otd" in alm:
        rows = "".join(f'<div class="otd fit"><span class="y">{y}</span><span class="e">{esc(t)}</span></div>' for y, t in alm["otd"])
        b += f'<div class="sec">{sh("On this day")}{rows}</div>'
    if "quote" in alm:
        b += f'<div class="quote"><q>{esc(alm["quote"][0])}</q><div class="by">— {esc(alm["quote"][1])}</div></div>'
    return b

def sec_day(events):
    if not events: return None
    rows = "".join(f'<div class="day fit"><b>{esc(w)}</b><span>{esc(s)}</span></div>' for w, s in events["today"]) or '<div class="cap">Nothing scheduled.</div>'
    b = f'<div class="first">{sh("Today", f"{NOW:%A}")}{rows}</div>'
    if events["later"]:
        b += f'<div class="sec">{sh("Later this week")}' + "".join(f'<div class="day fit"><b>{esc(d)} · {esc(w)}</b><span>{esc(s)}</span></div>' for d, w, s in events["later"]) + '</div>'
    return b

# ---------------- the paper ----------------
def build_pages():
    cached = lambda label, fn, **kw: (lambda: remember(label, fn, **kw))   # sources that fall back to their last good result
    got = {}
    for name, fn in (("wx", cached("Weather", weather)), ("air", cached("Air quality", air)), ("cal", calendar), ("comic", cached("xkcd", xkcd)),
                     ("alm", almanac), ("mk", markets), ("sub", substack)):
        try: got[name] = fn()
        except Exception as ex: print(f"[warn] {name}: {ex}", file=sys.stderr); got[name] = None
    wx, aq = got["wx"], got.get("air")
    news = interleave(rss(CFG["news_feeds"], 12), 14)
    tech = interleave(rss(CFG.get("niche_feeds", []), 10), 10)
    hnl = (remember("Hacker News", hn, 8) or []) if CFG.get("hacker_news") else []
    ind = rss(CFG.get("indonesia_feeds", []), 8)
    lead = next((n for n in news[:3] if n["img"]), news[0] if news else None)
    pool = [n for n in news if n is not lead]
    if lead: story(lead)      # first, so the cover's story is the first full-story page

    # sections after the cover and page 2: (name, title, subtitle, index line, button label, html)
    S = []
    def add(name, sub, desc, label, html_):
        if html_: S.append((name, name, sub, desc, label, html_))
    add("The Day Ahead", "Your schedule, at a glance", "Today and the week", "DAY AHEAD", sec_day(got["cal"]))
    add("The World", "What is happening today", "Top headlines from BBC and NPR", "THE WORLD", sec_world(pool))
    add("Nusantara", "Kabar Indonesia dan Bali", "Indonesia and Bali news", "NUSANTARA", sec_nusantara(ind))
    add("The Wire", "Tech, and what the internet is reading", "Tech, and what the internet is reading", "THE WIRE", sec_wire(tech, hnl))
    add("The Markets", "The numbers worth a glance", "Stocks, gold, crypto and the rupiah", "MARKETS", sec_markets(got["mk"]))
    add("Substack", "Fresh from the newsletters you follow", "Newsletters you follow", "SUBSTACK", sec_substack(got["sub"]))
    add("Comics", "A few laughs with your coffee", "A few laughs with your coffee", "COMICS", sec_comics(got["comic"]))
    add("The Almanac", "Words, history and a quote", "Word of the day, this day in history", "ALMANAC", sec_almanac(got["alm"]))
    SP = story_pages()
    first_story = len(S) + 3

    # cover (page 1)
    cover = (f'<div class="mast">{esc(CFG["paper_name"])}</div><div class="dl"><span>{DATE_LINE}</span><span>Vol. I · No. {NOW.timetuple().tm_yday}</span>'
             f'<span>{esc(CFG["location"]["name"])}</span></div>')
    if wx:
        air_html = f'<div class="aq">Air {aq["aqi"]} · {esc(aq["aqi_label"])}<br/>UV {aq["uv"]} · {esc(aq["uv_label"])}</div>' if aq else ""
        cover += f'<div class="wx"><span class="tp">{wx["now"]}°</span><span class="cd">{esc(wx["desc"])} · Rain {wx["rain"]}%<br/>Hi {wx["hi"]}° · Lo {wx["lo"]}°</span>{air_html}</div>'
    if lead:
        href, more = story(lead)
        cover += (f'<div class="lead">{chip("Top story · " + lead["src"])}<div class="h84">{link(href, esc(lead["title"]))}</div>{photo(lead["img"], 0, 1200) or '<div class="dekbig cvbig">' + esc(clip(lead["sum"], 380)) + '</div>'}'
                  + (f'<div class="dek36">{esc(clip(lead["sum"], 200))}</div>' if lead["img"] else "") + f'{more}</div>')

    # page 2: Today in 60 seconds + Inside
    try: brief = briefing([n["title"] for n in news[:10]] + [n["title"] for n in ind[:6]] + [n["title"] for n in tech[:4]])
    except Exception as ex: print(f"[warn] briefing: {ex}", file=sys.stderr); brief = None
    rows = [(i + 3, s[1], s[3]) for i, s in enumerate(S)] + ([(first_story, "Full stories", "The day's lead stories, with the text")] if SP else [])
    inside = head()
    if brief: inside += '<div class="b60"><div class="bt">Today in 60 seconds</div>' + "".join(f"<p>{esc(l)}</p>" for l in brief) + "</div>"
    inside += '<div class="ixh">Inside</div>' + "".join(f'<a class="ix" href="#p{n}"><span class="no">{n}</span><span class="nm">{esc(t)}</span><span class="ds">{esc(d)}</span></a>' for n, t, d in rows)

    # (name, html, label when it is the next page, label when it is the previous page)
    pages = [("Front", f'<div class="pb cv">{cover}</div>', "FRONT", "FRONT"), ("Inside", f'<div class="pb">{inside}</div>', "TODAY & INSIDE", "INSIDE")]
    for name, title_, sub, desc, label, html_ in S:
        pages.append((name, f'<div class="pb{" loose" if name == "The Day Ahead" else ""}">{head(title_, sub)}{html_}</div>', label, label))
    pages += [(n, f'<div class="pb">{h}</div>', nl, pl) for n, h, nl, pl in SP]

    total = len(pages)
    note, alert = short_note()
    print(f"[note] {printers_note()}", file=sys.stderr)
    out = []
    for i, (name, body, _, _) in enumerate(pages, 1):
        prev = (f'<span class="note{" alert" if alert else ""}">{esc(note)}</span>' if i == 1
                else f'<a class="btn" href="#p{i - 1}">← {esc(pages[i - 2][3])}</a>')
        nxt = f'<a class="btn" href="#p{i + 1}">{esc(pages[i][2])} →</a>' if i < total else "<span></span>"
        out.append(f'<section class="page" id="p{i}">{body}<div class="ft">{prev}<span class="pg">{i} / {total}</span>{nxt}</div></section>')
    doc = "".join(out)
    for k in range(len(STORIES)): doc = doc.replace(f"@@S{k}@@", str(first_story + k))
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

def render_pdf(html_path, pdf_path, measure=False):
    """Lay the pages out in headless Chromium (layout.js: fit, fill, grow) and print the PDF.
    Returns (layout log per page, overflowing pages, measurements or None)."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        br = p.chromium.launch(); pg = br.new_page()
        pg.goto("file:///" + html_path.replace("\\", "/")); pg.wait_for_timeout(800); pg.evaluate("document.fonts.ready")
        pg.add_script_tag(path=os.path.join(HERE, "layout.js"))
        log = pg.evaluate("TribuneLayout.run()")
        bad = pg.evaluate("TribuneLayout.overflow()")
        extra = {"pages": pg.evaluate("TribuneLayout.measure()"), "cover": pg.evaluate("TribuneLayout.coverGeometry()")} if measure else None
        pg.pdf(path=pdf_path, width=f"{PAGE_W}px", height=f"{PAGE_H}px", print_background=True, prefer_css_page_size=True); br.close()
    return log, bad, extra

def document_html(body):
    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>{esc(CFG["paper_name"])} {NOW:%Y-%m-%d}</title>'
            f'<style>{CSS}</style></head><body>{body}</body></html>')

def main():
    ensure_fonts()
    body, n = build_pages()
    outdir = os.path.join(HERE, "out"); os.makedirs(outdir, exist_ok=True)
    hp = os.path.join(HERE, "paper.html"); open(hp, "w", encoding="utf-8").write(document_html(body))
    pdf = os.path.join(outdir, f"tribune-{NOW:%Y-%m-%d}.pdf")
    log, bad, _ = render_pdf(hp, pdf)
    for r in log:
        if r["dropped"]: print(f"[fit] page {r['page']}: dropped {r['dropped']} item(s) to fit", file=sys.stderr)
        if r["trimmed"]: print(f"[trim] page {r['page']}: shortened excerpts {r['trimmed']}x to fit", file=sys.stderr)
        if r["story"] and r["story"]["cut"]: print(f"[story] page {r['page']}: showed {r['story']['shown']} of {r['story']['total']} paragraphs, last one cut", file=sys.stderr)
    for i, d in bad: print(f"[OVERFLOW] page {i}: content is {d}px too tall", file=sys.stderr)
    import shutil; shutil.copyfile(pdf, os.path.join(outdir, "latest.pdf"))
    # front page as a full-screen sleep-screen image (Paperwhite 11: 1236x1648)
    import pymupdf
    pix = pymupdf.open(pdf)[0].get_pixmap(dpi=192, colorspace=pymupdf.csGRAY)   # 2x of the 1236 px page, then reduced
    im = Image.frombytes("L", (pix.width, pix.height), pix.samples).resize((1236, 1648), Image.LANCZOS)
    im.save(os.path.join(outdir, "frontpage.png"), optimize=True)
    for f in sorted(x for x in os.listdir(outdir) if x.startswith("tribune-"))[:-8]: os.remove(os.path.join(outdir, f))
    write_opds(outdir)
    print("built", pdf, f"({n} pages, {os.path.getsize(pdf)//1024} KB)")

if __name__ == "__main__": main()
