local files = require('omp_teach.io.files')
local socket = require('omp_teach.io.launch_socket')
local api, uv = vim.api, vim.uv
local M = {}
local busy = false
local saved_file = 'Нужен сохранённый текстовый файл.'
local outside = 'Файл находится вне проекта Neovim.'

local function notify(message)
  vim.notify('Teach: ' .. message, vim.log.levels.WARN)
end

local function finish(err, path)
  busy = false
  if err then return notify(err) end
  local ok, why = pcall(function() require('omp_teach').connect(path) end)
  if not ok then notify('Не удалось открыть разбор: ' .. tostring(why)) end
end

local function receive_launch(reply, done)
  if reply and type(reply.error) == 'string' then return done(reply.error) end
  local path = reply and reply.socket
  if type(path) ~= 'string' or path:sub(1, 1) ~= '/' or path:find('\0', 1, true) then
    return done(socket.interrupted)
  end
  done(nil, path)
end

local function send_launch(ctx, root, file, path, done)
  local buf = ctx.buf
  if not api.nvim_buf_is_loaded(buf) or vim.bo[buf].modified or api.nvim_buf_get_name(buf) ~= ctx.name
    or api.nvim_buf_get_changedtick(buf) ~= ctx.tick then return done(saved_file) end
  socket.request(path, { type = 'launch', root = root, file = file,
    first = ctx.first, last = ctx.last, visual = ctx.visual }, function(reply) receive_launch(reply, done) end)
end

local function resolve_target(root, name, done)
  local prefix = files.prefix(root)
  uv.fs_realpath(name, function(_, file)
    if not file then return done(saved_file) end
    if file:sub(1, #prefix) ~= prefix then return done(outside) end
    uv.fs_stat(file, function(_, stat)
      if not stat or stat.type ~= 'file' then return done(saved_file) end
      done(nil, file)
    end)
  end)
end

local function launch_in_project(ctx, root, done)
  if not root then return done('Не удалось определить корень проекта Neovim.') end
  local project = vim.fn.sha256(root):sub(1, 20)
  resolve_target(root, ctx.name, function(err, file)
    if err then return done(err) end
    socket.discover(ctx.dir, root, project, ctx.uid, vim.schedule_wrap(function(path, why)
      if not path then return done(why) end
      send_launch(ctx, root, file, path, done)
    end))
  end)
end

function M.start(first, last, visual)
  if busy then return notify('Запрос на разбор уже выполняется.') end
  local buf = api.nvim_get_current_buf()
  local name, tick = api.nvim_buf_get_name(buf), api.nvim_buf_get_changedtick(buf)
  if name == '' or vim.bo[buf].modified or vim.bo[buf].buftype ~= '' then return notify(saved_file) end
  local cwd = vim.fn.getcwd()
  local user = uv.os_get_passwd()
  if not user or user.uid < 0 then return notify('Не удалось определить владельца сокетов OMP.') end
  local dir = vim.env.OMP_TEACH_RUNTIME
  if not dir or dir == '' then dir = '/tmp/omp-teach-sessions-' .. user.uid end
  busy = true
  local done = vim.schedule_wrap(finish)
  local ctx = { buf = buf, name = name, tick = tick, dir = dir, uid = user.uid, first = first, last = last, visual = visual }
  uv.fs_realpath(cwd, vim.schedule_wrap(function(_, root) launch_in_project(ctx, root, done) end))
end

return M
