local view = require('omp_teach.ui.view')
local api = vim.api
local M = {}

function M.dismiss(s)
  if not s.popup then return end
  local win = s.popup
  s.popup = nil
  if not api.nvim_win_is_valid(win) then return end
  local focused = api.nvim_get_current_win() == win
  if focused then vim.cmd.stopinsert() end
  api.nvim_win_close(win, true)
  if focused and api.nvim_win_is_valid(s.panel) then api.nvim_set_current_win(s.panel) end
end

function M.open(s, title, lines, editable)
  local buf = api.nvim_create_buf(false, true)
  vim.bo[buf].bufhidden = 'wipe'
  api.nvim_buf_set_lines(buf, 0, -1, false, lines)
  vim.bo[buf].modifiable = editable
  local height = math.min(#lines, math.max(1, api.nvim_win_get_height(s.panel) - 1))
  local width = math.max(1, api.nvim_win_get_width(s.panel) - 2)
  if vim.fn.strdisplaywidth(title) > width then title = '' end
  s.popup = api.nvim_open_win(buf, true, { relative = 'win', win = s.panel, anchor = 'SW',
    row = api.nvim_win_get_height(s.panel), col = 0, width = width,
    height = height, style = 'minimal', border = 'rounded', title = title })
  vim.wo[s.popup].wrap = editable
  vim.keymap.set({ 'i', 'n' }, '<Esc>', function() M.dismiss(s) end, { buffer = buf, nowait = true, silent = true })
  view.map(buf, 'q', s.stop)
  return buf
end

function M.choose(s, title, rows, selected, apply, remove)
  if #rows == 0 then rows = { 'Пусто' } end
  local buf = M.open(s, title, rows, false)
  vim.wo[s.popup].cursorline = true
  api.nvim_win_set_cursor(s.popup, { selected, 0 })
  local function invoke(callback)
    return function()
      local row = api.nvim_win_get_cursor(s.popup)[1]
      M.dismiss(s)
      callback(row)
    end
  end
  view.map(buf, '<CR>', invoke(apply))
  if remove then view.map(buf, 'x', invoke(remove)) end
  return buf
end

function M.preview(s, title, lines, diff)
  local buf = M.open(s, title, lines, false)
  if diff then vim.bo[buf].filetype = 'diff' end
  vim.wo[s.popup].wrap = true
  view.map(buf, '<CR>', function() M.dismiss(s) end)
end

return M
