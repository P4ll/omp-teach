local M = {}

function M.send(s, msg)
  msg.id = s.id
  s.pipe:write(vim.json.encode(msg) .. '\n')
end

local function receive_line(s, receive, line)
  receive(s, vim.json.decode(line))
end

local function reader(s, receive, disconnect)
  local rest = ''
  return function(err, data)
    if s.pipe:is_closing() then return end
    if not data then return disconnect(s, err) end
    local lines = vim.split(rest .. data, '\n', { plain = true })
    rest = table.remove(lines)
    for _, line in ipairs(lines) do
      local ok, why = pcall(receive_line, s, receive, line)
      if not ok then return disconnect(s, tostring(why)) end
    end
  end
end

function M.connect(s, path, receive, disconnect)
  local read = reader(s, receive, disconnect)
  s.pipe:connect(path, vim.schedule_wrap(function(err)
    if err then read(err) else s.pipe:read_start(vim.schedule_wrap(read)) end
  end))
end

return M
