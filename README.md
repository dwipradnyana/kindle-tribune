# Kindle Tribune

**A personal morning newspaper for a jailbroken Kindle.** Every morning a small server builds a designed,
newspaper-style PDF from news feeds, markets, newsletters, comics and more, in large type. The Kindle wakes up by itself,
downloads it, and shows the front page as its sleep screen.

Inspired by the viral "I turned my old Kindle into a morning newspaper" idea; built from scratch.

```
07:45  server builds today's paper ──► latest.pdf + frontpage.png + opds.xml
                                        at http://SERVER:8090/<secret-token>/
08:00  Kindle wakes itself (KOReader) ──► Wi-Fi on ──► downloads both files
       ├─ Tribune.pdf   → documents/, opens on the front page
       └─ frontpage.png → sleep screen
       Wi-Fi off, Kindle sleeps showing today's front page
```

## What's in the paper

| Page | Section | Contents | Sources |
|---|---|---|---|
| 1 | Front page | Masthead, weather with air quality and UV, one big lead story with a large photo, printer's note in the footer | RSS, Open-Meteo (forecast + air quality) |
| 2 | Today in 60 seconds + Inside | AI briefing (when a key is set) and the index of the paper | Gemini / Groq / Claude |
| 3 | The World | Lead story with photo + 4 headline cards with QR codes | BBC, NPR (RSS) |
| 4 | Nusantara | Indonesian lead story, then Indonesia and Bali columns | BBC Indonesia, Antara, CNBC Indonesia, The Bali Sun |
| 5 | The Wire | Hacker News trending, a tech feature with photo, In Brief | Hacker News API, The Verge, TechCrunch |
| 6 | The Markets | The rupiah, four big tiles (IHSG, S&P 500, gold, Bitcoin), the day's biggest movers | Yahoo Finance (unofficial), CoinGecko, open.er-api.com |
| 7 | Substack | The newest post of each newsletter you follow. Free posts get their own page, paid posts a preview + QR | Substack RSS (optional) |
| 8 | Comics | Recent xkcd strips | xkcd |
| 9 | The Almanac | Word of the day, six "on this day" events, a quote | Merriam-Webster, Wikipedia, ZenQuotes |
| opt. | The Day Ahead | Today's schedule and the week | Any iCal (.ics) calendar link |
| back | Full stories | The opening of the lead stories (cover, World, Nusantara, Wire) and free Substack posts; their headlines jump here | The article pages, via trafilatura |

Sections are config-driven. A source that fails falls back to its last good result (up to 48 h), or is skipped; the printer's note on the
front page says which. The same story from two outlets is shown once. Pages that run long drop their last optional items to fit.

## Repository layout

```
build_pdf.py            the newspaper builder (HTML/CSS → PDF via headless Chromium)
build_epub.py           legacy EPUB builder (first version)
config.example.yaml     copy to config.yaml and edit
deploy/
  vps_setup.sh          one-command Ubuntu server setup (systemd timer + file server)
  update.sh             git pull before each build (push-to-deploy)
  VPS_STEPS.md          step-by-step server guide
  KINDLE_SETUP.md       step-by-step Kindle guide
  requirements.txt
docs/
  DESIGN.md             page format, type scale, spacing rules
kindle/
  tribune.koplugin/     KOReader plugin: timed wake-up, download, sleep screen
  settings.txt          template for the Kindle-side settings
```

## Requirements

- **Kindle:** jailbroken, with **KOReader** (tested on a Paperwhite 11th gen Signature, firmware 5.19.2, KOReader v2026.07.2).
  The timed wake-up uses KOReader's built-in WakeupMgr on Kindle.
- **Server:** any always-on Linux box reachable from your Wi-Fi (tested on an Oracle Cloud free-tier ARM VM, Ubuntu).
- Python 3.10+.

## 1. Try it locally

```bash
pip install -r deploy/requirements.txt
python -m playwright install chromium
cp config.example.yaml config.yaml      # edit name, location, timezone, feeds…
python build_pdf.py                     # → out/latest.pdf, out/frontpage.png, out/opds.xml
```
Fonts (Google Fonts, SIL OFL) are downloaded into `fonts/` on the first run.

## 2. Configure

Everything lives in `config.yaml`:

| Key | What it does |
|---|---|
| `paper_name`, `owner_name` | Masthead and greeting |
| `timezone`, `location`, `temperature_unit` | Date line, weather, match times |
| `news_feeds`, `niche_feeds`, `indonesia_feeds` | RSS feeds per section |
| `markets` | Stock/index symbols (Yahoo format, e.g. `^JKSE`, `BBCA.JK`, `GC=F`), crypto ids, currencies. `tiles` picks the four big tiles; the rest compete for "Also moving" |
| `substack` | Newsletters to follow: `- {name: "...", url: "https://name.substack.com"}`. Public posts only; empty = no Substack page |
| `calendar_ics_url` | Enables The Day Ahead page |
| `ai.provider`, `ai.model` | `gemini` / `groq` / `claude` / `none` (used for the "Today in 60 seconds" box) |

**AI keys are read from environment variables only** (`GEMINI_API_KEY`, `GROQ_API_KEY`, `ANTHROPIC_API_KEY`), never from the config.
The AI only receives public headlines (one small request a day), well inside Gemini's or Groq's free tier.

## 3. Deploy the server

On an Ubuntu server:
```bash
git clone https://github.com/<you>/kindle-tribune.git ~/tribune
cd ~/tribune && bash deploy/vps_setup.sh
```
It installs everything, builds once, schedules the daily build at **07:45 in your configured timezone**, serves `out/` under a random
secret path on port **8090**, and prints:

```
Your paper:            http://IP:8090/<token>/latest.pdf
OPDS backup catalog:   http://IP:8090/<token>/opds.xml
Kindle settings.txt:   url=http://IP:8090/<token>/
```
Then open TCP 8090 in your cloud firewall (e.g. Oracle Security List). Full guide: [deploy/VPS_STEPS.md](deploy/VPS_STEPS.md).
Optional AI: put `GEMINI_API_KEY=...` in the server's `.env` (created by the script, `chmod 600`).

**Updating:** just `git push`. Each build first runs `deploy/update.sh` (`git pull --ff-only`, plus `pip install` if
`requirements.txt` changed). A failed pull never stops the build; it uses the code already on the server.
Note that this means whoever can push to your repo can run code on your server: keep the repo yours.

## 4. Set up the Kindle

1. Copy `kindle/tribune.koplugin` to `koreader/plugins/` on the Kindle.
2. Copy `kindle/settings.txt` to `tribune/settings.txt` on the Kindle drive and set `url=` to the line the server printed.
3. Restart KOReader → Tools → **Daily Tribune** → **Fetch today's paper now**.

The plugin then:
- wakes the Kindle at `fetch_time` (default 08:00), downloads the paper and front page, turns Wi-Fi off and sleeps again;
- fetches right away if you wake the Kindle after `fetch_time` and today's paper is missing (fallback);
- resets the reading position so each edition opens on page 1;
- sets the front page as the sleep screen (your previous sleep screen is restored if you turn it off);
- logs everything to `tribune/log.txt`.

**Backup:** add the `opds.xml` URL as an OPDS catalog in KOReader (Search → OPDS catalog) to download any of the last 8 editions by hand.
Details: [deploy/KINDLE_SETUP.md](deploy/KINDLE_SETUP.md).

## Tests

```bash
python tests/layout_qa.py        # builds the paper from 13 synthetic scenarios and checks margins, text size, blank space, links, the cover
python tests/test_plugin.py      # runs the KOReader plugin in a simulated KOReader (needs: pip install lupa)
python tests/test_watch.py       # the 08:30 download check
```
They need no network and no personal config. They don't replace a test on the real Kindle (Daily Tribune → *Test the timed wake-up*).

## Security & privacy

- The server is public so the Kindle can reach it; the random token in the path is the only protection. Treat the URL like a password.
- Keep `config.yaml`, `.env`, `.token` and `CLAUDE.local.md` out of git (already in `.gitignore`).
- Don't put private data (calendar details, personal stats) into AI prompts; the builder only sends public headlines.

## Data sources & licenses

This is a **personal-use** project: it reformats publicly available feeds for one reader. Don't host a shared/public paper from it.

- News: publishers' RSS feeds (BBC, NPR, Antara, CNBC Indonesia, The Verge, TechCrunch, The Bali Sun) — content © the publishers. Story pages print the opening of the article for personal reading and link to the original.
- Substack newsletters: each publication's public RSS feed — content © the authors; paid posts show only the preview the feed offers.
- [Open-Meteo](https://open-meteo.com) weather (CC BY 4.0) · [CoinGecko](https://www.coingecko.com) · [ExchangeRate-API](https://www.exchangerate-api.com) (open access)
- The Yahoo Finance endpoint is unofficial and may change without notice.
- [Wikipedia](https://www.wikipedia.org) (CC BY-SA 4.0) for "On this day".
- [xkcd](https://xkcd.com) by Randall Munroe (CC BY-NC 2.5).
- Quotes: [ZenQuotes](https://zenquotes.io) · Word of the day: Merriam-Webster.
- Fonts: UnifrakturCook, Playfair Display, Source Serif 4 — SIL Open Font License, via Google Fonts.

## Troubleshooting

| Symptom | Check |
|---|---|
| Is today's paper complete? | Read the **printer's note** at the bottom of the front page: build time, and any source that is missing or showing earlier data |
| A section shows old data | The source failed, so the paper reused its last good result (kept in `cache/`, up to 48 h). The log shows `[stale] <source>` |
| A section is missing | `tail -n 30 build.log` on the server — look for `[warn] <source>` (often a site blocking server IPs) and no cache younger than 48 h |
| `[OVERFLOW] page N` in the log | Too much content even after auto-fit (`[fit]` lines) dropped the optional items; reduce item counts for that section |
| Kindle didn't update | `tribune/log.txt` on the Kindle; Daily Tribune → Status; Kindle must be asleep (not powered off) with KOReader running. Book cover instead of the paper = KOReader was killed, see [deploy/KINDLE_SETUP.md](deploy/KINDLE_SETUP.md) |
| Phone alert at 08:30 | The server checks every morning that the paper was built and the Kindle downloaded it; the server reports to Uptime Kuma (`KUMA_PUSH_URL` in the server's `.env`, a *Push* monitor with a 25 h heartbeat) or to an ntfy topic (`NTFY_TOPIC`); `python deploy/check_kindle.py --test` sends a test DOWN then UP |
| Download fails | URL must end with `/`, use port 8090, and the firewall rule must be open |
| No "Today in 60 seconds" box | Key not set, or free-tier quota hit — the log shows which model was tried |
| No Substack page | `substack:` in `config.yaml` is empty, or no feed could be read (see `[warn]` / `[stale]` lines) |
