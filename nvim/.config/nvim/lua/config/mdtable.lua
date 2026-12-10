-- Tablas markdown anchas: ajusta el texto de cada celda al ancho disponible,
-- en el propio buffer (attach) o en una ventana flotante (open).
local M = {}

local width_of = vim.fn.strdisplaywidth

local BORDER = "RenderMarkdownTableRow"
local LINK_ICON = "󰖟 "

local function char(c, hl)
  return { c = c, hl = hl, w = width_of(c) }
end

-- Grupos con los que se ve el carácter en el buffer; nil si está oculto
local function style_at(buf, row, col)
  local groups, link = { "Normal" }, false
  for _, cap in ipairs(vim.treesitter.get_captures_at_pos(buf, row, col)) do
    local name, meta = cap.capture, cap.metadata or {}
    if meta.conceal or (meta[cap.id] and meta[cap.id].conceal) then return nil end
    if name ~= "spell" and name ~= "nospell" and name ~= "conceal" then
      table.insert(groups, "@" .. name .. "." .. cap.lang)
      -- Los mismos añadidos que pone render-markdown
      if name == "markup.raw" and cap.lang == "markdown_inline" then
        table.insert(groups, "RenderMarkdownCodeInline")
      elseif name == "markup.link.label" then
        table.insert(groups, "RenderMarkdownLink")
        link = true
      end
    end
  end
  return groups, link
end

local function cell_chars(buf, row, line, from, to)
  local text = line:sub(from, to)
  local lead = #text:match("^%s*")
  text = vim.trim(text)
  local out, col, in_link = {}, from - 1 + lead, false
  for _, c in ipairs(vim.fn.split(text, "\\zs")) do
    local hl, link = style_at(buf, row, col)
    -- "\|" es un pipe literal: se oculta la barra y se conserva el pipe
    if c == "\\" and line:sub(col + 2, col + 2) == "|" then
      hl = nil
    elseif c == "|" then
      hl = hl or { "Normal" }
    end
    if hl then
      if link and not in_link then
        for _, icon in ipairs(vim.fn.split(LINK_ICON, "\\zs")) do
          table.insert(out, char(icon, { "Normal", "RenderMarkdownLink" }))
        end
      end
      in_link = link
      table.insert(out, char(c, hl))
    end
    col = col + #c
  end
  return out
end

-- Celdas de la línea `row` (base 0), cada una como lista de caracteres
local function split_row(buf, row, line)
  local pipes = {}
  for pos in line:gmatch("()|") do
    if line:sub(pos - 1, pos - 1) ~= "\\" then table.insert(pipes, pos) end
  end
  if line:sub(1, (pipes[1] or 1) - 1):match("%S") or not pipes[1] then
    table.insert(pipes, 1, 0)
  end
  if line:sub(pipes[#pipes] + 1):match("%S") then table.insert(pipes, #line + 1) end

  local cells = {}
  for i = 1, #pipes - 1 do
    cells[i] = cell_chars(buf, row, line, pipes[i] + 1, pipes[i + 1] - 1)
  end
  return cells
end

local function is_delimiter(line)
  return line:find("-", 1, true) ~= nil and line:match("^[%s|:%-]+$") ~= nil
end

-- Primera y última línea de la tabla que contiene `lnum`, o nil
local function table_at(lines, lnum)
  local function has_pipe(i)
    return lines[i] ~= nil and lines[i]:find("|", 1, true) ~= nil
  end
  if not has_pipe(lnum) then return nil end
  local first, last = lnum, lnum
  while has_pipe(first - 1) do first = first - 1 end
  while has_pipe(last + 1) do last = last + 1 end
  if first == last or not is_delimiter(lines[first + 1]) then return nil end
  return first, last
end

local function read_rows(buf, lines, first, last)
  local parser = vim.treesitter.get_parser(buf, "markdown", { error = false })
  if parser then parser:parse(true) end
  local rows = {}
  for i = first, last do
    if i ~= first + 1 then table.insert(rows, split_row(buf, i - 1, lines[i])) end
  end
  return rows
end

local function chars_width(chars)
  local total = 0
  for _, ch in ipairs(chars) do total = total + ch.w end
  return total
end

-- Parte una celda en renglones de máximo `width`, cortando por palabras
local function wrap(chars, width)
  local out, current, used = {}, {}, 0
  local function flush()
    table.insert(out, current)
    current, used = {}, 0
  end
  local i = 1
  while i <= #chars do
    local space
    while chars[i] and chars[i].c:match("^%s$") do
      space, i = chars[i], i + 1
    end
    local word, size = {}, 0
    while chars[i] and not chars[i].c:match("^%s$") do
      table.insert(word, chars[i])
      size, i = size + chars[i].w, i + 1
    end
    if used > 0 and used + 1 + size > width then flush() end
    if used > 0 and space then
      table.insert(current, char(" ", space.hl))
      used = used + 1
    end
    -- Una palabra más ancha que la columna (URLs, nombres largos) se parte
    for _, ch in ipairs(word) do
      if used + ch.w > width then flush() end
      table.insert(current, ch)
      used = used + ch.w
    end
  end
  flush()
  return out
end

-- Reparte el ancho disponible: se va recortando la columna más ancha
local function column_widths(rows, available)
  local widths, total = {}, 0
  for col = 1, #rows[1] do
    widths[col] = 1
    for _, row in ipairs(rows) do
      widths[col] = math.max(widths[col], chars_width(row[col] or {}))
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

-- Devuelve cada renglón como lista de trozos { texto, resaltado }
function M.render(rows, available)
  local widths = column_widths(rows, available)
  local function rule(left, middle, right)
    local parts = {}
    for col, w in ipairs(widths) do parts[col] = string.rep("─", w + 2) end
    return { { left .. table.concat(parts, middle) .. right, BORDER } }
  end

  local out = { rule("┌", "┬", "┐") }
  for index, row in ipairs(rows) do
    local cells, height = {}, 1
    for col, w in ipairs(widths) do
      cells[col] = wrap(row[col] or {}, w)
      height = math.max(height, #cells[col])
    end
    for n = 1, height do
      local chunks = { { "│", BORDER } }
      for col, w in ipairs(widths) do
        local part = cells[col][n] or {}
        table.insert(chunks, { " ", "Normal" })
        local text, hl = "", nil
        for _, ch in ipairs(part) do
          if hl and not vim.deep_equal(hl, ch.hl) then
            table.insert(chunks, { text, hl })
            text = ""
          end
          text, hl = text .. ch.c, ch.hl
        end
        if hl then table.insert(chunks, { text, hl }) end
        table.insert(chunks, { string.rep(" ", w - chars_width(part) + 1), "Normal" })
        table.insert(chunks, { "│", BORDER })
      end
      table.insert(out, chunks)
    end
    table.insert(out, index < #rows and rule("├", "┼", "┤") or rule("└", "┴", "┘"))
  end
  return out
end

function M.open()
  local source = vim.api.nvim_get_current_buf()
  local lines = vim.api.nvim_buf_get_lines(source, 0, -1, false)
  local first, last = table_at(lines, vim.api.nvim_win_get_cursor(0)[1])
  if not first then
    vim.notify("Pon el cursor sobre una tabla", vim.log.levels.WARN)
    return
  end

  local rendered = M.render(read_rows(source, lines, first, last), vim.o.columns - 6)
  local out = {}
  for n, chunks in ipairs(rendered) do
    out[n] = table.concat(vim.tbl_map(function(chunk) return chunk[1] end, chunks))
  end
  local width = width_of(out[1])
  local height = math.min(#out, vim.o.lines - 6)
  local buf = vim.api.nvim_create_buf(false, true)
  vim.api.nvim_buf_set_lines(buf, 0, -1, false, out)
  local marks = vim.api.nvim_create_namespace("mdtable_float")
  for n, chunks in ipairs(rendered) do
    local col = 0
    for _, chunk in ipairs(chunks) do
      vim.api.nvim_buf_set_extmark(buf, marks, n - 1, col, {
        end_col = col + #chunk[1],
        hl_group = chunk[2],
      })
      col = col + #chunk[1]
    end
  end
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
      local virt = M.render(read_rows(buf, lines, t.first, t.last), available)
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
