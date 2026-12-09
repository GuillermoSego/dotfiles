#!/usr/bin/env bash
# Entrada de la tab bar (tab_bar_right en config.toml): "workspace › tarea del agente".
# Sirve para saber dónde estás prompteando con la sidebar cerrada (prefix b).
# herdr usa solo la última línea de la salida; sin salida, la entrada se oculta.
set -euo pipefail

herdr="${HERDR_BIN_PATH:-herdr}"
ws="${HERDR_ACTIVE_WORKSPACE_ID:-}"
pane="${HERDR_ACTIVE_PANE_ID:-}"

label="$("$herdr" workspace list | jq -r --arg ws "$ws" '
  .result.workspaces
  | (if $ws != "" then map(select(.workspace_id == $ws)) else map(select(.focused)) end)[0].label // empty
')"

task="$("$herdr" agent list | jq -r --arg pane "$pane" '
  .result.agents
  | (if $pane != "" then map(select(.pane_id == $pane)) else map(select(.focused)) end)[0].terminal_title_stripped // empty
')"

[ -z "$label" ] && exit 0
# Trunca títulos largos para no comerse los tabs
[ ${#task} -gt 40 ] && task="${task:0:39}…"

if [ -n "$task" ]; then
  printf '%s › %s\n' "$label" "$task"
else
  printf '%s\n' "$label"
fi
