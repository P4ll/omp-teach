local uv = vim.uv
local M = { interrupted = 'Соединение с OMP прервано или сессия не отвечает.' }
local none = 'Нет активной сессии OMP в этом проекте. Запустите OMP из корня проекта.'
local unsafe = 'Каталог сокетов OMP должен принадлежать текущему пользователю и иметь права 0700.'

local function gone(err)
  return err and (err:match('^ENOENT') or err:match('^ECONNREFUSED'))
end

local function reply_reader(launch, timer, finish)
  local pending, input = false, ''
  return function(read_err, data)
    if read_err or not data then return finish() end
    input = input .. data
    if #input > 8192 then return finish() end
    while true do
      local newline = input:find('\n', 1, true)
      if not newline then return end
      local ok, reply = pcall(vim.json.decode, input:sub(1, newline - 1))
      if not ok or type(reply) ~= 'table' then return finish() end
      if not launch or reply.pending ~= true then return finish(reply) end
      if pending then return finish() end
      pending = true
      input = input:sub(newline + 1)
      timer:start(120000, 0, function() finish() end)
      vim.schedule(function() vim.notify('Teach: OMP готовит разбор…', vim.log.levels.INFO) end)
    end
  end
end

function M.request(path, message, done)
  local pipe, timer = uv.new_pipe(false), uv.new_timer()
  local closed = false
  local function finish(reply, err)
    if closed then return end
    closed = true
    timer:close()
    pipe:close()
    done(reply, gone(err))
  end
  local read = reply_reader(message.type == 'launch', timer, finish)
  timer:start(2500, 0, function() finish() end)
  pipe:connect(path, function(err)
    if closed then return end
    if err then return finish(nil, err) end
    pipe:write(vim.json.encode(message) .. '\n', function(write_err)
      if write_err then finish() end
    end)
    pipe:read_start(function(read_err, data)
      if not closed then read(read_err, data) end
    end)
  end)
end

local function probe(path, pid, ctx, seen)
  uv.fs_lstat(path, function(err, entry)
    if not entry then return seen(nil, not gone(err)) end
    if entry.type ~= 'socket' or entry.uid ~= ctx.uid then return seen() end
    M.request(path, { type = 'probe', root = ctx.root }, function(reply, stale)
      if reply and reply.pid == pid then return seen(path) end
      if reply and type(reply.error) == 'string' then return seen() end
      seen(nil, not stale)
    end)
  end)
end

local function probe_directory(scan, prefix, ctx, done)
  local remaining, count, found, broken = 1, 0, nil, false
  local function seen(path, failed)
    if path then count, found = count + 1, path end
    broken = broken or failed
    remaining = remaining - 1
    if remaining ~= 0 then return end
    if count > 1 then return done(nil, 'Найдено несколько сессий OMP этого проекта. Оставьте одну.') end
    if broken then return done(nil, M.interrupted) end
    if count == 0 then return done(nil, none) end
    done(found)
  end
  -- Filter by project before connecting; only a successful probe authorizes launch data.
  for name in uv.fs_scandir_next, scan do
    local pid, nonce = name:match('^' .. ctx.project .. '%-(%d+)%-([0-9a-f]+)$')
    if nonce and #nonce == 6 then
      remaining = remaining + 1
      probe(prefix .. name, tonumber(pid), ctx, seen)
    end
  end
  seen()
end

function M.discover(dir, root, project, uid, done)
  dir = dir:gsub('/+$', '')
  local directory = dir == '' and '/' or dir
  local ctx = { root = root, project = project, uid = uid }
  uv.fs_lstat(directory, function(err, stat)
    if not stat then return done(nil, gone(err) and none or unsafe) end
    if stat.type ~= 'directory' or stat.uid ~= uid or bit.band(stat.mode, 511) ~= 448 then return done(nil, unsafe) end
    uv.fs_scandir(directory, function(_, scan)
      if not scan then return done(nil, 'Не удалось прочитать каталог сокетов OMP.') end
      probe_directory(scan, dir .. '/', ctx, done)
    end)
  end)
end

return M
