--[[--
Daily Tribune: fetch a daily PDF newspaper from your own server.

* Wakes the Kindle at fetch_time (KOReader's WakeupMgr -> powerd rtcWakeup), downloads the paper, goes back to sleep.
* Also fetches when you wake the Kindle (or start KOReader) after fetch_time and today's paper is missing.
* Saves the paper as /mnt/us/documents/Tribune.pdf (reading position reset to page 1 for each edition).
* Optionally shows /mnt/us/tribune/frontpage.png as the sleep screen.
* Keeps the Kindle light while it sleeps: the paper is closed before sleep and re-opened when you wake it, because
  a big PDF held in RAM all night is what got KOReader killed once (it only has ~470 MB, shared with the Kindle system).
Settings: /mnt/us/tribune/settings.txt   Log: /mnt/us/tribune/log.txt
--]]--

local Device = require("device")
local DocSettings = require("docsettings")
local InfoMessage = require("ui/widget/infomessage")
local NetworkMgr = require("ui/network/manager")
local Notification = require("ui/widget/notification")
local UIManager = require("ui/uimanager")
local WidgetContainer = require("ui/widget/container/widgetcontainer")
local lfs = require("libs/libkoreader-lfs")
local logger = require("logger")
local _ = require("gettext")

local HOME = "/mnt/us/tribune"
if not Device:isKindle() then
    HOME = require("datastorage"):getDataDir() .. "/tribune"   -- for testing in the desktop emulator
end
local SETTINGS_FILE = HOME .. "/settings.txt"
local STATE_FILE = HOME .. "/state.txt"
local LOG_FILE = HOME .. "/log.txt"
local IMG_PATH = HOME .. "/frontpage.png"
local PDF_PATH = (Device:isKindle() and "/mnt/us/documents" or HOME) .. "/Tribune.pdf"
local VERSION = "2"

-- One plugin instance exists per screen (file browser / reader); share state between them.
local S = package.loaded["tribune_shared_state"] or {}
package.loaded["tribune_shared_state"] = S

local function log(...)
    local parts = { os.date("%Y-%m-%d %H:%M:%S") }
    for i = 1, select("#", ...) do parts[#parts + 1] = tostring(select(i, ...)) end
    local line = table.concat(parts, " ")
    logger.info("Tribune:", line)
    lfs.mkdir(HOME)
    local f = io.open(LOG_FILE, "a")
    if f then f:write(line, "\n"); f:close() end
    -- keep the log small
    local size = lfs.attributes(LOG_FILE, "size")
    if size and size > 64 * 1024 then os.rename(LOG_FILE, LOG_FILE .. ".old") end
end

local function readSettings()
    local cfg = { url = "", fetch_time = "08:00", sleep_screen = "yes", wifi_off_after = "yes",
                  open_on_wake = "yes",         -- open today's paper when you wake the Kindle
                  close_before_sleep = "yes" }  -- close it before sleeping, to keep memory free
    local f = io.open(SETTINGS_FILE, "r")
    if f then
        for line in f:lines() do
            local k, v = line:match("^%s*([%w_]+)%s*=%s*(.-)%s*$")
            if k and not line:match("^%s*#") then cfg[k] = v end
        end
        f:close()
    end
    if cfg.url ~= "" and not cfg.url:match("/$") then cfg.url = cfg.url .. "/" end
    local h, m = cfg.fetch_time:match("^(%d%d?):(%d%d)$")
    cfg.hour, cfg.min = tonumber(h) or 8, tonumber(m) or 0
    return cfg
end

local function readState()
    local st = {}
    local f = io.open(STATE_FILE, "r")
    if f then
        for line in f:lines() do
            local k, v = line:match("^([%w_]+)=(.*)$")
            if k then st[k] = v end
        end
        f:close()
    end
    return st
end

local function saveState(st)
    lfs.mkdir(HOME)
    local f = io.open(STATE_FILE, "w")
    if not f then return end
    for k, v in pairs(st) do f:write(k, "=", tostring(v), "\n") end
    f:close()
end

local function setState(k, v)
    local st = readState(); st[k] = v; saveState(st)
end

local function today() return os.date("%Y-%m-%d") end

local function secondsUntil(hour, min)
    local now = os.time()
    local t = os.date("*t", now)
    t.hour, t.min, t.sec = hour, min, 0
    local target = os.time(t)
    if target <= now + 30 then target = target + 24 * 3600 end
    return target - now
end

local function isPastFetchTime(cfg)
    local t = os.date("*t")
    return t.hour > cfg.hour or (t.hour == cfg.hour and t.min >= cfg.min)
end

-- Free RAM in MiB (the Kindle has ~470 MB in total; KOReader starts warning below 20%).
local function memFreeMiB()
    local ok, free = pcall(function() return (require("util").calcFreeMem()) end)
    return (ok and free) and math.floor(free / 1048576) or -1
end

local function batteryPercent()
    local ok, cap = pcall(function() return Device:getPowerDevice():getCapacity() end)
    return (ok and cap) or -1
end

-- Release what KOReader can spare: its page cache and any garbage. Cheap and safe.
local function trimMemory(why)
    local before = memFreeMiB()
    pcall(function() require("cache"):clear() end)
    collectgarbage("collect"); collectgarbage("collect")
    log("memory trim (" .. why .. "): free " .. before .. " -> " .. memFreeMiB() .. " MiB")
end

local function lipcGet(service, prop)
    if not Device:isKindle() then return "?" end
    local ok, out = pcall(function()
        local p = io.popen("lipc-get-prop " .. service .. " " .. prop .. " 2>/dev/null")
        if not p then return "?" end
        local line = p:read("*l"); p:close(); return line or "?"
    end)
    return ok and out or "?"
end
local function powerState() return lipcGet("com.lab126.powerd", "state") end     -- active | screenSaver | suspended | readyToSuspend
local function wifiState() return lipcGet("com.lab126.wifid", "cmState") end

-- Keep the Kindle from going back to the sleep screen while a job runs (the same property KOReader's keepalive plugin uses).
local function holdAwake(on, why)
    if not Device:isKindle() then return end
    local rc = os.execute("lipc-set-prop com.lab126.powerd preventScreenSaver " .. (on and "1" or "0") .. " >/dev/null 2>&1")
    log("hold awake " .. (on and "on" or "off") .. " (" .. why .. ") ->", tostring(rc))
end

-- Is the server really reachable? "Wi-Fi connected" only means linked to the router; the address and route may still be missing
-- ("Network is unreachable"), which is what the first timed download ran into. A plain TCP connect to the server tells the truth.
local function serverReachable(url)
    local host, port = url:match("^https?://([^/:]+):?(%d*)")
    if not host then return true end
    local ok = pcall(function()
        local c = require("socket").tcp()
        c:settimeout(3)
        local r = c:connect(host, tonumber(port) or 80)
        c:close()
        if not r then error("unreachable") end
    end)
    return ok
end

-- The reader showing today's paper, if it is open right now.
local function openPaperUI()
    local ok, ui = pcall(function() return require("apps/reader/readerui").instance end)
    if ok and ui and ui.document and ui.document.file == PDF_PATH then return ui end
end

local function closePaper(why)
    local ui = openPaperUI()
    if not ui then return false end
    local ok, err = pcall(function() ui:onHome() end)      -- same as the Home gesture: close the book, show the file browser
    log("paper closed (" .. why .. ")", ok and "" or tostring(err))
    return ok
end

-- Download url to path via a .part file. Returns true, or false + reason.
local function download(url, path, expect_pdf)
    local http = require("socket.http")
    local ltn12 = require("ltn12")
    local socket = require("socket")
    local socketutil = require("socketutil")
    local part = path .. ".part"
    local fh = io.open(part, "wb")
    if not fh then return false, "cannot write " .. part end
    socketutil:set_timeout(socketutil.FILE_BLOCK_TIMEOUT, socketutil.FILE_TOTAL_TIMEOUT)
    local code = socket.skip(1, http.request{
        url = url,
        headers = { ["Accept-Encoding"] = "identity" },
        sink = ltn12.sink.file(fh),
    })
    socketutil:reset_timeout()
    if code ~= 200 then
        os.remove(part)
        return false, "HTTP " .. tostring(code) .. " for " .. url
    end
    local size = lfs.attributes(part, "size") or 0
    if expect_pdf then
        local f = io.open(part, "rb")
        local head = f and f:read(5) or ""
        if f then f:close() end
        if head ~= "%PDF-" or size < 10 * 1024 then
            os.remove(part)
            return false, "downloaded file is not a valid PDF (" .. size .. " bytes)"
        end
    end
    return true, part
end

local Tribune = WidgetContainer:extend{
    name = "tribune",
    is_doc_only = false,
}

function Tribune:init()
    S.instance = self
    self.ui.menu:registerToMainMenu(self)
    self:scheduleNext()
    if not S.started then          -- once per KOReader start, not once per screen
        S.started = true
        log("plugin v" .. VERSION .. " started; free " .. memFreeMiB() .. " MiB; battery " .. batteryPercent() .. "%")
        self:hookWakeup()
        UIManager:scheduleIn(10, function() if S.instance then S.instance:onStartup() end end)
    end
end

function Tribune:onCloseWidget()
    if S.instance == self then S.instance = nil end
end

-- KOReader waits 15 s after an alarm wake-up before it runs our job (to tell the alarm from a button press).
-- If the Kindle drifts back to sleep inside that window the job never runs, so hold it awake from the first moment.
function Tribune:hookWakeup()
    local powerd = Device.powerd
    if not (Device:isKindle() and powerd and powerd.wakeupFromSuspend) or S.wake_hooked then return end
    S.wake_hooked = true
    local original = powerd.wakeupFromSuspend
    powerd.wakeupFromSuspend = function(pd, ...)
        log("woke from sleep (free " .. memFreeMiB() .. " MiB; power state " .. powerState() .. ")")
        return original(pd, ...)
    end
end

-- Stable callback references (so removeTasks/unschedule work across instances).
S.wake_cb = S.wake_cb or function()
    if S.instance then S.instance:onScheduledWake("wake") end
end
S.retry_cb = S.retry_cb or function()
    if S.instance and (S.job_pending or readState().last_fetch ~= today()) then S.instance:onScheduledWake("retry") end
end
S.test_cb = S.test_cb or function()
    if S.instance then S.instance:onScheduledWake("test") end
end
S.timer_cb = S.timer_cb or function()
    if S.instance then S.instance:fetch{ silent = true, reason = "timer" } end
    if S.instance then S.instance:scheduleNext() end
end

function Tribune:scheduleNext()
    local cfg = readSettings()
    if cfg.url == "" then return end
    local secs = secondsUntil(cfg.hour, cfg.min)
    -- While asleep: the RTC alarm wakes the Kindle (applied by KOReader when it suspends).
    if Device.wakeup_mgr then
        Device.wakeup_mgr:removeTasks(nil, S.wake_cb)
        Device.wakeup_mgr:addTask(secs, S.wake_cb)
    end
    -- While awake: a normal timer.
    UIManager:unschedule(S.timer_cb)
    UIManager:scheduleIn(secs, S.timer_cb)
    S.next_run = os.time() + secs
end

-- Put the Kindle back to sleep after a timed job, if the job is what woke its screen.
function Tribune:sleepAgain(why)
    holdAwake(false, why)
    if S.we_woke_it and Device.powerd and Device.powerd.toggleSuspend then
        S.we_woke_it = false
        UIManager:scheduleIn(3, function()
            local st = powerState()
            log("putting the Kindle back to sleep (" .. why .. "); power state " .. st)
            if st == "active" then Device.powerd:toggleSuspend() end
        end)
    end
end

-- The Kindle wakes from the alarm in its sleep-screen state, where Wi-Fi will not connect. Bring it fully awake first
-- (the same as a short press on the power button), then run cb.
function Tribune:wakeScreen(cb)
    local st = powerState()
    log("job: power state " .. st .. "; Wi-Fi " .. wifiState())
    if st == "active" or st == "?" or not (Device.powerd and Device.powerd.toggleSuspend) then return cb() end
    S.we_woke_it = true
    Device.powerd:toggleSuspend()
    local tries = 0
    local function poll()
        tries = tries + 1
        local now = powerState()
        if now == "active" or tries >= 20 then
            log("job: power state after waking the screen: " .. now .. " (" .. tries .. " checks)")
            return cb()
        end
        UIManager:scheduleIn(0.5, poll)
    end
    UIManager:scheduleIn(0.5, poll)
end

-- The timed job: wake, fetch, tidy up, sleep. Same path for the daily alarm, retries and the test.
function Tribune:onScheduledWake(reason)
    S.in_wake = true
    S.job_pending = true
    UIManager:scheduleIn(420, function() S.in_wake = false end)     -- never stay in "timed job" mode
    setState("last_wake", os.date("%Y-%m-%d %H:%M:%S") .. " (" .. tostring(reason) .. ")")
    log("TIMED WAKE-UP (" .. tostring(reason) .. "): job started; free " .. memFreeMiB() .. " MiB; battery " .. batteryPercent() .. "%")
    holdAwake(true, "timed job")
    -- Safety net first: if anything below stalls (Wi-Fi, a crash, the Kindle dozing off), wake again in 4 minutes and retry.
    if Device.wakeup_mgr then
        Device.wakeup_mgr:removeTasks(nil, S.retry_cb)
        Device.wakeup_mgr:addTask(240, S.retry_cb)
    end
    self:scheduleNext()
    self:wakeScreen(function()
        if S.instance then S.instance:fetch{ silent = true, reason = reason == "test" and "test" or "wake", from_wake = true } end
    end)
end

-- If the timed job fails (Wi-Fi not up, server busy), try again in 3 minutes, up to 3 times.
function Tribune:retryLater(why)
    if S.retry_day ~= today() then S.retry_day = today(); S.retries = 0 end
    S.retries = (S.retries or 0) + 1
    S.in_wake = false
    if S.retries > 3 or not Device.wakeup_mgr then
        S.job_pending = false
        log("giving up for now (" .. tostring(why) .. "); it will try again when you wake the Kindle")
        self:sleepAgain("gave up")
        return
    end
    log("retry " .. S.retries .. "/3 in 3 minutes (" .. tostring(why) .. ")")
    Device.wakeup_mgr:removeTasks(nil, S.retry_cb)
    Device.wakeup_mgr:addTask(180, S.retry_cb)
    UIManager:scheduleIn(180, S.retry_cb)
    self:sleepAgain("waiting for the retry")
end

function Tribune:onSuspend()
    self:scheduleNext()
    local cfg = readSettings()
    local open = openPaperUI() ~= nil
    log("going to sleep; free " .. memFreeMiB() .. " MiB; paper open: " .. tostring(open))
    if open and cfg.close_before_sleep == "yes" and not S.in_wake then
        S.reopen = true                                         -- put it back in front of you when you wake it
        UIManager:nextTick(function() closePaper("before sleep"); trimMemory("before sleep") end)
    else
        trimMemory("before sleep")
    end
end

function Tribune:onResume()
    self:scheduleNext()
    local cfg = readSettings()
    if cfg.url == "" or S.in_wake then return end              -- a timed job is running: it does its own tidying
    if isPastFetchTime(cfg) and readState().last_fetch ~= today() then
        -- You woke it up yourself and today's paper is missing: get it now (it opens when it arrives).
        UIManager:scheduleIn(3, function() self:fetch{ silent = true, reason = "resume" } end)
    else
        self:maybeOpenPaper("wake")
    end
end

-- After KOReader is (re)started, e.g. you launched it again after it was closed.
function Tribune:onStartup()
    local cfg = readSettings()
    if cfg.url == "" then return end
    if isPastFetchTime(cfg) and readState().last_fetch ~= today() then
        self:fetch{ silent = true, reason = "start" }
    else
        self:maybeOpenPaper("start")
    end
end

-- Open the paper when you wake the Kindle: the first time each day, and again whenever we closed it for sleep.
function Tribune:maybeOpenPaper(why)
    local cfg = readSettings()
    if cfg.open_on_wake ~= "yes" or not lfs.attributes(PDF_PATH, "mode") then S.reopen = false; return end
    local st = readState()
    local first_today = st.last_fetch == today() and st.opened ~= today()
    if not (S.reopen or first_today) then return end
    local ui = require("apps/reader/readerui").instance
    if ui and ui.document then S.reopen = false; return end    -- you are reading something else: leave it alone
    S.reopen = false
    setState("opened", today())
    log("opening today's paper (" .. why .. ")")
    UIManager:nextTick(function() if S.instance then S.instance:openPaper() end end)
end

function Tribune:applySleepScreen(enable)
    if enable then
        if G_reader_settings:readSetting("screensaver_document_cover") ~= IMG_PATH then
            G_reader_settings:saveSetting("tribune_prev_screensaver_type", G_reader_settings:readSetting("screensaver_type"))
            G_reader_settings:saveSetting("tribune_prev_screensaver_cover", G_reader_settings:readSetting("screensaver_document_cover"))
        end
        G_reader_settings:saveSetting("screensaver_type", "document_cover")
        G_reader_settings:saveSetting("screensaver_document_cover", IMG_PATH)
    else
        local prev_type = G_reader_settings:readSetting("tribune_prev_screensaver_type")
        local prev_cover = G_reader_settings:readSetting("tribune_prev_screensaver_cover")
        if prev_type then G_reader_settings:saveSetting("screensaver_type", prev_type) end
        if prev_cover then G_reader_settings:saveSetting("screensaver_document_cover", prev_cover) end
    end
    G_reader_settings:flush()
end

-- If the Kindle is showing its sleep screen right now, redraw it with the new front page.
function Tribune:refreshSleepScreen()
    if not Device.screen_saver_mode then return end
    local ok, err = pcall(function()
        local Screensaver = require("ui/screensaver")
        Screensaver:close_widget()
        Screensaver:setup()
        Screensaver:show()
    end)
    if not ok then log("sleep screen refresh failed:", err) end
end

-- Poll every few seconds until the server answers (up to ~1 minute), then call cb(true); cb(false) if it never does.
function Tribune:whenServerReachable(cfg, cb)
    local tries = 0
    local function poll()
        tries = tries + 1
        if serverReachable(cfg.url) then
            if tries > 1 then log("network ready after " .. tries .. " checks") end
            return cb(true)
        end
        if tries >= 15 then
            log("server not reachable after " .. tries .. " checks (Wi-Fi " .. wifiState() .. ")")
            return cb(false)
        end
        UIManager:scheduleIn(3, poll)
    end
    poll()
end

function Tribune:fetch(opts)
    opts = opts or {}
    if S.busy then return end
    local cfg = readSettings()
    if cfg.url == "" then
        if not opts.silent then
            UIManager:show(InfoMessage:new{ text = _("Daily Tribune: no server address yet.\n\nPut it in tribune/settings.txt (url=...) over USB.") })
        end
        return
    end
    S.busy = true
    local wifi_was_on = NetworkMgr:isWifiOn()
    local run = function()
        self:whenServerReachable(cfg, function(reachable)
            if not reachable then
                S.busy = false
                if not opts.silent then
                    UIManager:show(InfoMessage:new{ text = _("Daily Tribune: cannot reach the server.\n\nIs Wi-Fi connected?") })
                end
                if opts.from_wake and S.instance then S.instance:retryLater("server not reachable") end
                return
            end
            local ok, err = pcall(function() self:doFetch(cfg, opts, wifi_was_on) end)
            if not ok then
                log("fetch crashed:", err)
                S.busy = false
                if opts.from_wake and S.instance then S.instance:retryLater("crash") end
            end
        end)
    end
    if NetworkMgr:isOnline() then
        run()
    elseif opts.silent then
        -- No prompts for automatic fetches.
        S.waiting_wifi = true
        local status = NetworkMgr:turnOnWifiAndWaitForConnection(function() S.waiting_wifi = false; run() end)
        if status == false then
            log("Wi-Fi connection failed (" .. tostring(opts.reason) .. ")")
            S.waiting_wifi = false; S.busy = false
            if opts.from_wake then self:retryLater("no Wi-Fi") end
        else
            -- KOReader gives up silently after 45 s; do not wait for a callback that will never come.
            UIManager:scheduleIn(55, function()
                if not S.waiting_wifi then return end
                S.waiting_wifi = false; S.busy = false
                log("Wi-Fi did not come up in time (Wi-Fi " .. wifiState() .. "; power state " .. powerState() .. ")")
                if opts.from_wake and S.instance then S.instance:retryLater("Wi-Fi did not come up") end
            end)
        end
        -- safety: never stay busy forever
        UIManager:scheduleIn(180, function() S.busy = false end)
    else
        NetworkMgr:runWhenOnline(run)
        UIManager:scheduleIn(180, function() S.busy = false end)
    end
end

function Tribune:doFetch(cfg, opts, wifi_was_on)
    log("fetching (" .. tostring(opts.reason) .. ") from", cfg.url)
    lfs.mkdir(HOME)
    -- The query string tells the server's log how the Kindle is doing (battery, why it fetched); the server ignores it.
    local ok, part = download(cfg.url .. "latest.pdf?r=" .. tostring(opts.reason) .. "&bat=" .. batteryPercent() .. "&v=" .. VERSION, PDF_PATH, true)
    if not ok then
        log("failed:", part)
        S.busy = false
        if not opts.silent then
            UIManager:show(InfoMessage:new{ text = _("Daily Tribune: download failed.\n\n") .. part })
        end
        if opts.from_wake then self:retryLater("download failed") end
        return
    end
    local img_ok, img_part = download(cfg.url .. "frontpage.png", IMG_PATH, false)
    if img_ok then
        os.rename(img_part, IMG_PATH)
    else
        log("front page image failed:", img_part)
    end

    local function install()
        os.rename(part, PDF_PATH)
        -- New edition: forget the old reading position so it opens on the front page.
        pcall(function() DocSettings:open(PDF_PATH):purge() end)
    end

    if opts.from_wake and openPaperUI() then closePaper("before installing the new edition") end   -- no reload of a big PDF in the night
    local doc = self.ui and self.ui.document
    if doc and doc.file == PDF_PATH and self.ui.reloadDocument then
        self.ui:reloadDocument(function() install() end)
    else
        install()
    end

    local st = readState()
    st.last_fetch = today()
    st.last_fetch_time = os.date("%Y-%m-%d %H:%M")
    st.opened = nil                                     -- a new edition: it may be opened again
    saveState(st)
    log("ok: new edition saved", img_ok and "(with front page image)" or "(no image)")

    if cfg.sleep_screen == "yes" and img_ok then
        self:applySleepScreen(true)
        if opts.from_wake then UIManager:nextTick(function() self:refreshSleepScreen() end) end
    end
    if opts.from_wake and cfg.wifi_off_after == "yes" and not wifi_was_on then
        UIManager:scheduleIn(2, function() NetworkMgr:turnOffWifi() end)
    end
    S.busy = false
    S.retries = 0
    if opts.from_wake then
        -- Done. Leave the Kindle light and let it sleep again.
        trimMemory("timed job done")
        S.job_pending = false
        if Device.wakeup_mgr then Device.wakeup_mgr:removeTasks(nil, S.retry_cb) end      -- no retry needed
        UIManager:scheduleIn(4, function()
            log("TIMED WAKE-UP: job finished; free " .. memFreeMiB() .. " MiB; letting the Kindle sleep")
            S.in_wake = false
            if S.instance then S.instance:sleepAgain("job finished") else holdAwake(false, "job finished") end
        end)
    elseif opts.reason == "resume" or opts.reason == "start" then
        S.reopen = false
        UIManager:scheduleIn(1, function() if S.instance then S.instance:maybeOpenPaper(opts.reason) end end)
    else
        UIManager:show(Notification:new{ text = _("Today's Daily Tribune is ready.") })
    end
end

function Tribune:openPaper()
    if not lfs.attributes(PDF_PATH, "mode") then
        UIManager:show(InfoMessage:new{ text = _("No paper downloaded yet. Use 'Fetch today's paper now'.") })
        return
    end
    if openPaperUI() then return end
    local RUI = require("apps/reader/readerui")
    if RUI.instance and RUI.instance.document then
        RUI.instance:switchDocument(PDF_PATH)
    else
        RUI:showReader(PDF_PATH)
    end
end

-- Test of the whole timed path with the Kindle asleep: wake in 3 minutes, fetch, sleep again.
function Tribune:startTest()
    if not Device.wakeup_mgr then
        UIManager:show(InfoMessage:new{ text = _("This device cannot be woken by a timer, so the 8 AM download cannot work here.") })
        return
    end
    S.test_started = os.time()
    Device.wakeup_mgr:removeTasks(nil, S.test_cb)
    Device.wakeup_mgr:addTask(180, S.test_cb)
    log("TEST: timed wake-up requested in 180 s; waiting for you to put the Kindle to sleep")
    UIManager:show(InfoMessage:new{ text = _("Test started.\n\nPress the power button NOW to put the Kindle to sleep.\n\nAbout 3 minutes later it should wake by itself, download the paper and go back to sleep. Do not touch it.\n\nThen read tribune/log.txt, or open this menu > Status.") })
end

function Tribune:statusText()
    local cfg = readSettings()
    local st = readState()
    local next_run = S.next_run and os.date("%a %d %b, %H:%M", S.next_run) or _("not scheduled")
    return table.concat({
        _("Server: ") .. (cfg.url ~= "" and _("set") or _("NOT SET (edit tribune/settings.txt)")),
        _("Daily download at: ") .. cfg.fetch_time,
        _("Next scheduled download: ") .. next_run,
        _("Last download: ") .. (st.last_fetch_time or _("never")),
        _("Last timed wake-up: ") .. (st.last_wake or _("never")),
        _("Sleep screen: ") .. (cfg.sleep_screen == "yes" and _("front page") or _("unchanged")),
        _("Opens when you wake it: ") .. cfg.open_on_wake .. " · closed for sleep: " .. cfg.close_before_sleep,
        _("Free memory: ") .. memFreeMiB() .. " MiB · battery " .. batteryPercent() .. "%",
        _("Timed wake-up supported: ") .. (Device.wakeup_mgr and _("yes") or _("no")),
    }, "\n")
end

function Tribune:addToMainMenu(menu_items)
    menu_items.tribune = {
        text = _("Daily Tribune"),
        sorting_hint = "tools",
        sub_item_table = {
            {
                text = _("Fetch today's paper now"),
                callback = function() self:fetch{ silent = false, reason = "menu" } end,
            },
            {
                text = _("Open today's paper"),
                callback = function() self:openPaper() end,
            },
            {
                text = _("Use front page as sleep screen"),
                checked_func = function()
                    return G_reader_settings:readSetting("screensaver_document_cover") == IMG_PATH
                        and G_reader_settings:readSetting("screensaver_type") == "document_cover"
                end,
                callback = function()
                    local on = G_reader_settings:readSetting("screensaver_document_cover") == IMG_PATH
                    if not on and not lfs.attributes(IMG_PATH, "mode") then
                        UIManager:show(InfoMessage:new{ text = _("Download the paper first, then turn this on.") })
                        return
                    end
                    self:applySleepScreen(not on)
                end,
            },
            {
                text = _("Test the timed wake-up (3 min)"),
                callback = function() self:startTest() end,
            },
            {
                text = _("Status"),
                keep_menu_open = true,
                callback = function() UIManager:show(InfoMessage:new{ text = self:statusText() }) end,
            },
        },
    }
end

return Tribune
