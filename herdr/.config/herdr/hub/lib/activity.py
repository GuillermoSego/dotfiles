#!/usr/bin/env python3
"""herdr-hub activity: live event feed + per-agent stats (zero LLM tokens).

Merges two streams:
  - hook events from <state>/events.jsonl (Claude; any harness that emits the schema)
  - herdr events.subscribe pane.agent_status_changed (every agent, incl. Codex)
Keys: q quit · a cycle agent filter · e errors/attention only · p pause · c clear
"""
import collections
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import hub_common as hc  # noqa: E402
import hub_state as hs  # noqa: E402
from hub_tui import STATUS_COLOR, Screen, c, fit, width  # noqa: E402

FEED_MAX = 2000
EVENT_STYLE = {
    "session.start": ("green", "start"), "session.end": ("grey", "end"),
    "prompt.submit": ("cyan", "prompt"), "tool.pre": ("grey", "→"), "tool.post": ("blue", "tool"),
    "tool.fail": ("red", "FAIL"), "turn.stop": ("green", "done"), "turn.error": ("red", "ERROR"),
    "subagent.start": ("magenta", "sub+"), "subagent.stop": ("magenta", "sub-"),
    "attention": ("red", "ATTN"), "policy.denied": ("orange", "DENY"), "policy.ask": ("orange", "ASK"),
    "steer.injected": ("magenta", "steer"), "steer.queued": ("magenta", "queued"),
    "compact.pre": ("grey", "compact"), "compact.post": ("grey", "compact"),
    "model.switch": ("cyan", "model"), "agent.spawn": ("green", "spawn"), "agent.closed": ("grey", "closed"),
    "herdr.status": ("grey", "state"),
}
ALERTS = {"tool.fail", "turn.error", "attention", "policy.denied", "policy.ask"}


def herdr_watcher(queue, stop):
    """Background thread: herdr status changes for every agent pane (any harness).

    pane.agent_status_changed needs one subscription per pane, so subscribe to
    the current agent panes plus agent_detected/closed, and resubscribe when
    the set of panes changes.
    """
    while not stop.is_set():
        try:
            panes = [a["pane_id"] for a in hc.herdr_call("agent.list", timeout=2).get("agents", [])]
            subs = [{"type": "pane.agent_status_changed", "pane_id": p} for p in panes]
            subs += [{"type": "pane.agent_detected"}, {"type": "pane.closed"}]
            for msg in hc.herdr_subscribe(subs):
                if stop.is_set():
                    return
                if "error" in msg:
                    break
                # pushed shape: {"event": "pane.agent_status_changed", "data": {...}}
                kind = msg.get("event")
                data = msg.get("data") or {}
                if kind == "pane.agent_status_changed":
                    queue.append({"ts": hc.now_iso(), "event": "herdr.status", "harness": "herdr",
                                  "pane_id": data.get("pane_id"), "summary": data.get("agent_status")})
                elif kind in ("pane.agent_detected", "pane.closed"):
                    break  # pane set changed: resubscribe
        except Exception:
            pass
        time.sleep(1)


def label(ev, names):
    return ev.get("agent") or names.get(ev.get("pane_id")) or ev.get("pane_id") or "?"


def fmt_event(ev, names, cols):
    color, tag = EVENT_STYLE.get(ev.get("event"), ("grey", ev.get("event", "?")))
    ts = (ev.get("ts") or "")[11:19]
    who = label(ev, names)
    if ev.get("subagent"):
        who += "/" + ev["subagent"]
    detail = []
    if ev.get("tool"):
        detail.append(c("fg", ev["tool"]))
    if ev.get("rule"):
        detail.append(c("orange", ev["rule"]))
    text = ev.get("error") or ev.get("summary") or ev.get("kind") or ev.get("reason") or ""
    if ev.get("event") == "herdr.status":
        text = c(STATUS_COLOR.get(text, "grey"), text)
    elif ev.get("event") in ALERTS:
        text = c("red", text)
    else:
        text = c("grey", text)
    dur = ev.get("duration_ms")
    tail = c("grey", " %dms" % dur) if dur else ""
    u = ev.get("usage") or {}
    if u.get("cost_usd"):
        tail += c("green", " $%.3f" % u["cost_usd"])
    if u.get("context_tokens"):
        tail += c("cyan", " ctx %dk" % round(u["context_tokens"] / 1000))
    left = "%s %s %s " % (c("grey", ts), c("cyan", "%-12s" % who[:12]), c(color, "%-6s" % tag[:6], bold=ev.get("event") in ALERTS))
    mid = " ".join(detail + [text])
    room = max(8, cols - width(left) - width(tail))
    return left + fit(mid, room) + tail


def stats_lines(feed, names, cols):
    per = collections.OrderedDict()
    tools = collections.Counter()
    for ev in feed:
        e = ev.get("event")
        if ev.get("harness") in ("herdr", "hub"):
            continue
        a = per.setdefault(label(ev, names), collections.Counter())
        if e in ("tool.post", "tool.fail"):
            a["tools"] += 1
            tools[ev.get("tool")] += 1
            a["ms"] += ev.get("duration_ms") or 0
        if e == "tool.fail":
            a["fails"] += 1
        if e == "policy.denied":
            a["denied"] += 1
        if e == "turn.stop":
            a["turns"] += 1
        if e == "prompt.submit":
            a["prompts"] += 1
    out = [c("magenta", " per agent", bold=True) + c("grey", "   turns  tools  fail  deny  tool-time")]
    for who, a in list(per.items())[-6:]:
        out.append("  %s %5d  %5d  %s  %s  %8s" % (
            c("cyan", "%-10s" % who[:10]), a["turns"], a["tools"],
            c("red" if a["fails"] else "grey", "%4d" % a["fails"]),
            c("orange" if a["denied"] else "grey", "%4d" % a["denied"]), "%.1fs" % (a["ms"] / 1000.0)))
    top = "  ".join("%s %d" % (t, n) for t, n in tools.most_common(8))
    out.append(c("magenta", " top tools ", bold=True) + c("grey", top))
    return out


def main():
    hc.ensure_dirs()
    tail = hs.EventTail(backlog=300)
    feed = collections.deque(maxlen=FEED_MAX)
    herdr_q = collections.deque()
    stop = threading.Event()
    if os.environ.get("HERDR_SOCKET_PATH"):
        threading.Thread(target=herdr_watcher, args=(herdr_q, stop), daemon=True).start()
    filt_idx, errors_only, paused = 0, False, False
    names = {}
    last_names = 0
    with Screen() as scr:
        while True:
            if time.time() - last_names > 5 and os.environ.get("HERDR_SOCKET_PATH"):
                try:
                    for a in hc.herdr_call("agent.list", timeout=2).get("agents", []):
                        names[a["pane_id"]] = a.get("name") or a.get("agent")
                except hc.HerdrError:
                    pass
                last_names = time.time()
            if not paused:
                for ev in tail.read():
                    if ev.get("event") != "tool.pre":  # tool.post carries the same info
                        feed.append(ev)
                while herdr_q:
                    feed.append(herdr_q.popleft())
            agents = sorted({label(e, names) for e in feed})
            filt = agents[filt_idx - 1] if 0 < filt_idx <= len(agents) else None
            view = [e for e in feed if (not filt or label(e, names) == filt)
                    and (not errors_only or e.get("event") in ALERTS)]
            cols, rows = scr.size()
            head = (c("cyan", " herdr-hub", bold=True) + c("grey", " · activity  ")
                    + c("fg", "agent: %s" % (filt or "all")) + c("grey", "  errors-only: %s%s" % (
                        "on" if errors_only else "off", "  PAUSED" if paused else "")))
            keys = c("grey", "q quit · a agent · e errors · p pause · c clear")
            lines = [head + " " * max(1, cols - width(head) - width(keys)) + keys]
            st = stats_lines(feed, names, cols)
            room = max(3, rows - len(st) - 3)
            lines += [fmt_event(e, names, cols) for e in list(view)[-room:]]
            lines += [""] * (rows - len(lines) - len(st) - 1)
            lines.append(c("grey", "─" * cols))
            lines += st
            scr.render(lines)
            k = scr.key(0.5)
            if k in ("q", "\x03", "\x1b"):
                stop.set()
                return 0
            if k == "a":
                filt_idx = (filt_idx + 1) % (len(agents) + 1)
            elif k == "e":
                errors_only = not errors_only
            elif k == "p":
                paused = not paused
            elif k == "c":
                feed.clear()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
