#!/usr/bin/env python3
"""Morning check, run by tribune-watch.timer at 08:30 (paper timezone).

Was today's paper built, and did the Kindle download it? The Kindle's download is the check-in: the file server logs it, with the
reason and battery level the plugin adds to the request (latest.pdf?r=wake&bat=77).

Reporting goes to Uptime Kuma, if KUMA_PUSH_URL is set in .env: the check pushes a heartbeat to a Kuma "Push" monitor, UP when all is
well and DOWN with the reason when not, and Kuma alerts through whatever notification channels it already has (Discord, ...).
If the check itself never runs (server down), Kuma notices the missing heartbeat. Optionally NTFY_TOPIC also sends a phone message
through ntfy.sh. With neither set it only prints; it exits 1 on a problem, so `systemctl status tribune-watch` shows it.

    python deploy/check_kindle.py --test     pushes DOWN, then UP again 10 s later, to prove the whole chain (Kuma -> Discord)
"""
import datetime as dt, os, re, subprocess, sys
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KUMA_URL = re.compile(r"^https?://[^\s?#]+/api/push/[\w-]+")      # an Uptime Kuma push URL; anything after the token (?status=...) is replaced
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

def push_kuma(ok, message):
    """Heartbeat to the Uptime Kuma push monitor: UP when all is well, DOWN with the reason when not. True if Kuma accepted it."""
    url = read_env("KUMA_PUSH_URL")
    if not url: return None
    m = KUMA_URL.match(url)
    if not m: print("kuma: KUMA_PUSH_URL does not look like a Kuma push URL (…/api/push/<token>); ignored"); return None
    import requests
    try:
        r = requests.get(m.group(0), params={"status": "up" if ok else "down", "msg": message[:240]}, timeout=20)
        done = r.status_code == 200 and (r.json() or {}).get("ok") is True
    except Exception as ex:
        print(f"kuma: push failed ({type(ex).__name__})"); return False
    print(f"kuma: heartbeat {'UP' if ok else 'DOWN'} sent" if done else f"kuma: push refused (HTTP {r.status_code})")
    return done

def notify(title, message):
    """Optional second channel: a phone message through ntfy.sh when NTFY_TOPIC is set."""
    topic = read_env("NTFY_TOPIC")
    if not topic: return False
    import requests
    r = requests.post(f"https://ntfy.sh/{topic}", data=message.encode("utf-8"),
                      headers={"Title": title, "Priority": "high", "Tags": "newspaper,warning"}, timeout=20)
    print("ntfy message sent" if r.ok else f"ntfy message failed: HTTP {r.status_code}")
    return r.ok

def main():
    if "--test" in sys.argv:
        import time
        down = push_kuma(False, "TEST: this is only a test of the Daily Tribune alert. No action needed.")
        if down is None: print("(no KUMA_PUSH_URL in .env)"); sys.exit(1)
        time.sleep(10)
        up = push_kuma(True, "TEST finished: the Daily Tribune alert chain works.")
        sys.exit(0 if (down and up) else 1)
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
    kuma = push_kuma(ok, message)
    if not ok:
        notify("dp's Daily Tribune", message)
        if kuma is None and not read_env("NTFY_TOPIC"): print("(no KUMA_PUSH_URL or NTFY_TOPIC in .env: nobody was told)")
    sys.exit(0 if ok else 1)

if __name__ == "__main__": main()
