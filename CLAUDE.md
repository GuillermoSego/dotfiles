# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

Personal dotfiles repository managing **Neovim**, **Tmux**, **Herdr**, and **Zsh** configurations. Targets macOS, Linux, and WSL environments.

## Installation & Deployment

```bash
# Fresh machine: install everything from zero (idempotent, safe to re-run)
./bootstrap.sh

# Symlinks only (if dependencies are already installed)
./install.sh

# Remove symlinks
./uninstall.sh
```

`bootstrap.sh` handles the full setup: Homebrew, brew packages (neovim, tmux, herdr, fzf, lazygit, go, etc.), Oh-My-Zsh + plugins, TPM, NVM + Node.js, Python tools (black, debugpy), Rust + stylua, Go toolchain, symlinks, default shell, and headless plugin installs. Mason + mason-tool-installer auto-install LSP servers, formatters, and debuggers on first launch. The `linux` branch has a WSL/Ubuntu variant using apt.

Symlinks are created by `install.sh` (not GNU Stow). The directory layout mirrors the home directory structure: `nvim/.config/nvim/` → `~/.config/nvim/`, `tmux/.tmux.conf` → `~/.tmux.conf`, `zsh/.zshrc` → `~/.zshrc`.

## Neovim Architecture

**Entry point:** `nvim/.config/nvim/init.lua` — sets editor options (spaces, 4-width tabs, line numbers), leader key (`<space>`), and bootstraps lazy.nvim.

**Config modules:**
- `lua/config/lazy.lua` — All plugin declarations and keymaps. Each plugin's config and keybindings are defined inline within the lazy.nvim spec.
- `lua/config/lsp.lua` — LSP module exporting `on_attach()`, `get_capabilities()`, `setup_diagnostics()`, and `setup()`. Configures **Pyright** + **Ruff** (Python), **gopls** (Go), and **lua_ls** (Lua). Mason auto-installs LSP servers, `mason-tool-installer` auto-installs formatters/debuggers.
- `lua/config/sql.lua` — Fast query flow on top of vim-dadbod/dadbod-ui: `new_query()` opens a connected scratch buffer without the drawer, `exec_statement()` runs only the statement under the cursor, `attach()` wires the buffer-local maps from the `FileType sql` autocmd.
- `lua/config/mdtable.lua` — Markdown tables wider than the window are concealed and redrawn with wrapped cells (virtual lines); the source shows when the cursor enters. `<leader>tv` opens the table under the cursor in a float.

**Language support:**
- **Go**: gopls (LSP), gofumpt + goimports-reviser + golines (formatting), delve (debugging via nvim-dap-go)
- **Python**: pyright (type checking), ruff (linting/formatting), black (formatting), debugpy (debugging)
- **Lua**: lua_ls (LSP), stylua (formatting)
- **Web**: prettier (JS/TS/HTML/CSS/YAML/MD)

**Key plugin groups:** Telescope (fuzzy finding), mini.files (file explorer with Miller columns + preview), nvim-cmp + LuaSnip (completion), Treesitter (syntax), nvim-dap (debugging), Conform (formatting), Cyberdream (theme), noice.nvim (UI).

**File explorer:** mini.files replaces Neo-tree. `<leader>e` opens Miller columns at current file, `-` is a quick alias, `<C-n>` toggles from project root. Git status is shown via colored lines (Cyberdream palette). Navigation: `h`/`l` (in/out folders), `j`/`k` (up/down), `<CR>` (open + close), `=` (sync changes to disk).

**SQL / databases:** vim-dadbod + dadbod-ui, tuned for Redshift (`db_ui_use_postgres_views = 0`, table helpers over `svv_columns`/`svv_table_info`). Connections live in `~/.local/share/nvim/db_ui/connections.json` (never in the repo). `<leader>Du` drawer, `<leader>Dq` connected scratch buffer, `<leader>Df` attach the current `.sql` file to a connection. `<leader><CR>` executes the statement under the cursor (or the visual selection); `<leader>S` executes the whole buffer. Scratch queries go to `~/.cache/nvim/db_ui_queries`, saved ones to the `db_ui` data dir via `<leader>W`.

**Keymap conventions:** Leader-prefixed groups organized by function — `f` (find), `c` (code), `g` (git), `d` (debug), `dg` (debug go), `x` (diagnostics), `s` (symbols), `l` (LSP), `h` (git hunks), `D` (database). `which-key` provides discovery.

## Tmux Configuration

`tmux/.tmux.conf` — Prefix is `Ctrl+Space`. Cyberdream Powerline theme. Vim-style pane navigation (`h/j/k/l`) with `vim-tmux-navigator` for seamless vim/tmux switching. TPM manages plugins (resurrect, continuum, fzf, yank, thumbs, vim-tmux-navigator). Clipboard integration is OS-aware via `tmux-copy` script (pbcopy/xclip/wl-copy/clip.exe).

`tmux/tmux-sessionizer` — Cyberdream-themed fzf session manager. `prefix+s` (switch sessions with preview, ctrl-x kill, ctrl-r rename, ctrl-n new), `prefix+w` (window switcher), `prefix+X` (multi-select kill). Uses tab-delimited parsing for reliable field extraction.

## Herdr Configuration

`herdr/.config/herdr/config.toml` → `~/.config/herdr/config.toml` (only the file is symlinked; herdr keeps its runtime state elsewhere). Herdr is an agent-aware terminal multiplexer used alongside tmux for running several Claude Code sessions in parallel: sidebar shows each agent as blocked/working/done/idle. Meant to run in its own terminal tab, outside tmux. Prefix is `Ctrl+Space` (same as tmux; switch to `ctrl+b` if nesting inside tmux). Keys mirror tmux: `prefix h/j/k/l` focus, `prefix |`/`v` and `prefix -` split, `prefix a` agent goto picker (`b` filters blocked agents), `prefix g` lazygit popup (as in tmux), tab bar at the bottom, `prefix .`/`,` next/previous top-level session and `prefix >`/`<` next/previous worker of the current supervisor (herdr-hub `hub nav`), `prefix i` jump to the next agent needing input (blocked, then done; via `scripts/next-attention.sh`), `prefix q` detach. The tab bar shows `workspace › agent task` (`scripts/status.sh`) so context stays visible with the sidebar collapsed (`prefix b`). `herdr/.config/herdr/scripts/` is symlinked to `~/.config/herdr/scripts/`. Cyberdream colors via `[theme.custom]`. Claude session restore requires a one-time `herdr integration install claude` (writes a `SessionStart` hook to `~/.claude/settings.json`, outside this repo); `bootstrap.sh` runs it automatically (Phase 12).

## herdr-hub (multi-agent orchestration)

`herdr/.config/herdr/hub/` → `~/.config/herdr/hub/` (full doc: `hub/README.md`). Python 3.9 stdlib only, no build. Two halves:
- **Claude Code plugin** `hub/claude-plugin/` (`herdr-hub@inline`): loaded **only inside herdr** via `CLAUDE_CODE_PLUGIN_DIRS`, exported by `.zshrc` when `HERDR_ENV=1`. It is never added to `~/.claude/settings.json`. Every hook runs `lib/hook.py`, which writes redacted events to `~/.local/state/herdr-hub/events.jsonl` and publishes pane metadata tokens (`$role $model $ctx $tool`) to herdr. Sync hooks: PreToolUse (policy + steering inbox), Stop (result capture + inbox checkpoint), SessionEnd. All other hooks are `async`. The plugin also provides skill `orchestrate` and `bin/hub` for the supervisor.
- **herdr plugin** `hub/herdr-plugin.toml` (linked by `install.sh` with `herdr plugin link`): `board` and `activity` panes (`prefix o` / `prefix O`), and actions `team-view` / `reset-view` (`agent.view.set`).

`hub` CLI: `spawn`, `list`, `wait`, `result`, `send`, `steer`, `read`, `stop`, `rule`, `view`, `open`, `events`, `doctor`. Worker placement (`choose_placement` in `bin/hub`, `--layout`/`HUB_LAYOUT`, default `auto`): the first `HUB_MAX_SPLITS` (2) workers are splits beside the supervisor, later ones get their own tab. Workers get `HUB_*` env (agent/role/parent/family/task/model) through `pane split --env`. When two workers of the same supervisor would edit the same git checkout, `hub` automatically creates a worktree with herdr's `worktree.create` (`lib/hub_worktree.py`, path `<repo>/.claude/worktrees/hub-<name>`, branch `hub/<name>`, `--worktree auto|always|never`). `--readonly` workers never get one. `hub merge <name>` squashes the work into the main checkout, staged and not committed. The agents panel is a tree: the tokens `family`/`depth`/`tree` plus the `agent.view.set` view "hub tree", reapplied on startup by `hub view tree`. `prefix .`/`,` cycle only top-level sessions and `prefix >`/`<` cycle the current supervisor's workers (`hub nav`). Native cycling moved to `prefix alt+.`/`alt+,`. The pane that spawns becomes `supervisor`. Steering rules live in `hub/policy.default.json`, with runtime overrides in `~/.local/state/herdr-hub/policy.json`. Default rules for workers: no `git push`, destructive git asks, no edits outside cwd. Headless `claude -p` children (`CLAUDE_CODE_ENTRYPOINT=sdk-cli`) are logged as `role: headless` and never write pane state. Tests: `cd herdr/.config/herdr/hub && python3 -m unittest discover -s tests`. For E2E experiments use an isolated server (`herdr --session hubtest server`) and `HUB_STATE_DIR`.

## Claude Code Skills

`claude/.claude/skills/<name>/` → `~/.claude/skills/<name>/`. `install.sh` links each skill directory individually (never the whole `~/.claude`, which holds history, sessions and credentials), so adding a new folder there is enough. `herdr/SKILL.md` is generated with `herdr --skill`; regenerate it after upgrading herdr (`herdr --skill > claude/.claude/skills/herdr/SKILL.md`). It teaches Claude, running inside a herdr pane (`HERDR_ENV=1`), to split panes, start other agents (`herdr agent start <name> --kind claude`), prompt them and wait for their state.

## Zsh Configuration

`zsh/.zshrc` — Oh-My-Zsh with Powerlevel10k theme. Plugins: git, zsh-autosuggestions, zsh-syntax-highlighting. Aliases `vim` to `nvim`. Optional integrations for Conda, NVM, and Google Cloud SDK.

## Commit Style

Commits use bracketed prefixes: `[feat]`, `[fix]`, `[FEAT]`, `chore:`. Example: `[feat] add plugins`.
