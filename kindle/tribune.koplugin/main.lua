--[[--
Daily Tribune: fetch a daily PDF newspaper from your own server.

* Wakes the Kindle at fetch_time (KOReader's WakeupMgr -> powerd rtcWakeup).
* Also fetches when you wake the Kindle yourself after fetch_time and today's paper is missing.
* Saves the paper as /mnt/us/documents/Tribune.pdf (reading position reset to page 1 for each edition).
* Optionally shows /mnt/us/tribune/frontpage.png as the sleep screen.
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
    local cfg = { url = "", fetch_time = "08:00", sleep_screen = "yes", wifi_off_after = "yes" }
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
end

function Tribune:onCloseWidget()
    if S.instance == self then S.instance = nil end
end

-- Stable callback references (so removeTasks/unschedule work across instances).
S.wake_cb = S.wake_cb or function()
    if S.instance then S.instance:onScheduledWake() end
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

function Tribune:onScheduledWake()
    log("scheduled wake-up")
    -- Ask powerd for more time before it suspends again (harmless if unsupported).
    if Device:isKindle() then
        os.execute("lipc-set-prop -i com.lab126.powerd deferSuspend 120 >/dev/null 2>&1")
    end
    self:fetch{ silent = true, reason = "wake", from_wake = true }
    self:scheduleNext()
end

function Tribune:onSuspend()
    self:scheduleNext()
end

function Tribune:onResume()
    self:scheduleNext()
    local cfg = readSettings()
    if cfg.url ~= "" and isPastFetchTime(cfg) and readState().last_fetch ~= today() then
        -- You woke it up yourself and today's paper is missing: get it now.
        UIManager:scheduleIn(3, function() self:fetch{ silent = true, reason = "resume" } end)
    end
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
        local ok, err = pcall(function() self:doFetch(cfg, opts, wifi_was_on) end)
        if not ok then
            log("fetch crashed:", err)
            S.busy = false
        end
    end
    if NetworkMgr:isOnline() then
        run()
    elseif opts.silent then
        -- No prompts for automatic fetches.
        local status = NetworkMgr:turnOnWifiAndWaitForConnection(run)
        if status == false then
            log("Wi-Fi connection failed (" .. tostring(opts.reason) .. ")")
            S.busy = false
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
    local ok, part = download(cfg.url .. "latest.pdf", PDF_PATH, true)
    if not ok then
        log("failed:", part)
        S.busy = false
        if not opts.silent then
            UIManager:show(InfoMessage:new{ text = _("Daily Tribune: download failed.\n\n") .. part })
        end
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

    local doc = self.ui and self.ui.document
    if doc and doc.file == PDF_PATH and self.ui.reloadDocument then
        self.ui:reloadDocument(function() install() end)
    else
        install()
    end

    local st = readState()
    st.last_fetch = today()
    st.last_fetch_time = os.date("%Y-%m-%d %H:%M")
    saveState(st)
    log("ok: new edition saved", img_ok and "(with front page image)" or "(no image)")

    if cfg.sleep_screen == "yes" and img_ok then
        self:applySleepScreen(true)
        if opts.from_wake then UIManager:nextTick(function() self:refreshSleepScreen() end) end
    end
    if opts.from_wake and cfg.wifi_off_after == "yes" and not wifi_was_on then
        UIManager:scheduleIn(2, function() NetworkMgr:turnOffWifi() end)
    end
    if not opts.from_wake then
        UIManager:show(Notification:new{ text = _("Today's Daily Tribune is ready.") })
    end
    S.busy = false
end

function Tribune:openPaper()
    if not lfs.attributes(PDF_PATH, "mode") then
        UIManager:show(InfoMessage:new{ text = _("No paper downloaded yet. Use 'Fetch today's paper now'.") })
        return
    end
    if self.ui.document then
        self.ui:switchDocument(PDF_PATH)
    else
        require("apps/reader/readerui"):showReader(PDF_PATH)
    end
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
        _("Sleep screen: ") .. (cfg.sleep_screen == "yes" and _("front page") or _("unchanged")),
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
                text = _("Status"),
                keep_menu_open = true,
                callback = function() UIManager:show(InfoMessage:new{ text = self:statusText() }) end,
            },
        },
    }
end

return Tribune
