local M = {}

local function register(s, level, parent, call)
  assert(type(level.frame) == 'number' and type(level.steps) == 'table' and level.steps[level.index], 'Неверный маршрут')
  for _, step in ipairs(level.steps) do step.history = step.history or {} end
  level.parent, level.call = parent, call
  s.frames[level.frame] = level
  return level
end

function M.start(s, msg)
  s.frames = {}
  local parent
  for _, level in ipairs(msg.parents or {}) do parent = register(s, level, parent, parent and parent.index) end
  s.level = register(s, msg, parent, parent and parent.index)
  s.jumps, s.jump, s.generation = { { s.level, s.level.index } }, 1, 0
end

function M.move(s, level, index, travel)
  if level ~= s.level or index ~= level.index then
    if not travel then
      for i = #s.jumps, s.jump + 1, -1 do s.jumps[i] = nil end
      s.jump = s.jump + 1
      s.jumps[s.jump] = { level, index }
    end
    s.generation = s.generation + 1
  end
  s.level, level.index = level, index
end

function M.travel(s, delta)
  local pos = s.jumps[s.jump + delta]
  if pos then
    s.jump = s.jump + delta
    return pos[1], pos[2]
  end
end

function M.stack(s)
  local stack = {}
  local level, index = s.level, s.level.index
  while level do
    table.insert(stack, 1, { level = level, index = index })
    index, level = level.call, level.parent
  end
  return stack
end

function M.append(s, frame, steps)
  local level = s.frames[frame]
  if s.level == level and level.index == #level.steps then s.direction = nil end
  for _, step in ipairs(steps) do
    step.history = step.history or {}
    table.insert(level.steps, step)
  end
end

function M.refresh(s, frames)
  for _, updated in ipairs(frames) do
    local level = s.frames[updated.frame]
    for i, step in ipairs(updated.steps) do
      step.history = step.history or {}
      local previous = level.steps[i]
      if vim.deep_equal(step.lines, previous.lines) and step.file == previous.file and step.explanation == previous.explanation then
        step.children, step.unread, step.failure = previous.children, previous.unread, previous.failure
      end
    end
    level.steps = updated.steps
  end
end

function M.add_child(s, pending, child)
  register(s, child, pending.level, pending.index)
  local step = pending.step
  step.children = step.children or {}
  step.children[pending.call] = child
end

function M.record_answer(pending, msg)
  local step = pending.step
  if msg.answer then
    table.insert(step.history, { question = pending.question, answer = msg.answer })
    step.unread = true
  else
    pending.error = msg.error or 'Нет ответа от OMP.'
    step.failure, step.unread = pending, true
  end
end

return M
