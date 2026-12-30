local files = require('omp_teach.io.files')
local panel = require('omp_teach.ui.panel')
local api = vim.api
local ns = api.nvim_create_namespace('omp.teach')
local M = {}

function M.colors()
  local dark = vim.o.background == 'dark'
  api.nvim_set_hl(0, 'OmpTeachRange', { bg = dark and '#344d64' or '#c6e3fa', ctermbg = dark and 24 or 153 })
  api.nvim_set_hl(0, 'OmpTeachMark', { fg = dark and '#72d5ff' or '#00549a', bold = true })
end

function M.map(buf, key, fn)
  vim.keymap.set('n', key, fn, { buffer = buf, nowait = true, silent = true })
end

function M.open(s)
  vim.cmd.stopinsert()
  vim.cmd('tabnew')
  s.panel, s.text, s.tab = api.nvim_get_current_win(), api.nvim_get_current_buf(), api.nvim_get_current_tabpage()
  vim.bo[s.text].buftype, vim.bo[s.text].bufhidden, vim.bo[s.text].buflisted = 'nofile', 'wipe', false
  vim.bo[s.text].swapfile, vim.bo[s.text].undolevels = false, -1
  s.empty = api.nvim_create_buf(false, true)
  vim.bo[s.empty].modifiable, vim.bo[s.empty].bufhidden = false, 'hide'
  s.code = api.nvim_open_win(s.empty, false, { split = 'above', win = s.panel })
  vim.w[s.code].omp_teach_root = s.root
  api.nvim__ns_set(ns, { wins = { s.code } })
  local wo = vim.wo[s.panel]
  wo.number, wo.relativenumber, wo.signcolumn, wo.foldcolumn = false, false, 'no', '0'
  wo.wrap, wo.linebreak, wo.cursorline, wo.spell = true, true, false, false
end

function M.clear(s)
  if s.buf and api.nvim_buf_is_valid(s.buf) then api.nvim_buf_clear_namespace(s.buf, ns, 0, -1) end
  s.buf, s.first = nil, nil
end

local function code_buffer(s, buf)
  if buf ~= s.empty and vim.bo[buf].autoread then
    -- Entering a file buffer can otherwise reload it after the fragment was verified.
    local opts = { buf = buf, scope = 'local' }
    local autoread = api.nvim_get_option_value('autoread', opts)
    api.nvim_set_option_value('autoread', false, opts)
    local ok, err = pcall(api.nvim_win_set_buf, s.code, buf)
    if api.nvim_buf_is_valid(buf) then api.nvim_set_option_value('autoread', autoread, opts) end
    if not ok then error(err, 0) end
  else
    api.nvim_win_set_buf(s.code, buf)
  end
  local wo = vim.wo[s.code]
  wo.number, wo.signcolumn, wo.foldenable = true, 'yes', false
  wo.winbar = buf ~= s.empty
    and ' Файл: %<%{luaeval("vim.fs.relpath(vim.w.omp_teach_root, _A) or _A", expand("%:p"))}' or ''
end

function M.invalidate(s, message)
  M.clear(s)
  code_buffer(s, s.empty)
  s.invalid = message
end

local function show_fragment(s, buf, first, count)
  code_buffer(s, buf)
  s.buf, s.first, s.tick = buf, first, api.nvim_buf_get_changedtick(buf)
  if s.code_view and s.code_view[1] == buf then
    api.nvim_win_call(s.code, function() vim.fn.winrestview(s.code_view[2]) end)
  else
    api.nvim_win_set_cursor(s.code, { first, 0 })
    api.nvim_win_call(s.code, function()
      local room = math.max(0, api.nvim_win_get_height(s.code) - count)
      vim.fn.winrestview({ topline = math.max(1, first - math.floor(room / 2)) })
    end)
  end
  for row = first - 1, first + count - 2 do
    api.nvim_buf_set_extmark(buf, ns, row, 0, {
      line_hl_group = 'OmpTeachRange', sign_text = '▌', sign_hl_group = 'OmpTeachMark', priority = 200,
    })
  end
end

function M.show(s, preserve)
  local old_buf = api.nvim_win_get_buf(s.code)
  if not preserve then s.code_view = nil
  elseif old_buf ~= s.empty then s.code_view = { old_buf, api.nvim_win_call(s.code, vim.fn.winsaveview) } end
  M.clear(s)
  s.invalid = nil
  if s.stale then
    code_buffer(s, s.empty)
  else
    local step = s.level.steps[s.level.index]
    local ok, buf, first = pcall(files.resolve, s.root, step)
    if ok then show_fragment(s, buf, first, #step.lines)
    else M.invalidate(s, tostring(buf)) end
  end
  panel.draw(s, preserve)
  panel.draw_list(s, not preserve)
end

function M.recheck(s)
  if s.stale then return end
  local ok, buf, first = pcall(files.resolve, s.root, s.level.steps[s.level.index])
  if not ok or buf ~= s.buf or first ~= s.first or api.nvim_buf_get_changedtick(buf) ~= s.tick then M.show(s, true) end
end

local function close_sidebar(s)
  local win = s.list
  s.list = nil
  local focused = api.nvim_get_current_win() == win
  api.nvim_win_close(win, false)
  if focused then api.nvim_set_current_win(s.panel) end
end

local function open_sidebar(s)
  local buf = api.nvim_create_buf(false, true)
  vim.bo[buf].bufhidden = 'wipe'
  s.list = api.nvim_win_call(s.panel, function()
    return api.nvim_open_win(buf, false, { split = 'left', win = -1, width = 30 })
  end)
  local wo = vim.wo[s.list]
  wo.winfixwidth, wo.wrap, wo.cursorline = true, false, true
  wo.number, wo.relativenumber, wo.signcolumn, wo.foldcolumn = false, false, 'no', '0'
  return buf
end

function M.sidebar(s)
  if s.list and (vim.o.columns < 120 or s.list_hidden) then
    close_sidebar(s)
  elseif not s.list and vim.o.columns >= 120 and not s.list_hidden then
    return open_sidebar(s)
  end
end

function M.close(s)
  local windows = { s.panel, s.code }
  if s.list then table.insert(windows, 1, s.list) end
  for _, win in ipairs(windows) do
    if api.nvim_win_is_valid(win) and #api.nvim_list_wins() > 1 then
      -- Never force a modified file out of its last window.
      pcall(api.nvim_win_close, win, false)
    end
  end
  if s.empty and api.nvim_buf_is_valid(s.empty) and #vim.fn.win_findbuf(s.empty) == 0 then
    api.nvim_buf_delete(s.empty, { force = true })
  end
end

return M
