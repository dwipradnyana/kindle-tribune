# Kindle side (Paperwhite 11 Signature, firmware 5.19.2, KOReader v2026.07.2)

The plugin `tribune.koplugin` is installed in `koreader/plugins/`. Its settings live in `tribune/settings.txt`
on the Kindle drive (create both by copying from `tribune/kindle/` in this project if you ever reinstall).

## After the VPS is running
1. Plug the Kindle in. Open `tribune/settings.txt` on the Kindle drive.
2. Set `url=` to the "Kindle settings.txt" line the VPS setup printed (ends with a slash). Save, eject.
3. On the Kindle restart KOReader (top menu > ⚙ > Device > Restart KOReader) so it loads the plugin.
4. Top menu > Tools (🛠) > Daily Tribune > **Fetch today's paper now**. You should see "Today's Daily Tribune is ready."
5. Daily Tribune > **Status** shows the next scheduled download.

## How the daily delivery works
- At `fetch_time` (default 08:00) KOReader's wake timer wakes the Kindle, Wi-Fi connects, the plugin downloads
  `latest.pdf` → `documents/Tribune.pdf` and `frontpage.png` → sleep screen, turns Wi-Fi off, and the Kindle sleeps.
- If the Kindle didn't wake (or Wi-Fi failed) and you wake it yourself after 08:00, it fetches right then.
- Each new edition opens on the front page (old reading position is reset).
- The Kindle must be asleep (not powered off) for the timed wake-up.

## Backup: OPDS catalog
Top menu > Search (🔍) > OPDS catalog > + (add) > URL: the "OPDS backup catalog" line from the VPS setup.
Tap the catalog, tap today's edition, download.

## Troubleshooting
- Log: `tribune/log.txt` on the Kindle drive (shows every wake-up and download).
- Turn the sleep screen back to your old one: Daily Tribune > uncheck "Use front page as sleep screen".
- Remove completely: delete `koreader/plugins/tribune.koplugin` and the `tribune` folder.
