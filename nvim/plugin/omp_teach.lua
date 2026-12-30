if vim.g.loaded_omp_teach then return end
vim.g.loaded_omp_teach = true

local api = vim.api

local function start(first, last, visual)
  require('omp_teach.launch').start(first, last, visual)
end

local function toggle()
  require('omp_teach').toggle()
end

local function map(mode, key, action, desc)
  if vim.fn.maparg(key, mode) == '' then vim.keymap.set(mode, key, action, { desc = desc }) end
end

local commands = api.nvim_get_commands({ builtin = false })
if not commands.TeachHere then
  api.nvim_create_user_command('TeachHere', function(opts) start(opts.line1, opts.line2, opts.range > 0) end, { range = true })
end
if not commands.TeachToggle then api.nvim_create_user_command('TeachToggle', toggle, {}) end
map('n', '<leader>t', function()
  local line = api.nvim_win_get_cursor(0)[1]
  start(line, line, false)
end, 'Teach: разобрать у курсора')
map('x', '<leader>t', function()
  local a, b = vim.fn.line('v'), api.nvim_win_get_cursor(0)[1]
  vim.cmd.normal({ args = { '\27' }, bang = true })
  start(math.min(a, b), math.max(a, b), true)
end, 'Teach: разобрать выделение')
map('n', '<leader>T', toggle, 'Teach: свернуть или вернуть разбор')
