-- Tablas markdown anchas: ajusta el texto de cada celda al ancho disponible,
-- en el propio buffer (attach) o en una ventana flotante (open).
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

-- Render automático: las tablas más anchas que la ventana se ocultan y en su
-- lugar se dibuja la versión ajustada. Al entrar con el cursor (o en insert)
-- se vuelve a ver el markdown original.
local ns = vim.api.nvim_create_namespace("mdtable")

local function tables(lines)
  local found, i, fenced = {}, 1, false
  while i <= #lines do
    if lines[i]:match("^%s*```") or lines[i]:match("^%s*~~~") then
      fenced = not fenced
    elseif not fenced and lines[i]:find("|", 1, true) and lines[i + 1]
        and lines[i + 1]:find("|", 1, true) and is_delimiter(lines[i + 1]) then
      local last = i + 1
      while lines[last + 1] and lines[last + 1]:find("|", 1, true) do last = last + 1 end
      table.insert(found, { first = i, last = last })
      i = last
    end
    i = i + 1
  end
  return found
end

-- Separa bordes y texto para que solo los bordes lleven color de tabla
local function chunks(line, header)
  if not line:find("^│") then return { { line, "RenderMarkdownTableRow" } } end
  local out = {}
  for i, part in ipairs(vim.split(line, "│", { plain = true })) do
    if i > 1 then table.insert(out, { "│", "RenderMarkdownTableRow" }) end
    if part ~= "" then
      table.insert(out, { part, header and { "Normal", "@markup.strong" } or "Normal" })
    end
  end
  return out
end

function M.refresh(buf)
  if not vim.api.nvim_buf_is_valid(buf) then return end
  vim.api.nvim_buf_clear_namespace(buf, ns, 0, -1)
  local win = vim.fn.bufwinid(buf)
  if win == -1 or vim.wo[win].conceallevel < 2 then return end
  if win == vim.api.nvim_get_current_win() and vim.fn.mode():match("^[iR]") then return end

  local info = vim.fn.getwininfo(win)[1]
  local available = info.width - info.textoff
  local cursor = vim.api.nvim_win_get_cursor(win)[1]
  local lines = vim.api.nvim_buf_get_lines(buf, 0, -1, false)
  local inside = false

  for _, t in ipairs(tables(lines)) do
    local widest = 0
    for i = t.first, t.last do widest = math.max(widest, width_of(lines[i])) end
    -- El ancla es la línea de después (o la de antes si la tabla cierra el archivo)
    local below = t.last < #lines
    local editing = cursor >= t.first and cursor <= t.last
    if editing and widest > available then inside = true end
    if widest > available and not editing and (below or t.first > 1) then
      local virt = {}
      local header = true
      for n, text in ipairs(M.render(table_at(lines, t.first), available)) do
        if text:find("^├") then header = false end
        virt[n] = chunks(text, header)
      end
      vim.api.nvim_buf_set_extmark(buf, ns, t.first - 1, 0, {
        end_row = t.last - 1,
        conceal_lines = "",
      })
      vim.api.nvim_buf_set_extmark(buf, ns, below and t.last or t.first - 2, 0, {
        virt_lines = virt,
        virt_lines_above = below,
      })
    end
  end

  -- Dentro de una tabla ancha el markdown original se lee mejor sin wrap.
  -- Solo se cambia al entrar, para respetar <leader>tw.
  if inside and not vim.w[win].mdtable_unwrapped and vim.wo[win].wrap then
    vim.w[win].mdtable_unwrapped = true
    vim.wo[win][0].wrap = false
  elseif not inside and vim.w[win].mdtable_unwrapped then
    vim.w[win].mdtable_unwrapped = nil
    vim.wo[win][0].wrap = true
  end
end

function M.attach(buf)
  local group = vim.api.nvim_create_augroup("mdtable_" .. buf, { clear = true })
  vim.api.nvim_create_autocmd(
    { "BufWinEnter", "CursorMoved", "TextChanged", "InsertEnter", "ModeChanged", "WinResized" },
    {
      group = group,
      buffer = buf,
      callback = function()
        M.refresh(buf)
        -- render-markdown cambia conceallevel con un pequeño retraso
        vim.defer_fn(function() M.refresh(buf) end, 150)
      end,
    }
  )
  vim.defer_fn(function() M.refresh(buf) end, 300)
end

return M
