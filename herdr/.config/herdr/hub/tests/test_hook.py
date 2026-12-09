"""Unit tests for herdr-hub hooks. Run: python3 -m unittest discover -s tests"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HUB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOK = os.path.join(HUB, "lib", "hook.py")
sys.path.insert(0, os.path.join(HUB, "lib"))

import hub_common as hc  # noqa: E402
import hub_policy as hp  # noqa: E402

SID = "11111111-2222-3333-4444-555555555555"


def payload(event, **kw):
    p = {"session_id": SID, "transcript_path": "/nonexistent.jsonl", "cwd": "/work/proj",
         "hook_event_name": event, "permission_mode": "default"}
    p.update(kw)
    return p


class HubTestCase(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.mkdtemp(prefix="hubtest-")
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("HUB_", "HERDR_"))}
        self.env.update(HUB_STATE_DIR=self.state, HERDR_ENV="1", HERDR_PANE_ID="t1:p9",
                        HERDR_SOCKET_PATH=os.path.join(self.state, "no.sock"))
        os.environ["HUB_STATE_DIR"] = self.state

    def tearDown(self):
        shutil.rmtree(self.state, ignore_errors=True)
        os.environ.pop("HUB_STATE_DIR", None)

    def run_hook(self, p, **env):
        e = dict(self.env)
        e.update(env)
        r = subprocess.run([sys.executable, "-S", HOOK], input=json.dumps(p),
                           capture_output=True, text=True, env=e, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.state, "hook-errors.log")),
                         open(os.path.join(self.state, "hook-errors.log")).read()
                         if os.path.exists(os.path.join(self.state, "hook-errors.log")) else "")
        return json.loads(r.stdout) if r.stdout.strip() else None

    def events(self):
        f = os.path.join(self.state, "events.jsonl")
        if not os.path.exists(f):
            return []
        with open(f) as fh:
            return [json.loads(l) for l in fh]


class TestRedaction(unittest.TestCase):
    def test_secrets(self):
        cases = [
            "export GITHUB_TOKEN=ghp_abcdefghijklmnopqrstuvwxyz0123",
            "curl -H 'Authorization: Bearer abc.def.ghijklmnop' https://x",
            "psql postgres://user:hunter2@db:5432/x",
            "aws s3 ls AKIAABCDEFGHIJKLMNOP",
            "ANTHROPIC_API_KEY=sk-ant-api03-aaaaaaaaaaaaaaaaaaaaaaaa claude",
            "mysql --password=hunter2 -u root",
            "password: 'hunter2'",
        ]
        for c in cases:
            out = hc.redact(c)
            for secret in ("ghp_abcdef", "ghijklmnop", "hunter2", "AKIAABCDEFGHIJKLMNOP", "sk-ant-api03"):
                self.assertNotIn(secret, out, "%r -> %r" % (c, out))

    def test_keeps_normal_text(self):
        self.assertEqual(hc.redact("git commit -m 'fix auth flow'"), "git commit -m 'fix auth flow'")
        self.assertEqual(hc.redact("ls -la src/"), "ls -la src/")

    def test_truncates(self):
        self.assertLessEqual(len(hc.redact("x " * 500, 50)), 50)


class TestHookEvents(HubTestCase):
    def test_isolation_guard(self):
        e = dict(self.env)
        e.pop("HERDR_ENV")
        r = subprocess.run([sys.executable, "-S", HOOK], input=json.dumps(payload("SessionStart")),
                           capture_output=True, text=True, env=e)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.events(), [])

    def test_lifecycle(self):
        env = dict(HUB_AGENT="w1", HUB_ROLE="worker", HUB_PARENT="boss", HUB_TASK="fix tests",
                   HUB_MODEL="sonnet")
        self.run_hook(payload("SessionStart", source="startup"), **env)
        self.run_hook(payload("UserPromptSubmit", prompt="do it with TOKEN=abcd1234secret"), **env)
        self.run_hook(payload("PreToolUse", tool_name="Bash", tool_use_id="t1",
                              tool_input={"command": "ls"}), **env)
        self.run_hook(payload("PostToolUse", tool_name="Bash", tool_use_id="t1", duration_ms=12,
                              tool_input={"command": "ls"}, tool_response={"stdout": "SECRETFILE"}), **env)
        self.run_hook(payload("PostToolUseFailure", tool_name="Read", tool_use_id="t2",
                              tool_input={"file_path": "/work/proj/a.txt"}, error="nope",
                              is_interrupt=False), **env)
        out = self.run_hook(payload("Stop", last_assistant_message="All done.",
                                    stop_hook_active=False), **env)
        self.assertIsNone(out)
        self.run_hook(payload("SessionEnd", reason="other"), **env)

        evs = self.events()
        self.assertEqual([e["event"] for e in evs],
                         ["session.start", "prompt.submit", "tool.pre", "tool.post", "tool.fail",
                          "turn.stop", "session.end"])
        for e in evs:
            self.assertEqual(e["agent"], "w1")
            self.assertEqual(e["role"], "worker")
            self.assertEqual(e["parent"], "boss")
            self.assertEqual(e["harness"], "claude")
            self.assertEqual(e["pane_id"], "t1:p9")
        with open(os.path.join(self.state, "events.jsonl")) as fh:
            raw = fh.read()
        self.assertNotIn("abcd1234secret", raw)
        self.assertNotIn("SECRETFILE", raw)  # tool_response never logged
        self.assertEqual(evs[4]["summary"], "a.txt")
        self.assertEqual(evs[3]["duration_ms"], 12)

        res = hc.read_json(os.path.join(self.state, "results", "t1_p9.json"))
        self.assertEqual(res["message"], "All done.")
        self.assertEqual(res["agent"], "w1")
        sess = hc.read_json(os.path.join(self.state, "sessions", SID + ".json"))
        self.assertEqual(sess["task"], "fix tests")
        self.assertTrue(sess["ended"])
        reg = hc.read_json(os.path.join(self.state, "agents", "w1.json"))
        self.assertEqual(reg["session_id"], SID)

    def test_task_from_first_prompt(self):
        self.run_hook(payload("SessionStart", source="startup"))
        self.run_hook(payload("UserPromptSubmit", prompt="Refactor the parser"))
        sess = hc.read_json(os.path.join(self.state, "sessions", SID + ".json"))
        self.assertEqual(sess["task"], "Refactor the parser")
        self.assertEqual(sess["role"], "solo")

    def test_transcript_usage(self):
        t = os.path.join(self.state, "t.jsonl")
        with open(t, "w") as f:
            f.write(json.dumps({"type": "user", "message": {}}) + "\n")
            f.write(json.dumps({"type": "assistant", "message": {
                "model": "claude-sonnet-5-5", "usage": {"input_tokens": 2, "cache_read_input_tokens": 30000,
                                                        "cache_creation_input_tokens": 1000,
                                                        "output_tokens": 50}}}) + "\n")
            f.write(json.dumps({"type": "cost-state", "totalCostUSD": 0.0123, "modelUsage": {
                "claude-sonnet-5-5": {"inputTokens": 5, "outputTokens": 70, "cacheReadInputTokens": 100,
                                      "cacheCreationInputTokens": 0}}}) + "\n")
        self.run_hook(payload("Stop", transcript_path=t, last_assistant_message="ok"))
        ev = self.events()[-1]
        self.assertEqual(ev["model"], "claude-sonnet-5-5")
        self.assertEqual(ev["usage"]["context_tokens"], 31002)
        self.assertEqual(ev["usage"]["cost_usd"], 0.0123)
        self.assertEqual(ev["usage"]["tokens_out"], 70)


    def test_headless_child_does_not_speak_for_pane(self):
        hp.inbox_put("t1:p9", "for the pane owner")
        env = dict(CLAUDE_CODE_ENTRYPOINT="sdk-cli", HUB_AGENT="boss", HUB_ROLE="supervisor")
        self.assertIsNone(self.run_hook(payload("PreToolUse", tool_name="Bash", tool_input={"command": "ls"}), **env))
        self.assertIsNone(self.run_hook(payload("Stop", last_assistant_message="child"), **env))
        self.assertEqual(len(hp.inbox_pending("t1:p9")), 1)
        self.assertFalse(os.path.exists(os.path.join(self.state, "results", "t1_p9.json")))
        ev = self.events()[-1]
        self.assertEqual((ev["role"], ev["parent"], ev.get("agent")), ("headless", "boss", None))


class TestPolicy(HubTestCase):
    def pre(self, tool, tin, **env):
        return self.run_hook(payload("PreToolUse", tool_name=tool, tool_use_id="x", tool_input=tin), **env)

    def test_worker_cannot_push(self):
        out = self.pre("Bash", {"command": "git push origin main"}, HUB_ROLE="worker")
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn("policy.denied", [e["event"] for e in self.events()])

    def test_solo_can_push(self):
        self.assertIsNone(self.pre("Bash", {"command": "git push"}))

    def test_destructive_git_asks(self):
        out = self.pre("Bash", {"command": "git reset --hard HEAD~1"}, HUB_ROLE="worker")
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "ask")

    def test_outside_cwd(self):
        out = self.pre("Edit", {"file_path": "/etc/hosts"}, HUB_ROLE="worker")
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIsNone(self.pre("Edit", {"file_path": "/work/proj/src/a.py"}, HUB_ROLE="worker"))
        self.assertIsNone(self.pre("Write", {"file_path": "/tmp/x.md"}, HUB_ROLE="worker"))

    def test_user_overrides_and_context_rules(self):
        hc.write_json(os.path.join(self.state, "policy.json"), {
            "disable": ["worker-no-push"],
            "rules": [{"id": "go-tests", "tools": ["Edit"], "match": r"\.go$", "action": "context",
                       "reason": "Run go test ./... before finishing."},
                      {"id": "no-prod", "agents": ["w2"], "tools": ["Bash"], "match": "prod",
                       "action": "deny", "reason": "no prod"}]})
        self.assertIsNone(self.pre("Bash", {"command": "git push"}, HUB_ROLE="worker"))
        out = self.pre("Edit", {"file_path": "/work/proj/main.go"})
        self.assertIn("go test", out["hookSpecificOutput"]["additionalContext"])
        self.assertNotIn("permissionDecision", out["hookSpecificOutput"])
        out = self.pre("Bash", {"command": "deploy prod"}, HUB_AGENT="w2")
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIsNone(self.pre("Bash", {"command": "deploy prod"}, HUB_AGENT="w3"))

    def test_broken_policy_file_is_ignored(self):
        with open(os.path.join(self.state, "policy.json"), "w") as f:
            f.write("{not json")
        out = self.pre("Bash", {"command": "git push"}, HUB_ROLE="worker")
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")  # defaults still apply


class TestSteering(HubTestCase):
    def test_inbox_delivered_on_pre_tool_once(self):
        hp.inbox_put("t1:p9", "Use pytest, not unittest", sender="boss")
        out = self.run_hook(payload("PreToolUse", tool_name="Bash", tool_input={"command": "ls"}))
        self.assertIn("Use pytest", out["hookSpecificOutput"]["additionalContext"])
        self.assertIsNone(self.run_hook(payload("PreToolUse", tool_name="Bash", tool_input={"command": "ls"})))
        self.assertIn("steer.injected", [e["event"] for e in self.events()])

    def test_inbox_not_delivered_to_subagent(self):
        hp.inbox_put("t1:p9", "hello")
        out = self.run_hook(payload("PreToolUse", tool_name="Read", agent_id="a1", agent_type="Explore",
                                    tool_input={"file_path": "/work/proj/x"}))
        self.assertIsNone(out)
        self.assertEqual(len(hp.inbox_pending("t1:p9")), 1)

    def test_stop_checkpoint_blocks_with_pending_message(self):
        hp.inbox_put("t1:p9", "Also update the README")
        out = self.run_hook(payload("Stop", last_assistant_message="done", stop_hook_active=False))
        self.assertEqual(out["decision"], "block")
        self.assertIn("README", out["reason"])
        self.assertFalse(os.path.exists(os.path.join(self.state, "results", "t1_p9.json")))
        self.assertIsNone(self.run_hook(payload("Stop", last_assistant_message="done", stop_hook_active=True)))
        self.assertTrue(os.path.exists(os.path.join(self.state, "results", "t1_p9.json")))


if __name__ == "__main__":
    unittest.main()
