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
  A failed download is retried after 3 minutes, up to 3 times.
- **The paper opens when you wake the Kindle** (first wake of the day, and again after any sleep while you were reading it).
  While the Kindle sleeps the paper is *closed*, so a big PDF is not held in RAM all night (`open_on_wake`, `close_before_sleep`).
- If the Kindle didn't wake and you wake it yourself after 08:00, it fetches right then and opens the paper.
  The same happens when you start KOReader again after it was closed.
- Each new edition opens on the front page (old reading position is reset).
- The Kindle must be asleep (not powered off) and KOReader must be running for the timed wake-up.
- The server notices when the Kindle did not download by 08:30 and tells Uptime Kuma, which alerts you through its own channels (`KUMA_PUSH_URL` in the server's `.env`); ntfy is an optional alternative (`NTFY_TOPIC`).

## Test the timed wake-up (do this after installing or updating the plugin)
1. Connect to Wi-Fi once, then Daily Tribune > **Test the timed wake-up (3 min)**.
2. Press the power button to put the Kindle to sleep. Don't touch it, and **keep the USB cable out for at least 7 minutes**: plugging it in
   wakes the Kindle and closes KOReader, which cancels the test and any retry.
3. About 3 minutes later it wakes by itself (the screen comes on), downloads and sleeps again. Open `tribune/log.txt` over USB.
   A good run shows, in order: `TEST: timed wake-up requested` · `woke from sleep ... power state screenSaver` ·
   `TIMED WAKE-UP (test): job started` · `job: power state after waking the screen: active` · `fetching (test)` ·
   `ok: new edition saved` · `TIMED WAKE-UP: job finished` · `putting the Kindle back to sleep`. If the line `network ready after N checks`
   appears first, Wi-Fi was linked but the address was not ready yet; the plugin waited for it (up to a minute) before downloading.
4. The Kindle wakes from the alarm in its *sleep-screen* state, where Wi-Fi will not connect, so the plugin first wakes the screen (like a
   short press on the power button). If the log says `Wi-Fi did not come up in time`, it books a retry 3 minutes later (up to 3 times) and
   shows the Kindle's power and Wi-Fi state, which is what to send for a diagnosis.

## Backup: OPDS catalog
Top menu > Search (🔍) > OPDS catalog > + (add) > URL: the "OPDS backup catalog" line from the VPS setup.
Tap the catalog, tap today's edition, download.

## Troubleshooting
- **The Kindle shows a book cover and KOReader is gone:** KOReader was closed or killed by the system, so the Kindle's own screen
  took over. Nothing can run the 08:00 job until KOReader is started again (open the `KOReader` launcher). The plugin then fetches
  and opens today's paper by itself, and the server's 08:30 check tells you if this happened. See `KOReader log` below.
- Log: `tribune/log.txt` on the Kindle drive (shows every wake-up and download, with free memory and battery).
- KOReader's own log: `koreader/crash.log` (look for `Killed` right after `Kindle unscheduled wakeup`).
- Turn the sleep screen back to your old one: Daily Tribune > uncheck "Use front page as sleep screen".
- Remove completely: delete `koreader/plugins/tribune.koplugin` and the `tribune` folder.
