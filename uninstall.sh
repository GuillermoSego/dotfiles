#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")" && pwd)"

remove_link () {
  local dest="$1"
  if [ -L "$dest" ]; then
    local target; target="$(readlink "$dest" || true)"
    if [[ "$target" == "$REPO_DIR"* ]]; then
      echo "Removing symlink: $dest"
      rm -f "$dest"
    else
      echo "Skipping $dest (not managed by dotfiles repo)"
    fi
  else
    echo "Skipping $dest (not a symlink)"
  fi
}

echo "[*] Removing symlinks created by dotfiles"

remove_link "$HOME/.zshrc"
remove_link "$HOME/.tmux.conf"
remove_link "$HOME/.config/nvim"
remove_link "$HOME/.config/herdr/config.toml"
remove_link "$HOME/.config/herdr/scripts"
if command -v herdr >/dev/null 2>&1 && herdr plugin list --json 2>/dev/null | grep -q '"plugin_id":"herdr-hub"'; then
  echo "Unlinking herdr plugin: herdr-hub"
  herdr plugin unlink herdr-hub >/dev/null || true
fi
remove_link "$HOME/.config/herdr/hub"
# El estado de herdr-hub (~/.local/state/herdr-hub: eventos, resultados) se conserva.
for skill in "$REPO_DIR"/claude/.claude/skills/*/; do
  remove_link "$HOME/.claude/skills/$(basename "$skill")"
done
remove_link "$HOME/bin/tmux-copy"
remove_link "$HOME/bin/tmux-sessionizer"

echo "[✓] Uninstall complete."
