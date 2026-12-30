local api, uv = vim.api, vim.uv
local M = {}
local max_bytes = 2 * 1024 * 1024

function M.prefix(root)
  return root == '/' and '/' or root .. '/'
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

local function verify_disk(root, step)
  local prefix = M.prefix(root)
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
  return path
end

function M.resolve(root, step)
  if #step.lines == 0 then error('Пустой фрагмент.', 0) end
  local path = verify_disk(root, step)
  local buf = vim.fn.bufadd(path)
  if not api.nvim_buf_is_loaded(buf) then vim.fn.bufload(buf) end
  if api.nvim_buf_get_offset(buf, api.nvim_buf_line_count(buf)) > max_bytes then
    error('Буфер Neovim больше 2 МиБ. Правки не затронуты.', 0)
  end
  local first, reason = locate(api.nvim_buf_get_lines(buf, 0, -1, false), step)
  if not first then error('Фрагмент ' .. reason .. ' в Neovim. Правки не затронуты.', 0) end
  return buf, first
end

local function project_buffers(root, visit)
  local prefix = M.prefix(root)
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

function M.modified_path(root)
  return project_buffers(root, function(buf, path) if vim.bo[buf].modified then return path end end)
end

local function reload_buffer(buf, path)
  if vim.bo[buf].modified then return 'Не перезагружен несохранённый буфер: ' .. path end
  local opts = { buf = buf, scope = 'local' }
  local autoread = api.nvim_get_option_value('autoread', opts)
  api.nvim_set_option_value('autoread', true, opts)
  local ok = pcall(vim.cmd.checktime, { args = { tostring(buf) } })
  if api.nvim_buf_is_valid(buf) then api.nvim_set_option_value('autoread', autoread, opts) end
  if not ok then return 'Не удалось перезагрузить буфер: ' .. path end
end

function M.reload(root)
  local warning
  project_buffers(root, function(buf, path)
    local message = reload_buffer(buf, path)
    warning = warning or message
  end)
  return warning
end

return M
