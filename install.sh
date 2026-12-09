#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")" && pwd)"
BACKUP_DIR="$HOME/.dotfiles_backup/$(date +%Y%m%d-%H%M%S)"

backup() {
  local dest="$1"
  mkdir -p "$BACKUP_DIR$(dirname "$dest")"
  mv -v "$dest" "$BACKUP_DIR$dest"
}

link() {
  local src_rel="$1" dest="$2"
  mkdir -p "$(dirname "$dest")"
  if [ -e "$dest" ] || [ -L "$dest" ]; then
    if [ "$(readlink "$dest" 2>/dev/null)" != "$REPO_DIR/$src_rel" ]; then
      echo "[*] Backup de $dest"
      backup "$dest"
    fi
  fi
  ln -sfn "$REPO_DIR/$src_rel" "$dest"
  echo " -> $dest"
}

echo "[*] Instalando dotfiles desde $REPO_DIR"

link "nvim/.config/nvim" "$HOME/.config/nvim"
link "zsh/.zshrc"        "$HOME/.zshrc"
link "tmux/.tmux.conf"   "$HOME/.tmux.conf"
link "herdr/.config/herdr/config.toml" "$HOME/.config/herdr/config.toml"
chmod +x "$REPO_DIR"/herdr/.config/herdr/scripts/*.sh
link "herdr/.config/herdr/scripts"     "$HOME/.config/herdr/scripts"

# herdr-hub (herdr/.config/herdr/hub/README.md): el plugin de Claude Code se
# carga solo dentro de herdr (CLAUDE_CODE_PLUGIN_DIRS en .zshrc); aquí solo se
# enlaza el directorio y se registra el plugin de herdr (paneles).
chmod +x "$REPO_DIR"/herdr/.config/herdr/hub/bin/hub "$REPO_DIR"/herdr/.config/herdr/hub/lib/*.py
link "herdr/.config/herdr/hub"         "$HOME/.config/herdr/hub"
mkdir -p -m 700 "${XDG_STATE_HOME:-$HOME/.local/state}/herdr-hub"
if command -v herdr >/dev/null 2>&1; then
  if herdr plugin list --json 2>/dev/null | grep -q '"plugin_id":"herdr-hub"'; then
    echo " -> herdr plugin herdr-hub ya enlazado"
  else
    herdr plugin link "$HOME/.config/herdr/hub" >/dev/null && echo " -> herdr plugin link herdr-hub" \
      || echo "[!] herdr plugin link falló (¿versión < 0.9?)"
  fi
fi

# Skills de Claude Code: se enlaza cada skill por separado (nunca ~/.claude
# entero, que guarda historial, sesiones y credenciales).
for skill in "$REPO_DIR"/claude/.claude/skills/*/; do
  name="$(basename "$skill")"
  link "claude/.claude/skills/$name" "$HOME/.claude/skills/$name"
done

# asegurar que los scripts tengan permisos de ejecución
chmod +x "$REPO_DIR/tmux/tmux-copy"
chmod +x "$REPO_DIR/tmux/tmux-sessionizer"

# crear symlinks en ~/bin
link "tmux/tmux-copy" "$HOME/bin/tmux-copy"
link "tmux/tmux-sessionizer" "$HOME/bin/tmux-sessionizer"

echo "[✓] Dotfiles instalados."
[ -d "$BACKUP_DIR" ] && echo "    Backups guardados en $BACKUP_DIR"
