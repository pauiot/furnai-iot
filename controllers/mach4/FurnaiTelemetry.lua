--[[
FurnAI telemetri — Mach4 modülü (SALT OKUNUR).

Kurulum:
  1. Bu dosyayı  C:\Mach4Hobby\Modules\FurnaiTelemetry.lua  olarak kopyalayın.
  2. Screen Editor → Screen Load Script sonuna:
       package.path = package.path .. ";" .. wx.wxGetCwd() .. "\\Modules\\?.lua"
       FurnaiTelemetry = require("FurnaiTelemetry")
  3. Screen Editor → PLC Script sonuna:
       if FurnaiTelemetry then FurnaiTelemetry.tick() end
  4. Aynı PC'de cnc_pc_agent.py --mode mach4 çalıştırın (localhost:47111'i dinler, dosya hash'i ekler,
     HMAC ile imzalayıp Pi'ye iletir).

Kurallar:
  * Hiçbir mc.*Set* / mcCntlGcodeExecute / mcCntlCycleStart çağrısı yoktur ve eklenmemelidir.
  * Her API çağrısı pcall içindedir: bir hata PLC betiğini durdurmamalıdır.
  * UDP engellemesizdir (settimeout(0)); ağ sorunu Mach4'ü yavaşlatmaz.
  * API adları Mach4 sürümüne göre farklılık gösterebilir; Mach4 API belgesinden (mcLua) doğrulayın.
]]

local M = {}
local socket_ok, socket = pcall(require, "socket")
local udp = nil
local last_sent = 0
local PERIOD = 0.2          -- 5 Hz
local TARGET_HOST, TARGET_PORT = "127.0.0.1", 47111

local function call(fn, ...)
  if type(fn) ~= "function" then return nil end
  local ok, value = pcall(fn, ...)
  if ok then return value end
  return nil
end

local function json_value(v)
  local t = type(v)
  if t == "number" then
    if v ~= v or v == math.huge or v == -math.huge then return "null" end
    return string.format("%.4f", v)
  elseif t == "string" then
    return '"' .. v:gsub('\\', '\\\\'):gsub('"', '\\"'):gsub('[%c]', ' ') .. '"'
  elseif t == "boolean" then
    return v and "true" or "false"
  end
  return "null"
end

local function encode(tbl)
  local parts = {}
  for k, v in pairs(tbl) do
    parts[#parts + 1] = '"' .. k .. '":' .. json_value(v)
  end
  return "{" .. table.concat(parts, ",") .. "}"
end

local function signal_state(inst, id)
  local handle = call(mc.mcSignalGetHandle, inst, id)
  if handle == nil then return nil end
  return call(mc.mcSignalGetState, handle)
end

function M.tick()
  if not socket_ok then return end
  local now = socket.gettime()
  if now - last_sent < PERIOD then return end
  last_sent = now
  if udp == nil then
    udp = socket.udp()
    udp:settimeout(0)
  end

  local inst = mc.mcGetInstance()
  local values = {
    tool = call(mc.mcToolGetCurrent, inst),
    line = call(mc.mcCntlGetGcodeLineNbr, inst),
    ctrl_state = call(mc.mcCntlGetState, inst),
    feed_override = call(mc.mcCntlGetFRO, inst),
    spindle_override = call(mc.mcSpindleGetOverride, inst),
    rpm_cmd = call(mc.mcSpindleGetCommandRPM, inst),
    spindle_rpm = call(mc.mcSpindleGetSensorRPM, inst),
    feed_prog = call(mc.mcCntlGetPoundVar, inst, mc.SV_FEEDRATE),
    x = call(mc.mcAxisGetPos, inst, mc.X_AXIS),
    y = call(mc.mcAxisGetPos, inst, mc.Y_AXIS),
    z = call(mc.mcAxisGetPos, inst, mc.Z_AXIS),
    machine_enabled = signal_state(inst, mc.OSIG_MACHINE_ENABLED),
  }
  local message = {
    app = "Mach4",
    app_version = call(mc.mcCntlGetBuild, inst),
    file = call(mc.mcCntlGetGcodeFileName, inst),
    ts = now,
  }
  local payload = '{"app":' .. json_value(message.app) ..
    ',"app_version":' .. json_value(message.app_version) ..
    ',"file":' .. json_value(message.file) ..
    ',"ts":' .. json_value(message.ts) ..
    ',"values":' .. encode(values) .. '}'
  pcall(function() udp:sendto(payload, TARGET_HOST, TARGET_PORT) end)
end

return M
