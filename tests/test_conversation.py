"""Conversations that wake and wait: ask / reply_to, reachability, owed replies,
fork-id capture, `python3 -I`, the identity lease, wake builders. No live model.
Run: python3 -m unittest discover -s tests"""

import json
import os
import plistlib
import shlex
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import bus  # noqa: E402

PARENT = "01a2337a-0000-7000-8000-000000000001"
FORK = "01a23dfa-0000-7000-8000-000000000002"


def wait_until(check, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.05)
    return check()


def run_bus(args, root, env=None, cwd=None, timeout=60):
    full = dict(os.environ, AGENT_BUS_DIR=str(root))
    for var, _ in bus.SESSION_ENVS:  # the test runner's own session must not leak in
        full.pop(var, None)
    full.update(env or {})
    return subprocess.run([sys.executable, str(REPO / "bus.py"), *args], env=full, cwd=cwd,
                          capture_output=True, text=True, timeout=timeout)


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def send(self, agent, body, channel="ch", **kw):
        return bus.send(self.root, channel, agent, f"{agent}-h", body, **kw)

    def ch(self, channel="ch"):
        return self.root / channel

    def poll_as(self, agent, channel="ch"):
        """A heartbeat: `agent` polled just now, so it counts as live."""
        bus.recv(self.root, channel, agent, peek=True)


class ReplyToTests(Case):
    def test_reply_to_is_recorded_and_must_name_a_message(self):
        q = self.send("alpha", "q?", for_agent="beta", kind="question")
        a = self.send("beta", "a.", reply_to=q["seq"])
        self.assertEqual(a["reply_to"], q["seq"])
        stored = json.loads((self.ch() / "messages" / f"{a['seq']:08d}.json").read_text())
        self.assertEqual(stored["reply_to"], q["seq"])
        for bad in (99, 0, -1, True, "1"):
            with self.assertRaises(bus.BusError):
                self.send("beta", "x", reply_to=bad)

    def test_from_waits_past_other_senders_and_skips_nothing(self):
        self.send("gamma", "chatter one")
        got = []
        reader = threading.Thread(target=lambda: got.extend(
            bus.recv(self.root, "ch", "beta", wait=True, timeout=10, poll=0.02,
                     from_agents=["alpha"])))
        reader.start()
        time.sleep(0.3)
        self.send("gamma", "chatter two")
        time.sleep(0.3)
        self.assertTrue(reader.is_alive())  # chatter alone never ends the wait
        self.send("alpha", "the follow-up")
        reader.join(10)
        self.assertEqual([m["body"] for m in got], ["chatter one", "chatter two", "the follow-up"])
        self.assertEqual(bus.recv(self.root, "ch", "beta"), [])  # acked, all of it

    def test_a_condition_that_never_matches_acks_nothing(self):
        self.send("gamma", "chatter")
        self.assertEqual(bus.recv(self.root, "ch", "beta", wait=True, timeout=0.3, poll=0.05,
                                  from_agents=["alpha"]), [])
        self.assertEqual([m["body"] for m in bus.recv(self.root, "ch", "beta")], ["chatter"])

    def test_on_a_peek_from_and_reply_to_filter(self):
        q = self.send("alpha", "q", for_agent="beta")
        self.send("gamma", "noise")
        self.send("beta", "answer", reply_to=q["seq"])
        self.assertEqual([m["body"] for m in bus.recv(self.root, "ch", "alpha", after=0,
                                                      reply_to=q["seq"])], ["answer"])
        self.assertEqual([m["body"] for m in bus.recv(self.root, "ch", "alpha", peek=True,
                                                      from_agents=["gamma"])], ["noise"])


class AskTests(Case):
    def setUp(self):
        super().setUp()
        self.woke = self.root / "woke.txt"
        self.cmd = f"echo \"$AGENT_BUS_AGENT\" >> {self.woke}"

    def after_the_question(self, delay, action):
        """Run action(question_seq) once alpha's question is on the bus, plus `delay`."""
        def go():
            wait_until(lambda: any(m["agent"] == "alpha" for m in
                                   bus._read_after(self.ch(), 0)) if self.ch().exists() else False)
            time.sleep(delay)
            action(max(m["seq"] for m in bus._read_after(self.ch(), 0) if m["agent"] == "alpha"))
        t = threading.Thread(target=go)
        t.start()
        self.addCleanup(t.join)

    def answer_later(self, delay, **kw):
        self.after_the_question(delay, lambda q: self.send("beta", "the answer",
                                                           **{"reply_to": q, **kw}))

    def test_ask_returns_the_reply_to_its_seq(self):
        self.poll_as("beta")
        self.answer_later(0.3)
        out = bus.ask(self.root, "ch", "alpha", "alpha-h", "beta", "which fillet?", wait=10,
                      poll=0.02)
        self.assertEqual(out["status"], "reply")
        self.assertEqual(out["reach"]["state"], "live")
        self.assertEqual([m["body"] for m in out["replies"]], ["the answer"])
        self.assertEqual(out["woken"], [])  # it was live: nobody woken
        # ask never moves the cursor: alpha's next recv still shows the answer once
        self.assertEqual([m["body"] for m in bus.recv(self.root, "ch", "alpha")], ["the answer"])

    def test_a_message_addressed_back_also_counts(self):
        self.poll_as("beta")
        self.after_the_question(0.1, lambda q: self.send("beta", "here", for_agent="alpha"))
        out = bus.ask(self.root, "ch", "alpha", "alpha-h", "beta", "q", wait=10, poll=0.02)
        self.assertEqual((out["status"], out["replies"][0]["body"]), ("reply", "here"))

    def test_chatter_and_other_senders_do_not_end_the_wait(self):
        self.poll_as("beta")
        self.after_the_question(0.1, lambda q: (self.send("gamma", "noise", for_agent="alpha"),
                                                self.send("beta", "unrelated, no reply_to")))
        out = bus.ask(self.root, "ch", "alpha", "alpha-h", "beta", "q", wait=0.8, poll=0.02)
        self.assertEqual(out["status"], "timeout")

    def test_ask_wakes_a_registered_peer_once_and_reports_done(self):
        bus.register_wake(self.root, "ch", "beta", "beta-h", self.cmd)
        self.after_the_question(0.5, lambda q: bus.post_done(self.root, "ch", "beta", "beta-h",
                                                             "PASS", "finished instead"))
        out = bus.ask(self.root, "ch", "alpha", "alpha-h", "beta", "q", wait=10, poll=0.02)
        self.assertEqual(out["reach"]["state"], "wakeable")
        self.assertEqual([w["agent"] for w in out["woken"]], ["beta"])
        self.assertEqual(out["status"], "done")
        self.assertTrue(wait_until(lambda: self.woke.exists()))
        self.assertEqual(self.woke.read_text(), "beta\n")
        log = [json.loads(line) for line in
               (self.ch() / "wake" / "log.jsonl").read_text().splitlines()]
        self.assertEqual(log[0]["source"], "ask")

    def test_a_live_peer_that_goes_idle_unanswered_is_woken(self):
        bus.register_wake(self.root, "ch", "beta", "beta-h", self.cmd)
        self.poll_as("beta")
        out = bus.ask(self.root, "ch", "alpha", "alpha-h", "beta", "q", wait=1.5, poll=0.05,
                      idle=0.5, recheck=0.1)
        self.assertEqual(out["reach"]["state"], "live")
        self.assertEqual([w["agent"] for w in out["woken"]], ["beta"])  # once, after idle
        self.assertEqual(out["status"], "timeout")

    def test_an_unreachable_peer_returns_at_once_but_the_message_stays(self):
        start = time.monotonic()
        out = bus.ask(self.root, "ch", "alpha", "alpha-h", "nobody", "hello?", wait=30)
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(out["status"], "unreachable")
        self.assertEqual(bus.recv(self.root, "ch", "nobody")[0]["body"], "hello?")

    def test_ask_refuses_yourself_and_reserved_kinds(self):
        with self.assertRaises(bus.BusError):
            bus.ask(self.root, "ch", "alpha", "alpha-h", "alpha", "me?")
        with self.assertRaises(bus.BusError):
            bus.ask(self.root, "ch", "alpha", "alpha-h", "beta", "x", kind="done")

    def test_cli_exit_codes(self):
        out = run_bus(["ask", "-c", "ch", "--as", "alpha", "--harness", "h", "--for", "nobody",
                       "--body", "hi", "--wait", "5"], self.root)
        self.assertEqual(out.returncode, 3, out.stderr)
        self.assertIn("warning: nobody is unreachable", out.stderr)
        self.poll_as("beta")
        out = run_bus(["ask", "-c", "ch", "--as", "alpha", "--harness", "h", "--for", "beta",
                       "--body", "hi", "--wait", "0.5"], self.root)
        self.assertEqual(out.returncode, 2, out.stderr)
        self.assertEqual(json.loads(out.stdout)["status"], "timeout")
        out = run_bus(["ask", "-c", "ch", "--as", "alpha", "--harness", "h", "--for", "alpha",
                       "--body", "me"], self.root)
        self.assertEqual(out.returncode, 1)  # refused, not a timeout

    def test_cli_body_only_prints_the_reply(self):
        self.poll_as("beta")
        self.answer_later(0.8)
        out = run_bus(["ask", "-c", "ch", "--as", "alpha", "--harness", "h", "--for", "beta",
                       "--body", "q", "--wait", "20", "--body-only"], self.root)
        self.assertEqual((out.returncode, out.stdout), (0, "the answer\n"), out.stderr)


class ReachTests(Case):
    def reach(self, agent, **kw):
        return bus.reachability(self.root, "ch", agent, **kw)

    def test_states(self):
        self.send("alpha", "hi")
        self.assertEqual(self.reach("beta")["state"], "unreachable")
        self.poll_as("beta")
        self.assertEqual(self.reach("beta")["state"], "live")
        self.assertEqual(self.reach("beta", idle=0)["state"], "unreachable")
        bus.register_wake(self.root, "ch", "beta", "beta-h", "true")
        self.assertEqual(self.reach("beta", idle=0)["state"], "unreachable")  # nobody runs it
        self.assertEqual(self.reach("beta", idle=0, will_wake=True)["state"], "wakeable")
        (self.root / "watch-wake.pid").write_text(f"{os.getpid()}\n")
        self.assertEqual(self.reach("beta", idle=0)["state"], "unreachable")  # a pid is not a daemon
        import fcntl
        life = os.open(self.root / "watch-wake.lock", os.O_RDWR | os.O_CREAT)
        self.addCleanup(os.close, life)
        fcntl.flock(life, fcntl.LOCK_EX)  # what a running watch-wake holds for its lifetime
        r = self.reach("beta", idle=0)
        self.assertEqual(r["state"], "wakeable")
        self.assertIn("watch-wake", r["reason"])
        bus.post_done(self.root, "ch", "beta", "beta-h", "PASS", "bye", keep_wake=True)
        self.assertEqual(self.reach("beta")["state"], "unreachable")

    def test_a_live_watch_is_live_even_without_a_fresh_heartbeat(self):
        reader = threading.Thread(target=bus.recv, args=(self.root, "ch", "beta"),
                                  kwargs={"wait": True, "timeout": 2, "poll": 0.05})
        reader.start()
        self.addCleanup(reader.join)
        ch = bus._channel_dir(self.root, "ch", create=True)
        self.assertTrue(wait_until(lambda: bus.watch_holder(ch, "beta") is not None))
        r = self.reach("beta", idle=0)
        self.assertEqual(r["state"], "live")
        self.assertIn("watching", r["reason"])

    def test_a_person_with_a_notify_hook(self):
        bus.register_notify(self.root, "ch", "zohar", "human", "true")
        self.assertEqual(self.reach("zohar")["state"], "notify")

    def test_send_reports_reach_and_drops_the_notify_line_for_agents(self):
        bus.register_wake(self.root, "ch", "beta", "beta-h", "true")
        sent = self.send("alpha", "q", for_agent="beta")
        self.assertEqual([(r["agent"], r["state"]) for r in sent["reach"]],
                         [("beta", "unreachable")])
        out = run_bus(["send", "-c", "ch", "--as", "alpha", "--harness", "h", "--for", "beta",
                       "--body", "q2"], self.root)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("warning: beta is unreachable", out.stderr)
        self.assertNotIn("notify", out.stderr)
        out = run_bus(["send", "-c", "ch", "--as", "alpha", "--harness", "h", "--for", "beta",
                       "--body", "q3", "--wake"], self.root)
        self.assertNotIn("unreachable", out.stderr)  # --wake makes it wakeable

    def test_a_broadcast_reports_every_other_open_participant(self):
        self.send("beta", "hi")
        self.send("gamma", "hi")
        bus.post_done(self.root, "ch", "gamma", "gamma-h", "PASS", "left")
        self.send("zohar", "a person", )
        sent = bus.send(self.root, "ch", "alpha", "alpha-h", "all of you")
        self.assertEqual([r["agent"] for r in sent["reach"]], ["beta", "zohar"])
        bus.send(self.root, "ch", "carol", "human", "a person")
        sent = bus.send(self.root, "ch", "alpha", "alpha-h", "again")
        self.assertNotIn("carol", [r["agent"] for r in sent["reach"]])


class AwaitingTests(Case):
    def test_owed_replies(self):
        q1 = self.send("alpha", "q1", for_agent="beta", kind="question")
        self.send("alpha", "fyi", for_agent="beta")  # a plain message is not owed
        r = self.send("gamma", "review this", for_agent="beta", kind="review")
        self.send("beta", "unrelated chatter")
        st = bus.status(self.root, "ch")
        self.assertEqual([(a["agent"], a["from"], a["seq"]) for a in st["awaiting"]],
                         [("beta", "alpha", q1["seq"]), ("beta", "gamma", r["seq"])])
        self.assertIsNotNone(st["awaiting"][0]["age_s"])
        self.send("beta", "a1", reply_to=q1["seq"])
        self.assertEqual([a["seq"] for a in bus.status(self.root, "ch")["awaiting"]], [r["seq"]])
        self.send("beta", "looks fine", for_agent="gamma")  # addressed back settles it
        self.assertEqual(bus.status(self.root, "ch")["awaiting"], [])

    def test_an_ask_of_any_kind_is_owed_until_done(self):
        bus.ask(self.root, "ch", "alpha", "alpha-h", "beta", "plain ask", kind="message", wait=0)
        self.assertEqual([a["kind"] for a in bus.status(self.root, "ch")["awaiting"]],
                         ["message"])
        bus.post_done(self.root, "ch", "beta", "beta-h", "PASS", "gone")
        self.assertEqual(bus.status(self.root, "ch")["awaiting"], [])


class ForkTests(Case):
    def fake(self, name, script):
        bindir = self.root / "bin"
        bindir.mkdir(exist_ok=True)
        path = bindir / name
        path.write_text("#!/bin/sh\n" + script)
        path.chmod(0o755)
        return path

    def stop(self, pid):
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        for proc in bus._DETACHED:
            if proc.pid == pid:
                proc.wait()

    def test_find_session_id_skips_the_parent(self):
        text = f"forking\nsession id: {PARENT}\n--------\nsession id: {FORK}\n"
        self.assertEqual(bus.find_session_id(text), PARENT)
        self.assertEqual(bus.find_session_id(text, (PARENT,)), FORK)
        self.assertEqual(bus.find_session_id(text, (PARENT.upper(),)), FORK)
        self.assertIsNone(bus.find_session_id(f"session id: {PARENT}\n", (PARENT,)))
        self.assertEqual(bus.find_session_id(f'{{"thread_id":"{FORK}"}}', (PARENT,)), FORK)

    def test_fork_argv(self):
        argv = ["codex", "exec", "-m", "gpt-6.2-astra", "-c", 'model_reasoning_effort="xhigh"',
                "--skip-git-repo-check", "the prompt"]
        self.assertEqual(bus.fork_argv(argv, PARENT),
                         ["codex", "exec", "fork", "-m", "gpt-6.2-astra", "-c",
                          'model_reasoning_effort="xhigh"', "--skip-git-repo-check", PARENT,
                          "the prompt"])
        for bad in (["claude", "-p", "x"], ["codex", "exec", "-m", "gpt"],
                    ["codex", "exec", "--json"], ["codex", "exec", "fork", "x"],
                    ["codex", "exec"]):
            with self.assertRaises(bus.BusError, msg=bad):
                bus.fork_argv(bad, PARENT)
        with self.assertRaises(bus.BusError):
            bus.fork_argv(["codex", "exec", "go"], "not a session; rm -rf /")

    def test_spawn_fork_of_captures_the_fork_never_the_parent(self):
        argv_file = self.root / "argv.txt"
        # The parent's id is printed first (as a fork's prompt echo might), then the fork's.
        codex = self.fake("codex", f'echo "$@" > {argv_file}\n'
                                   f'echo "session id: {PARENT}" >&2\n'
                                   f'echo "session id: {FORK}" >&2\nexec sleep 30\n')
        bus.touch_identity(self.root, "ch", "codex", "codex", f"codex:{PARENT}")
        rec = bus.spawn(self.root, "ch", "codex", "codex",
                        [str(codex), "exec", "-m", "gpt-6.2-astra", "stand in for the thread"],
                        cwd=str(self.root), id_timeout=10, fork_of=PARENT)
        self.addCleanup(self.stop, rec["pid"])
        self.assertEqual((rec["session_id"], rec["forked_from"]), (FORK, PARENT))
        self.assertTrue(wait_until(lambda: argv_file.exists() and argv_file.read_text()))
        self.assertEqual(argv_file.read_text().split(),
                         ["exec", "fork", "-m", "gpt-6.2-astra", PARENT, "stand", "in", "for",
                          "the", "thread"])
        wake = bus.get_wake(self.root, "ch", "codex")["command"]
        self.assertIn(f"exec resume -m gpt-6.2-astra {FORK} ", wake)
        self.assertNotIn(PARENT, wake)
        lease = json.loads((self.ch() / "identities" / "codex.json").read_text())
        self.assertEqual((lease["session"], lease["forked_from"], lease["previous"]["session"]),
                         (f"codex:{FORK}", f"codex:{PARENT}", f"codex:{PARENT}"))
        # The Desktop thread speaking again as codex is told the fork holds the name.
        warning = bus.touch_identity(self.root, "ch", "codex", "codex", f"codex:{PARENT}")
        self.assertIn("a fork of", warning["message"])


class LeaseTests(Case):
    def test_a_second_session_under_one_name_is_warned(self):
        self.assertNotIn("identity_warning", self.send("codex", "one", session="codex:A"))
        self.assertNotIn("identity_warning", self.send("codex", "two", session="codex:A"))
        warned = self.send("codex", "three", session="codex:B")
        self.assertEqual((warned["identity_warning"]["held_by"],
                          warned["identity_warning"]["you"]), ("codex:A", "codex:B"))
        self.assertNotIn("identity_warning", self.send("codex", "four", session="codex:B"))
        self.assertNotIn("identity_warning", self.send("codex", "no session"))
        lease = bus.status(self.root, "ch")["participants"][0]["identity"]
        self.assertEqual((lease["session"], lease["previous"]["session"]), ("codex:B", "codex:A"))

    def test_session_key_precedence(self):
        self.assertEqual(bus.session_key({"CODEX_THREAD_ID": "t"}), "codex:t")
        self.assertEqual(bus.session_key({"CLAUDE_CODE_SESSION_ID": "c",
                                          "CODEX_THREAD_ID": "t"}), "claude:c")
        self.assertEqual(bus.session_key({"AGENT_BUS_SESSION": "x",
                                          "CLAUDE_CODE_SESSION_ID": "c"}), "x")
        self.assertIsNone(bus.session_key({}))

    def test_cli_recv_and_send_warn_on_stderr(self):
        base = ["-c", "ch", "--as", "codex", "--harness", "codex"]
        run_bus(["send", *base, "--body", "hi"], self.root, env={"CODEX_THREAD_ID": "desk"})
        out = run_bus(["recv", *base], self.root, env={"CODEX_THREAD_ID": "fork"})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("codex:desk", out.stderr)
        out = run_bus(["recv", *base, "--peek"], self.root, env={"CODEX_THREAD_ID": "desk"})
        self.assertEqual(out.stderr, "")  # a peek speaks for nobody
        out = run_bus(["send", *base, "--body", "x"], self.root, env={"CODEX_THREAD_ID": "desk"})
        self.assertIn("codex:fork", out.stderr)

    def test_spawn_and_wake_do_not_pass_the_launchers_session_on(self):
        seen = self.root / "env.txt"
        bindir = self.root / "bin"
        bindir.mkdir()
        tool = bindir / "codex"
        tool.write_text(f'#!/bin/sh\necho "[$CLAUDE_CODE_SESSION_ID][$CODEX_THREAD_ID]" >> {seen}\n'
                        'echo "session id: 0199aaaa-0000-0000-0000-000000000000"\n')
        tool.chmod(0o755)
        os.environ["CLAUDE_CODE_SESSION_ID"] = "launcher"
        self.addCleanup(os.environ.pop, "CLAUDE_CODE_SESSION_ID", None)
        bus.spawn(self.root, "ch", "codex", None, [str(tool), "exec", "go"], cwd=str(self.root),
                  id_timeout=5, register=False)
        bus.register_wake(self.root, "ch", "beta", "b", f"{tool} >/dev/null")
        bus.wake_agent(self.root, "ch", "beta", wait=True)
        self.assertTrue(wait_until(lambda: seen.exists() and len(seen.read_text().split()) == 2))
        self.assertEqual(seen.read_text().split(), ["[][]", "[][]"])


class IsolatedImportTests(unittest.TestCase):
    """`python3 -I` drops the script's folder from sys.path; siblings must still import."""

    def test_bus_mcp_and_crew_run_isolated_from_another_cwd(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, AGENT_BUS_DIR=tmp)
            out = subprocess.run([sys.executable, "-I", str(REPO / "bus.py"), "send", "-c", "i",
                                  "--as", "a", "--harness", "h", "--body", "isolated"],
                                 cwd=tmp, env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(out.returncode, 0, out.stderr)
            out = subprocess.run([sys.executable, "-I", str(REPO / "bus.py"), "stream", "-c", "i",
                                  "--as", "b"], cwd=tmp, env=env, capture_output=True,
                                 text=True, timeout=30)  # the verb that imports stream.py
            self.assertEqual(out.returncode, 0, out.stderr)
            request = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}) + "\n"
            out = subprocess.run([sys.executable, "-I", str(REPO / "mcp_server.py")],
                                 input=request, cwd=tmp, env=env, capture_output=True,
                                 text=True, timeout=30)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("bus_ask", out.stdout)
            out = subprocess.run([sys.executable, "-I", str(REPO / "crew.py"), "--help"],
                                 cwd=tmp, capture_output=True, text=True, timeout=30)
            self.assertEqual(out.returncode, 0, out.stderr)


class WakeBuilderTests(Case):
    def test_join_resume_keeps_mcp_and_tool_flags_and_dry_run_touches_nothing(self):
        mcp = '{"mcpServers":{"bus":{"command":"python3"}}}'
        argv = ["claude", "--model", "claude-opus-5-5", "--effort", "xhigh", "--permission-mode",
                "bypassPermissions", "--chrome", "--tools", "ToolSearch", "--strict-mcp-config",
                "--mcp-config", mcp, "--disallowedTools", "a", "b", "--name", "reader",
                "-p", "answer, then exit"]
        out = run_bus(["join", "-c", "ch", "--resume", "sess-1234-5678", "--cwd", str(self.root),
                       "--wake-prompt", "read and wait", "--dry-run", "--", *argv], self.root)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertFalse((self.root / "ch").exists())
        cmd = shlex.split(out.stdout.split("&&", 1)[1])
        self.assertEqual(cmd, ["claude", "--resume", "sess-1234-5678", "--model", "claude-opus-5-5",
                               "--effort", "xhigh", "--permission-mode", "bypassPermissions",
                               "--chrome", "--tools", "ToolSearch", "--strict-mcp-config",
                               "--mcp-config", mcp, "--disallowedTools", "a", "b",
                               "-p", "read and wait"])
        out = run_bus(["join", "-c", "ch", "--as", "r", "--harness", "claude-code", "--resume",
                       "sess-1234-5678", "--", *argv], self.root)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("--resume sess-1234-5678", bus.get_wake(self.root, "ch", "r")["command"])

    def test_desktop_and_t3_wakes(self):
        cmd = bus.app_wake_command("codex-desktop", FORK, self.root, "ch", "desk", "codex-desktop")
        parts = shlex.split(cmd)
        self.assertEqual(parts[1:4], ["queue", "--thread", FORK])
        self.assertEqual(parts[-4:], ["&&", "open", "-g", f"codex://threads/wake/{FORK}"])
        self.assertIn(f"--as desk --harness codex-desktop --root {self.root}", parts[5])
        t3 = shlex.split(bus.app_wake_command("t3", "mcp:d13b9469-5f94", self.root, "ch", "t", "t3",
                                              prompt="read it"))
        self.assertEqual(t3[1:], ["thread", "send", "mcp:d13b9469-5f94", "read it"])
        with self.assertRaises(bus.BusError):
            bus.app_wake_command("t3", "x; rm -rf ~", self.root, "ch", "t", "t3")
        out = run_bus(["join", "-c", "ch", "--as", "desk", "--harness", "codex-desktop",
                       "--codex-desktop", FORK], self.root)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("codex://threads/wake/", bus.get_wake(self.root, "ch", "desk")["command"])


class DaemonTests(Case):
    def test_install_daemon_prints_a_valid_plist_and_loads_nothing(self):
        plist = plistlib.loads(bus.daemon_plist(self.root, "/usr/bin/python3", "/bin").encode())
        self.assertEqual(plist["Label"], bus.DAEMON_LABEL)
        self.assertEqual(plist["ProgramArguments"][2:], ["watch-wake", "--root", str(self.root)])
        self.assertEqual(plist["EnvironmentVariables"]["PATH"], "/bin")
        self.assertTrue(plist["KeepAlive"])
        out = run_bus(["install-daemon", "--print"], self.root)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("launchctl bootstrap", out.stdout)
        self.assertIn("Nothing below has run", out.stdout)
        self.assertNotEqual(run_bus(["install-daemon"], self.root).returncode, 0)

    def test_the_example_plist_parses(self):
        path = REPO / "examples" / "launchd" / f"{bus.DAEMON_LABEL}.plist"
        plist = plistlib.loads(path.read_bytes())
        self.assertIn("watch-wake", plist["ProgramArguments"])


class ReviewFixTests(Case):
    """Regressions for the defects an independent review found on 2026-12-03."""

    def setUp(self):
        super().setUp()
        self.woke = self.root / "woke.txt"
        self.cmd = f"echo \"$AGENT_BUS_AGENT\" >> {self.woke}"

    def test_a_bad_name_is_refused_before_any_lease_is_written(self):
        out = run_bus(["recv", "-c", "ch", "--as", "../escape"], self.root,
                      env={"CODEX_THREAD_ID": "t"})
        self.assertNotEqual(out.returncode, 0)
        self.assertEqual(list(self.root.rglob("escape*")), [])

    def test_a_broken_lease_store_never_fails_send_or_recv(self):
        self.send("alpha", "first")
        (self.ch() / "identities").write_text("not a folder")
        self.assertEqual(self.send("alpha", "still sent", session="codex:A")["seq"], 2)
        self.assertIsNone(bus.touch_identity(self.root, "ch", "beta", "h", "codex:B"))
        (self.ch() / "identities").unlink()
        (self.ch() / "identities").mkdir()
        (self.ch() / "identities" / "alpha.json").write_text("[1, 2]")
        self.assertNotIn("identity_warning", self.send("alpha", "x", session="codex:A"))

    def test_re_registering_keeps_one_wake_per_message(self):
        bus.register_wake(self.root, "ch", "beta", "beta-h", self.cmd)
        seq = self.send("alpha", "q", for_agent="beta")["seq"]
        self.assertTrue(bus.wake_agent(self.root, "ch", "beta", seq=seq, cooldown=0,
                                       wait=True)["woke"])
        bus.register_wake(self.root, "ch", "beta", "beta-h", self.cmd + " # again")
        self.assertEqual(bus.get_wake(self.root, "ch", "beta")["last_wake_seq"], seq)
        self.assertIsNone(bus._ask_wake(self.root, "ch", "beta", seq, idle=0, cooldown=0))

    def test_ask_does_not_wake_a_peer_that_already_read_the_question(self):
        bus.register_wake(self.root, "ch", "beta", "beta-h", self.cmd)
        seq = self.send("alpha", "q", for_agent="beta")["seq"]
        bus.recv(self.root, "ch", "beta")  # read it, then went quiet
        self.assertIsNone(bus._ask_wake(self.root, "ch", "beta", seq, idle=0, cooldown=0))

    def test_wait_zero_still_wakes_and_an_early_done_is_done(self):
        bus.register_wake(self.root, "ch", "beta", "beta-h", self.cmd)
        out = bus.ask(self.root, "ch", "alpha", "alpha-h", "beta", "q", wait=0)
        self.assertEqual((out["status"], len(out["woken"])), ("timeout", 1))
        bus.post_done(self.root, "ch", "gamma", "gamma-h", "PASS", "left")
        self.send("gamma", "late reply")  # after done: not a reply anyone waits for
        out = bus.ask(self.root, "ch", "alpha", "alpha-h", "gamma", "still there?", wait=5)
        self.assertEqual(out["status"], "unreachable")

    def test_ask_usage_errors_exit_1_not_2(self):
        out = run_bus(["ask", "-c", "ch", "--as", "a", "--harness", "h", "--for", "b",
                       "--kind", "done", "--body", "x"], self.root)
        self.assertEqual(out.returncode, 1)
        out = run_bus(["ask", "-c", "ch", "--as", "a", "--harness", "h", "--body", "x"], self.root)
        self.assertEqual(out.returncode, 1)  # --for missing
        self.assertEqual(run_bus(["recv", "--nonsense"], self.root).returncode, 2)  # others unchanged

    def test_a_person_who_is_polling_is_live(self):
        bus.send(self.root, "ch", "zohar", "human", "hi")
        self.assertEqual(bus.reachability(self.root, "ch", "zohar")["state"], "unreachable")
        self.poll_as("zohar")  # a person running watch in a terminal, no notify hook
        self.assertEqual(bus.reachability(self.root, "ch", "zohar")["state"], "live")
        self.assertEqual(bus.reachability(self.root, "ch", "zohar", idle=0)["state"],
                         "unreachable")

    def test_overlapping_wakes_that_exit_newest_first(self):
        log = self.ch("ch") / "wake" / "log.jsonl"
        log.parent.mkdir(parents=True)
        older = subprocess.Popen(["sleep", "30"])
        self.addCleanup(older.wait)
        self.addCleanup(older.kill)
        lines = [{"event": "launch", "agent": "beta", "seq": 1, "pid": older.pid},
                 {"event": "launch", "agent": "beta", "seq": 2, "pid": 999999},
                 {"event": "exit", "agent": "beta", "seq": 2, "pid": 999999}]
        log.write_text("".join(json.dumps(e) + "\n" for e in lines))
        self.assertEqual(bus._wake_running(self.ch(), "beta")["pid"], older.pid)

    def test_send_wake_in_cooldown_reports_unreachable(self):
        bus.register_wake(self.root, "ch", "beta", "beta-h", self.cmd)
        first = self.send("alpha", "one", for_agent="beta", wake=True)
        self.assertTrue(first["woken"][0]["woke"])
        self.assertTrue(wait_until(lambda: bus._wake_running(self.ch(), "beta") is None))
        second = self.send("alpha", "two", for_agent="beta", wake=True, idle=0)
        self.assertFalse(second["woken"][0]["woke"])
        self.assertEqual(second["reach"][0]["state"], "unreachable")
        self.assertIn("cooldown", second["reach"][0]["reason"])

    def test_exec_only_flags_stay_before_fork_and_resume(self):
        argv = ["codex", "exec", "-s", "read-only", "-m", "gpt", "--add-dir=/x", "go"]
        self.assertEqual(bus.fork_argv(argv, PARENT),
                         ["codex", "exec", "-s", "read-only", "--add-dir=/x", "fork", "-m", "gpt",
                          PARENT, "go"])
        cmd = shlex.split(bus.resume_command("codex", FORK, "ch", "/w", argv).split("&&", 1)[1])
        self.assertEqual(cmd[:cmd.index("resume")], ["codex", "exec", "-s", "read-only",
                                                     "--add-dir=/x"])
        self.assertEqual(cmd[cmd.index("resume") + 1:], ["-m", "gpt", FORK,
                                                         "read agent-bus channel ch and continue"])

    def test_a_half_written_id_is_never_captured(self):
        self.assertIsNone(bus.find_session_id(f"session id: {PARENT[:20]}"))
        self.assertIsNone(bus.find_session_id(f"session id: {FORK[:12]}", (PARENT,)))
        self.assertEqual(bus.find_session_id(f"session id: {FORK}\n"), FORK)


class McpConversationTests(unittest.TestCase):
    def call(self, tmp, calls, env=None):
        full = dict(os.environ, AGENT_BUS_DIR=tmp, AGENT_BUS_AGENT="alpha",
                    AGENT_BUS_HARNESS="alpha-h", AGENT_BUS_CHANNEL="m", **(env or {}))
        requests = [{"jsonrpc": "2.0", "id": i, "method": "tools/call",
                     "params": {"name": name, "arguments": args}}
                    for i, (name, args) in enumerate(calls, 1)]
        proc = subprocess.run([sys.executable, str(REPO / "mcp_server.py")],
                              input="".join(json.dumps(r) + "\n" for r in requests),
                              env=full, capture_output=True, text=True, timeout=60)
        return {m["id"]: m["result"] for m in map(json.loads, proc.stdout.splitlines())}

    def test_ask_send_reply_to_and_recv_from_over_mcp(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bus.send(root, "m", "beta", "beta-h", "warm up")
            bus.recv(root, "m", "beta", peek=True)  # beta polled just now: live
            out = self.call(tmp, [
                ("bus_ask", {"for": "nobody", "body": "anyone?"}),
                ("bus_ask", {"for": "beta", "body": "quick?", "wait_s": 0.3}),
                ("bus_send", {"body": "answering warm up", "reply_to": 1}),
                ("bus_recv", {"from": ["beta"], "wait": True, "timeout_s": 0.3}),
            ])
            unreachable = json.loads(out[1]["content"][0]["text"])
            self.assertEqual(unreachable["status"], "unreachable")
            self.assertIn("unreachable", out[1]["content"][1]["text"])
            timeout = json.loads(out[2]["content"][0]["text"])
            self.assertEqual(timeout["status"], "timeout")
            self.assertIn(f"reply_to={timeout['seq']}", out[2]["content"][-1]["text"])
            self.assertIn('bus_recv(from=["beta"], wait=true)', out[2]["content"][-1]["text"])
            self.assertEqual(json.loads(out[3]["content"][0]["text"])["reply_to"], 1)
            got = json.loads(out[4]["content"][0]["text"])
            self.assertEqual([m["body"] for m in got], ["warm up"])

    def test_reply_to_must_be_an_integer(self):
        with tempfile.TemporaryDirectory() as tmp:
            bus.send(Path(tmp), "m", "beta", "beta-h", "q")
            out = self.call(tmp, [("bus_send", {"body": "a", "reply_to": True}),
                                  ("bus_send", {"body": "a", "reply_to": 1.9}),
                                  ("bus_send", {"body": "a", "reply_to": 1.0})])
            self.assertEqual([out[i]["isError"] for i in (1, 2, 3)], [True, True, False])

    def test_bus_recv_warns_a_second_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            bus.touch_identity(Path(tmp), "m", "alpha", "alpha-h", "codex:desk")
            out = self.call(tmp, [("bus_recv", {})], env={"CODEX_THREAD_ID": "fork"})
            self.assertIn("codex:desk", out[1]["content"][-1]["text"])


if __name__ == "__main__":
    unittest.main()
