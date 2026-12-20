# Kindle Tribune — notes for Claude Code

Personal daily newspaper for a jailbroken Kindle running KOReader. See README.md for the full picture.
Host-specific details (SSH alias, server quirks) live in `CLAUDE.local.md`, which is git-ignored. Read it if present.

## Layout
- `build_pdf.py` — the builder. Fetches all sources, renders HTML → PDF with Playwright (Chromium), writes `out/latest.pdf`,
  `out/frontpage.png` (1236×1648 sleep screen), `out/opds.xml`, and dated copies (keeps 8).
- `build_epub.py` — legacy reflowable EPUB builder (first version). Not used by the server.
- `config.example.yaml` → copy to `config.yaml` (git-ignored). Keys for AI come from env vars, never from config.
- `deploy/vps_setup.sh` — idempotent Ubuntu setup: venv, Chromium, systemd timer (07:45 in the paper's timezone),
  `python -m http.server` on port 8090 serving `public/<token>/ → out/`.
- `deploy/update.sh` — `ExecStartPre` of the build: `git pull --ff-only` on the server. Deploying = `git push`.
  Must never fail the build (always exit 0).
- `kindle/tribune.koplugin` — KOReader plugin (Lua/LuaJIT). `kindle/settings.txt` is the template for `/mnt/us/tribune/settings.txt`.

## Conventions
- One section = one fixed page. Content must fit; the build prints `[OVERFLOW] page N` when it doesn't — trim items, never let it clip.
- Every data source fails soft. Fetch it through `remember(label, fn, ...)`: it caches the last good result in `cache/`
  (git-ignored) and reuses it for up to 48 h when the fetch fails or comes back empty. Its status feeds the front-page
  printer's note, so give each source a short readable label. Cached data goes through JSON: tuples come back as lists,
  dates are handled, other objects are not.
- Optional list items carry `class="fit"`; the build drops the bottom-most ones on a page that is too tall.
- The page is 1236 × 1648 CSS px (the Kindle's screen), so CSS numbers are screen pixels. Follow `docs/DESIGN.md`: the type scale, no text under 28px, black chip for lead stories only.
- Substack: public RSS only (`substack:` in config). Never use the user's login cookies to get past a paywall.
- Never write secrets (API keys, the URL token, server IPs) into tracked files.
- Plugin code: check KOReader's own source on the device (`/mnt/us/koreader/frontend/...`) before using an API; syntax-check with LuaJIT.

## Tests (run before every push that touches layout, plugin or deploy)
- `python tests/layout_qa.py` — layout across scenarios; the cover geometry is frozen in `tests/golden_cover.json` (re-record with `--update-golden` only for an approved cover change).
- `python tests/test_plugin.py` — the Lua plugin in a simulated KOReader (`pip install lupa`). `python tests/test_watch.py` — the 08:30 check.
- Layout is finished in `layout.js` (trim → fit → fill → grow). New optional items get `class="fit"`, growable photos `data-max`, excerpts `class="trim"`.

## Commands
- Local build: `python build_pdf.py` (needs `pip install -r deploy/requirements.txt` and `python -m playwright install chromium`)
- Server build now: `sudo systemctl start tribune-build.service`; log: `tail -n 30 ~/tribune/build.log`
- Next build: `systemctl list-timers tribune-build.timer`
