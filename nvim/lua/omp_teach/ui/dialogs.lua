local panel = require('omp_teach.ui.panel')
local popup = require('omp_teach.ui.popup')
local api = vim.api
local M = {}

function M.prompt(s, kind, submit)
  local failure = s.level.steps[s.level.index].failure
  local prefill = kind == 'question' and failure and failure.type == kind and failure.question
    or kind == 'edit' and not s.edit and s.edit_report and s.edit_report.error and s.edit_report.item.question or ''
  local title = kind == 'edit' and ' Правка · Enter отправить · Esc отменить ' or ' Вопрос · Enter отправить · Esc отменить '
  local buf = popup.open(s, title, vim.split(prefill, '\n', { plain = true }), true)
  vim.keymap.set({ 'i', 'n' }, '<CR>', function()
    local question = vim.trim(table.concat(api.nvim_buf_get_lines(buf, 0, -1, false), '\n'))
    popup.dismiss(s)
    if question ~= '' then submit(question, question == prefill and failure and failure.preset) end
  end, { buffer = buf, nowait = true, silent = true })
  vim.cmd.startinsert({ bang = true })
end

function M.diff(s)
  local report = s.diff_report
  if not report then return end
  local lines = {}
  for _, change in ipairs(report.changes or {}) do
    local path = panel.plain(change.file)
    lines[#lines + 1] = '--- ' .. (change.before == vim.NIL and '/dev/null' or panel.plain(change.from or path))
    lines[#lines + 1] = '+++ ' .. (change.after == vim.NIL and '/dev/null' or path)
    local patch = change.diff or vim.diff(change.before ~= vim.NIL and change.before or '',
      change.after ~= vim.NIL and change.after or '', { result_type = 'unified', ctxlen = 0 })
    if patch ~= '' then vim.list_extend(lines, vim.split(patch:gsub('\n$', ''), '\n', { plain = true })) end
  end
  if report.limited then lines[#lines + 1] = 'Часть diff недоступна: размер или формат файла.' end
  if #lines == 0 then lines[1] = 'Эта правка не изменила текст файлов.' end
  popup.preview(s, ' Diff правки · Esc закрыть ', lines, true)
end

local function queue_rows(s)
  local rows, items = {}, {}
  if s.edit then
    items[1] = s.edit
    rows[1] = (s.edit.cancel and 'Отмена…: ' or s.edit.waiting and 'Готова, ждёт ответа: ' or 'Активная: ')
      .. panel.plain(s.edit.question)
  end
  for _, item in ipairs(s.edit_queue) do
    items[#items + 1] = item
    rows[#rows + 1] = ('Ожидает: %s'):format(panel.plain(item.question))
  end
  if s.queue_pause then rows[#rows + 1] = s.queue_pause end
  return rows, items
end

function M.queue(s, cancel)
  local rows, items = queue_rows(s)
  popup.choose(s, ' Правки · Enter запрос · x отменить ', rows, 1, function(row)
    local item = items[row]
    if item then
      local file = item.level.steps[item.index].file
      popup.preview(s, ' Запрос правки ', vim.split(file .. '\n\n' .. item.question, '\n', { plain = true }))
    end
  end, function(row)
    if items[row] then cancel(items[row]) end
  end)
end

function M.report(s)
  local lines = {}
  if s.edit_report then
    local edit = s.edit_report
    lines[1] = (edit.error and 'Правка не завершена: ' .. edit.error or 'Правка завершена.')
    if edit.answer and edit.answer ~= '' then vim.list_extend(lines, vim.split(edit.answer, '\n', { plain = true })) end
  end
  if s.edit_warning then lines[#lines + 1] = s.edit_warning end
  if s.queue_pause then lines[#lines + 1] = s.queue_pause end
  if #lines == 0 then lines[1] = 'Нет результата правки.' end
  popup.preview(s, ' Результат правки ', lines)
end

return M
