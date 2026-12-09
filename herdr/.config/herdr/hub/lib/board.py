#!/usr/bin/env python3
"""herdr-hub board: supervisor → worker tree with live state (zero LLM tokens).

Sources: herdr agent.list (state of every agent, any harness), hub registry
(hierarchy, task), hook events (model, last tool, errors, tokens, cost).
Keys: q quit · w only my workspace/all · f focus agent by number · r reload
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import hub_common as hc  # noqa: E402
import hub_state as hs  # noqa: E402
from hub_tui import STATUS_COLOR, STATUS_ICON, Screen, ago, c, fit, width  # noqa: E402

REFRESH = 1.0


class Stats:
    """Per-pane activity folded from the event stream."""

    def __init__(self):
        self.by_pane = {}
        self.tail = hs.EventTail(backlog=5000)

    def update(self):
        for ev in self.tail.read():
            pane = ev.get("pane_id")
            if not pane or ev.get("role") == "headless" or ev.get("harness") == "hub":
                continue
            st = self.by_pane.get(pane)
            if ev.get("event") == "session.start" or st is None or (
                    ev.get("session_id") and st.get("session_id") not in (None, ev.get("session_id"))):
                st = self.by_pane[pane] = {"session_id": ev.get("session_id"), "tools": 0,
                                           "fails": 0, "denied": 0, "steers": 0}
            e = ev.get("event", "")
            st["last_ts"] = ev.get("ts")
            if ev.get("subagent"):
                st["subagent"] = ev["subagent"]
            if e == "tool.pre":
                st["current"] = "%s %s" % (ev.get("tool"), ev.get("summary") or "")
                st["attention"] = None
            elif e == "tool.post":
                st["tools"] += 1
                st["last"] = "%s %s" % (ev.get("tool"), ev.get("summary") or "")
                st["current"] = None
            elif e == "tool.fail":
                st["tools"] += 1
                st["fails"] += 1
                st["last_error"] = "%s: %s" % (ev.get("tool"), ev.get("error") or "")
                st["current"] = None
            elif e == "policy.denied":
                st["denied"] += 1
                st["last_error"] = "policy %s" % ev.get("rule")
            elif e == "steer.injected":
                st["steers"] += 1
            elif e == "attention":
                st["attention"] = ev.get("summary") or ev.get("kind")
            elif e == "turn.stop":
                st["current"] = None
                st["attention"] = None
                st["last_reply"] = ev.get("summary")
                u = ev.get("usage") or {}
                st["ctx"], st["cost"] = u.get("context_tokens"), u.get("cost_usd")
            elif e == "prompt.submit":
                st["last_error"] = None


def fmt_tokens(n):
    if not n:
        return ""
    return "%dk" % round(n / 1000) if n >= 1000 else str(n)


def agent_line(r, st, idx, indent, cols):
    status = r.get("status") or "unknown"
    icon = c(STATUS_COLOR.get(status, "grey"), STATUS_ICON.get(status, "?"), bold=status == "blocked")
    name = r.get("name") or r.get("kind") or "?"
    model = (r.get("model") or "").replace("claude-", "") or (r.get("kind") or "")
    if st.get("current") and status == "working":
        act = c("yellow", "▸ " + st["current"])
    elif status == "blocked":
        act = c("red", "needs input: %s" % (st.get("attention") or "approval/question"), bold=True)
    elif st.get("last"):
        act = c("grey", st["last"])
    else:
        act = ""
    counts = []
    if st.get("tools"):
        counts.append(c("grey", "%d tools" % st["tools"]))
    if st.get("fails"):
        counts.append(c("red", "%d✗" % st["fails"]))
    if st.get("denied"):
        counts.append(c("orange", "%d⛔" % st["denied"]))
    if st.get("steers"):
        counts.append(c("magenta", "%d↪" % st["steers"]))
    ctx = st.get("ctx") or r.get("ctx")
    cost = st.get("cost") or r.get("cost_usd")
    if ctx:
        counts.append(c("cyan", "ctx " + fmt_tokens(ctx)))
    if cost:
        counts.append(c("green", "$%.2f" % cost))
    left = "%s%s %s %s %s %s " % (
        indent, c("grey", "%2d" % idx), icon,
        c("fg" if r["live"] else "grey", "%-14s" % name[:14], bold=r.get("role") == "supervisor"),
        c("grey", "%-6s" % (r.get("pane_id") or "")[:6]), c("blue", "%-12s" % model[:12]))
    right = " ".join(counts)
    room = max(10, cols - width(left) - width(right) - 2)
    return left + fit(act, room) + " " + right


def build(stats, rows, cols, show_all, my_ws):
    lines = []
    now = time.strftime("%H:%M:%S")
    title = c("cyan", " herdr-hub", bold=True) + c("grey", " · board")
    keys = c("grey", "q quit · w %s · 1-9 focus " % ("all" if show_all else "workspace"))
    lines.append(title + " " * max(1, cols - width(title) - width(keys) - 10) + keys + c("grey", now))

    if not show_all and my_ws:
        rows = [r for r in rows if r.get("workspace_id") in (my_ws, None) or not r["live"]]
    blocked = [r for r in rows if r.get("status") == "blocked"]
    for r in blocked:
        st = stats.by_pane.get(r["pane_id"], {})
        lines.append(c("red", " ▲ NEEDS YOU ", bold=True) + c("fg", "%s (%s) " % (r.get("name") or r.get("kind"), r["pane_id"]))
                     + c("grey", st.get("attention") or "approval / question"))
    lines.append("")

    index = []
    live = [r for r in rows if r["live"]]
    sup_panes = {r["parent_pane"] for r in rows if r.get("parent_pane")}
    supervisors = [r for r in live if r["pane_id"] in sup_panes]
    orphans_parents = sup_panes - {r["pane_id"] for r in supervisors}

    def emit(r, indent, show_task=True):
        index.append(r)
        st = stats.by_pane.get(r["pane_id"], {}) if r["live"] else {}
        lines.append(agent_line(r, st, len(index), indent, cols))
        detail = []
        if show_task and r.get("task"):
            detail.append(c("grey", r["task"], dim=True))
        if st.get("last_error") and r["live"]:
            detail.append(c("red", "✗ " + st["last_error"], dim=True))
        if detail:
            cont = indent.replace("├─", "│ ").replace("└─", "  ")
            lines.append(cont + "      " + "  ".join(detail))

    if supervisors or orphans_parents:
        lines.append(c("magenta", " SUPERVISORS", bold=True))
        for sup in supervisors:
            emit(sup, " ")
            kids = [r for r in rows if r.get("parent_pane") == sup["pane_id"] and r["live"]]
            for i, k in enumerate(kids):
                emit(k, "   " + ("└─" if i == len(kids) - 1 else "├─"))
        for pp in orphans_parents:
            kids = [r for r in live if r.get("parent_pane") == pp]
            if kids:
                lines.append(c("grey", "  (supervisor %s not live)" % pp))
                for k in kids:
                    emit(k, "   └─")
        lines.append("")

    others = [r for r in live if r["pane_id"] not in sup_panes and not r.get("parent_pane")]
    if others:
        lines.append(c("blue", " AGENTS", bold=True))
        for r in others:
            emit(r, " ", show_task=False)
        lines.append("")

    gone = sorted([r for r in rows if not r["live"]], key=lambda r: -(r.get("created") or 0))[:8]
    if gone:
        lines.append(c("grey", " FINISHED", bold=True))
        for r in gone:
            lines.append(c("grey", "   · %-14s %-6s %-10s %s ago  %s" % (
                (r.get("name") or "")[:14], (r.get("pane_id") or "")[:6], (r.get("model") or "")[:10],
                ago(r.get("finished") or r.get("created")), r.get("task") or ""), dim=True))
    if len(index) == 0 and not gone:
        lines.append(c("grey", "  no agents yet — start one, or `hub spawn <name> --prompt ...`"))
    return lines, index


def main():
    if not os.environ.get("HERDR_SOCKET_PATH"):
        print("board: HERDR_SOCKET_PATH not set (run inside herdr)")
        return 1
    hc.ensure_dirs()
    hs.prune()
    stats = Stats()
    show_all = True
    my_ws = os.environ.get("HERDR_WORKSPACE_ID")
    index = []
    err = None
    with Screen() as scr:
        while True:
            try:
                live = hc.herdr_call("agent.list", timeout=2).get("agents", [])
                err = None
            except hc.HerdrError as e:
                live, err = [], str(e)
            stats.update()
            rows = hs.snapshot(live)
            cols, _ = scr.size()
            lines, index = build(stats, rows, cols, show_all, my_ws)
            if err:
                lines.insert(1, c("red", " herdr unreachable: %s" % err))
            scr.render(lines)
            k = scr.key(REFRESH)
            if k in ("q", "\x03", "\x1b"):
                return 0
            if k == "w":
                show_all = not show_all
            if k and k.isdigit() and 0 < int(k) <= len(index):
                target = index[int(k) - 1]
                if target["live"]:
                    try:
                        hc.herdr_call("agent.focus", {"target": target["pane_id"]}, timeout=2)
                    except hc.HerdrError:
                        pass


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
