local actions = require('omp_teach.actions')
local messages = require('omp_teach.messages')
local session = require('omp_teach.session')
local M = { toggle = session.toggle }

function M.connect(path, standalone)
  return session.connect(path, standalone, messages.receive)
end

function M.click(n, clicks, button)
  local s = session.active()
  if s and button == 'l' and clicks == 1 then vim.schedule(function() actions.button(s, n) end) end
end

return M
