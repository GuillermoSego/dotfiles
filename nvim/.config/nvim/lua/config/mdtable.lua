-- Visor de tablas markdown: abre la tabla bajo el cursor en una ventana
-- flotante, ajustando el texto de cada celda al ancho de la pantalla.
local M = {}

local width_of = vim.fn.strdisplaywidth

local function split_row(line)
  line = vim.trim(line):gsub("\\|", "\1")
  line = line:gsub("^|", ""):gsub("|$", "")
  local cells = {}
  for _, cell in ipairs(vim.split(line, "|", { plain = true })) do
    cell = vim.trim(cell:gsub("\1", "|"))
    -- Quitar marcado inline: solo estorba al leer
    cell = cell:gsub("%[([^%]]*)%]%([^%)]*%)", "%1"):gsub("%*%*", ""):gsub("`", ""):gsub("<br%s*/?>", " ")
    table.insert(cells, cell)
  end
  return cells
end

local function is_delimiter(line)
  return line:find("-", 1, true) ~= nil and line:match("^[%s|:%-]+$") ~= nil
end

-- Filas de la tabla que contiene la línea `lnum`, o nil si no hay tabla
local function table_at(lines, lnum)
  local function has_pipe(i)
    return lines[i] ~= nil and lines[i]:find("|", 1, true) ~= nil
  end
  if not has_pipe(lnum) then return nil end
  local first, last = lnum, lnum
  while has_pipe(first - 1) do first = first - 1 end
  while has_pipe(last + 1) do last = last + 1 end
  if first == last or not is_delimiter(lines[first + 1]) then return nil end

  local rows = {}
  for i = first, last do
    if i ~= first + 1 then table.insert(rows, split_row(lines[i])) end
  end
  return rows
end

local function wrap(text, width)
  local out, current = {}, ""
  for word in text:gmatch("%S+") do
    local candidate = current == "" and word or (current .. " " .. word)
    if width_of(candidate) <= width then
      current = candidate
    else
      if current ~= "" then table.insert(out, current) end
      current = ""
      -- Palabra más ancha que la columna (URLs, nombres largos): partirla
      for _, char in ipairs(vim.fn.split(word, "\\zs")) do
        if width_of(current .. char) > width then
          table.insert(out, current)
          current = ""
        end
        current = current .. char
      end
    end
  end
  table.insert(out, current)
  return out
end

-- Reparte el ancho disponible: se va recortando la columna más ancha
local function column_widths(rows, available)
  local widths, total = {}, 0
  for col = 1, #rows[1] do
    widths[col] = 1
    for _, row in ipairs(rows) do
      widths[col] = math.max(widths[col], width_of(row[col] or ""))
    end
    total = total + widths[col]
  end
  local room = available - (3 * #widths + 1) -- bordes y espacios
  while total > room do
    local widest = 1
    for col = 2, #widths do
      if widths[col] > widths[widest] then widest = col end
    end
    if widths[widest] <= 4 then break end
    widths[widest] = widths[widest] - 1
    total = total - 1
  end
  return widths
end

function M.render(rows, available)
  local widths = column_widths(rows, available)
  local function rule(left, middle, right)
    local parts = {}
    for col, w in ipairs(widths) do parts[col] = string.rep("─", w + 2) end
    return left .. table.concat(parts, middle) .. right
  end

  local out = { rule("┌", "┬", "┐") }
  for index, row in ipairs(rows) do
    local cells, height = {}, 1
    for col, w in ipairs(widths) do
      cells[col] = wrap(row[col] or "", w)
      height = math.max(height, #cells[col])
    end
    for n = 1, height do
      local line = "│"
      for col, w in ipairs(widths) do
        local text = cells[col][n] or ""
        line = line .. " " .. text .. string.rep(" ", w - width_of(text)) .. " │"
      end
      table.insert(out, line)
    end
    table.insert(out, index < #rows and rule("├", "┼", "┤") or rule("└", "┴", "┘"))
  end
  return out
end

function M.open()
  local lines = vim.api.nvim_buf_get_lines(0, 0, -1, false)
  local rows = table_at(lines, vim.api.nvim_win_get_cursor(0)[1])
  if not rows then
    vim.notify("Pon el cursor sobre una tabla", vim.log.levels.WARN)
    return
  end

  local out = M.render(rows, vim.o.columns - 6)
  local width = width_of(out[1])
  local height = math.min(#out, vim.o.lines - 6)
  local buf = vim.api.nvim_create_buf(false, true)
  vim.api.nvim_buf_set_lines(buf, 0, -1, false, out)
  vim.bo[buf].modifiable = false
  vim.bo[buf].bufhidden = "wipe"
  local win = vim.api.nvim_open_win(buf, true, {
    relative = "editor",
    width = math.min(width, vim.o.columns - 4),
    height = height,
    row = math.max(0, math.floor((vim.o.lines - height) / 2) - 1),
    col = math.max(0, math.floor((vim.o.columns - width) / 2) - 1),
    style = "minimal",
    border = "rounded",
    title = " Tabla (q para cerrar) ",
  })
  vim.wo[win].wrap = false
  for _, key in ipairs({ "q", "<Esc>" }) do
    vim.keymap.set("n", key, "<cmd>close<cr>", { buffer = buf, nowait = true })
  end
end

return M
