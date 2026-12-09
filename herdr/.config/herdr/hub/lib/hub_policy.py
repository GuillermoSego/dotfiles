"""herdr-hub: deterministic steering (policy rules + steering inbox).

Policy = repo defaults (policy.default.json, versioned) + runtime overrides
(<state>/policy.json, edited by `hub rule ...` or by hand). Both are read on
every PreToolUse, so changes apply to running agents immediately.

Rule fields (all conditions optional, all must match):
  id            unique name
  roles         ["worker", "supervisor", "solo"]   (HUB_ROLE of the session)
  agents        ["w1", ...]                        (HUB_AGENT of the session)
  tools         ["Bash", "Edit", ...]              (exact tool names)
  match         regex searched in the tool subject (Bash: command; file tools: path)
  outside_cwd   true -> file path is outside the session cwd (and not a temp dir)
  action        "deny" | "ask" | "context"
  reason        text shown to the model (deny/ask) or injected (context)
"""
import glob
import json
import os
import re
import time

from hub_common import path, pane_key, read_json, write_json

_HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_POLICY = os.path.join(os.path.dirname(_HERE), "policy.default.json")
FILE_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit", "Read")
_TEMP_PREFIXES = ("/tmp/", "/private/tmp/", "/var/folders/", "/private/var/folders/")


def load_policy():
    base = read_json(DEFAULT_POLICY, {}) or {}
    user = read_json(path("policy.json"), {}) or {}
    disabled = set(user.get("disable", []))
    rules = [r for r in base.get("rules", []) if r.get("id") not in disabled]
    rules += [r for r in user.get("rules", []) if r.get("id") not in disabled]
    checkpoints = dict(base.get("checkpoints", {}))
    checkpoints.update(user.get("checkpoints", {}))
    return {"rules": rules, "checkpoints": checkpoints}


def subject_of(tool, tool_input):
    if not isinstance(tool_input, dict):
        return ""
    if tool == "Bash":
        return tool_input.get("command") or ""
    for key in ("file_path", "notebook_path", "path"):
        if tool_input.get(key):
            return tool_input[key]
    return json.dumps(tool_input, ensure_ascii=False)


def _outside_cwd(p, cwd):
    if not p or not cwd:
        return False
    p = os.path.normpath(os.path.join(cwd, os.path.expanduser(p)))
    if p.startswith(_TEMP_PREFIXES) or p.startswith(os.environ.get("TMPDIR", "/nonexistent")):
        return False
    cwd = os.path.normpath(cwd)
    return not (p == cwd or p.startswith(cwd + os.sep))


def rule_matches(rule, ident, tool, tool_input, cwd):
    if rule.get("roles") and ident.get("role") not in rule["roles"]:
        return False
    if rule.get("agents") and ident.get("agent") not in rule["agents"]:
        return False
    if rule.get("tools") and tool not in rule["tools"]:
        return False
    subj = subject_of(tool, tool_input)
    if rule.get("match"):
        try:
            if not re.search(rule["match"], subj):
                return False
        except re.error:
            return False
    if rule.get("outside_cwd"):
        if tool not in FILE_TOOLS or not _outside_cwd(subj, cwd):
            return False
    return True


def evaluate(policy, ident, tool, tool_input, cwd):
    """Return (decision, rule, contexts). decision in deny|ask|None."""
    decision, hit, contexts = None, None, []
    rank = {"deny": 2, "ask": 1}
    for rule in policy.get("rules", []):
        if not rule_matches(rule, ident, tool, tool_input, cwd):
            continue
        action = rule.get("action", "deny")
        if action == "context":
            contexts.append(rule.get("reason") or "")
        elif rank.get(action, 0) > rank.get(decision, 0):
            decision, hit = action, rule
    return decision, hit, [c for c in contexts if c]


# ── Steering inbox: messages for a running agent, keyed by herdr pane ────

def inbox_dir(pane_id):
    return path("inbox", pane_key(pane_id))


def inbox_put(pane_id, text, sender=None):
    d = inbox_dir(pane_id)
    os.makedirs(d, mode=0o700, exist_ok=True)
    name = "%d-%d.json" % (int(time.time() * 1000), os.getpid())
    write_json(os.path.join(d, name), {"ts": time.time(), "from": sender, "text": text})
    return name


def inbox_pending(pane_id):
    return sorted(glob.glob(os.path.join(inbox_dir(pane_id), "*.json")))


def inbox_drain(pane_id):
    """Take all pending messages (rename first, so two hooks never both deliver)."""
    msgs = []
    for f in inbox_pending(pane_id):
        taken = f + ".taken"
        try:
            os.rename(f, taken)
        except OSError:
            continue
        msg = read_json(taken)
        try:
            os.unlink(taken)
        except OSError:
            pass
        if msg and msg.get("text"):
            msgs.append(msg)
    return msgs


def format_steering(msgs):
    lines = ["[herdr-hub steering] New instructions arrived while you were working. "
             "Apply them now; they take precedence over earlier instructions where they conflict:"]
    for m in msgs:
        who = m.get("from") or "supervisor"
        lines.append("- (%s) %s" % (who, m["text"]))
    return "\n".join(lines)
