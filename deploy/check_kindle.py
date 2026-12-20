#!/usr/bin/env python3
"""Morning check, run by tribune-watch.timer at 08:30 (paper timezone).

Was today's paper built, and did the Kindle download it? The Kindle's download is the check-in: the file server logs it, with the
reason and battery level the plugin adds to the request (latest.pdf?r=wake&bat=77). If something is missing it sends a message to
Discord (DISCORD_WEBHOOK_URL=... in .env) and/or ntfy.sh (NTFY_TOPIC=...), whichever is set. With neither it only prints, and still
exits 1 so `systemctl status tribune-watch` shows the failure. Silence means everything is fine.

    python deploy/check_kindle.py --test     sends a test message to every channel that is set up
"""
import datetime as dt, os, re, subprocess, sys
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DISCORD_URL = re.compile(r"^https://(?:canary\.|ptb\.)?discord(?:app)?\.com/api/webhooks/\d+/[\w-]+$")   # never post to anything else
GET = re.compile(r'^(?P<ts>\d+(?:\.\d+)?) .*"GET /[^/ ]+/latest\.pdf(?:\?(?P<q>[^ ]*))? HTTP/[\d.]+" (?P<code>\d+)')

def parse_downloads(journal_text, since_ts):
    """Successful latest.pdf downloads at or after since_ts, from `journalctl -o short-unix` lines of the file server."""
    out = []
    for line in journal_text.splitlines():
        m = GET.match(line)
        if not m or m["code"] != "200" or float(m["ts"]) < since_ts: continue
        q = dict(p.split("=", 1) for p in (m["q"] or "").split("&") if "=" in p)
        out.append({"ts": float(m["ts"]), "reason": q.get("r", "?"), "battery": q.get("bat", "?")})
    return out

def decide(now, built_ts, downloads, tz):
    """(ok, message). now is timezone-aware; built_ts is when today's PDF was written, or None."""
    if built_ts is None:
        return False, f"Today's Tribune was NOT built (no edition dated {now:%Y-%m-%d}). Check build.log on the server."
    built = dt.datetime.fromtimestamp(built_ts, tz)
    if not downloads:
        return False, (f"The Kindle has not downloaded today's paper (built {built:%H:%M}, now {now:%H:%M}). "
                       "KOReader may have been closed or killed: wake the Kindle and open KOReader.")
    d = downloads[0]
    when = dt.datetime.fromtimestamp(d["ts"], tz)
    return True, f"OK: the Kindle downloaded the paper at {when:%H:%M} (reason {d['reason']}, battery {d['battery']}%)."

def read_env(name):
    if os.environ.get(name): return os.environ[name]
    try:
        for line in open(os.path.join(HERE, ".env"), encoding="utf-8"):
            if line.startswith(name + "="): return line.split("=", 1)[1].strip()
    except OSError: pass
    return ""

def notify(title, message):
    """Send to every configured channel. Returns the names of the channels that accepted it."""
    topic, hook = read_env("NTFY_TOPIC"), read_env("DISCORD_WEBHOOK_URL")
    if not topic and not hook:
        print("(no DISCORD_WEBHOOK_URL or NTFY_TOPIC in .env: not sending a message)"); return []
    import requests
    sent = []
    if hook:
        if not DISCORD_URL.match(hook): print("discord: DISCORD_WEBHOOK_URL does not look like a Discord webhook; ignored")
        else:
            r = requests.post(hook, json={"username": "dp's Daily Tribune", "content": f"**{title}**\n{message}", "allowed_mentions": {"parse": []}}, timeout=20)
            print("discord message sent" if r.status_code in (200, 204) else f"discord message failed: HTTP {r.status_code}")
            if r.status_code in (200, 204): sent.append("discord")
    if topic:
        r = requests.post(f"https://ntfy.sh/{topic}", data=message.encode("utf-8"),
                          headers={"Title": title, "Priority": "high", "Tags": "newspaper,warning"}, timeout=20)
        print("ntfy message sent" if r.ok else f"ntfy message failed: HTTP {r.status_code}")
        if r.ok: sent.append("ntfy")
    return sent

def main():
    if "--test" in sys.argv:
        sent = notify("dp's Daily Tribune", "Test: alerts are working. You will only hear from the Tribune if the paper is not built "
                                           "or the Kindle does not download it by 08:30.")
        sys.exit(0 if sent else 1)
    import yaml
    cfg_path = os.path.join(HERE, "config.yaml")
    if not os.path.exists(cfg_path): cfg_path = os.path.join(HERE, "config.example.yaml")
    tz = ZoneInfo(yaml.safe_load(open(cfg_path, encoding="utf-8"))["timezone"])
    now = dt.datetime.now(tz)
    pdf = os.path.join(HERE, "out", f"tribune-{now:%Y-%m-%d}.pdf")
    built_ts = os.path.getmtime(pdf) if os.path.exists(pdf) and dt.datetime.fromtimestamp(os.path.getmtime(pdf), tz).date() == now.date() else None
    journal = subprocess.run(["journalctl", "-u", "tribune-web", "--since", "yesterday", "--no-pager", "-o", "short-unix"],
                             capture_output=True, text=True).stdout
    since = now.replace(hour=6, minute=0, second=0, microsecond=0).timestamp()      # 06:00 local: before the 07:45 build, so later rebuilds do not hide a download
    downloads = parse_downloads(journal, since) if built_ts else []
    ok, message = decide(now, built_ts, downloads, tz)
    print(message)
    if not ok: notify("dp's Daily Tribune", message)
    sys.exit(0 if ok else 1)

if __name__ == "__main__": main()
