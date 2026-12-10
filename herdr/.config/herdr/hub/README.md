# herdr-hub

Orquestación multiagente, observabilidad y steering sobre **herdr 0.9.5** + **Claude Code 2.1.340**,
basado en eventos deterministas de hooks. La observabilidad no hace llamadas extra al LLM.
Python 3.9+ stdlib, sin dependencias ni build.

```
herdr (TUI, socket API)                         Claude Code (cada pane)
┌───────────────────────────┐                   ┌───────────────────────────────┐
│ supervisor pane (claude)  │  hub spawn ─────▶ │ worker panes (claude/codex)   │
│   skill orchestrate + hub │◀── hub result ─── │   plugin herdr-hub (hooks)    │
├───────────────────────────┤                   └──────────────┬────────────────┘
│ board  (prefix o)         │◀── events.jsonl ◀── lib/hook.py ◀┘ (cada evento)
│ activity (prefix O)       │◀── events.subscribe (estado de TODOS los agentes)
│ sidebar: $role $model …   │◀── pane.report_metadata (tokens)
└───────────────────────────┘
```

## Componentes

| Ruta | Rol |
|---|---|
| `claude-plugin/` | Plugin de Claude Code `herdr-hub`. Contiene los hooks (`hooks/hooks.json`), la skill `orchestrate` y `bin/hub` (en el PATH de Bash). |
| `lib/hook.py` | Punto de entrada único de todos los hooks: redacta, registra, reporta metadata y aplica policy/steering. |
| `lib/hub_common.py` | Rutas, redacción de secretos, log de eventos y cliente del socket de herdr. |
| `lib/hub_policy.py` | Reglas deterministas e inbox de steering. |
| `lib/hub_state.py` | Vista combinada (herdr + registro + hooks) para `hub` y los paneles. |
| `lib/hub_worktree.py` | Decisión y ciclo de vida de los git worktrees de workers (crear, recoger, borrar). |
| `lib/board.py`, `lib/activity.py` | Paneles TUI con ANSI puro y paleta Cyberdream. |
| `bin/hub` | CLI de orquestación. |
| `herdr-plugin.toml` | Plugin de herdr: panes `board` y `activity`, acciones (`board`, `activity`, `tree-view`, `reset-view`) y un `[[startup]]` que reaplica la vista en árbol. |
| `policy.default.json` | Reglas versionadas. |
| `tests/` | `python3 -m unittest discover -s tests` |

Estado en runtime: `~/.local/state/herdr-hub/` (permisos 0700), fuera del repo. Contiene:
- `events.jsonl` (rota a `.1` al superar 20 MB)
- `sessions/`, `agents/` (registro de workers), `results/` (última respuesta por pane), `inbox/` (steering)
- `roles/`, `policy.json` (overrides) y `hook-errors.log`

Las sesiones, agentes y resultados de más de 7 días se purgan al abrir el board.

## Aislamiento: solo dentro de herdr

- `zsh/.zshrc` exporta `CLAUDE_CODE_PLUGIN_DIRS=~/.config/herdr/hub/claude-plugin` **solo si `HERDR_ENV=1`**,
  una variable que herdr pone en cada pane. Es el equivalente por entorno de `--plugin-dir`: carga el plugin
  como `herdr-hub@inline` solo para esa sesión.
- Fuera de herdr la variable no existe y `claude plugin list` no muestra `herdr-hub`. Además, `hook.py` termina
  sin hacer nada si `HERDR_ENV != 1`.
- `hub spawn` pasa la variable explícitamente al pane del worker con `pane split --env`.
- No se toca `~/.claude/settings.json` ni el hook de `herdr integration install claude`.
- Un `claude -p` lanzado desde el Bash de otro agente hereda el `HERDR_PANE_ID` del padre. Se detecta con
  `CLAUDE_CODE_ENTRYPOINT=sdk-cli`, se registra como `role: headless` y nunca escribe metadata, resultados
  ni inbox del pane.

## Orquestación (`hub`)

```bash
hub spawn w1 --model sonnet --prompt "…" [--cwd DIR] [--permission-mode acceptEdits] [--kind codex] [-- args]
hub list [--all] [--json]
hub wait w1 w2 [--any] [--timeout 540]   # exit 3 = timeout
hub result w1                            # last_assistant_message del hook Stop
hub send w1 "…"                          # idle → prompt; working → inbox
hub steer w1 "…"                         # siempre por inbox (a mitad de turno)
hub merge w1 [--keep]                    # cambios de su worktree → staged en el checkout principal
hub discard w1 --yes                     # borra worktree, rama y trabajo del worker
hub read w1 · hub stop w1 [--close] · hub rule … · hub view [tree|reset] · hub open board|activity · hub doctor
hub nav next|prev|next-worker|prev-worker   # lo usan los atajos prefix . , > <
```

- **Layout** (`--layout auto|split|tab`, o la variable `HUB_LAYOUT`; por defecto `auto`):
  - `auto`: el primer worker divide al supervisor hacia la derecha y el segundo se apila debajo. A partir
    del tercero, cada worker se abre en **su propia tab** (con su nombre y sin robar el foco) para que los
    panes no se vuelvan diminutos. El límite de splits se ajusta con `HUB_MAX_SPLITS` (por defecto 2).
    Solo cuentan los workers vivos de la tab del supervisor: al cerrar uno se libera su hueco.
  - `split`: siempre en splits. `tab`: siempre en tabs. `--tab` o `--direction right|down` fuerzan la
    colocación de un worker concreto.
- **Worktree automático** (`--worktree auto|always|never`, o `HUB_WORKTREE`; por defecto `auto`). `hub`
  decide solo, sin que el supervisor tenga que pedirlo:
  - Si el cwd no es un repo git, o el worker es `--readonly` (o `--permission-mode plan`), comparte la
    carpeta.
  - El **primer** worker que edita en un repo comparte el checkout: el caso común no necesita merge.
  - Si ya hay otro worker editor vivo del mismo supervisor en ese checkout, el nuevo recibe un worktree
    propio en `<repo>/.claude/worktrees/hub-<name>`, en la rama `hub/<name>` creada desde `HEAD`. Así dos
    workers nunca pisan los mismos archivos.

  Detalles:
  - La ruta queda dentro del repo, así que Claude no muestra el diálogo de confianza. Se añade a
    `.git/info/exclude`, de modo que `git status` sigue limpio.
  - herdr crea el worktree con `worktree.create` y lo muestra como workspace hijo del repo en la sidebar.
    Ese método no acepta variables de entorno, así que `hub` divide su pane raíz con el entorno `HUB_*` y
    cierra el pane original.
  - El prompt del worker recibe una nota con la ruta y la rama.
  - Recoger el trabajo: `hub merge <name>` commitea lo pendiente en la rama y hace
    `git merge --squash` hacia el checkout principal. Los cambios quedan **staged sin commit**, para
    revisarlos con `git diff --cached`. Si hay conflicto aborta sin tocar nada. Después elimina el
    workspace de herdr, el worktree y la rama (`--keep` los conserva).
  - `hub stop <name> --close` borra el worktree si no tiene cambios. Si los tiene lo conserva y te
    sugiere `hub merge` o `hub discard`.
  - `hub list` muestra la rama `[hub/<name>]` de cada worker con worktree.
- **Jerarquía**: cada worker recibe en su entorno `HUB_AGENT`, `HUB_ROLE=worker`, `HUB_PARENT`,
  `HUB_PARENT_PANE`, `HUB_FAMILY`, `HUB_TASK` y `HUB_MODEL`. El pane que hace `spawn` queda marcado como `supervisor`.
- **Detección de fin de turno**: herdr reporta un estado asentado y además el hook Stop escribió un resultado
  posterior al último prompt. Para Codex, que no tiene hooks de hub, se usa `state_change_seq` y la lectura
  de pantalla.
- **Diálogos de arranque** (confianza de carpeta, login): `hub` **nunca** los responde. Devuelve
  `status: blocked` (exit 4) y le corresponde al humano responder.

## Esquema de eventos (v1)

Una línea JSON por evento en `events.jsonl`. Los campos son opcionales salvo `v`, `ts`, `harness` y `event`.

```json
{"v":1,"ts":"2026-12-09T12:00:44.123","harness":"claude","event":"tool.post",
 "session_id":"…","pane_id":"w1:p4","agent":"fixer","role":"worker","parent":"boss",
 "subagent":null,"tool":"Bash","summary":"sleep 8","ok":true,"duration_ms":8037}
```

| event | origen | campos extra |
|---|---|---|
| `session.start` / `session.end` | SessionStart / SessionEnd | `source`, `model`, `task` / `reason` |
| `prompt.submit` | UserPromptSubmit | `summary` (redactado, 160 caracteres) |
| `tool.pre` / `tool.post` / `tool.fail` | PreToolUse / PostToolUse / PostToolUseFailure | `tool`, `summary`, `duration_ms`, `error` |
| `turn.stop` / `turn.error` | Stop / StopFailure | `summary`, `chars`, `model`, `usage{context_tokens,output_tokens,tokens_in,tokens_out,cost_usd}` |
| `subagent.start` / `subagent.stop` | SubagentStart / SubagentStop | `subagent` (se ignoran los helpers internos sin `agent_type`) |
| `attention` | Notification | `kind` (`permission_prompt`, `idle_prompt`…), `summary` |
| `policy.denied` / `policy.ask` | PreToolUse + policy | `rule`, `tool`, `summary` |
| `steer.queued` / `steer.injected` | `hub send/steer` / PreToolUse o Stop | `via`, `count`, `summary` |
| `compact.pre/post`, `model.switch` | PreCompact/PostCompact, PostModelSwitch | `trigger`, `model` |
| `agent.spawn` / `agent.closed` | `hub` (`harness: "hub"`) | `kind`, `model`, `summary` |

**Redacción**:
- Nunca se guardan `tool_response`, contenido de archivos ni variables de entorno.
- Los comandos y prompts se truncan y pasan por filtros de secretos: `KEY=`, `Bearer`, URLs con
  credenciales, AWS, `sk-…`, `gh*_`, `xox*`, JWT, claves privadas y blobs largos.
- Las rutas se guardan relativas al cwd o a `~`.

**Uso de tokens y modelo**: se leen localmente de la cola del `transcript_path` (`assistant.message.usage`,
`cost-state`). No hay inferencia.

## Paneles

- **Board** (`prefix o`, popup): avisos `▲ NEEDS YOU` y árbol supervisor → workers. Por agente muestra
  estado, modelo, herramienta en curso o última, número de tools/fallos/denegaciones/steers, contexto y
  coste, más una sección `FINISHED`. Teclas: `1-9` enfoca el agente, `w` filtra por workspace, `q` sale.
- **Activity** (`prefix O`, split): feed en vivo de los hooks combinado con `events.subscribe` de herdr,
  así que incluye el estado de cualquier harness (Codex incluido). En la parte inferior muestra
  estadísticas por agente y las herramientas más usadas. Teclas: `a` cambia de agente, `e` muestra solo
  errores, `p` pausa, `c` limpia.
- **Sidebar**: `rows_by_agent.claude` muestra los tokens `$role $model $ctx $tool`, que se publican con
  `pane.report_metadata` (source `hub:claude`). El título del pane es la tarea.
- **Panel de agentes en árbol** (vista `hub tree`): cada supervisor aparece seguido de sus workers, y
  las demás sesiones van después.
  - El hook SessionStart y `hub spawn` (también para Codex) publican los tokens `family` (pane del
    supervisor), `depth` (0/1) y `tree` (`◆` / `└─`).
  - `agent.view.set` ordena por `family`, `depth`, atención y orden de workspace/tab/pane. La sidebar
    pinta `$tree` delante del estado.
  - Las vistas y la metadata de pane no sobreviven a un reinicio del servidor de herdr. Por eso el
    `[[startup]]` del plugin ejecuta `hub view tree`, que vuelve a publicar los tokens desde el registro y
    reaplica la vista. `hub view reset` (acción `reset-view`) vuelve al orden nativo.
  - Los workers con worktree aparecen además anidados bajo el workspace del repo en la sección
    `spaces`, que es el anidado nativo de herdr.
- **Navegación jerárquica** (`hub nav`, atajos en `config.toml`):
  - `prefix .` / `prefix ,` recorren solo las sesiones de primer nivel (supervisores y sesiones sueltas)
    y se saltan los workers. Desde un worker se avanza relativo a su supervisor.
  - `prefix >` / `prefix <` recorren los workers del supervisor actual, en orden de creación.
  - El ciclo nativo de herdr por todos los agentes queda en `prefix alt+.` / `prefix alt+,`.

## Steering

| Mecanismo | Tipo | ¿Tokens? |
|---|---|---|
| `herdr agent prompt/send-keys` (`hub send` con el worker idle) | nativo herdr | sí (mensaje nuevo) |
| Reglas `deny`/`ask` en PreToolUse (`policy.default.json` + `hub rule`, en caliente) | hook determinista | 0 (solo el motivo del deny) |
| Reglas `context`: recordatorio inyectado cuando se cumple la condición (p. ej. edits `*.go` → "corre go test") | hook | solo ese texto |
| Inbox: `hub steer` entra como `additionalContext` en el siguiente PreToolUse, a mitad de turno y sin teclear | hook | solo el mensaje |
| Checkpoint en Stop: si hay inbox pendiente, `decision: block` y el worker sigue con las instrucciones | hook | mínimo |
| Escalado: Notification `permission_prompt` → `attention` en board, activity y `hub wait` (estado `blocked`) | hook + herdr | 0 |
| Detección semántica de desvío (hook `prompt`/`agent`) | requiere LLM; **no implementado** (se puede añadir como hook `prompt` en Stop) | sí |
| Despertar un worker idle sin teclear (Channels / `asyncRewake`) | **experimental**, no implementado: se usa `agent prompt` | — |

Reglas (`policy.default.json` o `~/.local/state/herdr-hub/policy.json`):

```json
{"disable": ["worker-no-push"],
 "rules": [{"id": "go-tests", "tools": ["Edit"], "match": "\\.go$", "action": "context",
            "reason": "Run go test ./... before finishing."}],
 "checkpoints": {"deliver_inbox_on_stop": true}}
```

Campos de una regla:
- `roles`, `agents` y `tools` son listas.
- `match` es una regex sobre el comando de Bash o la ruta del archivo.
- `outside_cwd: true` (los directorios temporales están permitidos).
- `action` es `deny`, `ask` o `context`.

Por defecto:
- Los workers no pueden hacer `git push`.
- El git destructivo pide confirmación.
- Los workers no editan fuera de su cwd.

Un JSON roto en `policy.json` se ignora y siguen aplicando los defaults.

## Coste: latencia y tokens

- Latencia medida (M-series, `python3 -S`), con piso de arranque de Python de unos 30 ms:
  - PreToolUse síncrono: p50 42 ms, p95 46 ms.
  - Stop síncrono: p95 53 ms.
  - El resto de hooks son `async: true` y no bloquean el turno.
- **Tokens extra por observabilidad: 0.** Los hooks no llaman al modelo.
- El único coste fijo es la descripción de la skill `orchestrate` en la lista de skills de cada sesión
  dentro de herdr (unos 100 tokens). El cuerpo solo se carga al invocarla.
- Se gastan tokens en: mensajes de steering y reglas `context`, prompts de delegación y lo que el
  supervisor lee con `hub result`.
- Reemplaza a los antiguos "summaries" pedidos al modelo: estado, herramientas, errores, modelo, uso
  y respuesta final salen de los hooks.

## Clasificación de capacidades

- **Nativas**:
  - herdr: panes, `agent start/prompt/wait/read`, `events.subscribe`, metadata y tokens de sidebar,
    `agent.view.set`, plugins con panes/acciones.
  - Claude Code: `--plugin-dir` / `CLAUDE_CODE_PLUGIN_DIRS`, hooks, skills, `bin/` del plugin.
- **Implementadas como extensión (este repo)**: jerarquía supervisor/worker, registro y resultados, esquema
  de eventos, redacción, paneles, políticas e inbox de steering, checkpoint en Stop, `hub`.
- **Experimentales, no usadas**: Channels (`--dangerously-load-development-channels`), `asyncRewake`,
  monitors de plugin, hooks `agent`.
- **No soportado**: UI no-terminal en plugins de herdr (plugin v1). El CLI de herdr no tiene
  `herdr events`; solo existe por socket. Los payloads de hooks no traen tokens por turno (se leen del
  transcript).

## Extender a otros harnesses

El esquema es agnóstico (`harness`). Para añadir uno (Codex, Antigravity…):
1. Escribe un emisor que use sus hooks y produzca eventos v1 con `hub_common.append_event` (mismo
   `pane_id`, `agent`, `role` y `parent`, tomados del entorno `HUB_*` que pone `hub spawn`).
2. Opcionalmente, escribe un resultado en `results/<pane>.json`, y `hub result` deja de depender de la
   pantalla.
3. Sin emisor, el harness ya aparece en board y activity a través del estado de herdr.

## Instalación y rollback

- `./install.sh` enlaza `~/.config/herdr/hub`, crea el state dir y ejecuta `herdr plugin link`.
  `bootstrap.sh` lo invoca.
- Recarga la config de herdr con `prefix shift+r` y abre panes nuevos para que carguen el `.zshrc`.
- `hub doctor` verifica la instalación.
- Rollback:
  - `./uninstall.sh`, o `herdr plugin unlink herdr-hub` + `rm ~/.config/herdr/hub` y quitar el bloque
    del `.zshrc`.
  - El state dir se conserva; bórralo a mano si quieres.
