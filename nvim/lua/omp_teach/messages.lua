local actions = require('omp_teach.actions')
local events = require('omp_teach.events')
local files = require('omp_teach.io.files')
local panel = require('omp_teach.ui.panel')
local requests = require('omp_teach.requests')
local route = require('omp_teach.route')
local session = require('omp_teach.session')
local transport = require('omp_teach.io.transport')
local view = require('omp_teach.ui.view')
local M = {}

local function start(s, msg)
  s.id, s.root, s.editable = msg.id, msg.root, msg.queuedEdits
  s.stale, s.loading, s.partial, s.base, s.dirty = msg.stale, msg.loading, msg.partial, msg.base, msg.dirty
  route.start(s, msg)
  session.open(s)
  actions.bind_panel(s)
  events.watch(s)
  view.colors()
  events.resize(s)
  view.show(s)
  transport.send(s, { type = 'ready' })
end

local function route_append(s, msg)
  route.append(s, msg.frame, msg.steps)
  panel.draw_list(s, false)
  panel.buttons(s)
end

local function route_end(s, msg)
  s.loading, s.partial = nil, msg.error
  panel.draw_list(s, false)
  requests.next_edit(s)
  panel.buttons(s)
end

local function edit_result(s, msg)
  if not requests.finish_edit(s, msg) then return end
  if msg.reload then
    view.clear(s)
    s.edit_warning = nil
    s.edit_warning = files.reload(s.root)
    s.stale = not msg.frames
    route.refresh(s, msg.frames or {})
    view.show(s, true)
  end
  requests.next_edit(s)
  panel.buttons(s)
end

local function edit_waiting(s, msg)
  if not requests.waiting(s, msg) then return end
  if msg.invalidate then s.stale = true end
  if msg.invalidate or msg.check then view.show(s, true) else panel.buttons(s) end
end

local function auto_dive(s, pending, origin, child)
  if not origin or s.generation ~= pending.generation or s.popup or s.invalid or s.stale
      or vim.api.nvim_get_current_win() ~= s.panel then return end
  s.direction = nil
  actions.navigate(s, child, 1)
  return true
end

local function answer(s, msg)
  local pending = requests.take_answer(s, msg)
  if not pending then return end
  local origin = s.level == pending.level and s.level.index == pending.index
  if msg.child then
    route.add_child(s, pending, msg.child)
    if auto_dive(s, pending, origin, msg.child) then origin = false end
  else
    route.record_answer(pending, msg)
  end
  requests.next_edit(s)
  if origin then panel.draw(s, true) else panel.buttons(s) end
end

local handlers = { route_append = route_append, route_end = route_end, edit_result = edit_result, edit_waiting = edit_waiting }

function M.receive(s, msg)
  if not s.id then return start(s, msg) end
  if msg.id ~= s.id then return end
  local handle = handlers[msg.type] or answer
  handle(s, msg)
end

return M
