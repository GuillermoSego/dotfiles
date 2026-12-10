---
name: orchestrate
description: Delegate work to independent Claude Code / Codex sessions running in sibling herdr panes, supervise them, steer them mid-task and consolidate their results with the `hub` CLI. Use when the user asks to delegate, parallelize, spawn workers/agents/sessions, act as a supervisor or orchestrator, or "use hub" — inside herdr only (HERDR_ENV=1). Prefer it over built-in subagents when the user wants visible, independent sessions they can watch or talk to.
---

# Orchestrating worker sessions with `hub`

You are the **supervisor**. Workers are full, independent agent sessions in their own herdr panes
(the user can watch and talk to them). The herdr-hub hooks record everything they do — tools,
errors, policy denials, tokens, final answers — deterministically and at zero token cost.
**Do not ask workers for progress summaries and do not poll their screens**: wait, then read the result.

Check first: `test "$HERDR_ENV" = 1` — if not inside herdr, say so and stop.
`hub` is on your Bash PATH (plugin `bin/`). `hub <cmd> -h` for details.
Run every `hub` command as its own Bash call — no `cd`, `&&`, `;`, pipes or `echo` around it — so
permission rules such as `Bash(hub:*)` match and the user is not prompted for each step.

## Commands

| Goal | Command |
|---|---|
| Start a worker | `hub spawn <name> --model sonnet --prompt "<self-contained task>" [--cwd DIR] [--permission-mode acceptEdits] [--kind codex] [-- <native args>]` |
| See my workers | `hub list` (`--json`, `--all` for every agent in herdr) |
| Wait for workers | `hub wait <name> [<name>...] [--any] [--timeout 540]` → exit 3 on timeout |
| Final answer of last turn | `hub result <name>` |
| Follow-up (idle worker) | `hub send <name> "<text>"` |
| Steer a working worker | `hub steer <name> "<text>"` (injected at its next tool call, no typing) |
| Inspect a blocked worker | `hub read <name>` |
| Interrupt / close | `hub stop <name>` (esc) · `hub stop <name> --close` (only panes you spawned) |
| Collect a worktree worker | `hub merge <name>` → its changes staged (uncommitted) in your checkout · `hub discard <name> --yes` |
| Runtime rules | `hub rule list` · `hub rule add <id> --tools Bash --match 'regex' --action deny --reason "..." [--agents w1] [--roles worker]` |

Names: `[a-z][a-z0-9_-]{0,31}`, unique among live agents.
Layout and isolation are automatic. The first two workers split beside you and the rest open in their
own tabs. Only pass `--tab` / `--layout` if the user asks for a specific arrangement.
**Worktrees are decided by `hub`**: when a second worker would edit the same git checkout, it gets its own
worktree (branch `hub/<name>`) and `spawn` reports it under `worktree`. Pass `--readonly` to workers that
only read (review, research, analysis): they never get one.

## Workflow

1. **Decompose** into independent tasks with clear file ownership. You do not need to manage worktrees:
   `hub` isolates concurrent editors on its own. Mark read-only workers with `--readonly`.
2. **Pick the model per task**: `haiku` for mechanical/simple work, `sonnet` for normal implementation,
   `opus` only for hard reasoning. Use `--kind codex` only when the user asks for Codex or it is clearly
   better suited (Codex workers have no hooks: `hub result` falls back to their screen).
3. **Write self-contained prompts**: goal, scope (dirs/files), constraints, definition of done, and
   "Finish with a short final report: what changed (files), how you verified it, open issues."
   The worker does not see this conversation.
4. **Spawn**, then `hub wait a b c` (for long tasks run it with `run_in_background` and keep working).
   A `blocked` status means an approval/question dialog: `hub read <name>`, then tell the user
   which pane needs them. Never answer permission or folder-trust dialogs on the user's behalf.
5. **Collect** with `hub result <name>`. For worktree workers, `hub merge <name>` once they are done: one
   at a time, then check `git diff --cached`. On a conflict the checkout is left untouched; resolve it or
   ask the worker to rebase. Verify the claims yourself (diff, tests), then consolidate for the user. Send follow-ups with `hub send`; course-correct running workers with `hub steer`.
6. **Clean up**: `hub stop <name> --close` for workers you no longer need (ask before closing
   anything you did not spawn).

## Policies already enforced on workers (deterministic hooks)

- Worktree workers may commit on their own `hub/<name>` branch; `hub merge` squashes it.
- No `git push` (deny) · destructive git (`reset --hard`, `clean -f`, `branch -D`) asks the human ·
  no edits outside the worker's cwd (temp dirs allowed).
- A denial reaches the worker as a reason; it will report back instead. Add task-specific guardrails
  with `hub rule add` (they apply immediately to running workers).

The user watches everything in the herdr panels: `prefix o` (board), `prefix O` (activity).
