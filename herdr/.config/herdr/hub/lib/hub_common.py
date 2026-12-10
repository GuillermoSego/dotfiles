"""herdr-hub: shared primitives (paths, redaction, event log, herdr socket).

Stdlib only, Python >= 3.9. Imported by the hook entry point on every tool
call, so keep module-level work to a minimum.
"""
import json
import os
import re
import time

SCHEMA_VERSION = 1
MAX_LOG_BYTES = 20 * 1024 * 1024  # events.jsonl rotates to events.jsonl.1


# ── Paths ────────────────────────────────────────────────────────────────

def state_dir():
    base = os.environ.get("HUB_STATE_DIR") or os.path.join(
        os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"),
        "herdr-hub",
    )
    return base


def path(*parts):
    return os.path.join(state_dir(), *parts)


def ensure_dirs():
    for sub in ("", "sessions", "agents", "inbox", "results"):
        p = path(sub)
        if not os.path.isdir(p):
            os.makedirs(p, mode=0o700, exist_ok=True)


def pane_key(pane_id):
    """Filesystem-safe key for a herdr pane id (w1:p3 -> w1_p3)."""
    return re.sub(r"[^A-Za-z0-9_-]", "_", pane_id or "nopane")


# ── Redaction ────────────────────────────────────────────────────────────

_SECRET_PATTERNS = [
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 ***"),
    # key=value / key: value for secret-looking keys (keeps the key name)
    (re.compile(r"(?i)\b([A-Za-z0-9_]*(?:api[_-]?key|token|secret|passw(?:or)?d|pwd|"
                r"credential|private[_-]?key|access[_-]?key|auth)[A-Za-z0-9_]*)"
                r"(\s*[=:]\s*)(['\"]?)[^\s'\"]+\3"), r"\1\2\3***\3"),
    (re.compile(r"(?i)(--?(?:password|passwd|token|secret|api-key|key)[ =])\S+"), r"\1***"),
    (re.compile(r"://[^/\s:@]+:[^/\s@]+@"), "://***@"),          # URL credentials
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "AKIA***"),              # AWS access key id
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"), "sk-***"),            # OpenAI/Anthropic style
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"), "gh*_***"),      # GitHub tokens
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"), "xox*-***"),   # Slack tokens
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]+"), "<jwt>"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(-----END [A-Z ]*PRIVATE KEY-----|$)"),
     "<private-key>"),
    (re.compile(r"\b[A-Za-z0-9+_=-]{40,}\b"), "<redacted>"),       # long opaque blobs
]


def redact(text, limit=160):
    if text is None:
        return None
    if not isinstance(text, str):
        text = json.dumps(text, ensure_ascii=False)
    text = text[: limit * 4]  # bound regex work before truncating
    for pat, repl in _SECRET_PATTERNS:
        text = pat.sub(repl, text)
    text = " ".join(text.split())  # one line
    if len(text) > limit:
        text = text[: limit - 1] + "…"
    return text


def relpath(p, cwd):
    if not p or not isinstance(p, str):
        return p
    try:
        if cwd and os.path.isabs(p) and p.startswith(cwd.rstrip("/") + "/"):
            return os.path.relpath(p, cwd)
    except ValueError:
        pass
    home = os.path.expanduser("~")
    return "~" + p[len(home):] if p.startswith(home + "/") else p


def tool_summary(tool, tool_input, cwd):
    """Short, redacted, human summary of a tool call. Never file contents."""
    if not isinstance(tool_input, dict):
        return None
    ti = tool_input
    if tool == "Bash":
        return redact(ti.get("command"), 120)
    for key in ("file_path", "notebook_path", "path"):
        if ti.get(key):
            return relpath(ti[key], cwd)
    if tool in ("Grep", "Glob"):
        return redact(ti.get("pattern"), 80)
    if tool in ("WebFetch",):
        return redact(ti.get("url"), 120)
    if tool in ("WebSearch",):
        return redact(ti.get("query"), 80)
    if tool in ("Agent", "Task"):
        return redact("%s: %s" % (ti.get("subagent_type") or "agent", ti.get("description") or ""), 100)
    if tool == "Skill":
        return redact(ti.get("skill"), 60)
    return None


# ── Identity (from the pane environment) ─────────────────────────────────

def identity():
    """Who is emitting: herdr pane + hub role/parent set by `hub spawn`."""
    env = os.environ
    ident = {
        "pane_id": env.get("HERDR_PANE_ID"),
        "workspace_id": env.get("HERDR_WORKSPACE_ID"),
        "agent": env.get("HUB_AGENT"),
        "role": env.get("HUB_ROLE") or "solo",
        "parent": env.get("HUB_PARENT"),
        "parent_pane": env.get("HUB_PARENT_PANE"),
        "task": env.get("HUB_TASK"),
        "model": env.get("HUB_MODEL"),
        "family": env.get("HUB_FAMILY") or env.get("HUB_PARENT_PANE"),
        "bound": True,  # owns the pane: may write pane metadata, results, inbox
    }
    # `hub spawn` marks the calling pane as supervisor (no env var to set there).
    if not env.get("HUB_ROLE") and ident["pane_id"]:
        try:
            with open(path("roles", pane_key(ident["pane_id"]))) as f:
                ident["role"] = f.read().strip() or "solo"
        except OSError:
            pass
    # A headless `claude -p` started from another agent's Bash tool inherits the
    # pane env of its parent. Log it, but never let it speak for the pane.
    if env.get("CLAUDE_CODE_ENTRYPOINT", "cli").startswith("sdk"):
        ident.update(bound=False, role="headless", parent=ident["agent"] or ident["pane_id"],
                     agent=None, task=None, model=None)
    return ident


# ── Event log ────────────────────────────────────────────────────────────

def now_iso():
    t = time.time()
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(t)) + ".%03d" % int((t % 1) * 1000)


def append_event(ev):
    """Append one JSON line. O_APPEND + single write < PIPE_BUF stays atomic."""
    ev.setdefault("v", SCHEMA_VERSION)
    ev.setdefault("ts", now_iso())
    line = json.dumps({k: v for k, v in ev.items() if v is not None},
                      ensure_ascii=False, separators=(",", ":"))
    if len(line) > 4000:
        ev["summary"] = (ev.get("summary") or "")[:200]
        line = json.dumps({k: v for k, v in ev.items() if v is not None},
                          ensure_ascii=False, separators=(",", ":"))[:4000]
    log = path("events.jsonl")
    try:
        if os.path.getsize(log) > MAX_LOG_BYTES:
            os.replace(log, log + ".1")
    except OSError:
        pass
    fd = os.open(log, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, (line + "\n").encode("utf-8"))
    finally:
        os.close(fd)


def read_json(p, default=None):
    try:
        with open(p) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(p, data):
    tmp = "%s.%d.tmp" % (p, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, p)


# ── herdr socket API (NDJSON over a Unix socket) ─────────────────────────

class HerdrError(Exception):
    pass


def herdr_call(method, params=None, timeout=2.0, sock_path=None):
    import socket  # lazy: keeps hook startup lean
    sock_path = sock_path or os.environ.get("HERDR_SOCKET_PATH")
    if not sock_path:
        raise HerdrError("HERDR_SOCKET_PATH not set")
    req = {"id": "hub:%d:%d" % (os.getpid(), int(time.time() * 1000)),
           "method": method, "params": params or {}}
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(sock_path)
        s.sendall((json.dumps(req) + "\n").encode())
        buf = b""
        while b"\n" not in buf:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
    except OSError as e:
        raise HerdrError(str(e))
    finally:
        s.close()
    try:
        resp = json.loads(buf.split(b"\n", 1)[0])
    except ValueError:
        raise HerdrError("bad response from herdr")
    if "error" in resp:
        err = resp["error"]
        raise HerdrError("%s: %s" % (err.get("code"), err.get("message")))
    return resp.get("result", {})


def herdr_subscribe(subscriptions, sock_path=None):
    """Yield events forever from events.subscribe. Caller handles reconnects."""
    import socket
    sock_path = sock_path or os.environ.get("HERDR_SOCKET_PATH")
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.connect(sock_path)
    s.sendall((json.dumps({"id": "hub:sub", "method": "events.subscribe",
                           "params": {"subscriptions": subscriptions}}) + "\n").encode())
    buf = b""
    try:
        while True:
            chunk = s.recv(65536)
            if not chunk:
                return
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                if line.strip():
                    yield json.loads(line)
    finally:
        s.close()


METADATA_SOURCE = "hub:claude"

# Agent-panel tree (agent.view.set sorts by family, then depth): a supervisor
# and its workers share `family` (the supervisor's pane id); `tree` is the glyph
# drawn by the sidebar rows ($tree). Agents outside a team carry no tokens and
# sort after the teams.
TREE_SUPERVISOR, TREE_WORKER = "◆", "└─"


def tree_tokens(role, family=None):
    if role == "supervisor" and family:
        return {"role": "supervisor", "family": family, "depth": "0", "tree": TREE_SUPERVISOR}
    if role == "worker" and family:
        return {"role": "worker", "family": family, "depth": "1", "tree": TREE_WORKER}
    return {"family": None, "depth": None, "tree": None}


def report_metadata(pane_id, tokens=None, title=None, seq=None):
    """Display-only tokens for the herdr sidebar ($role, $model, ...)."""
    if not pane_id:
        return
    params = {"pane_id": pane_id, "source": METADATA_SOURCE}
    if tokens:
        params["tokens"] = {k: (None if v in (None, "") else str(v)[:48])
                            for k, v in tokens.items()}
    if title:
        params["title"] = title[:80]
    if seq is not None:
        params["seq"] = seq
    herdr_call("pane.report_metadata", params, timeout=0.5)
