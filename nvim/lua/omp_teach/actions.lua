local dialogs = require('omp_teach.ui.dialogs')
local files = require('omp_teach.io.files')
local panel = require('omp_teach.ui.panel')
local popup = require('omp_teach.ui.popup')
local requests = require('omp_teach.requests')
local route = require('omp_teach.route')
local session = require('omp_teach.session')
local transport = require('omp_teach.io.transport')
local view = require('omp_teach.ui.view')
local api = vim.api
local M = {}

local prompts = {
  { 's', 'Объясни проще' }, { 'd', 'Объясни подробнее' }, { 'e', 'Приведи пример' },
  { 'w', 'Почему сделано так?' }, { 'b', 'Что будет, если убрать этот код?' },
}

function M.navigate(s, level, index, travel)
  route.move(s, level, index, travel)
  api.nvim_set_current_win(s.panel)
  view.show(s)
  transport.send(s, { type = 'position', frame = level.frame, index = index })
end

local function ask(s, kind, question, preset, call)
  if #question > 16000 then
    vim.notify('Teach: слишком длинный запрос.', vim.log.levels.WARN)
    return
  end
  if kind == 'edit' then
    requests.enqueue(s, question)
    return panel.buttons(s)
  end
  local msg = requests.begin(s, kind, question, preset, call)
  panel.draw(s, true)
  transport.send(s, msg)
end

local function prompt(s, kind)
  dialogs.prompt(s, kind, function(question, preset) ask(s, kind, question, preset) end)
end

local function question(s)
  if requests.can_ask(s) then prompt(s, 'question') end
end

local function edit(s)
  if s.editable and not s.loading then prompt(s, 'edit') end
end

local function preset_action(text)
  return function(s)
    if requests.can_ask(s) then ask(s, 'question', text, true) end
  end
end

local function pick_step(s)
  s.direction = nil
  popup.choose(s, ' Шаги ', panel.step_rows(s, false), s.level.index, function(index) M.navigate(s, s.level, index) end)
end

local function levels(s)
  local rows, stack = {}, route.stack(s)
  for i, pos in ipairs(stack) do
    rows[i] = ('%d › %s'):format(i, panel.plain(pos.level.steps[pos.index].title))
  end
  popup.choose(s, ' Уровни ', rows, #rows, function(row)
    local pos = stack[row]
    M.navigate(s, pos.level, pos.index)
  end)
end

local function dive(s)
  if not requests.can_ask(s) then return end
  local step = s.level.steps[s.level.index]
  local row = api.nvim_win_get_cursor(s.code)[1]
  local text = api.nvim_buf_get_lines(s.buf, row - 1, row, false)[1] or ''
  local call = (row - s.first) .. ':' .. text
  local child = step.children and step.children[call]
  if child and pcall(files.resolve, s.root, child.steps[1]) then return M.navigate(s, child, 1) end
  -- Refresh snapshots in one stable frame set; don't add a new branch during a write.
  if s.edit or #s.edit_queue > 0 then
    vim.notify('Teach: новый вызов доступен после правок.', vim.log.levels.INFO)
    return
  end
  ask(s, 'dive', ('Разбери подробнее вызов в %s:%d'):format(step.file, row), nil, call)
end

local function jump(s, delta)
  local level, index = route.travel(s, delta)
  if level then
    s.direction = nil
    M.navigate(s, level, index, true)
  elseif delta > 0 then
    -- Legacy terminals send the same byte for Ctrl-I and Tab.
    pick_step(s)
  end
end

local function back(s) jump(s, -1) end
local function forward(s) jump(s, 1) end

local function last_answer(s)
  local step = s.level.steps[s.level.index]
  local pair = step.failure or step.history[#step.history]
  if not pair or not pair.row or s.invalid or s.stale then return end
  step.unread = nil
  api.nvim_win_set_cursor(s.panel, { pair.row, 0 })
  api.nvim_win_call(s.panel, function() vim.cmd('normal! zt') end)
  panel.buttons(s)
end

local function queue(s)
  dialogs.queue(s, function(item)
    requests.cancel(s, item)
    panel.buttons(s)
  end)
end

local function focus_code(s)
  if s.buf then api.nvim_set_current_win(s.code) end
end

local function recheck(s)
  if s.invalid then view.show(s, true) end
end

function M.sidebar(s)
  local buf = view.sidebar(s)
  if not buf then return end
  view.map(buf, '<CR>', function()
    if session.active() ~= s or s.popup then return end
    s.direction = nil
    M.navigate(s, s.level, api.nvim_win_get_cursor(s.list)[1])
  end)
  view.map(buf, 'm', function() s.list_hidden = true; M.sidebar(s) end)
  view.map(buf, 'q', s.stop)
  panel.draw_list(s, true)
end

local function toggle_sidebar(s)
  s.list_hidden = s.list ~= nil
  M.sidebar(s)
end

local function session_items(s, item)
  if s.editable then
    item('F  Запросы правок', queue)
    item('R  Отчёт о правке', dialogs.report)
    if s.diff_report then item('D  Diff последней правки', dialogs.diff) end
  end
  if s.base then item('Git: ' .. panel.plain(s.base) .. ' · только коммиты' .. (s.dirty and ' (рабочие правки исключены)' or '')) end
  if s.partial then item(s.partial) end
end

local function menu(s)
  local rows, handlers = {}, {}
  local function item(text, handler)
    rows[#rows + 1] = text
    handlers[#rows] = handler
  end
  item('t  Шаги', pick_step)
  item('B  Уровни', levels)
  item('Ctrl-O  Назад по истории', back)
  item('Ctrl-I  Вперёд по истории', forward)
  item('a  Последний ответ', last_answer)
  if s.buf then item('c  К коду (Ctrl-W j — назад)', focus_code) end
  item('m  Боковой список (от 120 колонок)', toggle_sidebar)
  if s.invalid then item('r  Перепроверить шаг', recheck) end
  if s.pending then item(('Ждём ответ · шаг %d: %s'):format(s.pending.index, panel.plain(s.pending.question))) end
  for _, preset in ipairs(prompts) do item(preset[1] .. '  ' .. preset[2], preset_action(preset[2])) end
  session_items(s, item)
  item('<leader>T  Свернуть Teach', session.toggle)
  item('q  Закрыть Teach', s.stop)
  local buf = popup.choose(s, ' Teach ', rows, 1, function(row) if handlers[row] then handlers[row](s) end end)
  -- With a Space leader, the immediate menu consumes the prefix of <leader>T.
  view.map(buf, 'T', function() popup.dismiss(s); session.toggle() end)
end

local function relative(s, n)
  local now = vim.uv.hrtime()
  if s.direction == n and now - s.last_move < 180000000 then return end
  s.direction, s.last_move = n, now
  local level = s.level
  local last = n == 2 and level.index == #level.steps
  local first = n == 4 and level.index == 1
  if level.parent and (last or first) then return M.navigate(s, level.parent, level.call) end
  if last then
    if not s.loading and not s.pending and not s.edit then s.stop() end
  elseif not first then
    M.navigate(s, level, level.index + (n == 2 and 1 or -1))
  end
end

local buttons = { [3] = question, [5] = pick_step, [6] = edit, [7] = focus_code, [8] = dive, [9] = menu, [10] = levels }

function M.button(s, n)
  if session.active() ~= s then return end
  if n == 1 then return s.stop() end
  if s.popup then return end
  if n == 2 or n == 4 then return relative(s, n) end
  s.direction = nil
  if buttons[n] then buttons[n](s) end
end

function M.bind_panel(s)
  local function bind(key, action)
    view.map(s.text, key, function() action(s) end)
  end
  for n, key in ipairs({ 'q', '<CR>', '?', '<BS>', 't', 'f', 'c', 'g', '<Space>', 'B' }) do
    view.map(s.text, key, function() M.button(s, n) end)
  end
  bind('m', function() toggle_sidebar(s); panel.buttons(s) end)
  bind('r', recheck)
  bind('a', last_answer)
  bind('<C-o>', back)
  bind('<C-i>', forward)
  bind('<Tab>', forward)
  if s.editable then
    bind('F', queue)
    bind('D', dialogs.diff)
    bind('R', dialogs.report)
  end
  for _, preset in ipairs(prompts) do bind(preset[1], preset_action(preset[2])) end
end

return M
