local api = vim.api
local M = {}

function M.plain(text)
  return (text:gsub('[%z\1-\31\127]', ' '))
end

function M.fill(buf, lines)
  vim.bo[buf].modifiable = true
  api.nvim_buf_set_lines(buf, 0, -1, false, lines)
  vim.bo[buf].modifiable = false
end

function M.step_rows(s, marked)
  local rows = {}
  local level = s.level
  for i, item in ipairs(level.steps) do
    local mark = marked and (i == level.index and '› ' or i < level.index and '✓ ' or '· ') or ''
    rows[i] = ('%s%d. %s'):format(mark, i, M.plain(item.title))
  end
  return rows
end

local function edit_label(s, width)
  local tag = s.edit and (s.edit.cancel and '×' or s.edit.waiting and '↳' or '…')
    or s.queue_pause and 'Ⅱ' or s.edit_report and (s.edit_report.error and '!' or '✓') or ''
  local queue = #s.edit_queue > 0 and '+' .. #s.edit_queue or ''
  return 'f' .. tag .. queue .. (width >= 84 and ' Правка' or '')
end

local function button_labels(s, width)
  local level = s.level
  local step = level.steps[level.index]
  local parts = {}
  local function button(n, label)
    parts[#parts + 1] = ('%%%d@v:lua.require\'omp_teach\'.click@%s%%T'):format(n, label)
  end
  local at_end = level.index == #level.steps
  local enter = at_end and (level.parent and 'К вызову' or s.loading and 'Ожидание' or 'Конец') or 'Далее'
  button(2, width >= 55 and 'Enter ' .. enter or (at_end and s.loading and '↵…' or '↵'))
  button(4, width >= 55 and 'BS Назад' or 'BS')
  button(3, s.pending and (width >= 55 and '? Ждём…' or '?…') or step.unread and '?+' or (width >= 65 and '? Вопрос' or '?'))
  button(8, width >= 65 and (step.children and 'g ✓ Вызов' or 'g Вызов') or (step.children and 'g✓' or 'g'))
  if s.editable then button(6, edit_label(s, width)) end
  if width >= 31 then button(9, width >= 55 and 'Space Меню' or '␣') end
  if width >= 44 then button(1, 'q') end
  return table.concat(parts, ' ')
end

local function short_title(text, limit)
  local full = M.plain(text)
  local title = vim.fn.strcharpart(full, 0, limit)
  return title .. (#title < #full and '…' or '')
end

local function breadcrumbs(level, width)
  local parent = level.parent
  if not parent then return '' end
  if width < 88 then
    local depth = 2
    while parent.parent do depth, parent = depth + 1, parent.parent end
    return '↳' .. depth .. ' '
  end
  local limit = width >= 115 and 16 or 9
  local previous = short_title(parent.steps[level.call].title, limit)
  local current = short_title(level.steps[level.index].title, limit)
  return ((parent.parent and '… › ' or '') .. previous .. ' › ' .. current .. ' · '):gsub('%%', '%%%%')
end

function M.buttons(s)
  local width = api.nvim_win_get_width(s.panel)
  local level = s.level
  local progress = ('%d/%d%s'):format(level.index, #level.steps, s.loading and '…' or s.partial and '*' or '')
  local prefix = ('%%#OmpTeachMark#%%10@v:lua.require\'omp_teach\'.click@ %s%s %%T%%*'):format(breadcrumbs(level, width), progress)
  vim.wo[s.panel].winbar = prefix .. '%=' .. button_labels(s, width) .. ' '
end

function M.draw_list(s, move)
  if not s.list then return end
  local level = s.level
  local view = api.nvim_win_call(s.list, vim.fn.winsaveview)
  M.fill(api.nvim_win_get_buf(s.list), M.step_rows(s, true))
  vim.wo[s.list].winbar = (' Шаги %d/%d%s'):format(level.index, #level.steps, s.loading and '…' or '')
  if move then api.nvim_win_set_cursor(s.list, { level.index, 0 })
  else api.nvim_win_call(s.list, function() vim.fn.winrestview(view) end) end
end

local function step_lines(s)
  local step = s.level.steps[s.level.index]
  local first = s.first or step.first
  local location = (s.invalid or s.stale) and (M.plain(step.file) .. ':') or 'Строки '
  local lines = { M.plain(step.title), ('%s%d–%d'):format(location, first, first + #step.lines - 1), '' }
  local function add(text)
    vim.list_extend(lines, vim.split(text, '\n', { plain = true }))
  end
  local function add_pair(pair, text)
    add('\nВы: ' .. pair.question)
    pair.row = #lines + 1
    add(text)
  end
  if s.stale then
    add('Разбор устарел. f — обновить; очередь ждёт проверки маршрута.')
  elseif s.invalid then
    add(s.invalid .. ' r — проверить снова.')
  else
    add(step.explanation)
    for _, pair in ipairs(step.history) do add_pair(pair, pair.answer) end
    if step.failure then add_pair(step.failure, step.failure.error) end
  end
  return lines
end

function M.draw(s, preserve)
  local lines = step_lines(s)
  local view = preserve and api.nvim_win_call(s.panel, vim.fn.winsaveview) or { lnum = 1, col = 0, topline = 1 }
  M.fill(s.text, lines)
  api.nvim_win_call(s.panel, function() vim.fn.winrestview(view) end)
  M.buttons(s)
end

return M
