#!/usr/bin/env python3
"""Tests for deploy/check_kindle.py (the 08:30 check): log parsing and the decision. No server needed."""
import datetime as dt, os, sys
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "deploy"))
import check_kindle as c

TZ = ZoneInfo("Asia/Makassar")
NOW = dt.datetime(2026, 12, 20, 8, 30, tzinfo=TZ)
BUILT = dt.datetime(2026, 12, 20, 7, 45, tzinfo=TZ).timestamp()
at = lambda h, m: dt.datetime(2026, 12, 20, h, m, tzinfo=TZ).timestamp()
line = lambda ts, req, code=200: f'{ts:.6f} dp-server python3[1]: 1.2.3.4 - - [20/Dec/2026 00:00:00] "GET {req} HTTP/1.1" {code} -'
OK = []
def check(name, cond): OK.append(bool(cond)); print(("  ok   " if cond else "  FAIL ") + name)

journal = "\n".join([
    line(at(7, 50), "/TOK/frontpage.png"),                          # not the paper
    line(at(7, 52), "/TOK/latest.pdf", 404),                       # failed
    line(at(1, 10), "/TOK/latest.pdf?r=menu&bat=50&v=2"),          # yesterday's night: before the build
    line(at(8, 0) + 14, "/TOK/latest.pdf?r=wake&bat=77&v=2"),      # the 08:00 timed download
    line(at(8, 1), "/TOK/latest.pdf"),                             # an older plugin (no query)
])
d = c.parse_downloads(journal, BUILT)
check("only successful paper downloads after the build count", len(d) == 2)
check("reason and battery are read from the request", d[0]["reason"] == "wake" and d[0]["battery"] == "77")
check("an old plugin without a query string still counts", d[1]["reason"] == "?")
ok, msg = c.decide(NOW, BUILT, d, TZ)
check("all fine: OK message with the time", ok and "08:00" in msg and "battery 77" in msg)
ok, msg = c.decide(NOW, BUILT, [], TZ)
check("built but no download: alert", not ok and "has not downloaded" in msg and "07:45" in msg)
ok, msg = c.decide(NOW, None, [], TZ)
check("not built: alert says the build failed", not ok and "NOT built" in msg)
check("no secrets in the messages", "TOK" not in msg and "1.2.3.4" not in msg)

# --- notifications
import types
posts = []
class Resp:
    def __init__(self, code): self.status_code = code; self.ok = code < 400
fake = types.ModuleType("requests"); fake.post = lambda url, **kw: (posts.append((url, kw)) or Resp(204 if "discord" in url else 200))
sys.modules["requests"] = fake
HOOK = "https://discord.com/api/webhooks/123456789012345678/abc-DEF_ghi123"
def env(**kv): c.read_env = lambda name: kv.get(name, "")
env(DISCORD_WEBHOOK_URL=HOOK)
sent = c.notify("Title", "Kindle has not downloaded today's paper.")
check("Discord: posts to the webhook and reports it", sent == ["discord"] and posts[0][0] == HOOK)
check("Discord: message has the title and text, and cannot ping @everyone", "**Title**" in posts[0][1]["json"]["content"] and posts[0][1]["json"]["allowed_mentions"] == {"parse": []})
posts.clear(); env(DISCORD_WEBHOOK_URL="https://evil.example/api/webhooks/1/x")
check("a URL that is not a Discord webhook is never posted to", c.notify("T", "m") == [] and not posts)
posts.clear(); env(DISCORD_WEBHOOK_URL=HOOK, NTFY_TOPIC="topic123")
check("both channels can be on at once", sorted(c.notify("T", "m")) == ["discord", "ntfy"] and len(posts) == 2)
posts.clear(); env()
check("no channel set: sends nothing", c.notify("T", "m") == [] and not posts)
print(f"\n{sum(OK)}/{len(OK)} checks passed"); sys.exit(0 if all(OK) else 1)
