local popup = require('omp_teach.ui.popup')
local transport = require('omp_teach.io.transport')
local view = require('omp_teach.ui.view')
local api = vim.api
local M = {}
local active

function M.active()
  return active
end

function M.track_mouse(s)
  if api.nvim_get_current_tabpage() == s.tab and not vim.o.mouse:find('[an]') then
    s.old_mouse = vim.o.mouse
    vim.o.mouse = 'a'
  end
end

local function restore_mouse(s)
  if s.old_mouse and vim.o.mouse == 'a' then vim.o.mouse = s.old_mouse end
end

function M.leave_tab(s)
  if api.nvim_get_current_tabpage() ~= s.tab then return end
  restore_mouse(s)
  s.old_mouse = nil
end

function M.open(s)
  s.home, s.homebuf = api.nvim_get_current_win(), api.nvim_get_current_buf()
  s.home_tab = api.nvim_get_current_tabpage()
  view.open(s)
  M.track_mouse(s)
end

local function restore_focus(s)
  if s.return_tab and api.nvim_tabpage_is_valid(s.return_tab) then
    api.nvim_set_current_tabpage(s.return_tab)
  elseif api.nvim_win_is_valid(s.home) then
    api.nvim_set_current_win(s.home)
  end
end

local function quit_standalone(s)
  if not s.standalone or #api.nvim_list_wins() ~= 1 or api.nvim_get_current_win() ~= s.home then return end
  for _, buf in ipairs(api.nvim_list_bufs()) do
    if vim.bo[buf].modified then return end
  end
  if api.nvim_get_current_buf() == s.homebuf and api.nvim_buf_get_name(s.homebuf) == '' then vim.cmd.quit() end
end

function M.stop(s)
  if active ~= s then return end
  active = nil
  if s.group then api.nvim_del_augroup_by_id(s.group) end
  if not s.pipe:is_closing() then s.pipe:close() end
  if not s.panel then return end
  local restore = api.nvim_get_current_tabpage() == s.tab
  view.clear(s)
  popup.dismiss(s)
  restore_mouse(s)
  view.close(s)
  if restore then restore_focus(s) end
  quit_standalone(s)
end

local function disconnect(s, err)
  M.stop(s)
  if err then vim.notify('Teach: ' .. err, vim.log.levels.ERROR) end
end

function M.connect(path, standalone, receive)
  if active then error('В этом Neovim уже открыт разбор Teach') end
  local s = { pipe = vim.uv.new_pipe(false), standalone = standalone, request = 0, edit_queue = {} }
  s.stop = function() M.stop(s) end
  active = s
  transport.connect(s, path, receive, disconnect)
  return true
end

local function other_tab(s)
  local back = s.return_tab or s.home_tab
  if api.nvim_tabpage_is_valid(back) then return back end
  for _, tab in ipairs(api.nvim_list_tabpages()) do
    if tab ~= s.tab then return tab end
  end
end

function M.toggle()
  local s = active
  if not s or not s.tab then
    vim.notify('Teach: нет открытого разбора.', vim.log.levels.INFO)
    return
  end
  local current = api.nvim_get_current_tabpage()
  if current == s.tab then
    local back = other_tab(s)
    if back then
      api.nvim_set_current_tabpage(back)
    else
      vim.cmd.tabnew()
      s.return_tab = api.nvim_get_current_tabpage()
    end
  else
    s.return_tab = current
    api.nvim_set_current_tabpage(s.tab)
    view.recheck(s)
  end
end

return M
