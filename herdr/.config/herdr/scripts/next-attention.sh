#!/usr/bin/env bash
# Salta al siguiente agente que necesita atención (prefix i en config.toml).
#
# Prioridad: blocked (pide input / aprobación) > done (terminó y no lo has visto).
# Pulsaciones repetidas ciclan entre los agentes de esa prioridad. Al enfocar un
# agente done, herdr lo marca como visto y pasa a idle, así que sale de la cola.
set -euo pipefail

herdr="${HERDR_BIN_PATH:-herdr}"
current="${HERDR_ACTIVE_PANE_ID:-}"

target="$("$herdr" agent list | jq -r --arg cur "$current" '
  .result.agents as $all
  | ([$all[] | select(.agent_status == "blocked")] as $b
     | if ($b | length) > 0 then $b
       else [$all[] | select(.agent_status == "done")] end) as $q
  | if ($q | length) == 0 then empty
    else
      # siguiente en la cola después del pane actual (con vuelta al inicio)
      ([$q[].pane_id] | index($cur)) as $i
      | $q[(if $i == null then 0 else ($i + 1) % ($q | length) end)].pane_id
    end
')"

if [ -z "$target" ]; then
  "$herdr" notification show "Ningún agente necesita input" --sound none >/dev/null 2>&1 || true
  exit 0
fi

"$herdr" agent focus "$target" >/dev/null
