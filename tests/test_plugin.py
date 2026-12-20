#!/usr/bin/env python3
"""Runs the KOReader plugin (kindle/tribune.koplugin/main.lua) in a simulated KOReader: a fake Kindle, a fake UI event loop,
a fake network and a temp folder instead of /mnt/us. It cannot replace a test on the real device (see docs), but it catches
logic and runtime errors in the timed job, retries, memory handling and open-on-wake.

    pip install lupa          (development only)
    python tests/test_plugin.py
"""
import os, re, sys, tempfile
from lupa import LuaRuntime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN = os.path.join(ROOT, "kindle", "tribune.koplugin", "main.lua")

PRELUDE = r"""
local TMP = ...
-- everything the plugin writes under /mnt/us goes to a temp folder
local real_open, real_rename, real_remove = io.open, os.rename, os.remove
local function map(p) return (type(p) == "string") and p:gsub("^/mnt/us", TMP) or p end
io.open = function(p, m) return real_open(map(p), m) end
os.rename = function(a, b) return real_rename(map(a), map(b)) end
os.remove = function(p) return real_remove(map(p)) end
EXEC = {}
os.execute = function(cmd) EXEC[#EXEC + 1] = cmd; return 0 end

NOW = 0                    -- fake seconds since the test started
TASKS, TICKS, SHOWN, EVENTS = {}, {}, {}, {}
local function ev(s) EVENTS[#EVENTS + 1] = s end
function RUN(secs)         -- advance the fake clock, running what is due
    local target = NOW + secs
    while true do
        while #TICKS > 0 do table.remove(TICKS, 1)() end
        table.sort(TASKS, function(a, b) return a.at < b.at end)
        local t = TASKS[1]
        if not t or t.at > target then break end
        table.remove(TASKS, 1); NOW = math.max(NOW, t.at); t.fn()
    end
    NOW = target
    while #TICKS > 0 do table.remove(TICKS, 1)() end
end

local UIManager = {}
function UIManager:scheduleIn(secs, fn) TASKS[#TASKS + 1] = { at = NOW + secs, fn = fn } end
function UIManager:unschedule(fn) for i = #TASKS, 1, -1 do if TASKS[i].fn == fn then table.remove(TASKS, i) end end end
function UIManager:nextTick(fn) TICKS[#TICKS + 1] = fn end
function UIManager:show(w) SHOWN[#SHOWN + 1] = w.text or w.name or "widget" end

READER = { instance = nil, shown = {} }
function READER:showReader(file) ev("showReader " .. file); READER.instance = { document = { file = file }, onHome = function() ev("onHome"); READER.instance = nil end } end

WAKEUP = { added = {} }
function WAKEUP:addTask(secs, cb) self.added[#self.added + 1] = { secs = secs, cb = cb } end
function WAKEUP:removeTasks(epoch, cb) for i = #self.added, 1, -1 do if self.added[i].cb == cb then table.remove(self.added, i) end end end

POWER_STATE = "screenSaver"
POWERD = { woke = 0 }
function POWERD:wakeupFromSuspend(ts) self.woke = self.woke + 1 end
function POWERD:toggleSuspend()          -- same as a short press on the power button
    ev("toggleSuspend (" .. POWER_STATE .. ")")
    if POWER_STATE == "active" then POWER_STATE = "suspended" else POWER_STATE = "active" end
end
io.popen = function(cmd)
    local val = "?"
    if cmd:find("powerd state") then val = POWER_STATE elseif cmd:find("cmState") then val = NET.wifi and "CONNECTED" or "NA" end
    return { read = function() return val end, close = function() end }
end
DEVICE = { wakeup_mgr = WAKEUP, powerd = POWERD }
function DEVICE:isKindle() return true end
function DEVICE:getPowerDevice() return { getCapacity = function() return 77 end } end

NET = { online = false, wifi = false, fail_next = 0, unreachable = 0, downloads = {} }
function NET:isWifiOn() return self.wifi end
function NET:isOnline() return self.online end
function NET:turnOnWifiAndWaitForConnection(cb)
    if self.no_connect then ev("wifi on (never connects)"); return nil end     -- KOReader only logs after 45 s and never calls back
    self.wifi = true; self.online = true; ev("wifi on"); cb(); return true
end
function NET:turnOffWifi() self.wifi = false; self.online = false; ev("wifi off") end
function NET:runWhenOnline(cb) cb() end

package.preload["device"] = function() return DEVICE end
package.preload["docsettings"] = function() return { open = function() return { purge = function() end } end } end
package.preload["ui/widget/infomessage"] = function() return { new = function(_, t) return t end } end
package.preload["ui/widget/notification"] = function() return { new = function(_, t) return t end } end
package.preload["ui/network/manager"] = function() return NET end
package.preload["ui/uimanager"] = function() return UIManager end
package.preload["ui/widget/container/widgetcontainer"] = function()
    local W = {}; W.__index = W
    function W:extend(t) t.__index = t; return setmetatable(t, { __index = W }) end
    return W
end
package.preload["libs/libkoreader-lfs"] = function()
    return { mkdir = function(p) os.execute("mkdir " .. p) end,
             attributes = function(p, what)
                 local f = real_open(map(p), "rb"); if not f then return nil end
                 local size = f:seek("end"); f:close()
                 if what == "size" then return size end
                 return what == "mode" and "file" or { size = size, mode = "file" }
             end }
end
package.preload["logger"] = function() return { info = function() end } end
package.preload["gettext"] = function() return function(s) return s end end
package.preload["util"] = function() return { calcFreeMem = function() return 120 * 1048576, 474 * 1048576 end } end
package.preload["cache"] = function() return { clear = function() ev("cache cleared") end } end
package.preload["apps/reader/readerui"] = function() return READER end
package.preload["datastorage"] = function() return { getDataDir = function() return TMP end } end
package.preload["ltn12"] = function() return { sink = { file = function(fh) return function(chunk) if chunk then fh:write(chunk) else fh:close() end return 1 end end } } end
package.preload["socketutil"] = function() return { set_timeout = function() end, reset_timeout = function() end, FILE_BLOCK_TIMEOUT = 1, FILE_TOTAL_TIMEOUT = 1 } end
package.preload["socket"] = function()
    return { skip = function(n, ...) return select(n + 1, ...) end,
             tcp = function() return { settimeout = function() end, close = function() end,
                connect = function(self, host, port)        -- Wi-Fi is linked but there is no route yet, for the first N tries
                    if NET.unreachable > 0 then NET.unreachable = NET.unreachable - 1; return nil, "Network is unreachable" end
                    return 1
                end } end }
end
package.preload["socket.http"] = function()
    return { request = function(req)
        NET.downloads[#NET.downloads + 1] = req.url
        if NET.fail_next > 0 then NET.fail_next = NET.fail_next - 1; req.sink(nil); return 1, 503 end
        local body = req.url:match("latest%.pdf") and ("%PDF-1.7\n" .. string.rep("x", 20000)) or "PNGDATA"
        req.sink(body); req.sink(nil)
        return 1, 200
    end }
end
SETTINGS = {}
G_reader_settings = { readSetting = function(_, k) return SETTINGS[k] end, saveSetting = function(_, k, v) SETTINGS[k] = v end, flush = function() end }
"""

def fresh(settings_extra="", past_fetch_time=True, started=True):
    """New simulated KOReader: returns (lua, tribune_instance, tmp_dir)."""
    tmp = tempfile.mkdtemp(prefix="tribune-plugin-").replace("\\", "/")
    os.makedirs(tmp + "/tribune"); os.makedirs(tmp + "/documents")
    ft = "00:00" if past_fetch_time else "23:59"
    open(tmp + "/tribune/settings.txt", "w").write(f"url=http://test.invalid:8090/TOKEN/\nfetch_time={ft}\n{settings_extra}")
    lua = LuaRuntime(unpack_returned_tuples=True)
    lua.eval("function(src, tmp) return assert(load(src))(tmp) end")(PRELUDE, tmp)
    src = open(PLUGIN, encoding="utf-8").read()
    Tribune = lua.eval("function(src) return assert(load(src, 'main.lua'))() end")(src)
    if started: lua.execute("package.loaded['tribune_shared_state'].started = true")    # skip the 10 s start-up check unless a test wants it
    inst = lua.eval("function(T) local o = setmetatable({ ui = { menu = { registerToMainMenu = function() end } } }, { __index = T }); return o end")(Tribune)
    return lua, inst, tmp

def events(lua): return "\n".join(str(v) for v in lua.eval("EVENTS").values())
def urls(lua): return "\n".join(str(v) for v in lua.eval("NET.downloads").values())

def log_text(tmp): return open(tmp + "/tribune/log.txt", encoding="utf-8").read() if os.path.exists(tmp + "/tribune/log.txt") else ""
def state(tmp):
    return dict(l.split("=", 1) for l in open(tmp + "/tribune/state.txt").read().split("\n") if "=" in l) if os.path.exists(tmp + "/tribune/state.txt") else {}

CHECKS = []
def check(name, ok, detail=""):
    ok = bool(ok); CHECKS.append(ok); print(("  ok   " if ok else "  FAIL ") + name + (f"   [{detail}]" if detail and not ok else ""))

def scenario_timed_job():
    print("1. The 08:00 timed job (Kindle asleep, Wi-Fi off)")
    lua, t, tmp = fresh(started=False)
    lua.execute("RUN(0)"); t.init(t)
    check("daily wake-up scheduled with the power manager", lua.eval("#WAKEUP.added") >= 1)
    check("wake hook installed", "plugin v2 started" in log_text(tmp))
    lua.execute("POWERD:wakeupFromSuspend(0)")                       # the Kindle wakes: KOReader's event, 15 s before it runs the job
    log = log_text(tmp)
    check("logs the power state the moment it wakes", "woke from sleep" in log and "power state screenSaver" in log, log[-300:])
    lua.execute("S = package.loaded['tribune_shared_state']; S.wake_cb()")   # KOReader runs the job
    lua.execute("RUN(14)")
    log = log_text(tmp)
    check("fetched, with battery and reason in the request", "latest.pdf?r=wake&bat=77" in urls(lua), urls(lua))
    check("paper and front page saved", os.path.exists(tmp + "/documents/Tribune.pdf") and os.path.exists(tmp + "/tribune/frontpage.png"))
    check("state records today's fetch", state(tmp).get("last_fetch") == __import__("datetime").date.today().isoformat(), str(state(tmp)))
    check("sleep screen set to the front page", lua.eval("SETTINGS.screensaver_document_cover") == "/mnt/us/tribune/frontpage.png")
    check("Wi-Fi turned off again", "wifi off" in events(lua), events(lua))
    ev_ = events(lua); lg = log_text(tmp)
    check("wakes the screen fully BEFORE turning Wi-Fi on", "toggleSuspend (screenSaver)" in ev_ and ev_.index("toggleSuspend (screenSaver)") < ev_.index("wifi on"), ev_)
    check("job finishes, releases the hold and puts the Kindle back to sleep", "TIMED WAKE-UP: job finished" in lg and "hold awake off" in lg and "toggleSuspend (active)" in ev_, lg[-500:] + ev_)
    check("no fallback wake-up is left over after success", lua.eval("(function() for _, x in ipairs(WAKEUP.added) do if x.secs == 240 then return true end end return false end)()") is False)
    check("next daily wake-up scheduled again", lua.eval("#WAKEUP.added") >= 1)

def scenario_retry():
    print("2. The server is busy: retry, then succeed")
    lua, t, tmp = fresh()
    lua.execute("RUN(0)"); t.init(t)
    lua.execute("NET.fail_next = 1; S = package.loaded['tribune_shared_state']; S.wake_cb(); RUN(5)")
    log = log_text(tmp)
    check("failure is logged and a retry is booked", "retry 1/3 in 3 minutes" in log, log[-300:])
    check("retry is also a timer task (it fires if the Kindle stays awake)", lua.eval("#TASKS") >= 1)
    lua.execute("RUN(200)")                                          # the retry fires
    check("retry downloads the paper", os.path.exists(tmp + "/documents/Tribune.pdf") and state(tmp).get("last_fetch"), log_text(tmp)[-300:])
    os.remove(tmp + "/tribune/state.txt"); open(tmp + "/tribune/log.txt", "w").close()       # a new day: nothing fetched yet
    lua.execute("NET.fail_next = 99; S.retries = 0; S.retry_day = nil; S.wake_cb(); RUN(5); RUN(200); RUN(200); RUN(200); RUN(200)")
    check("gives up after 3 retries without looping", log_text(tmp).count("retry ") <= 8 and "giving up for now" in log_text(tmp), log_text(tmp)[-400:])

def scenario_sleep_and_wake():
    print("3. You read the paper, put the Kindle to sleep and wake it")
    lua, t, tmp = fresh(past_fetch_time=False)
    open(tmp + "/documents/Tribune.pdf", "wb").write(b"%PDF-1.7" + b"x" * 20000)
    open(tmp + "/tribune/state.txt", "w").write("last_fetch=" + __import__("datetime").date.today().isoformat() + "\nopened=" + __import__("datetime").date.today().isoformat() + "\n")
    lua.execute("RUN(0)"); t.init(t)
    lua.execute("S = package.loaded['tribune_shared_state']; READER.instance = { document = { file = '/mnt/us/documents/Tribune.pdf' }, onHome = function() EVENTS[#EVENTS+1] = 'onHome'; READER.instance = nil end }")
    t.onSuspend(t); lua.execute("RUN(1)")
    ev = events(lua)
    check("paper closed before sleep", "onHome" in ev and "paper closed (before sleep)" in log_text(tmp), ev + log_text(tmp)[-300:])
    check("memory trimmed before sleep", "cache cleared" in ev and "memory trim (before sleep)" in log_text(tmp))
    t.onResume(t); lua.execute("RUN(2)")
    ev = events(lua)
    check("paper re-opened when you wake it", "showReader /mnt/us/documents/Tribune.pdf" in ev, ev)
    # another book is open: leave it alone
    lua.execute("EVENTS = {}; READER.instance = { document = { file = '/mnt/us/documents/other.epub' } }; S.reopen = true")
    t.onResume(t); lua.execute("RUN(2)")
    check("does not interfere when you are reading another book", "showReader" not in events(lua))

def scenario_first_wake_of_day():
    print("4. Morning: the timed job ran at 08:00, you press the power button at 09:15")
    lua, t, tmp = fresh()
    lua.execute("RUN(0)"); t.init(t)
    lua.execute("S = package.loaded['tribune_shared_state']; S.wake_cb(); RUN(10)")           # 08:00 job
    lua.execute("EVENTS = {}"); t.onResume(t); lua.execute("RUN(2)")
    ev = events(lua)
    check("today's paper opens on the first wake", "showReader /mnt/us/documents/Tribune.pdf" in ev, ev)
    lua.execute("EVENTS = {}; READER.instance = nil"); t.onResume(t); lua.execute("RUN(2)")
    check("but not again on every later wake", "showReader" not in events(lua))

def scenario_restart_and_test_menu():
    print("5. KOReader restarted after being killed; and the 3-minute test")
    lua, t, tmp = fresh(started=False)
    lua.execute("RUN(0)"); t.init(t); lua.execute("RUN(11)")        # onStartup runs 10 s after start
    check("after a restart it fetches today's paper and opens it", os.path.exists(tmp + "/documents/Tribune.pdf") and "(start)" in log_text(tmp), log_text(tmp)[-300:])
    lua, t, tmp = fresh(past_fetch_time=False)
    lua.execute("RUN(0)"); t.init(t); t.startTest(t)
    check("test books a wake-up in 180 s", lua.eval("(function() for _, x in ipairs(WAKEUP.added) do if x.secs == 180 then return true end end return false end)()"))
    lua.execute("S = package.loaded['tribune_shared_state']; S.test_cb(); RUN(10)")
    check("test runs the real timed job and logs it", "TIMED WAKE-UP (test)" in log_text(tmp) and os.path.exists(tmp + "/documents/Tribune.pdf"), log_text(tmp)[-300:])

def scenario_wifi_never_comes_up():
    print("6. Wi-Fi does not come up after the alarm (what happened in the first real test)")
    lua, t, tmp = fresh()
    lua.execute("RUN(0)"); t.init(t)
    lua.execute("POWER_STATE = 'screenSaver'; NET.no_connect = true; S = package.loaded['tribune_shared_state']; S.wake_cb()")
    check("a fallback wake-up is booked as soon as the job starts", lua.eval("(function() for _, x in ipairs(WAKEUP.added) do if x.secs == 240 then return true end end return false end)()"))
    lua.execute("RUN(2)")
    check("the screen is woken before Wi-Fi is tried", "toggleSuspend (screenSaver)" in events(lua), events(lua))
    lua.execute("RUN(60)")
    lg = log_text(tmp)
    check("it notices that Wi-Fi never came up (KOReader never calls back)", "Wi-Fi did not come up in time" in lg, lg[-500:])
    check("it books a retry and puts the Kindle back to sleep", "retry 1/3" in lg and "putting the Kindle back to sleep" in lg, lg[-500:])
    check("no download was attempted", urls(lua) == "")
    lua.execute("NET.no_connect = false; RUN(200)")
    check("the retry succeeds once Wi-Fi works", os.path.exists(tmp + "/documents/Tribune.pdf") and "TIMED WAKE-UP: job finished" in log_text(tmp), log_text(tmp)[-500:])

def scenario_route_not_ready():
    print("7. Wi-Fi is linked but the network is not ready yet (what the second real test hit)")
    lua, t, tmp = fresh()
    lua.execute("RUN(0)"); t.init(t)
    lua.execute("POWER_STATE = 'screenSaver'; NET.unreachable = 3; S = package.loaded['tribune_shared_state']; S.wake_cb(); RUN(40)")
    lg = log_text(tmp)
    check("it waits until the server answers instead of failing at once", "network ready after 4 checks" in lg, lg[-500:])
    check("then downloads in the same job, with no retry needed", os.path.exists(tmp + "/documents/Tribune.pdf") and "retry 1/3" not in lg and "TIMED WAKE-UP: job finished" in lg, lg[-500:])
    check("the download came after the waiting, not before", lg.index("network ready") < lg.index("fetching (wake)"))

def scenario_server_never_reachable():
    print("8. The server never becomes reachable")
    lua, t, tmp = fresh()
    lua.execute("RUN(0)"); t.init(t)
    lua.execute("POWER_STATE = 'screenSaver'; NET.unreachable = 999; S = package.loaded['tribune_shared_state']; S.wake_cb(); RUN(80)")
    lg = log_text(tmp)
    check("it gives up waiting after about a minute and says why", "server not reachable after 15 checks" in lg, lg[-500:])
    check("no download is attempted, a retry is booked, the Kindle sleeps again", urls(lua) == "" and "retry 1/3" in lg and "putting the Kindle back to sleep" in lg, lg[-500:])
    lua.execute("NET.unreachable = 0; RUN(260)")
    check("the retry succeeds when the network is back", os.path.exists(tmp + "/documents/Tribune.pdf") and "TIMED WAKE-UP: job finished" in log_text(tmp), log_text(tmp)[-600:])

if __name__ == "__main__":
    for s in (scenario_timed_job, scenario_retry, scenario_sleep_and_wake, scenario_first_wake_of_day, scenario_restart_and_test_menu, scenario_wifi_never_comes_up, scenario_route_not_ready, scenario_server_never_reachable):
        s()
    print(f"\n{sum(CHECKS)}/{len(CHECKS)} checks passed")
    sys.exit(0 if all(CHECKS) else 1)
