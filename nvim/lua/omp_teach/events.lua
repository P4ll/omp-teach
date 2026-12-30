local actions = require('omp_teach.actions')
local panel = require('omp_teach.ui.panel')
local requests = require('omp_teach.requests')
local session = require('omp_teach.session')
local view = require('omp_teach.ui.view')
local api = vim.api
local M = {}

function M.resize(s)
  if not api.nvim_win_is_valid(s.panel) then return end
  actions.sidebar(s)
  api.nvim_win_set_height(s.panel, math.min(11, math.max(4, math.floor(vim.o.lines * 0.35))))
  panel.buttons(s)
end

local function redraw_buttons(s)
  if api.nvim_win_is_valid(s.panel) then panel.buttons(s) end
end

local function buffer_saved(s, event)
  if not s.queue_pause or vim.bo[event.buf].buftype ~= '' then return end
  vim.schedule(function()
    if session.active() ~= s or not s.queue_pause or not api.nvim_win_is_valid(s.panel) then return end
    requests.next_edit(s)
    panel.buttons(s)
  end)
end

local function window_closed(s, event)
  local win = tonumber(event.match)
  if win == s.popup then s.popup = nil end
  if win == s.list then s.list, s.list_hidden = nil, true end
  if win == s.panel or win == s.code then vim.schedule(s.stop) end
end

local function fragment_changed(s, event)
  if event.buf ~= s.buf or api.nvim_buf_get_changedtick(event.buf) == s.tick then return end
  local tick = s.tick
  vim.schedule(function()
    if session.active() ~= s or s.buf ~= event.buf or s.tick ~= tick
        or not (api.nvim_win_is_valid(s.code) and api.nvim_win_is_valid(s.panel)) then return end
    view.invalidate(s, 'Фрагмент изменён в Neovim. Правки не затронуты.')
    panel.draw(s, true)
  end)
end

function M.watch(s)
  s.group = api.nvim_create_augroup('OmpTeach', { clear = true })
  local function on(events, handler)
    api.nvim_create_autocmd(events, { group = s.group, callback = function(event) handler(s, event) end })
  end
  on('ColorScheme', view.colors)
  on('TabEnter', session.track_mouse)
  on('TabLeave', session.leave_tab)
  on('VimResized', M.resize)
  on({ 'BufWritePost', 'BufReadPost', 'BufModifiedSet', 'BufUnload' }, buffer_saved)
  on('WinResized', redraw_buttons)
  on('WinClosed', window_closed)
  on({ 'TextChanged', 'TextChangedI', 'BufReadPost' }, fragment_changed)
end

return M
