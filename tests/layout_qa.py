#!/usr/bin/env python3
"""Layout QA for the Tribune: does every edition look like the same newspaper?

Builds the paper from synthetic but realistic data (no network, no personal config) for a set of scenarios, lays it
out exactly as the real build does (layout.js in headless Chromium), and checks:
  * no page overflows;  * no text under 28px;  * identical page margins on every page and nothing outside them;
  * blank space above the footer stays small (story pages end where the article does);
  * the cover's fixed parts never move (compared with tests/golden_cover.json);
  * every "page N" link and prev/next button points where it says.

    python tests/layout_qa.py                 run every scenario
    python tests/layout_qa.py long no_photos  run some
    python tests/layout_qa.py --update-golden re-record the cover geometry (only after an approved cover change)
Contact sheets go to tests/out/. Exit code 1 when a check fails.
"""
import base64, io, json, os, random, re, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
os.environ["TRIBUNE_CONFIG"] = os.path.join(HERE, "config.test.yaml")
sys.path.insert(0, ROOT)
import build_pdf as b                       # noqa: E402
from PIL import Image, ImageDraw            # noqa: E402

MIN_FONT = 28
MARGIN_L, MARGIN_R, PADDING = 66, 1170, [51, 66, 60, 66]
SECTION_BLANK_FAIL = 200      # px of unused space above the footer on a section page: warn above 100, fail above this
SECTION_BLANK_WARN = 100
STORY_BLANK_FAIL = 70         # a story page must be full unless the whole article is already shown
GOLDEN = os.path.join(HERE, "golden_cover.json")

# ---------------------------------------------------------------- synthetic data
WORDS = ("council officials will review plans after residents raised concerns about water roads and schools while energy prices fell "
         "and exports rose across several regions according to figures released on Friday by the national statistics agency "
         "minister said talks would continue next week with unions regulators and local business leaders").split()
DEFAULTS = dict(per_feed=8, title=(8, 14), summ=(18, 30), imgs=1.0, story_words=(320, 520), one_para=False, stories_ok=True,
                pubs=3, paid=(False, True, False), poem=True, strict=True, brief=True, cal=False, fail=(), hn=6, quote_words=8, otd_len=(60, 110))
SCENARIOS = {
    "normal": {},
    "long_headlines": dict(title=(20, 30), summ=(45, 75), quote_words=24),
    "short_headlines": dict(title=(3, 6), summ=(6, 10), quote_words=4, otd_len=(25, 50)),
    "no_photos": dict(imgs=0.0),
    "some_photos": dict(imgs=0.3),
    "sparse_feeds": dict(per_feed=4, hn=3, pubs=1),
    "very_sparse": dict(per_feed=2, hn=2, pubs=1, strict=False),     # must not crash or overflow; pages may legitimately be short
    "short_stories": dict(story_words=(45, 200), pubs=2),
    "one_long_paragraph": dict(one_para=True, story_words=(420, 480)),
    "stories_blocked": dict(stories_ok=False, pubs=0),
    "no_ai_no_substack": dict(brief=False, pubs=0),
    "calendar": dict(cal=True),
    "stale_sources": dict(fail=("BBC", "NPR", "Antara")),
}

def rng_for(scn, key): return random.Random(f"{scn['name']}:{key}")
def words(r, lo, hi): return " ".join(r.choice(WORDS) for _ in range(r.randint(lo, hi)))
def cap(t): return t[0].upper() + t[1:]

def _image(w, h, kind):
    im = Image.new("L", (w, h), 235); d = ImageDraw.Draw(im)
    if kind == "photo":
        for y in range(h): d.line([(0, y), (w, y)], fill=int(60 + 150 * y / h))
        d.ellipse([w * .25, h * .15, w * .75, h * .95], fill=90)
    else:
        d.rectangle([4, 4, w - 5, h - 5], outline=0, width=3); d.line([(30, h * .6), (w - 30, h * .6)], fill=0, width=3)
    buf = io.BytesIO(); im.save(buf, "JPEG" if kind == "photo" else "PNG", quality=80)
    return f"data:image/{'jpeg' if kind == 'photo' else 'png'};base64," + base64.b64encode(buf.getvalue()).decode()
PHOTO = _image(1200, 800, "photo")
COMIC_SIZES = [(740, 330), (520, 520), (1000, 300)]

def install(scn):
    """Replace every data source of build_pdf with deterministic test data."""
    def no_net(*a, **k): raise RuntimeError("network call in a layout test")
    b.requests.get = no_net; b.requests.head = no_net
    b.photo_uri = lambda url, w=700, art=False: PHOTO
    b.CACHE_DIR = scn["_cache"]
    b.SRC.clear(); b.STORIES.clear()

    def rss_feed(f, n):
        if f["name"] in scn["fail"]: raise RuntimeError("feed down")
        r = rng_for(scn, f["name"]); out = []
        for i in range(min(n, scn["per_feed"])):
            out.append({"src": f["name"], "title": cap(words(r, *scn["title"])), "sum": cap(words(r, *scn["summ"])) + ".",
                        "link": f"https://example.invalid/{f['name'].replace(' ', '')}/{i}", "img": "x" if r.random() < scn["imgs"] else None})
        return out
    b.rss_feed = rss_feed
    b.hn = lambda n: [{"title": cap(words(rng_for(scn, f"hn{i}"), 4, 12)), "score": 100 + 37 * i, "link": f"https://example.invalid/hn/{i}"} for i in range(min(n, scn["hn"]))]
    b.weather = lambda: {"city": "Badung, Bali", "now": 28, "desc": "Partly cloudy", "hi": 31, "lo": 24, "rain": 40, "sunset": "18:10", "hours": []}
    b.air = lambda: {"aqi": 62, "aqi_label": "Moderate", "uv": 8, "uv_label": "High", "uv_peak": "12pm"}
    b.calendar = lambda: ({"today": [("9:00 AM", "Standup"), ("1:30 PM", "Dentist")], "later": [("Mon", "10:00 AM", "Review"), ("Wed", "All day", "Trip")]} if scn["cal"] else None)
    b.xkcd = lambda: [{"title": f"Strip {i + 1}", "alt": cap(words(rng_for(scn, f"alt{i}"), 14, 30)) + ".", "img": _image(*COMIC_SIZES[i], "comic")} for i in range(3)]
    def almanac():
        r = rng_for(scn, "alm")
        return {"word": (r.choice(["contiguous", "repartee", "ephemeral"]), "noun — " + cap(words(r, 18, 34)) + ".", "\\kun-TIG-yuh-wus\\"),
                "otd": [(1800 + 31 * i, cap(words(r, *[int(x / 5.5) for x in scn["otd_len"]]))[: scn["otd_len"][1]] + ".") for i in range(6)],
                "quote": (cap(words(r, scn["quote_words"], scn["quote_words"])) + ".", "Someone Wise")}
    b.almanac = almanac
    b.markets = lambda: {"stocks": [("IHSG (Jakarta)", 5191.5, 2.57, "IDR"), ("S&P 500", 7301.3, 1.46, "USD"), ("Nasdaq", 24888.2, 1.9, "USD"), ("Gold (per oz)", 3677.9, -1.52, "USD"),
                                   ("BCA (BBCA)", 5975.0, 6.7, "IDR"), ("BRI (BBRI)", 3040.0, 6.29, "IDR"), ("Tesla", 393.33, 4.6, "USD"), ("Crude oil (WTI)", 80.69, -1.01, "USD")],
                         "crypto": [("Bitcoin", 46990, 865824530, 6.12), ("Ethereum", 1565.0, 28837356, 9.99)],
                         "fx": [("USD", 18434.0), ("EUR", 19709.9), ("SGD", 14156.4), ("AUD", 11910.4)], "fx_base": "IDR"}
    b.briefing = lambda heads: (["Sara Duterte impeached, barred from public office.", "Mangione sentenced to 35+ years for CEO killing.", "Ten suspects named in alleged plot against Prabowo.",
                                 "Court rejects Sumatra flood lawsuit against Prabowo.", "Ex-staff say OpenAI, Anthropic put winning over safety."] if scn["brief"] else None)

    def paras(r, lo, hi):
        total = r.randint(lo, hi)
        if scn["one_para"]: return [cap(words(r, total, total)) + "."]
        out, left = [], total
        while left > 0:
            n = min(left, r.randint(25, 80)); out.append(cap(words(r, n, n)) + "."); left -= n
        return out
    def full_story(it):
        if not scn["stories_ok"]: return None
        ps = paras(rng_for(scn, "story" + it["link"]), *scn["story_words"])
        return ps if sum(len(x.split()) for x in ps) >= 150 else None     # same rule as build_pdf.full_story
    b.full_story = full_story
    NAMES = ["Import AI", "Sahil Bloom", "ONLY POEMS"]
    b.CFG["substack"] = [{"name": NAMES[i], "url": f"https://example.invalid/pub{i}"} for i in range(scn["pubs"])]
    def rss_xml(i):
        r = rng_for(scn, f"pub{i}"); paid = scn["paid"][i % len(scn["paid"])]; poem = scn["poem"] and i == 2; items = ""
        for k in range(3):
            title = cap(words(r, 4, 12))
            if poem:
                stanzas = "\n\n".join("\n".join(cap(words(r, 3, 6)) for _ in range(4)) for _ in range(3))
                body = f'<div class="preformatted-block"><pre class="text"><strong>{title}\nby A. Poet</strong>\n\n{stanzas}</pre></div>'
            else:
                ps = paras(r, 250, 600)
                body = "".join(f"<p>{x}</p>" for x in (ps[:2] if paid else ps)) + ('<p><a href="https://example.invalid/x">Read more</a></p>' if paid else "")
            desc = "" if k % 2 else cap(words(r, 6, 12)) + "."
            items += (f"<item><title>{title}</title><description>{desc}</description><link>https://example.invalid/pub{i}/{k}</link>"
                      f"<pubDate>Sat, 20 Dec 2026 0{k}:00:00 GMT</pubDate><content:encoded><![CDATA[{body}]]></content:encoded></item>")
        return ('<?xml version="1.0"?><rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>'
                f"<title>{NAMES[i]}</title>{items}</channel></rss>").encode()
    class Resp:
        def __init__(self, content): self.content = content
    def fake_get(url, **kw):
        m = re.fullmatch(r"https://example\.invalid/pub(\d)/feed", url)
        if not m: raise RuntimeError(f"unexpected network call in a layout test: {url}")
        return Resp(rss_xml(int(m.group(1))))
    b.get = fake_get

# ---------------------------------------------------------------- run + checks
def run(name, spec, golden, update_golden, outdir):
    scn = {**DEFAULTS, **spec, "name": name, "_cache": CACHE}
    install(scn)
    body, n = b.build_pages()
    hp = os.path.join(ROOT, f"_qa_{name}.html")          # next to fonts/, like the real paper.html, so the real fonts load
    open(hp, "w", encoding="utf-8").write(b.document_html(body))
    pdf = os.path.join(outdir, f"{name}.pdf")
    log, bad, extra = b.render_pdf(hp, pdf, measure=True)
    links = None
    problems, warns = [], []
    if bad: problems.append(f"overflow on page(s) {[p for p, _ in bad]}")
    for rec, m in zip(log, extra["pages"]):
        pg = m["page"]; spare = m["spare"]
        if m["minFont"] < MIN_FONT - 0.01: problems.append(f"p{pg}: smallest text {m['minFont']:.0f}px (limit {MIN_FONT})")
        if m["pad"] != PADDING: problems.append(f"p{pg}: page padding {m['pad']} != {PADDING}")
        if m["minX"] < MARGIN_L - 1 or m["maxX"] > MARGIN_R + 1: problems.append(f"p{pg}: content spans x {m['minX']}..{m['maxX']} outside {MARGIN_L}..{MARGIN_R}")
        if m["kind"] == "section" and pg != 2 and scn["strict"]:
            if spare > SECTION_BLANK_FAIL: problems.append(f"p{pg}: {spare}px blank above the footer")
            elif spare > SECTION_BLANK_WARN: warns.append(f"p{pg}: {spare}px blank above the footer")
        if m["kind"] == "story":
            st = rec["story"]; whole = st and st["shown"] == st["total"] and not st["cut"]
            if spare > STORY_BLANK_FAIL and not whole: problems.append(f"p{pg}: story page {spare}px short but the article continues")
    # cover: the fixed parts must not move
    cov = extra["cover"]
    if update_golden:
        json.dump(cov, open(GOLDEN, "w"), indent=1); print(f"  golden cover written to {GOLDEN}")
    else:
        for k in (".mast", ".dl", ".wx", ".ft"):
            if k in golden and cov.get(k) != golden[k]: problems.append(f"cover {k} moved: {cov.get(k)} != golden {golden[k]}")
        if ".lead" in cov and cov[".lead"][3] > cov[".ft"][1] + 1: problems.append("cover lead block runs into the footer")
    # links
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        br = p.chromium.launch(); pg_ = br.new_page(); pg_.goto("file:///" + hp.replace("\\", "/")); pg_.wait_for_timeout(300)
        pg_.add_script_tag(path=os.path.join(ROOT, "layout.js")); pg_.evaluate("TribuneLayout.run()")
        links = pg_.evaluate("TribuneLayout.links()"); br.close()
    for l in links:
        if l["page"] is None: problems.append(f"link to #{l['href']} on p{l['from']} has no target")
        m_ = re.search(r"page (\d+)", l["text"], re.I)
        if m_ and int(m_.group(1)) != l["page"]: problems.append(f"p{l['from']}: '{l['text']}' points to page {l['page']}")
    os.remove(hp)
    nav = {}
    for l in links:
        if re.fullmatch(r"p\d+", l["href"]): nav.setdefault(l["from"], []).append(l["page"])
    for i in range(1, n + 1):
        want = ([i - 1] if i > 1 else []) + ([i + 1] if i < n else [])
        got = sorted(set(x for x in nav.get(i, []) if x in (i - 1, i + 1)))
        if sorted(want) != got and i != 2: problems.append(f"p{i}: prev/next buttons go to {got}, expected {sorted(want)}")
    # contact sheet
    import pymupdf
    d = pymupdf.open(pdf); ims = []
    for pgx in d:
        pix = pgx.get_pixmap(dpi=26, colorspace=pymupdf.csGRAY); ims.append(Image.frombytes("L", (pix.width, pix.height), pix.samples))
    w, h = ims[0].size; cols = 8; rows = -(-len(ims) // cols)
    sheet = Image.new("L", (cols * w + (cols + 1) * 6, rows * h + (rows + 1) * 6), 120)
    for k, im in enumerate(ims): sheet.paste(im, (6 + (k % cols) * (w + 6), 6 + (k // cols) * (h + 6)))
    sheet.save(os.path.join(outdir, f"{name}.png"))
    spare_txt = " ".join(f"{m['spare']:>3}" for m in extra["pages"])
    return n, problems, warns, spare_txt

def main():
    global CACHE
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    update = "--update-golden" in sys.argv
    names = args or list(SCENARIOS)
    for nme in names:
        if nme not in SCENARIOS: sys.exit(f"unknown scenario {nme}; choose from {', '.join(SCENARIOS)}")
    outdir = os.path.join(HERE, "out"); os.makedirs(outdir, exist_ok=True)
    b.ensure_fonts()
    golden = json.load(open(GOLDEN)) if os.path.exists(GOLDEN) and not update else {}
    if not golden and not update: print("(no golden cover recorded yet: run with --update-golden)")
    CACHE = tempfile.mkdtemp(prefix="tribune-qa-")
    failed = 0
    print(f"{'scenario':20} {'pages':>5}  result   blank px above footer, per page")
    for nme in names:
        n, problems, warns, spare = run(nme, SCENARIOS[nme], golden, update and nme == "normal", outdir)
        print(f"{nme:20} {n:5}  {'FAIL' if problems else 'ok  '}     {spare}")
        for w in warns: print(f"    warn: {w}")
        for p in problems: print(f"    FAIL: {p}")
        failed += bool(problems)
    print(f"\n{len(names) - failed}/{len(names)} scenarios passed. Contact sheets: {outdir}")
    sys.exit(1 if failed else 0)

CACHE = ""
if __name__ == "__main__": main()
