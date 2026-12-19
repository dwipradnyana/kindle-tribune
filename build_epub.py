#!/usr/bin/env python3
"""Builds a daily newspaper EPUB for a Kindle (KOReader). Each section fails soft."""
import base64, datetime as dt, hashlib, html, io, json, os, re, sys, uuid, zipfile
import feedparser, qrcode, requests, yaml
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = yaml.safe_load(open(os.path.join(HERE, "config.yaml"), encoding="utf-8"))
if os.environ.get("ANTHROPIC_API_KEY"):
    CFG["anthropic_api_key"] = os.environ["ANTHROPIC_API_KEY"]
TZ = ZoneInfo(CFG["timezone"])
NOW = dt.datetime.now(TZ)
UA = {"User-Agent": "DailyTribune/1.0"}
N = CFG.get("articles_per_feed", 6)

def esc(s): return html.escape(s or "", quote=True)
def strip_tags(s): return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(s or ""))).strip()
def get(url, **kw):
    r = requests.get(url, headers=UA, timeout=20, **kw); r.raise_for_status(); return r
def qr_png(url):
    img = qrcode.make(url, box_size=6, border=2); b = io.BytesIO(); img.save(b, "PNG"); return b.getvalue()

images = {}   # filename -> bytes
def add_qr(url):
    name = "qr_" + hashlib.md5(url.encode()).hexdigest()[:10] + ".png"
    images[name] = qr_png(url); return name

pages = []    # (id, title, body_html)
def page(pid, title, body): pages.append((pid, title, body))

# ---------- sections ----------
def weather_line():
    L = CFG["location"]
    j = get("https://api.open-meteo.com/v1/forecast", params={
        "latitude": L["lat"], "longitude": L["lon"], "timezone": CFG["timezone"],
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code",
        "temperature_unit": "fahrenheit"}).json()["daily"]
    codes = {0:"Clear",1:"Mostly clear",2:"Partly cloudy",3:"Overcast",45:"Fog",48:"Fog",51:"Drizzle",53:"Drizzle",55:"Drizzle",
             61:"Rain",63:"Rain",65:"Heavy rain",71:"Snow",73:"Snow",75:"Heavy snow",80:"Showers",81:"Showers",82:"Heavy showers",95:"Thunderstorms"}
    return f"{L['name']}: {codes.get(j['weather_code'][0],'')} · High {round(j['temperature_2m_max'][0])}° / Low {round(j['temperature_2m_min'][0])}° · {j['precipitation_probability_max'][0]}% chance of precip"

def feed_section(pid, title, feeds):
    body, n_ok = [], 0
    for f in feeds:
        try:
            d = feedparser.parse(requests.get(f["url"], headers=UA, timeout=20).content)
            items = []
            for e in d.entries[:N]:
                link = e.get("link", ""); summ = strip_tags(e.get("summary", ""))[:300]
                qr = f'<p><img src="images/{add_qr(link)}" alt="QR" width="90"/></p>' if link else ""
                items.append(f'<div class="item"><h3>{esc(strip_tags(e.get("title","")))}</h3><p>{esc(summ)}</p>'
                             f'<p class="src">{esc(f["name"])} · <a href="{esc(link)}">open link</a></p>{qr}</div>')
            if items: body.append(f'<h2>{esc(f["name"])}</h2>' + "".join(items)); n_ok += 1
        except Exception as ex: print(f"[warn] feed {f['name']}: {ex}", file=sys.stderr)
    if body: page(pid, title, f"<h1>{esc(title)}</h1>" + "".join(body))

def hacker_news():
    ids = get("https://hacker-news.firebaseio.com/v0/topstories.json").json()[:N+2]
    out = []
    for i in ids:
        s = get(f"https://hacker-news.firebaseio.com/v0/item/{i}.json").json()
        url = s.get("url") or f"https://news.ycombinator.com/item?id={i}"
        out.append(f'<div class="item"><h3>{esc(s["title"])}</h3><p class="src">{s.get("score",0)} points · <a href="{esc(url)}">open link</a></p>'
                   f'<p><img src="images/{add_qr(url)}" alt="QR" width="90"/></p></div>')
    page("hn", "Hacker News", "<h1>Hacker News</h1>" + "".join(out))

def sports():
    out = []
    for t in CFG.get("sports", []):
        try:
            base = f"https://site.api.espn.com/apis/site/v2/sports/{t['sport']}/{t['league']}"
            team = get(f"{base}/teams/{t['team'].lower()}").json()["team"]
            rec = team.get("record", {}).get("items", [{}])[0].get("summary", "")
            nxt = team.get("nextEvent", [{}])
            line = f"<p>Record: {esc(rec)}</p>"
            if nxt: line += f"<p>Next: {esc(nxt[0].get('name',''))} — {esc(nxt[0].get('date','')[:10])}</p>"
            sched = get(f"{base}/teams/{t['team'].lower()}/schedule").json().get("events", [])
            done = [e for e in sched if e["competitions"][0]["status"]["type"]["completed"]]
            if done:
                c = done[-1]["competitions"][0]
                sc = " – ".join(f"{x['team']['abbreviation']} {x.get('score',{}).get('displayValue','')}" for x in c["competitors"])
                line += f"<p>Last game: {esc(sc)}</p>"
            out.append(f"<h2>{esc(t['label'])}</h2>{line}")
        except Exception as ex: print(f"[warn] sports {t['label']}: {ex}", file=sys.stderr)
    if out: page("sports", "Sports", "<h1>Sports</h1>" + "".join(out))

def calendar():
    url = CFG.get("calendar_ics_url")
    if not url: return
    from icalendar import Calendar; import recurring_ical_events
    cal = Calendar.from_ical(get(url).content)
    start = NOW.replace(hour=0, minute=0, second=0, microsecond=0)
    evs = sorted(recurring_ical_events.of(cal).between(start, start + dt.timedelta(days=1)),
                 key=lambda e: str(e["DTSTART"].dt))
    rows = []
    for e in evs:
        s = e["DTSTART"].dt
        when = s.astimezone(TZ).strftime("%I:%M %p").lstrip("0") if isinstance(s, dt.datetime) else "All day"
        rows.append(f"<li><b>{when}</b> — {esc(str(e.get('SUMMARY','')))}</li>")
    page("today", "Today's Schedule", "<h1>Today's Schedule</h1><ul>" + ("".join(rows) or "<li>Nothing scheduled.</li>") + "</ul>")

def instagram():
    ig = CFG.get("instagram", {})
    if not ig.get("access_token"): return
    u = ig["user_id"]; tok = ig["access_token"]; g = "https://graph.facebook.com/v21.0"
    prof = get(f"{g}/{u}", params={"fields": "username,followers_count,media_count", "access_token": tok}).json()
    ins = get(f"{g}/{u}/insights", params={"metric": "reach,profile_views", "period": "day", "access_token": tok}).json().get("data", [])
    rows = [f"<li>Followers: <b>{prof.get('followers_count')}</b></li>", f"<li>Posts: {prof.get('media_count')}</li>"]
    for m in ins: rows.append(f"<li>{esc(m['title'])}: <b>{m['values'][-1]['value']}</b></li>")
    page("ig", "Instagram Stats", f"<h1>Instagram — @{esc(prof.get('username',''))}</h1><ul>{''.join(rows)}</ul>")

def comic():
    j = get("https://xkcd.com/info.0.json").json()
    images["comic.png"] = get(j["img"]).content
    page("comic", "Comic", f'<h1>Comic: xkcd</h1><h3>{esc(j["title"])}</h3><p><img src="images/comic.png" alt="comic" style="max-width:100%"/></p><p class="src">{esc(j["alt"])}</p>')

def claude(prompt, max_tokens=700):
    key = CFG.get("anthropic_api_key")
    if not key: return None
    r = requests.post("https://api.anthropic.com/v1/messages", timeout=60,
        headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        json={"model": "claude-haiku-5-5", "max_tokens": max_tokens, "messages": [{"role": "user", "content": prompt}]})
    r.raise_for_status(); return r.json()["content"][0]["text"]

PROMPTS = ["Describe a place you return to in your mind often.", "Write about a small decision that changed everything.",
 "What would you tell yourself one year ago?", "Write a letter to something you've lost.", "Describe today in six words, then expand.",
 "What are you avoiding, and why?", "Write about a stranger you noticed recently."]

def inspiration():
    parts = []
    try:
        q = get("https://zenquotes.io/api/today").json()[0]
        parts.append(f'<h2>Quote of the Day</h2><blockquote>“{esc(q["q"])}”<br/>— {esc(q["a"])}</blockquote>')
    except Exception as ex: print(f"[warn] quote: {ex}", file=sys.stderr)
    wp = None
    try: wp = claude(f"Give one short, original journaling prompt for {NOW:%A, %B %d}. Output only the prompt.", 150)
    except Exception as ex: print(f"[warn] claude prompt: {ex}", file=sys.stderr)
    parts.append(f"<h2>Writing Prompt</h2><p>{esc((wp or PROMPTS[NOW.toordinal() % len(PROMPTS)]).strip())}</p>")
    try:
        h = get("https://horoscope-app-api.vercel.app/api/v1/get-horoscope/daily",
                params={"sign": CFG["horoscope_sign"], "day": "TODAY"}).json()["data"]["horoscope"]
        parts.append(f"<h2>Horoscope — {esc(CFG['horoscope_sign'])}</h2><p>{esc(h)}</p>")
    except Exception as ex: print(f"[warn] horoscope: {ex}", file=sys.stderr)
    page("inspo", "Inspiration & Writing", "<h1>Inspiration</h1>" + "".join(parts))

def video_ideas():
    if not CFG.get("anthropic_api_key"): return
    heads = []
    for f in CFG.get("niche_feeds", [])[:2]:
        try: heads += [strip_tags(e.get("title","")) for e in feedparser.parse(requests.get(f["url"], headers=UA, timeout=20).content).entries[:6]]
        except Exception: pass
    txt = claude("You help a short-form video creator. Based on these headlines, suggest 4 punchy video ideas, each with a one-line hook. "
                 "Plain text, numbered, no markdown.\n\n" + "\n".join(heads))
    if txt: page("ideas", "Video Ideas", "<h1>Video Ideas</h1>" + "".join(f"<p>{esc(l)}</p>" for l in txt.splitlines() if l.strip()))

# ---------- assemble ----------
def build():
    wl = ""
    try: wl = weather_line()
    except Exception as ex: print(f"[warn] weather: {ex}", file=sys.stderr)
    for fn in (lambda: feed_section("news", "Top Stories", CFG["news_feeds"]),
               lambda: feed_section("niche", "Your Niche", CFG.get("niche_feeds", [])),
               lambda: hacker_news() if CFG.get("hacker_news") else None,
               sports, calendar, instagram, video_ideas, comic, inspiration):
        try: fn()
        except Exception as ex: print(f"[warn] section failed: {ex}", file=sys.stderr)

    date = NOW.strftime("%A, %B %d, %Y")
    toc = "".join(f'<li><a href="{pid}.xhtml">{esc(t)}</a></li>' for pid, t, _ in pages)
    cover = (f'<h1 class="mast">{esc(CFG["paper_name"])}</h1><p class="date">{date}</p><p class="wx">{esc(wl)}</p>'
             f'<p>Good morning, {esc(CFG["owner_name"])}. Tap a section:</p><ol class="toc">{toc}</ol>')
    allp = [("front", "Front Page", cover)] + pages
    css = ("body{font-family:serif;margin:4%;line-height:1.35}h1{border-bottom:2px solid #000;padding-bottom:2px}.mast{text-align:center;font-size:2em}"
           ".date,.wx{text-align:center;margin:.2em}.item{border-bottom:1px solid #999;margin:.8em 0}.src{font-size:.8em;color:#444}"
           ".toc li{font-size:1.3em;margin:.6em 0}blockquote{font-style:italic}a{color:#000}")
    wrap = lambda title, b: (f'<?xml version="1.0" encoding="utf-8"?><!DOCTYPE html><html xmlns="http://www.w3.org/1999/xhtml"><head><title>{esc(title)}</title>'
        f'<link rel="stylesheet" href="style.css" type="text/css"/></head><body>{b}<p><a href="front.xhtml">« Front page</a></p></body></html>')
    uid = str(uuid.uuid4()); out = os.path.join(HERE, "out"); os.makedirs(out, exist_ok=True)
    fname = f"tribune-{NOW:%Y-%m-%d}.epub"; path = os.path.join(out, fname)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        z.writestr("OEBPS/style.css", css)
        for pid, t, b in allp: z.writestr(f"OEBPS/{pid}.xhtml", wrap(t, b))
        for n, data in images.items(): z.writestr(f"OEBPS/images/{n}", data)
        manifest = "".join(f'<item id="{p}" href="{p}.xhtml" media-type="application/xhtml+xml"/>' for p, _, _ in allp)
        manifest += '<item id="css" href="style.css" media-type="text/css"/><item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>'
        manifest += "".join(f'<item id="img{i}" href="images/{n}" media-type="image/png"/>' for i, n in enumerate(images))
        spine = "".join(f'<itemref idref="{p}"/>' for p, _, _ in allp)
        z.writestr("OEBPS/content.opf", f'<?xml version="1.0" encoding="utf-8"?><package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{esc(CFG["paper_name"])} — {date}</dc:title><dc:language>en</dc:language><dc:identifier id="id">{uid}</dc:identifier><dc:creator>Daily Tribune</dc:creator></metadata><manifest>{manifest}</manifest><spine toc="ncx">{spine}</spine></package>')
        nav = "".join(f'<navPoint id="n{i}" playOrder="{i+1}"><navLabel><text>{esc(t)}</text></navLabel><content src="{p}.xhtml"/></navPoint>' for i, (p, t, _) in enumerate(allp))
        z.writestr("OEBPS/toc.ncx", f'<?xml version="1.0" encoding="utf-8"?><ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1"><head><meta name="dtb:uid" content="{uid}"/></head><docTitle><text>{esc(CFG["paper_name"])}</text></docTitle><navMap>{nav}</navMap></ncx>')
    # stable name for the Kindle to fetch + prune old editions
    import shutil; shutil.copyfile(path, os.path.join(out, "latest.epub"))
    for f in sorted(os.listdir(out))[:-8]:
        if f.startswith("tribune-"): os.remove(os.path.join(out, f))
    print("built", path, f"({len(allp)} pages, {os.path.getsize(path)//1024} KB)")

if __name__ == "__main__": build()
