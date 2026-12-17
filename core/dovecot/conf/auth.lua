-- ImagiroMail passdb/userdb for Dovecot 2.4 (replaces the 2.3 dict passdb/userdb
-- that went through podop). Same admin endpoints, same semantics:
--   /internal/dovecot/passdb/<user>  {"nopassword":"Y","allow_nets":"..."}  or 404
--   /internal/dovecot/userdb/<user>  {"quota_rule":"*:bytes=N"}              or 404
-- Passwords are checked by front/admin before IMAP is proxied here, so passdb
-- only says "known user, trusted networks". quota_rule (2.3 syntax) becomes
-- 2.4's quota_storage_size; 0 bytes meant unlimited in 2.3 and still does.
-- Rendered by start.py (jinja) so ADMIN_ADDRESS is a literal IP:port.

local json = require "cjson"

local ADMIN = "http://{{ ADMIN_ADDRESS }}/internal/dovecot/"
-- 2.4: options are the http_client_* settings without the prefix.
local http = dovecot.http.client {
  request_timeout = "10s",
  request_max_attempts = 3,
  connect_timeout = "5s",
}

local function quote(s)
  return (s:gsub("[^%w%.%-_@+]", function(c) return string.format("%%%02X", string.byte(c)) end))
end

-- returns ok(bool), notfound(bool), table-or-error
local function fetch(kind, user)
  local req = http:request { url = ADMIN .. kind .. "/" .. quote(user) }
  local resp = req:submit()
  local status = resp:status()
  if status == 404 then return false, true, "unknown user" end
  if status ~= 200 then return false, false, "admin " .. kind .. " HTTP " .. tostring(status) end
  local ok, data = pcall(json.decode, resp:payload())
  if not ok or type(data) ~= "table" then return false, false, "admin " .. kind .. " bad JSON" end
  return true, false, data
end

function auth_passdb_lookup(req)
  local ok, notfound, data = fetch("passdb", req.user)
  if notfound then return dovecot.auth.PASSDB_RESULT_USER_UNKNOWN, data end
  if not ok then return dovecot.auth.PASSDB_RESULT_INTERNAL_FAILURE, data end
  local fields = { nopassword = "y" }
  if data.allow_nets and data.allow_nets ~= "" then fields.allow_nets = data.allow_nets end
  return dovecot.auth.PASSDB_RESULT_OK, fields
end

local function shq(s)
  return "'" .. s:gsub("'", "'\\''") .. "'"
end

-- mail_home (/mail/<user>/dovecot-home, see dovecot.conf) is not created by
-- Dovecot 2.4 itself; without it the LMTP duplicate db fails. Runs in the
-- auth-worker (user mail) and only for users the admin just confirmed.
local function ensure_home(user)
  if user:find("/", 1, true) or user:sub(1, 1) == "." then return end
  local home = "/mail/" .. user .. "/dovecot-home"
  if os.rename(home, home) then return end
  os.execute("mkdir -p -m 0700 " .. shq(home))
end

function auth_userdb_lookup(req)
  local ok, notfound, data = fetch("userdb", req.user)
  if notfound then return dovecot.auth.USERDB_RESULT_USER_UNKNOWN, data end
  if not ok then return dovecot.auth.USERDB_RESULT_INTERNAL_FAILURE, data end
  ensure_home(req.user)
  local fields = {}
  local bytes = tonumber(tostring(data.quota_rule or ""):match("bytes=(%d+)"))
  if bytes and bytes > 0 then fields.quota_storage_size = tostring(bytes) .. "B" end
  return dovecot.auth.USERDB_RESULT_OK, fields
end

-- `doveadm ... -A` (nightly `fts optimize -A`) needs a user list; 2.3 had
-- iterate_disable = yes, so -A failed there. Every mailbox is /mail/<user>.
function auth_userdb_iterate()
  local users = {}
  local p = io.popen("ls -1 /mail")
  if p then
    for name in p:lines() do
      if name:find("@", 1, true) then users[#users + 1] = name end
    end
    p:close()
  end
  return users
end
