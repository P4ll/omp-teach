local api, uv = vim.api, vim.uv
local M = {}
local ns = api.nvim_create_namespace('omp.teach')
local max_bytes = 2 * 1024 * 1024
local active

local function colors()
  local dark = vim.o.background == 'dark'
  api.nvim_set_hl(0, 'OmpTeachRange', { bg = dark and '#344d64' or '#c6e3fa', ctermbg = dark and 24 or 153 })
  api.nvim_set_hl(0, 'OmpTeachMark', { fg = dark and '#72d5ff' or '#00549a', bold = true })
end

local function locate(lines, step)
  local before, after = step.before or {}, step.after or {}
  local function matches(i, expected)
    for j, text in ipairs(expected) do
      if lines[i + j - 1] ~= text then return false end
    end
    return true
  end
  local found, exact, duplicate
  for i = 1, #lines - #step.lines + 1 do
    if matches(i, step.lines) then
      duplicate = found ~= nil
      found = i
      if matches(i - #before, before) and matches(i + #step.lines, after) then
        if exact then return nil, 'неоднозначен' end
        exact = i
      end
    end
  end
  if not found then return nil, 'изменён' end
  if duplicate and not exact then return nil, 'неоднозначен' end
  return duplicate and exact or found
end

local function resolve(s, step)
  if #step.lines == 0 then error('Пустой фрагмент.', 0) end
  local prefix = s.root == '/' and '/' or s.root .. '/'
  local path = step.file:sub(1, 1) ~= '/' and not step.file:find('[%z\1-\31]') and uv.fs_realpath(prefix .. step.file)
  local stat = path and uv.fs_stat(path)
  if not stat or path:sub(1, #prefix) ~= prefix or stat.type ~= 'file' then
    error('Файл недоступен или вне проекта: ' .. step.file, 0)
  end
  if stat.size > max_bytes then error('Файл на диске больше 2 МиБ.', 0) end
  local ok, disk = pcall(vim.fn.readfile, path)
  if not ok then error('Не удалось прочитать файл: ' .. step.file, 0) end
  disk[1] = (disk[1] or ''):gsub('^\239\187\191', '')
  local on_disk, why = locate(disk, step)
  if not on_disk then error('Фрагмент ' .. why .. ' на диске.', 0) end
  local buf = vim.fn.bufadd(path)
  if not api.nvim_buf_is_loaded(buf) then vim.fn.bufload(buf) end
  if api.nvim_buf_get_offset(buf, api.nvim_buf_line_count(buf)) > max_bytes then
    error('Буфер Neovim больше 2 МиБ. Правки не затронуты.', 0)
  end
  local first, reason = locate(api.nvim_buf_get_lines(buf, 0, -1, false), step)
  if not first then error('Фрагмент ' .. reason .. ' в Neovim. Правки не затронуты.', 0) end
  return buf, first
end

local function send(s, msg)
  msg.id = s.id
  s.pipe:write(vim.json.encode(msg) .. '\n')
end

local function clear(s)
  if s.buf and api.nvim_buf_is_valid(s.buf) then api.nvim_buf_clear_namespace(s.buf, ns, 0, -1) end
  s.buf, s.first = nil, nil
end

local function dismiss(s)
  if not s.popup then return end
  local win = s.popup
  s.popup = nil
  if not api.nvim_win_is_valid(win) then return end
  local focused = api.nvim_get_current_win() == win
  if focused then vim.cmd.stopinsert() end
  api.nvim_win_close(win, true)
  if focused and api.nvim_win_is_valid(s.panel) then api.nvim_set_current_win(s.panel) end
end

local function stop(s)
  if active ~= s then return end
  active = nil
  if s.group then api.nvim_del_augroup_by_id(s.group) end
  if not s.pipe:is_closing() then s.pipe:close() end
  if not s.panel then return end
  local restore = api.nvim_get_current_tabpage() == s.tab or api.nvim_get_current_win() == s.home
  clear(s)
  dismiss(s)
  if s.old_mouse and vim.o.mouse == 'a' then vim.o.mouse = s.old_mouse end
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
  if restore and api.nvim_win_is_valid(s.home) then
    api.nvim_set_current_win(s.home)
    if api.nvim_get_current_buf() == s.homebuf then vim.fn.winrestview(s.view) end
  end
  if s.standalone and #api.nvim_list_wins() == 1 and api.nvim_get_current_win() == s.home then
    for _, b in ipairs(api.nvim_list_bufs()) do
      if vim.bo[b].modified then return end
    end
    if api.nvim_get_current_buf() == s.homebuf and api.nvim_buf_get_name(s.homebuf) == '' then vim.cmd.quit() end
  end
end

local function buttons(s)
  local width = api.nvim_win_get_width(s.panel)
  local last = s.index == #s.steps
  local finish = #s.parents > 0 and 'Enter К вызову' or 'Enter Завершить'
  local labels = { 'q Прекратить', last and finish or 'Enter Идём дальше', '? Задать вопрос', 'BS Назад', 'Tab Шаги' }
  if width < 85 then labels = { 'q Стоп', last and finish or 'Enter Далее', '? Вопрос', 'BS', 'Tab' } end
  if width < 56 then labels = { 'q', last and (#s.parents > 0 and 'Enter К вызову' or 'Enter Конец') or 'Enter', '?', 'BS', 'Tab' } end
  if width < 32 then labels = { 'q', 'Enter', '?' } end
  if s.editable then
    local compact = width < 100
    if s.edit then
      labels[6] = s.edit.waiting and (compact and 'f↳' or 'f Ждёт ответа') or (compact and 'f…' or 'f В работе')
    elseif s.queue_pause then
      labels[6] = compact and 'fⅡ' or 'f Пауза'
    elseif s.edit_report then
      labels[6] = s.edit_report.error and (compact and 'f!' or 'f Ошибка') or (compact and 'f✓' or 'f Готово')
    else
      labels[6] = width < 85 and 'f' or 'f Правка'
    end
    if #s.edit_queue > 0 then labels[6] = labels[6] .. ' +' .. #s.edit_queue end
  end
  if s.buf then labels[7] = width < 85 and 'c' or 'c Код' end
  local parts = {}
  for n = 1, 7 do
    if labels[n] then
      local hl = n == 1 and 'DiagnosticError' or n == 2 and 'OmpTeachMark' or 'WinBar'
      parts[#parts + 1] = ('%%#%s#%%%d@v:lua.require\'omp_teach\'.click@ %s %%T'):format(hl, n, labels[n])
    end
  end
  vim.wo[s.panel].winbar = table.concat(parts, '%=')
end

local function fill(buf, lines)
  vim.bo[buf].modifiable = true
  api.nvim_buf_set_lines(buf, 0, -1, false, lines)
  vim.bo[buf].modifiable = false
end

local function step_rows(s, marked)
  local rows = {}
  for i, item in ipairs(s.steps) do
    local mark = marked and (i == s.index and '› ' or i < s.index and '✓ ' or '· ') or ''
    rows[i] = ('%s%d. %s'):format(mark, i, item.title:gsub('[\r\n]', ' '))
  end
  return rows
end

local function draw_list(s)
  if not s.list then return end
  fill(api.nvim_win_get_buf(s.list), step_rows(s, true))
  vim.wo[s.list].winbar = (' Шаги %d/%d · m скрыть'):format(s.index, #s.steps)
  api.nvim_win_set_cursor(s.list, { s.index, 0 })
end

local function draw(s, focus)
  local step = s.steps[s.index]
  local first = s.first or step.first
  local location = s.invalid and (step.file .. '  ') or 'Строки '
  local lines = { ('Шаг %d из %d  ·  %s'):format(s.index, #s.steps, step.title:gsub('[\r\n]', ' ')),
    ('%s%d–%d'):format(location, first, first + #step.lines - 1), '' }
  local top = 1
  local function add(text)
    vim.list_extend(lines, vim.split(text, '\n', { plain = true }))
  end
  local function exchange(pair, text)
    add('\nВы: ' .. pair.question)
    if pair == focus then top = #lines + 1 end
    add(text)
  end
  if s.edit then
    local status = s.edit.waiting and 'Результат правки ждёт ответа на вопрос: ' or 'Агент выполняет правку: '
    add(status .. s.edit.question)
  end
  if #s.edit_queue > 0 then
    add(('Правок в очереди: %d'):format(#s.edit_queue))
    if s.queue_pause then add('Очередь на паузе. Сначала сохраните буфер: ' .. s.queue_pause) end
  end
  if s.edit_report then
    local report = s.edit_report
    if report.error then
      local retry = not s.edit and #s.edit_queue == 0 and '  f — повторить' or ''
      add('Правка не завершена: ' .. report.error .. retry)
    else
      add('Правка завершена.')
      if report.answer and report.answer ~= '' then add(report.answer) end
    end
  end
  if s.edit_warning then add(s.edit_warning) end
  if s.stale then add('Показ устарел. f — запросить обновление разбора.') end
  if s.invalid then
    add(s.invalid .. ' r — проверить снова; если не помогло, запустите разбор заново.')
  elseif not s.stale then
    add(step.explanation)
    for _, pair in ipairs(step.history) do exchange(pair, pair.answer) end
  end
  if step.failure then
    local retry = step.failure.type == 'dive' and 'g' or '?'
    exchange(step.failure, step.failure.error .. '  ' .. retry .. ' — повторить')
  end
  if s.pending then
    local status = s.pending.type == 'dive' and 'Агент готовит углубление…' or 'Агент отвечает…'
    exchange(s.pending, status .. '  q — прекратить')
  end
  if not s.invalid and not s.stale then
    add('\ns — проще · d — подробнее · e — пример · w — почему · b — если убрать · g — углубиться · m — шаги')
  end
  fill(s.text, lines)
  api.nvim_win_set_cursor(s.panel, { top, 0 })
  api.nvim_win_call(s.panel, function() vim.cmd('normal! zt') end)
  buttons(s)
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

local function invalidate(s, message)
  clear(s)
  code_buffer(s, s.empty)
  s.invalid = message
end

local function show(s, index, keep_focus)
  clear(s)
  s.index, s.invalid = index, nil
  local step = s.steps[index]
  local ok, buf, first = pcall(resolve, s, step)
  if ok then
    code_buffer(s, buf)
    s.buf, s.first, s.tick = buf, first, api.nvim_buf_get_changedtick(buf)
    api.nvim_win_set_cursor(s.code, { first, 0 })
    api.nvim_win_call(s.code, function()
      local room = math.max(0, api.nvim_win_get_height(s.code) - #step.lines)
      vim.fn.winrestview({ topline = math.max(1, first - math.floor(room / 2)) })
    end)
    for row = first - 1, first + #step.lines - 2 do
      api.nvim_buf_set_extmark(buf, ns, row, 0, {
        line_hl_group = 'OmpTeachRange', sign_text = '▌', sign_hl_group = 'OmpTeachMark', priority = 200,
      })
    end
  else
    invalidate(s, tostring(buf))
  end
  if not keep_focus then api.nvim_set_current_win(s.panel) end
  draw(s)
  draw_list(s)
end

local function navigate(s, index)
  show(s, index)
  send(s, { type = 'position', index = s.index })
end

local function project_buffers(s, visit)
  local prefix = s.root == '/' and '/' or s.root .. '/'
  for _, buf in ipairs(api.nvim_list_bufs()) do
    if api.nvim_buf_is_loaded(buf) and vim.bo[buf].buftype == '' then
      local name = api.nvim_buf_get_name(buf)
      local path = name ~= '' and (uv.fs_realpath(name) or name)
      if path and path:sub(1, #prefix) == prefix then
        local found = visit(buf, path)
        if found then return found end
      end
    end
  end
end

local function reload(s)
  clear(s)
  s.edit_warning = nil
  project_buffers(s, function(buf, path)
    if vim.bo[buf].modified then
      s.edit_warning = s.edit_warning or ('Не перезагружен несохранённый буфер: ' .. path)
    else
      local opts = { buf = buf, scope = 'local' }
      local autoread = api.nvim_get_option_value('autoread', opts)
      api.nvim_set_option_value('autoread', true, opts)
      local ok = pcall(vim.cmd.checktime, { args = { tostring(buf) } })
      if api.nvim_buf_is_valid(buf) then api.nvim_set_option_value('autoread', autoread, opts) end
      if not ok then s.edit_warning = s.edit_warning or ('Не удалось перезагрузить буфер: ' .. path) end
    end
  end)
end

local function next_edit(s)
  if s.edit or not s.edit_queue[1] then return end
  s.queue_pause = project_buffers(s, function(buf, path) if vim.bo[buf].modified then return path end end)
  if s.queue_pause then return end
  local item = table.remove(s.edit_queue, 1)
  local target = item.steps[item.index]
  local frames = {}
  for i, parent in ipairs(s.parents) do frames[i] = parent.steps end
  frames[#frames + 1] = s.steps
  s.request = s.request + 1
  s.edit = { request = s.request, question = item.question, frames = frames }
  s.edit_warning = nil
  send(s, { type = 'edit', request = s.request, index = s.index, question = item.question,
    target = { file = target.file, first = target.first, last = target.last, title = target.title } })
end

local function ask(s, kind, question, preset)
  local step = s.steps[s.index]
  step.failure = nil
  if kind == 'edit' then
    local idle = not s.edit and not s.edit_queue[1]
    s.edit_queue[#s.edit_queue + 1] = { steps = s.steps, index = s.index, question = question }
    next_edit(s)
    if idle then
      s.edit_report = nil
      if s.queue_pause then
        s.edit_report = { question = question, error = 'Сначала сохраните буфер: ' .. s.queue_pause }
        s.edit_queue[1], s.queue_pause = nil, nil
      end
    end
    return draw(s, s.pending)
  end
  s.request = s.request + 1
  s.pending = { request = s.request, type = kind, question = question, preset = preset }
  draw(s, s.pending)
  send(s, { type = kind, request = s.request, index = s.index, first = s.first or step.first, question = question, preset = preset })
end

local function popup(s, kind)
  local list = kind == 'list'
  local buf = api.nvim_create_buf(false, true)
  vim.bo[buf].bufhidden = 'wipe'
  local failure = s.steps[s.index].failure
  local prefill = failure and failure.type == kind and failure.question
    or kind == 'edit' and not s.edit and not s.edit_queue[1] and s.edit_report and s.edit_report.error and s.edit_report.question or ''
  local items = list and step_rows(s, false) or vim.split(prefill, '\n', { plain = true })
  api.nvim_buf_set_lines(buf, 0, -1, false, items)
  vim.bo[buf].modifiable = not list
  local height = math.min(#items, math.max(1, api.nvim_win_get_height(s.panel) - 2))
  s.popup = api.nvim_open_win(buf, true, { relative = 'win', win = s.panel, anchor = 'SW',
    row = api.nvim_win_get_height(s.panel), col = 0, width = math.max(1, api.nvim_win_get_width(s.panel) - 2),
    height = height, style = 'minimal', border = 'rounded',
    title = list and ' Шаги ' or (kind == 'edit' and ' Правка кода' or ' Вопрос') .. ' · Enter отправить · Esc отменить ' })
  local opts = { buffer = buf, nowait = true, silent = true }
  vim.keymap.set({ 'i', 'n' }, '<Esc>', function() dismiss(s) end, opts)
  vim.keymap.set('n', 'q', function() stop(s) end, opts)
  vim.keymap.set({ 'i', 'n' }, '<CR>', function()
    if list then
      local i = api.nvim_win_get_cursor(s.popup)[1]
      dismiss(s)
      navigate(s, i)
      return
    end
    local question = vim.trim(table.concat(api.nvim_buf_get_lines(buf, 0, -1, false), '\n'))
    dismiss(s)
    if question ~= '' then ask(s, kind, question, question == prefill and failure and failure.preset) end
  end, opts)
  if list then api.nvim_win_set_cursor(s.popup, { s.index, 0 }) else vim.cmd.startinsert({ bang = true }) end
end

local function action(s, n)
  if active ~= s then return end
  if n == 1 then return stop(s) end
  if s.popup then return end
  if n == 7 and s.buf then return api.nvim_set_current_win(s.code) end
  if n == 6 and s.editable then return popup(s, 'edit') end
  if s.pending then return end
  if n == 3 or n == 5 then s.direction = nil end
  if n == 3 and not (s.invalid or s.stale) then return popup(s, 'question') end
  if n == 5 then return popup(s, 'list') end
  if n ~= 2 and n ~= 4 then return end
  local now = uv.hrtime()
  if s.direction == n and now - s.last_move < 180000000 then return end
  s.direction, s.last_move = n, now
  local last = n == 2 and s.index == #s.steps
  local first = n == 4 and s.index == 1
  if #s.parents > 0 and (last or first) then
    local parent = table.remove(s.parents)
    send(s, { type = 'back' })
    s.steps = parent.steps
    return navigate(s, parent.index)
  end
  if last then return stop(s) end
  if not first then navigate(s, s.index + (n == 2 and 1 or -1)) end
end

function M.click(n, clicks, button)
  local s = active
  if s and button == 'l' and clicks == 1 then vim.schedule(function() action(s, n) end) end
end

local function map(buf, key, fn)
  vim.keymap.set('n', key, fn, { buffer = buf, nowait = true, silent = true })
end

local function sidebar(s)
  if s.list and (vim.o.columns < 120 or s.list_hidden) then
    local win = s.list
    s.list = nil
    local focused = api.nvim_get_current_win() == win
    api.nvim_win_close(win, false)
    if focused then api.nvim_set_current_win(s.panel) end
  elseif not s.list and vim.o.columns >= 120 and not s.list_hidden then
    local buf = api.nvim_create_buf(false, true)
    vim.bo[buf].bufhidden = 'wipe'
    s.list = api.nvim_win_call(s.panel, function()
      return api.nvim_open_win(buf, false, { split = 'left', win = -1, width = 30 })
    end)
    local wo = vim.wo[s.list]
    wo.winfixwidth, wo.wrap, wo.cursorline = true, false, true
    wo.number, wo.relativenumber, wo.signcolumn, wo.foldcolumn = false, false, 'no', '0'
    map(buf, '<CR>', function()
      if active ~= s or s.pending or s.popup then return end
      s.direction = nil
      navigate(s, api.nvim_win_get_cursor(s.list)[1])
    end)
    map(buf, 'm', function()
      s.list_hidden = true
      sidebar(s)
    end)
    map(buf, 'q', function() stop(s) end)
    draw_list(s)
  end
end

local function route(steps, index)
  assert(type(steps) == 'table' and steps[index], 'Неверный номер шага')
  for _, step in ipairs(steps) do step.history = step.history or {} end
  return steps
end

local prompts = {
  s = 'Объясни проще', d = 'Объясни подробнее', e = 'Приведи пример',
  w = 'Почему сделано так?', b = 'Что будет, если убрать этот код?',
}

local function start(s, msg)
  s.id, s.root, s.parents, s.editable = msg.id, msg.root, msg.parents or {}, msg.queuedEdits
  s.index, s.stale = msg.index or 1, msg.stale
  s.steps = route(msg.steps, s.index)
  for _, parent in ipairs(s.parents) do route(parent.steps, parent.index) end
  s.home, s.homebuf, s.view = api.nvim_get_current_win(), api.nvim_get_current_buf(), vim.fn.winsaveview()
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
  local function resize()
    if not api.nvim_win_is_valid(s.panel) then return end
    sidebar(s)
    api.nvim_win_set_height(s.panel, math.min(11, math.max(4, math.floor(vim.o.lines * 0.35))))
    buttons(s)
  end
  local wo = vim.wo[s.panel]
  wo.number, wo.relativenumber, wo.signcolumn, wo.foldcolumn = false, false, 'no', '0'
  wo.wrap, wo.linebreak, wo.cursorline, wo.spell = true, true, false, false
  if not vim.o.mouse:find('[an]') then s.old_mouse = vim.o.mouse; vim.o.mouse = 'a' end
  for n, key in ipairs({ 'q', '<CR>', '?', '<BS>', '<Tab>', 'f', 'c' }) do
    map(s.text, key, function() action(s, n) end)
  end
  map(s.text, 'm', function()
    if active ~= s or s.popup or vim.o.columns < 120 then return end
    s.list_hidden = s.list ~= nil
    sidebar(s)
    buttons(s)
  end)
  map(s.text, 'r', function()
    if active == s and not s.pending and not s.popup and s.invalid then show(s, s.index) end
  end)
  local function can_ask()
    return active == s and not (s.invalid or s.stale or s.pending or s.popup)
  end
  for key, question in pairs(prompts) do
    map(s.text, key, function()
      if can_ask() then ask(s, 'question', question, true) end
    end)
  end
  map(s.text, 'g', function()
    if not can_ask() then return end
    local row = api.nvim_win_get_cursor(s.code)[1]
    ask(s, 'dive', ('Разбери подробнее вызов в %s:%d'):format(s.steps[s.index].file, row))
  end)
  s.group = api.nvim_create_augroup('OmpTeach', { clear = true })
  local function on(events, callback)
    api.nvim_create_autocmd(events, { group = s.group, callback = callback })
  end
  on('ColorScheme', colors)
  on('VimResized', resize)
  on({ 'BufWritePost', 'BufReadPost', 'BufModifiedSet', 'BufUnload' }, function(event)
    if not s.queue_pause or vim.bo[event.buf].buftype ~= '' then return end
    vim.schedule(function()
      if active ~= s or not s.queue_pause or not api.nvim_win_is_valid(s.panel) then return end
      next_edit(s)
      draw(s, s.pending)
    end)
  end)
  on({ 'VimResized', 'WinResized' }, function()
    if api.nvim_win_is_valid(s.panel) then buttons(s) end
  end)
  on('WinClosed', function(event)
    local win = tonumber(event.match)
    if win == s.popup then s.popup = nil end
    if win == s.list then s.list, s.list_hidden = nil, true end
    if win == s.panel or win == s.code then vim.schedule(function() stop(s) end) end
  end)
  on({ 'TextChanged', 'TextChangedI', 'BufReadPost' }, function(event)
    if event.buf ~= s.buf or api.nvim_buf_get_changedtick(event.buf) == s.tick then return end
    local tick = s.tick
    vim.schedule(function()
      if active ~= s or s.buf ~= event.buf or s.tick ~= tick
          or not (api.nvim_win_is_valid(s.code) and api.nvim_win_is_valid(s.panel)) then return end
      invalidate(s, 'Фрагмент изменён в Neovim. Правки не затронуты.')
      draw(s)
    end)
  end)
  colors()
  resize()
  show(s, s.index)
  send(s, { type = 'ready' })
end

local function finish_edit(s, msg)
  local edit = s.edit
  if not edit or msg.request ~= edit.request then return end
  s.edit = nil
  s.edit_report = { question = edit.question, error = msg.error, answer = msg.answer }
  if msg.reload then
    reload(s)
    s.stale = not msg.frames
    if msg.frames then
      local updated = {}
      for i, steps in ipairs(edit.frames) do updated[steps] = msg.frames[i] end
      for _, parent in ipairs(s.parents) do
        if updated[parent.steps] then parent.steps = route(updated[parent.steps], parent.index) end
      end
      if updated[s.steps] then s.steps = route(updated[s.steps], s.index) end
      for _, item in ipairs(s.edit_queue) do item.steps = updated[item.steps] or item.steps end
    end
  end
  next_edit(s)
  if msg.reload then
    show(s, s.index, true)
  else
    draw(s, s.pending)
  end
end

local function receive(s, line)
  local msg = vim.json.decode(line)
  if not s.id then return start(s, msg) end
  if msg.id ~= s.id then return end
  if msg.type == 'edit_result' then return finish_edit(s, msg) end
  if msg.type == 'edit_waiting' then
    if s.edit and msg.request == s.edit.request then
      s.edit.waiting = true
      draw(s, s.pending)
    end
    return
  end
  local pending = s.pending
  if not pending or msg.request ~= pending.request or msg.index ~= s.index then return end
  s.pending = nil
  local step = s.steps[s.index]
  if not msg.error then
    if pending.type == 'dive' and type(msg.steps) == 'table' and #msg.steps > 0 then
      table.insert(s.parents, { steps = s.steps, index = s.index })
      s.steps = route(msg.steps, 1)
      s.direction = nil
      return navigate(s, 1)
    elseif pending.type == 'question' and type(msg.answer) == 'string' then
      local pair = { question = pending.question, answer = msg.answer }
      table.insert(step.history, pair)
      return draw(s, pair)
    end
  end
  pending.error = msg.error or 'Нет ответа от OMP.'
  step.failure = pending
  draw(s, pending)
end

function M.connect(path, standalone)
  if active then error('В этом Neovim уже открыт разбор Teach') end
  local s = { pipe = uv.new_pipe(false), standalone = standalone, request = 0, edit_queue = {} }
  active = s
  local rest = ''
  local function read(err, data)
    if active ~= s then return end
    if not data then
      stop(s)
      if err then vim.notify('Teach: ' .. err, vim.log.levels.ERROR) end
      return
    end
    local lines = vim.split(rest .. data, '\n', { plain = true })
    rest = table.remove(lines)
    for _, line in ipairs(lines) do
      local ok, why = pcall(receive, s, line)
      if not ok then
        stop(s)
        vim.notify('Teach: ' .. tostring(why), vim.log.levels.ERROR)
        return
      end
    end
  end
  s.pipe:connect(path, vim.schedule_wrap(function(err)
    if err then read(err) else s.pipe:read_start(vim.schedule_wrap(read)) end
  end))
  return true
end

return M
