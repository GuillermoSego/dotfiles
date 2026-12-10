#!/usr/bin/env python3
"""herdr-hub: single entry point for every Claude Code hook.

Reads the hook payload from stdin, dispatches on hook_event_name, appends a
redacted event to <state>/events.jsonl and updates herdr pane metadata.
Never fails the agent: any internal error is logged and the hook exits 0
(except policy decisions, which are the point of the sync hooks).

Sync hooks (decide something): PreToolUse, Stop, SessionEnd.
Everything else runs with "async": true in hooks.json.
"""
import json
import os
import sys
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import hub_common as hc  # noqa: E402

HARNESS = "claude"


def base_event(p, ident, event):
    return {
        "harness": HARNESS,
        "event": event,
        "session_id": p.get("session_id"),
        "pane_id": ident["pane_id"],
        "agent": ident["agent"],
        "role": ident["role"],
        "parent": ident["parent"],
        "subagent": p.get("agent_type") if p.get("agent_id") else None,
    }


def session_file(p):
    return hc.path("sessions", "%s.json" % (p.get("session_id") or "unknown"))


def update_session(p, **fields):
    f = session_file(p)
    data = hc.read_json(f, {}) or {}
    data.update({k: v for k, v in fields.items() if v is not None})
    data["updated"] = time.time()
    hc.write_json(f, data)
    return data


def safe_metadata(ident, tokens=None, title=None):
    if not ident["bound"]:
        return
    try:
        hc.report_metadata(ident["pane_id"], tokens=tokens, title=title)
    except hc.HerdrError:
        pass


def emit(out):
    sys.stdout.write(json.dumps(out))
    sys.stdout.flush()


# ── Transcript usage (local parse, no inference) ─────────────────────────

def transcript_usage(transcript_path, tail_bytes=262144):
    """Last model, context size and session cost from the transcript tail."""
    res = {}
    try:
        with open(transcript_path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - tail_bytes))
            chunk = f.read().decode("utf-8", "replace")
    except (OSError, TypeError):
        return res
    for line in reversed(chunk.splitlines()):
        if '"assistant"' not in line and '"cost-state"' not in line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("type") == "assistant" and "model" not in res:
            m = d.get("message") or {}
            u = m.get("usage") or {}
            if m.get("model"):
                res["model"] = m["model"]
            if u:
                res["context_tokens"] = (u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0)
                                         + u.get("cache_creation_input_tokens", 0))
                res["output_tokens"] = u.get("output_tokens", 0)
        elif d.get("type") == "cost-state" and "cost_usd" not in res:
            res["cost_usd"] = round(d.get("totalCostUSD") or 0, 4)
            mu = d.get("modelUsage") or {}
            res["tokens_in"] = sum((v.get("inputTokens", 0) + v.get("cacheReadInputTokens", 0)
                                    + v.get("cacheCreationInputTokens", 0)) for v in mu.values())
            res["tokens_out"] = sum(v.get("outputTokens", 0) for v in mu.values())
        if "model" in res and "cost_usd" in res:
            break
    return res


def short_model(m):
    if not m:
        return None
    return m.replace("claude-", "").replace("-2025", "").split("[")[0]


def fmt_k(n):
    if n is None:
        return None
    return "%dk" % round(n / 1000) if n >= 1000 else str(n)


# ── Handlers ─────────────────────────────────────────────────────────────

def on_session_start(p, ident):
    # A brand-new conversation in a pane resets a supervisor mark left by a
    # previous one (pane ids are reused after a herdr restart).
    if p.get("source") == "startup" and ident["bound"] and not os.environ.get("HUB_ROLE"):
        try:
            os.unlink(hc.path("roles", hc.pane_key(ident["pane_id"])))
            ident["role"] = "solo"
        except OSError:
            pass
    model = ident["model"] or p.get("model")
    update_session(p, session_id=p.get("session_id"), pane_id=ident["pane_id"],
                   workspace_id=ident["workspace_id"], agent=ident["agent"], role=ident["role"],
                   parent=ident["parent"], parent_pane=ident["parent_pane"], task=ident["task"],
                   model=model, cwd=hc.relpath(p.get("cwd"), None), harness=HARNESS,
                   started=time.time(), ended=None, transcript_path=p.get("transcript_path"))
    if ident["agent"] and ident["bound"]:
        reg = hc.path("agents", "%s.json" % ident["agent"])
        data = hc.read_json(reg, {}) or {}
        data.update({"session_id": p.get("session_id"), "pane_id": ident["pane_id"]})
        hc.write_json(reg, data)
    ev = base_event(p, ident, "session.start")
    ev.update(source=p.get("source"), model=model, task=hc.redact(ident["task"], 120))
    hc.append_event(ev)
    tokens = {"role": ident["role"], "model": short_model(model),
              "task": hc.redact(ident["task"], 40), "parent": ident["parent"],
              "tool": None, "ctx": None, "cost": None}
    family = ident["family"] if ident["role"] == "worker" else ident["pane_id"]
    tokens.update(hc.tree_tokens(ident["role"], family))
    safe_metadata(ident, tokens=tokens, title=ident["task"])


def on_prompt(p, ident):
    prompt = p.get("prompt") or ""
    ev = base_event(p, ident, "prompt.submit")
    ev["summary"] = hc.redact(prompt, 160)
    hc.append_event(ev)
    sess = hc.read_json(session_file(p), {}) or {}
    if not sess.get("task") and not prompt.startswith("/"):
        task = hc.redact(prompt, 60)
        update_session(p, task=task)
        safe_metadata(ident, tokens={"task": hc.redact(prompt, 40)})


def on_pre_tool(p, ident):
    import hub_policy as hp
    tool, tin, cwd = p.get("tool_name"), p.get("tool_input"), p.get("cwd")
    out = {}
    contexts = []
    try:
        decision, rule, contexts = hp.evaluate(hp.load_policy(), ident, tool, tin, cwd)
    except Exception:  # a broken policy file must not break the agent
        log_error()
        decision, rule = None, None
    if decision:
        out = {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                      "permissionDecision": decision,
                                      "permissionDecisionReason": rule.get("reason") or rule.get("id")}}
        ev = base_event(p, ident, "policy." + ("denied" if decision == "deny" else "ask"))
        ev.update(tool=tool, rule=rule.get("id"), summary=hc.tool_summary(tool, tin, cwd))
        hc.append_event(ev)
    # Steering goes to the main agent of the pane, never to one of its subagents.
    if ident["pane_id"] and ident["bound"] and decision != "deny" and not p.get("agent_id"):
        msgs = hp.inbox_drain(ident["pane_id"])
        if msgs:
            contexts.append(hp.format_steering(msgs))
            ev = base_event(p, ident, "steer.injected")
            ev.update(via="PreToolUse", count=len(msgs), summary=hc.redact(msgs[-1]["text"], 160))
            hc.append_event(ev)
    if contexts:
        out.setdefault("hookSpecificOutput", {"hookEventName": "PreToolUse"})
        out["hookSpecificOutput"]["additionalContext"] = "\n\n".join(contexts)
    if decision != "deny":  # a denied call never runs; policy.denied already logged it
        ev = base_event(p, ident, "tool.pre")
        ev.update(tool=tool, tool_use_id=p.get("tool_use_id"), summary=hc.tool_summary(tool, tin, cwd))
        hc.append_event(ev)
    if out:
        emit(out)


def on_post_tool(p, ident, ok):
    tool, tin = p.get("tool_name"), p.get("tool_input")
    ev = base_event(p, ident, "tool.post" if ok else "tool.fail")
    ev.update(tool=tool, tool_use_id=p.get("tool_use_id"), ok=ok,
              duration_ms=p.get("duration_ms"), summary=hc.tool_summary(tool, tin, p.get("cwd")))
    if not ok:
        ev["error"] = hc.redact(p.get("error"), 160)
        ev["interrupted"] = p.get("is_interrupt") or None
    hc.append_event(ev)
    if not p.get("agent_id"):
        safe_metadata(ident, tokens={"tool": tool if ok else "%s ✗" % tool})


def on_stop(p, ident):
    import hub_policy as hp
    if ident["pane_id"] and ident["bound"]:
        policy = hp.load_policy()
        if policy["checkpoints"].get("deliver_inbox_on_stop", True):
            msgs = hp.inbox_drain(ident["pane_id"])
            if msgs:
                ev = base_event(p, ident, "steer.injected")
                ev.update(via="Stop", count=len(msgs), summary=hc.redact(msgs[-1]["text"], 160))
                hc.append_event(ev)
                emit({"decision": "block", "reason": hp.format_steering(msgs)})
                return
    msg = p.get("last_assistant_message") or ""
    usage = transcript_usage(p.get("transcript_path"))
    if ident["pane_id"] and ident["bound"]:
        hc.write_json(hc.path("results", "%s.json" % hc.pane_key(ident["pane_id"])), {
            "agent": ident["agent"], "pane_id": ident["pane_id"], "session_id": p.get("session_id"),
            "ts": time.time(), "message": msg})
    update_session(p, model=usage.get("model"), context_tokens=usage.get("context_tokens"),
                   cost_usd=usage.get("cost_usd"), tokens_in=usage.get("tokens_in"),
                   tokens_out=usage.get("tokens_out"), last_stop=time.time())
    ev = base_event(p, ident, "turn.stop")
    ev.update(summary=hc.redact(msg, 160), chars=len(msg), model=usage.get("model"),
              usage={k: usage[k] for k in ("context_tokens", "output_tokens", "tokens_in",
                                           "tokens_out", "cost_usd") if k in usage} or None)
    hc.append_event(ev)
    cost = usage.get("cost_usd")
    safe_metadata(ident, tokens={"model": short_model(usage.get("model")) or None,
                                 "ctx": fmt_k(usage.get("context_tokens")),
                                 "cost": ("$%.2f" % cost) if cost else None, "tool": None})


def on_simple(p, ident, event, **extra):
    ev = base_event(p, ident, event)
    ev.update({k: v for k, v in extra.items() if v is not None})
    hc.append_event(ev)


def on_session_end(p, ident):
    update_session(p, ended=time.time(), end_reason=p.get("reason"))
    on_simple(p, ident, "session.end", reason=p.get("reason"))
    safe_metadata(ident, tokens={"tool": None})


def dispatch(p):
    ident = hc.identity()
    name = p.get("hook_event_name")
    if name == "PreToolUse":
        on_pre_tool(p, ident)
    elif name == "PostToolUse":
        on_post_tool(p, ident, True)
    elif name == "PostToolUseFailure":
        on_post_tool(p, ident, False)
    elif name == "Stop":
        on_stop(p, ident)
    elif name == "SessionStart":
        on_session_start(p, ident)
    elif name == "UserPromptSubmit":
        on_prompt(p, ident)
    elif name == "SessionEnd":
        on_session_end(p, ident)
    elif name == "StopFailure":
        on_simple(p, ident, "turn.error", error=hc.redact(p.get("error") or p.get("reason"), 160))
    elif name in ("SubagentStart", "SubagentStop") and not p.get("agent_type"):
        return  # Claude Code's own background helpers (no agent_type): noise
    elif name == "SubagentStart":
        on_simple(p, ident, "subagent.start", subagent=p.get("agent_type"))
    elif name == "SubagentStop":
        on_simple(p, ident, "subagent.stop", subagent=p.get("agent_type"),
                  summary=hc.redact(p.get("last_assistant_message"), 160))
    elif name == "Notification":
        on_simple(p, ident, "attention", kind=p.get("notification_type"),
                  summary=hc.redact(p.get("message"), 160))
    elif name in ("PreCompact", "PostCompact"):
        on_simple(p, ident, "compact." + ("pre" if name == "PreCompact" else "post"),
                  trigger=p.get("trigger"))
    elif name == "PostModelSwitch":
        on_simple(p, ident, "model.switch", model=p.get("to_model"))
        update_session(p, model=p.get("to_model"))
        safe_metadata(ident, tokens={"model": short_model(p.get("to_model"))})


def log_error():
    try:
        with open(hc.path("hook-errors.log"), "a") as f:
            f.write("%s %s\n" % (hc.now_iso(), traceback.format_exc()))
    except OSError:
        pass


def main():
    # Isolation guard: the plugin is only meant to run inside herdr panes.
    if os.environ.get("HERDR_ENV") != "1" and not os.environ.get("HUB_FORCE"):
        return 0
    try:
        raw = sys.stdin.read()
        p = json.loads(raw) if raw.strip() else {}
        hc.ensure_dirs()
        dispatch(p)
    except Exception:
        log_error()
    return 0


if __name__ == "__main__":
    sys.exit(main())
