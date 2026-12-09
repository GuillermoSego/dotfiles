"""herdr-hub: joined read model (herdr live agents + hub registry + hook state).

Shared by the `hub` CLI and the board/activity panels. Read-only except for
prune(), which drops state of sessions that ended long ago.
"""
import json
import os
import time

import hub_common as hc

SESSION_TTL = 7 * 86400


def load_dir(sub):
    d = hc.path(sub)
    out = []
    if os.path.isdir(d):
        for f in os.listdir(d):
            if f.endswith(".json"):
                data = hc.read_json(os.path.join(d, f))
                if data:
                    out.append(data)
    return out


def registry():
    return {r["name"]: r for r in load_dir("agents") if r.get("name")}


def sessions():
    return {s["session_id"]: s for s in load_dir("sessions") if s.get("session_id")}


def result_for(pane_id):
    return hc.read_json(hc.path("results", "%s.json" % hc.pane_key(pane_id))) if pane_id else None


def _session_for(agent, by_id, by_pane):
    sid = (agent.get("agent_session") or {}).get("value")
    if sid and sid in by_id:
        return by_id[sid]
    return by_pane.get(agent.get("pane_id")) or {}


def snapshot(live, my_pane=None, scope="all"):
    """Rows for every live agent plus hub workers that are gone.

    live: herdr agent.list result list. scope="mine" keeps only my workers.
    """
    regs = registry()
    sess = sessions()
    by_pane = {}
    for s in sorted(sess.values(), key=lambda s: s.get("started", 0)):
        if not s.get("ended") and s.get("role") != "headless" and s.get("pane_id"):
            by_pane[s["pane_id"]] = s
    rows = []
    live_names = set()
    for a in live:
        name = a.get("name")
        live_names.add(name)
        r = regs.get(name, {}) if name else {}
        s = _session_for(a, sess, by_pane)
        rows.append({
            "name": name, "pane_id": a["pane_id"], "kind": a.get("agent"),
            "status": a.get("agent_status"), "seen": a.get("seen"),
            "role": "worker" if r else (s.get("role") or "solo"),
            "parent": r.get("parent") or s.get("parent"),
            "parent_pane": r.get("parent_pane") or s.get("parent_pane"),
            "model": s.get("model") or r.get("model"),
            "task": s.get("task") or r.get("task") or a.get("terminal_title_stripped"),
            "ctx": s.get("context_tokens"), "cost_usd": s.get("cost_usd"),
            "session_id": s.get("session_id"), "workspace_id": a.get("workspace_id"),
            "cwd": a.get("cwd"), "live": True, "created": r.get("created") or s.get("started"),
        })
    for name, r in regs.items():
        if name not in live_names:
            rows.append({"name": name, "pane_id": r.get("pane_id"), "kind": r.get("kind"),
                         "status": "gone", "role": "worker", "parent": r.get("parent"),
                         "parent_pane": r.get("parent_pane"), "model": r.get("model"),
                         "task": r.get("task"), "live": False,
                         "created": r.get("created"), "finished": r.get("finished")})
    parents = {r["parent_pane"] for r in rows if r.get("parent_pane")}
    for r in rows:
        if r["live"] and r["pane_id"] in parents and r["role"] != "worker":
            r["role"] = "supervisor"
    if scope == "mine" and my_pane:
        rows = [r for r in rows if r.get("parent_pane") == my_pane]
    return rows


def prune(now=None):
    """Drop sessions/agents/results older than SESSION_TTL. Cheap; call occasionally."""
    now = now or time.time()
    for sub in ("sessions", "agents", "results"):
        d = hc.path(sub)
        if not os.path.isdir(d):
            continue
        for f in os.listdir(d):
            p = os.path.join(d, f)
            try:
                if now - os.path.getmtime(p) > SESSION_TTL:
                    os.unlink(p)
            except OSError:
                pass


class EventTail:
    """Incremental reader of events.jsonl (survives rotation)."""

    def __init__(self, backlog=400):
        self.path = hc.path("events.jsonl")
        self.offset = 0
        self.inode = None
        self.backlog = backlog

    def read(self):
        try:
            st = os.stat(self.path)
        except OSError:
            return []
        first = self.inode is None
        if st.st_ino != self.inode or st.st_size < self.offset:
            self.inode, self.offset = st.st_ino, 0
        with open(self.path, "rb") as f:
            if first and st.st_size > 512 * 1024:
                f.seek(st.st_size - 512 * 1024)
                f.readline()
            else:
                f.seek(self.offset)
            start = f.tell()
            data = f.read()
        cut = data.rfind(b"\n") + 1  # leave a half-written last line for next time
        data = data[:cut]
        self.offset = start + cut
        evs = []
        for line in data.decode("utf-8", "replace").splitlines():
            try:
                evs.append(json.loads(line))
            except ValueError:
                pass
        return evs[-self.backlog:] if first else evs
