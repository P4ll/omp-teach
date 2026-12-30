local files = require('omp_teach.io.files')
local transport = require('omp_teach.io.transport')
local M = {}

function M.can_ask(s)
  return not (s.invalid or s.stale or s.pending or s.popup)
end

local function next_request(s)
  s.request = s.request + 1
  return s.request
end

local function paused(s, item)
  if s.stale and not item.refresh then return 'Сначала обновите разбор.' end
  local path = files.modified_path(s.root)
  if path then return 'Сначала сохраните: ' .. path end
end

function M.next_edit(s)
  if s.edit or s.loading or (s.pending and s.pending.type == 'dive') or not s.edit_queue[1] then return end
  local item = s.edit_queue[1]
  s.queue_pause = paused(s, item)
  if s.queue_pause then return end
  table.remove(s.edit_queue, 1)
  item.request = next_request(s)
  s.edit, s.edit_warning = item, nil
  transport.send(s, { type = 'edit', request = item.request, frame = item.level.frame, index = item.index, question = item.question })
end

function M.enqueue(s, question)
  local item = { level = s.level, index = s.level.index, question = question, refresh = s.stale }
  if item.refresh then table.insert(s.edit_queue, 1, item) else table.insert(s.edit_queue, item) end
  M.next_edit(s)
end

function M.cancel(s, item)
  if item == s.edit then
    if not item.cancel and not item.waiting then
      item.cancel = true
      transport.send(s, { type = 'cancel_edit', request = item.request })
    end
  else
    for i, queued in ipairs(s.edit_queue) do
      if item == queued then table.remove(s.edit_queue, i); break end
    end
    s.queue_pause = nil
    M.next_edit(s)
  end
end

function M.begin(s, kind, question, preset, call)
  local level = s.level
  local step = level.steps[level.index]
  step.failure, step.unread = nil, nil
  local request = next_request(s)
  s.pending = { request = request, type = kind, question = question, preset = preset, call = call,
    level = level, index = level.index, step = step, generation = s.generation }
  return { type = kind, request = request, frame = level.frame, index = level.index,
    first = s.first or step.first, question = question, preset = preset }
end

function M.take_answer(s, msg)
  local pending = s.pending
  if not pending or msg.request ~= pending.request or msg.frame ~= pending.level.frame or msg.index ~= pending.index then return end
  s.pending = nil
  return pending
end

function M.waiting(s, msg)
  if not s.edit or msg.request ~= s.edit.request then return end
  s.edit.waiting = true
  return true
end

function M.finish_edit(s, msg)
  local edit = s.edit
  if not edit or msg.request ~= edit.request then return end
  s.edit = nil
  s.edit_report = { item = edit, error = msg.error, answer = msg.answer }
  if (msg.reload and not msg.error) or msg.changes or msg.limited then s.diff_report = msg end
  return true
end

return M
