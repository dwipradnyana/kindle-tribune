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

# --- reporting to Uptime Kuma
import types
calls = []
class Resp:
    def __init__(self, code, ok=True): self.status_code = code; self.ok = code < 400; self._ok = ok
    def json(self): return {"ok": self._ok}
fake = types.ModuleType("requests")
fake.get = lambda url, **kw: (calls.append((url, kw)) or Resp(200))
fake.post = lambda url, **kw: (calls.append((url, kw)) or Resp(200))
sys.modules["requests"] = fake
PUSH = "https://kuma.example.org/api/push/AbC123xyz"
def env(**kv): c.read_env = lambda name: kv.get(name, "")
env(KUMA_PUSH_URL=PUSH + "?status=up&msg=OK&ping=")        # a copied URL comes with its own query string
check("Kuma: all fine -> status=up", c.push_kuma(True, "OK: all good") is True and calls[-1][1]["params"]["status"] == "up")
check("Kuma: the copied query string is replaced, not duplicated", calls[-1][0] == PUSH and "?" not in calls[-1][0])
check("Kuma: a problem -> status=down with the reason", c.push_kuma(False, "The Kindle has not downloaded today's paper.") and calls[-1][1]["params"]["status"] == "down" and "Kindle" in calls[-1][1]["params"]["msg"])
c.push_kuma(False, "x" * 1000)
check("Kuma: the message is shortened", len(calls[-1][1]["params"]["msg"]) <= 240)
calls.clear(); env(KUMA_PUSH_URL="https://evil.example/collect?x=1")
check("a URL that is not a Kuma push URL is never called", c.push_kuma(False, "m") is None and not calls)
env()
check("no Kuma URL: nothing is sent and the caller can tell", c.push_kuma(True, "m") is None and not calls)
fake.get = lambda url, **kw: Resp(404, ok=False)
env(KUMA_PUSH_URL=PUSH)
check("Kuma refuses (unknown token): reported as not delivered", c.push_kuma(False, "m") is False)
fake.get = lambda url, **kw: (_ for _ in ()).throw(ConnectionError("down"))
check("Kuma unreachable: no crash, reported as not delivered", c.push_kuma(False, "m") is False)
calls.clear(); env(NTFY_TOPIC="topic123")
check("ntfy still works as an optional second channel", c.notify("T", "m") is True and calls and "ntfy.sh/topic123" in calls[0][0])
print(f"\n{sum(OK)}/{len(OK)} checks passed"); sys.exit(0 if all(OK) else 1)
